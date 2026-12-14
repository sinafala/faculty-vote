#!/usr/bin/env python3
"""
test_audit.py — offline tests for the audit trail and the session state machine.

Builds complete vote records from the practice ballots, then tries to forge them in several
different ways and checks that the verifier catches each one. Needs nothing but Python.

    python3 test_audit.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import audit
import config
import report
import session as session_mod
import tally
from session import Session, StepError

PASSED = FAILED = 0
HERE = os.path.dirname(os.path.abspath(__file__))


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


ADMIN = "Dana Whitfield"          # the department's administrative assistant, in the tests
CHAIR = "Maria Delgado"           # someone else, for the handover tests


def build_session(root, export, title="Test vote", candidates=None, eligible=25,
                  archive=True, operator=ADMIN):
    """Run a whole vote through the state machine, as the app would."""
    src = os.path.join(HERE, "practice", export)
    names, rows = tally.read_qualtrics(open(src, encoding="utf-8-sig"), quiet=True)
    s = Session.create(root, title, candidates or names, eligible, operator, "pdx1")
    s.complete("build", survey_id="SV_fake123")
    s.record_preflight(True, [{"check": "everything", "ok": True}])
    s.complete("load_voters", directory_id="POOL_1", mailing_list_id="CG_1")
    s.complete("open")
    s.log.confirm("Send the invitation to 25 voters?", "yes")
    s.complete("invite", distribution_id="EMD_1")
    s.complete("confirm_sent", invitations_sent=True)
    s.complete("close")
    s.record_responses(src)
    s.complete("download")
    a = tally.analyze(*tally.read_qualtrics(open(s.path("responses.csv"),
                                                 encoding="utf-8-sig"), quiet=True))
    txt, html = report.build_report(s.path("responses.csv"), eligible=eligible, title=title)
    open(s.path("result.txt"), "w", encoding="utf-8").write(txt)
    open(s.path("result.html"), "w", encoding="utf-8").write(html)
    s.record_result(a, report.status_line(a), [s.path("result.txt"), s.path("result.html")])
    if archive:
        s.archive()
    return s


def verify(folder):
    """Run the verifier as a separate process, the way an auditor would."""
    r = subprocess.run([sys.executable, os.path.join(HERE, "verify_audit.py"), folder],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout + r.stderr


def main():
    import textout
    textout.utf8()
    tmp = tempfile.mkdtemp(prefix="ballotverify_")
    # Keep the tests out of the real settings file: creating a session remembers the
    # operator's name, and a test run must not change what the app offers next time.
    config.app_dir = lambda: os.path.join(tmp, "settings")
    try:
        # ---------------------------------------------------- a clean record
        print("\nA clean record")
        root = os.path.join(tmp, "clean")
        s = build_session(root, "export_1_clear_winner.csv", "Clear winner")
        code, out = verify(s.folder)
        check("a clean record verifies", code == 0, f"exit {code}")
        for n in ("1. audit chain", "2. steps taken", "3. session.json", "4. responses.csv",
                  "5. recount", "6. sealed record", "7. every action names"):
            check(f"check {n} passes", f"PASS {n}" in out)
        check("the operator is named on every entry",
              all(en["operator_name"] == ADMIN for en in s.log.entries()))

        # ---------------------------------------------- the state machine
        print("\nThe order of steps is enforced")
        root2 = os.path.join(tmp, "order")
        s2 = Session.create(root2, "Order test", ["A", "B", "C"], 25, ADMIN)
        for step, word in (("invite", "invite"), ("count", "count"), ("close", "close"),
                           ("archive", "archive"), ("download", "download")):
            try:
                s2.require(step)
                check(f"{word} is refused before its time", False, "it was allowed")
            except StepError as e:
                check(f"{word} is refused before its time", True, str(e)[:38] + "…")
        s2.complete("build", survey_id="SV_x")
        try:
            s2.require("open")
            check("opening is refused until preflight passes", False)
        except StepError:
            check("opening is refused until preflight passes", True)
        s2.record_preflight(False, [{"check": "rank question", "ok": False}])
        check("a failed preflight does not advance the session", s2.state == "built")
        check("a failed preflight still blocks opening", not s2.can("open")[0])
        s2.record_preflight(True, [{"check": "rank question", "ok": True}])
        check("a passed preflight advances the session", s2.state == "preflighted")
        check("the refusals are themselves in the log",
              any(e["kind"] == "problem" for e in s2.log.entries()))

        # ------------------------------------------------------- revotes
        print("\nRevotes")
        root3 = os.path.join(tmp, "revote")
        s3 = build_session(root3, "export_3_tie_revote_needed.csv", "Tied vote", archive=False)
        check("a tied result is recorded as tied", bool(s3.meta["result"]["tied"]))
        child = s3.start_revote()
        check("the revote holds only the tied candidates",
              child.meta["candidates"] == s3.meta["result"]["tied"][0],
              ", ".join(child.meta["candidates"]))
        check("the revote names its parent", child.meta["parent"] == s3.meta["session_id"])
        check("the revote is nested inside the parent folder",
              os.path.dirname(child.folder) == s3.folder)
        s3.archive()
        code, out = verify(s3.folder)
        check("parent and revote are both verified", "2 session(s) checked" in out, f"exit {code}")

        root4 = os.path.join(tmp, "norevote")
        s4 = build_session(root4, "export_1_clear_winner.csv", "Clear", archive=False)
        try:
            s4.start_revote()
            check("a revote is refused when nothing is tied", False, "it was allowed")
        except StepError as e:
            check("a revote is refused when nothing is tied", True, str(e)[:34] + "…")

        # ------------------------------------------------------- forgeries
        print("\nSeven attempts to forge a record")
        def forged(label, mutate, expect):
            d = os.path.join(tmp, "forge_" + label)
            shutil.rmtree(d, ignore_errors=True)
            f = build_session(d, "export_1_clear_winner.csv", "Forge " + label)
            mutate(f)
            code, out = verify(f.folder)
            hit = expect in out and code == 1
            check(f"caught: {label}", hit,
                  "" if hit else f"exit {code}; expected {expect!r}")

        def edit_log_value(f):
            lines = open(f.path("audit.jsonl"), encoding="utf-8").read().splitlines()
            e = json.loads(lines[3]); e["summary"] = "something else"
            lines[3] = json.dumps(e, ensure_ascii=False)
            open(f.path("audit.jsonl"), "w", encoding="utf-8").write("\n".join(lines) + "\n")

        def delete_log_line(f):
            lines = open(f.path("audit.jsonl"), encoding="utf-8").read().splitlines()
            del lines[4]
            open(f.path("audit.jsonl"), "w", encoding="utf-8").write("\n".join(lines) + "\n")

        def rehash_after_edit(f):
            lines = open(f.path("audit.jsonl"), encoding="utf-8").read().splitlines()
            e = json.loads(lines[3]); e["summary"] = "something else"
            e.pop("hash"); e["hash"] = audit.digest(e)
            lines[3] = json.dumps(e, ensure_ascii=False)
            open(f.path("audit.jsonl"), "w", encoding="utf-8").write("\n".join(lines) + "\n")

        def unlock(p):
            """A forger would of course remove the read-only flag first."""
            os.chmod(p, 0o644)
            return p

        def swap_ballots(f):
            p = unlock(f.path("responses.csv"))
            shutil.copyfile(os.path.join(HERE, "practice", "export_6_no_qualifier.csv"), p)

        def edit_a_vote(f):
            p = unlock(f.path("responses.csv"))
            rows = open(p, encoding="utf-8").read().splitlines()
            rows[4] = rows[4].replace("Yes", "No", 1)
            open(p, "w", encoding="utf-8").write("\n".join(rows) + "\n")

        def rewrite_result(f):
            txt = open(f.path("result.txt"), encoding="utf-8").read().replace("Ana Rivera", "Chen Wu")
            open(f.path("result.txt"), "w", encoding="utf-8").write(txt)

        def swap_ballots_and_relock(f):
            """The careful forger: swap the file, then restore the read-only flag."""
            p = unlock(f.path("responses.csv"))
            shutil.copyfile(os.path.join(HERE, "practice", "export_6_no_qualifier.csv"), p)
            os.chmod(p, 0o444)

        forged("a value edited inside the log", edit_log_value, "FAIL 1. audit chain")
        forged("a log line deleted", delete_log_line, "FAIL 1. audit chain")
        forged("a log line edited and re-hashed", rehash_after_edit, "FAIL 1. audit chain")
        forged("the whole ballot file swapped", swap_ballots, "FAIL 4. responses.csv")
        forged("one vote changed in the ballot file", edit_a_vote, "FAIL 4. responses.csv")
        forged("the written result altered", rewrite_result, "FAIL 6. sealed record")
        forged("a swap with the read-only flag put back", swap_ballots_and_relock,
               "FAIL 4. responses.csv")

        # ----------------------------------------- the deepest check of all
        print("\nThe recount catches a result that does not follow from the ballots")
        d = os.path.join(tmp, "liar")
        f = build_session(d, "export_1_clear_winner.csv", "Liar", archive=False)
        # Rewrite the logged result to name the wrong winner, re-hashing the whole chain so
        # the chain itself is perfectly consistent. Only re-counting can catch this.
        lines = open(f.path("audit.jsonl"), encoding="utf-8").read().splitlines()
        out_lines, prev = [], audit.GENESIS
        for ln in lines:
            e = json.loads(ln)
            if e["kind"] == "count":
                e["data"]["result"]["order"] = ["Chen Wu", "Ana Rivera"]
            e["prev"] = prev
            e.pop("hash", None)
            e["hash"] = audit.digest(e)
            prev = e["hash"]
            out_lines.append(json.dumps(e, ensure_ascii=False))
        open(f.path("audit.jsonl"), "w", encoding="utf-8").write("\n".join(out_lines) + "\n")
        meta = json.load(open(f.path("session.json"), encoding="utf-8"))
        meta["result"]["order"] = ["Chen Wu", "Ana Rivera"]
        json.dump(meta, open(f.path("session.json"), "w", encoding="utf-8"), indent=2)
        code, out = verify(f.folder)
        check("the forged chain still looks intact", "PASS 1. audit chain" in out)
        check("but the recount exposes the false result", "FAIL 5. recount" in out, f"exit {code}")

        # ------------------------------------------------- the evidence file
        print("\nThe ballot file is treated as evidence")
        d3 = os.path.join(tmp, "evidence")
        f3 = build_session(d3, "export_1_clear_winner.csv", "Evidence", archive=False)
        mode = oct(os.stat(f3.path("responses.csv")).st_mode)[-3:]
        check("responses.csv is made read-only", mode == "444", mode)
        try:
            f3.record_responses(os.path.join(HERE, "practice", "export_6_no_qualifier.csv"))
            check("a second download is refused", False, "it was allowed")
        except StepError as ex:
            check("a second download is refused", True, str(ex)[:34] + "…")

        # ------------------------------------------------------- the operator
        print("\nThe operator is named per session, and handovers are recorded")
        for bad, label in ((None, "no name"), ("", "an empty name"), ("   ", "only spaces"),
                           ("D", "a single letter")):
            try:
                Session.create(os.path.join(tmp, "noname"), "No name", ["A", "B"], 25, bad)
                check(f"a session with {label} is refused", False, "it was allowed")
            except StepError as ex:
                check(f"a session with {label} is refused", True, str(ex)[:30] + "…")

        dh = os.path.join(tmp, "hands")
        h = Session.create(dh, "Handover", ["A", "B", "C"], 25, ADMIN)
        check("the creator is recorded separately", h.meta["created_by"] == ADMIN)
        h.complete("build", survey_id="SV_h")
        h.set_operator(CHAIR, note="closed and counted the ballot")
        check("the operator changes", h.operator_name == CHAIR)
        check("the roster holds both, in order",
              [x["name"] for x in h.operator_history()] == [ADMIN, CHAIR])
        check("the handover is an entry in the log",
              any(en["kind"] == "operator" for en in h.log.entries()))
        h.record_preflight(True, [{"check": "all", "ok": True}])
        ents = h.log.entries()
        check("entries before the handover keep the first name",
              ents[1]["operator_name"] == ADMIN, ents[1]["kind"])
        check("entries after it carry the second",
              ents[-1]["operator_name"] == CHAIR, ents[-1]["kind"])
        check("setting the same name again is not logged as a handover",
              h.set_operator(CHAIR) == CHAIR and
              sum(1 for en in h.log.entries() if en["kind"] == "operator") == 1)
        h2 = Session.load(h.folder, operator_name=ADMIN)
        check("reopening under another name records the handover",
              h2.operator_name == ADMIN and
              sum(1 for en in h2.log.entries() if en["kind"] == "operator") == 2)
        code, out = verify(h.folder)
        check("a session that changed hands still verifies",
              "PASS 7. every action names" in out, f"exit {code}")
        check("the verifier names both operators",
              ADMIN in out and CHAIR in out)

        print("\nA forged name does not survive verification")
        df = os.path.join(tmp, "fakename")
        ff = build_session(df, "export_1_clear_winner.csv", "Fake name")
        lines = open(ff.path("audit.jsonl"), encoding="utf-8").read().splitlines()
        out_lines, prev = [], audit.GENESIS
        for i, ln in enumerate(lines):
            en = json.loads(ln)
            if i >= 4:                    # re-attribute the second half of the vote
                en["operator_name"] = CHAIR
            en["prev"] = prev
            en.pop("hash", None)
            en["hash"] = audit.digest(en)
            prev = en["hash"]
            out_lines.append(json.dumps(en, ensure_ascii=False))
        open(ff.path("audit.jsonl"), "w", encoding="utf-8").write("\n".join(out_lines) + "\n")
        code, out = verify(ff.folder)
        check("the re-hashed chain still looks intact", "PASS 1. audit chain" in out)
        check("but the unrecorded change of hands is caught",
              "FAIL 7. every action names" in out, f"exit {code}")

        # -------------------------------------------------------- secrets
        print("\nSecrets never reach the log")
        d2 = os.path.join(tmp, "secrets")
        f2 = Session.create(d2, "Secrets", ["A", "B"], 10, ADMIN)
        f2.log.api("POST", "/oauth2/token", 200,
                   request={"client_secret": "TOPSECRET", "grant_type": "client_credentials"},
                   response={"access_token": "ALSOSECRET", "scope": "read:surveys"})
        blob = open(f2.path("audit.jsonl"), encoding="utf-8").read()
        check("the client secret is not in the log", "TOPSECRET" not in blob)
        check("the bearer token is not in the log", "ALSOSECRET" not in blob)
        check("the harmless parts are kept", "client_credentials" in blob)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
