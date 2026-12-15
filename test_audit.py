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
import verify_audit
from session import Session, StepError, ranking_only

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
NAMES3 = ["Ana Rivera", "Ben Osei", "Chen Wu"]


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def dump_json(obj, path):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)


def remove_tree(path):
    """Delete a folder and all it holds. Windows will not delete a read-only file, and the
    stored ballots are one, so each file is made writable first."""
    for folder, _, files in os.walk(path):
        for name in files:
            os.chmod(os.path.join(folder, name), 0o644)
    shutil.rmtree(path)


def run_ballot(s, export, archive=True):
    """Take a ballot (a first vote, or a revote begun from one) from created to counted, and
    sealed if asked, through the state machine, as the app would."""
    src = export if os.path.isabs(export) else os.path.join(HERE, "practice", export)
    while s.state != "counted":
        next_step(s, src)
    if archive:
        s.archive()
    return s


def next_step(s, src):
    """Take the one step that comes next for a ballot not yet counted, going by where its
    record stands (so a ballot whose last step failed, or was cut short, is carried on)."""
    names = s.meta["candidates"] if ranking_only(s.meta) else None
    revote = bool(s.meta.get("parent"))
    at = s.state
    if at == "created":
        s.complete("build", survey_id="SV_fake123")
    elif at == "built":
        s.record_preflight(True, [{"check": "everything", "ok": True}])
    elif at == "preflighted":
        s.complete("load_voters", directory_id="POOL_1", mailing_list_id="CG_1")
    elif at == "voters_loaded":
        s.complete("open")
    elif at == "open":
        s.log.confirm("Send the invitation to 25 voters?", "yes")
        s.complete("invite", distribution_id="EMD_1")
    elif at == "invited" and not s.meta.get("invitations_sent"):
        s.complete("confirm_sent", invitations_sent=True)
    elif at == "invited":
        s.complete("close")
    elif at == "closed":
        if not s.responses_stored():
            s.record_responses(src)
        s.complete("download")
    elif at == "downloaded":
        with open(s.path("responses.csv"), encoding="utf-8-sig", newline="") as fh:
            got, rows = tally.read_qualtrics(fh, quiet=True, names=names)
        a = tally.analyze(got, rows, rank_only=names is not None)
        txt, html = report.build_report(s.path("responses.csv"), eligible=s.meta["eligible"],
                                        title=s.meta["title"], revote=revote, names=names)
        write_text(s.path("result.txt"), txt)
        write_text(s.path("result.html"), html)
        s.record_result(a, report.status_line(a, revote, s.meta["eligible"]),
                        [s.path("result.txt"), s.path("result.html")])
    else:
        raise AssertionError(f"no next step from {at!r}")


def whole_vote(folder, fresh, trouble=()):
    """A whole vote with a tie, a revote that leaves it level, the chair's decision and the
    sealing, each step taken going by what the folder holds. trouble: the exceptions a
    failing step may raise; after one, the step is tried again. fresh() says whether to
    reopen the vote from its folder first (as after the program stopped) or to go on with
    the objects in hand (as after a message and Try again). Returns the sealed first vote."""
    first, revote = "export_3_tie_revote_needed.csv", "export_9_revote_still_level.csv"
    top = child = None
    for _ in range(200):
        try:
            if top is None or fresh():
                if not os.path.exists(os.path.join(folder, "session.json")):
                    top = Session.create(None, "Swept", ["Ana Rivera", "Ben Osei", "Chen Wu"],
                                         25, ADMIN, "pdx1", folder=folder)
                else:
                    top = Session.load(folder, operator_name=ADMIN)
                child = None
            if top.state == "archived":
                return top
            if top.state != "counted":
                next_step(top, os.path.join(HERE, "practice", first))
                continue
            stages = top.revote_groups()
            under = [name for _, stage, name in stages if stage == "under_way"]
            if under:
                if child is None or fresh():
                    child = Session.load(top.path(under[0]), operator_name=ADMIN)
                if child.state == "counted":
                    child.archive()
                else:
                    next_step(child, os.path.join(HERE, "practice", revote))
            elif any(stage == "open" for _, stage, _ in stages):
                child = top.start_revote()
            elif top.final()["needs_chair"]:
                top.record_chair_decision(["Ben Osei", "Ana Rivera"], "Closer fit.", CHAIR)
            else:
                top.archive()
        except trouble:
            continue
    raise AssertionError("the vote did not finish")


def failures_in(folder):
    """What the verifier fails in a vote's folder and its revotes', run in this process."""
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        found = verify_audit.verify_session(folder)
    return [f"{os.path.basename(f)}: {c}: {d}" for f, rep in found
            for level, c, d in rep.rows if level == verify_audit.FAIL]


def build_session(root, export, title="Test vote", candidates=None, eligible=25,
                  archive=True, operator=ADMIN):
    """Run a whole vote through the state machine, as the app would."""
    src = os.path.join(HERE, "practice", export)
    names, rows = tally.read_qualtrics(open(src, encoding="utf-8-sig"), quiet=True)
    s = Session.create(root, title, candidates or names, eligible, operator, "pdx1")
    return run_ballot(s, export, archive=archive)


def refused(fn):
    """The refusal a call raises, as text, or "" if it was allowed."""
    try:
        fn()
    except StepError as e:
        return str(e)
    return ""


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
        check("the revote asks for the ranking only", ranking_only(child.meta)
              and child.meta["ballot_parts"] == ["ranking"])
        why = refused(s3.archive)
        check("the first vote cannot be sealed while its revote is open",
              "revote-1" in why and s3.state == "counted", why[:60])
        check("nor a second revote started", "already under way" in refused(s3.start_revote))
        run_ballot(child, "export_4_revote_two_candidates.csv")
        check("the revote's result counts everyone in it, without the offer questions",
              child.meta["result"]["qualified"] == child.meta["candidates"]
              and child.meta["result"]["ranking_only"] is True
              and child.meta["result"]["status"].startswith("Revote decided: Ana Rivera"))
        check("a revote is not itself revoted", "not itself revoted" in refused(child.start_revote))
        s3 = Session.load(s3.folder, operator_name=ADMIN)
        final = s3.final()
        check("with the revote sealed, the final ranking is complete",
              final["complete"] and final["order"][:2] == ["Ana Rivera", "Ben Osei"]
              and final["decided_by"][0] == "the revote: head-to-head wins", str(final)[:90])
        man = s3.archive()
        check("sealing writes the final ranking, and the manifest lists it",
              os.path.exists(s3.path("final_result.txt"))
              and {"final_result.txt", "final_result.html"} <= {f["file"] for f in man["files"]}
              and man["final"]["order"] == final["order"])
        code, out = verify(s3.folder)
        check("parent and revote are both verified", "2 session(s) checked" in out
              and code == 0, f"exit {code}")
        check("and the final ranking is worked out again from the counts",
              "PASS 5. the final ranking follows from the counts" in out)

        print("\nA revote that leaves them level: the chair decides")
        s5 = build_session(os.path.join(tmp, "chair"), "export_3_tie_revote_needed.csv",
                           "Chair decides", archive=False)
        c5 = run_ballot(s5.start_revote(), "export_9_revote_still_level.csv")
        check("the revote reports them still level, for the chair",
              c5.meta["result"]["status"].startswith("STILL LEVEL AFTER THE REVOTE")
              and "chair decides" in c5.meta["result"]["status"])
        s5 = Session.load(s5.folder, operator_name=ADMIN)
        why = refused(s5.archive)
        check("the first vote cannot be sealed until the chair's decision is recorded",
              "chair decides" in why and s5.state == "counted", why[:70])
        check("no further revote is offered", "has had its revote" in refused(s5.start_revote))
        check("the chair must order exactly the candidates still level",
              "exactly the candidates" in refused(
                  lambda: s5.record_chair_decision(["Ana Rivera", "Chen Wu"], "Why", CHAIR)))
        check("and give reasons in writing", "reasons in writing" in refused(
            lambda: s5.record_chair_decision(["Ben Osei", "Ana Rivera"], "  ", CHAIR)))
        check("and be named", "Name the chair" in refused(
            lambda: s5.record_chair_decision(["Ben Osei", "Ana Rivera"], "Why", "")))
        s5.record_chair_decision(["Ben Osei", "Ana Rivera"], "Closer fit to the search.", CHAIR)
        final = s5.final()
        check("the chair's order completes the ranking",
              final["complete"] and final["order"][:2] == ["Ben Osei", "Ana Rivera"]
              and final["decided_by"][0] == "the chair", str(final)[:90])
        s5.archive()
        text = read_text(s5.path("final_result.txt"))
        check("the final result names the chair, the order and the reasons",
              CHAIR in text and "Closer fit to the search." in text
              and "Ben Osei placed above Ana Rivera by: the chair" in text)
        code, out = verify(s5.folder)
        check("the record with a chair's decision verifies", code == 0
              and "PASS 5. the final ranking follows from the counts" in out, f"exit {code}")
        meta = load_json(s5.path("session.json"))
        meta["chair_decisions"][0]["order"] = ["Ana Rivera", "Ben Osei"]
        dump_json(meta, s5.path("session.json"))
        code, out = verify(s5.folder)
        check("a chair's decision altered in session.json is caught",
              code == 1 and "FAIL 3. session.json agrees with the log" in out, f"exit {code}")

        print("\nEvery tie is broken, wherever it sits")
        s6 = build_session(os.path.join(tmp, "twoties"), "export_7_two_ties.csv", "Two ties",
                           archive=False)
        check("both level groups are named in the result",
              len(s6.meta["result"]["tied"]) == 2
              and "and between Chen Wu and Dee Park" in s6.meta["result"]["status"])
        c6 = s6.start_revote()
        check("the first revote is between the first group",
              c6.meta["candidates"] == ["Ana Rivera", "Ben Osei"])
        run_ballot(c6, "export_4_revote_two_candidates.csv")
        s6 = Session.load(s6.folder, operator_name=ADMIN)
        why = refused(s6.archive)
        check("sealing is refused while the lower tie has had no revote",
              "Chen Wu and Dee Park are still level" in why, why[:60])
        d6 = s6.start_revote()
        check("the second revote is between the lower group",
              d6.meta["candidates"] == ["Chen Wu", "Dee Park"] and d6.meta["session_id"] == "revote-2")
        run_ballot(d6, "export_10_revote_lower_pair.csv")
        s6 = Session.load(s6.folder, operator_name=ADMIN)
        final = s6.final()
        check("the final ranking places all four, each by what decided it",
              final["order"] == ["Ana Rivera", "Ben Osei", "Dee Park", "Chen Wu"]
              and final["decided_by"] == ["the revote: head-to-head wins", "head-to-head wins",
                                          "the revote: head-to-head wins"], str(final)[:120])
        s6.archive()
        code, out = verify(s6.folder)
        check("the vote and both revotes verify", code == 0 and "3 session(s) checked" in out,
              f"exit {code}")

        print("\nBelow quorum a ballot decides nothing")
        s7 = build_session(os.path.join(tmp, "short"), "export_3_tie_revote_needed.csv",
                           "Below quorum", eligible=60, archive=False)
        st = s7.meta["result"]["status"]
        check("the result says no decision, before anything else",
              st.startswith("NO DECISION: quorum not met. 24 ballots were received against a "
                            "quorum of 30") and s7.meta["result"]["quorum_met"] is False, st[:60])
        txt = read_text(s7.path("result.txt"))
        check("the written result says so at the top and in its RESULT line",
              "QUORUM NOT MET" in txt and "RESULT: NO DECISION" in txt
              and "REVOTE REQUIRED" not in txt and "Order decided" not in txt)
        check("no revote is offered, though the counts show a tie",
              "did not reach quorum" in refused(s7.start_revote))
        s7.archive()
        code, out = verify(s7.folder)
        check("the record seals and verifies as no decision",
              code == 0 and "below quorum: the ballot decided nothing" in out, f"exit {code}")
        s8 = build_session(os.path.join(tmp, "shortrevote"), "export_3_tie_revote_needed.csv",
                           "Revote below quorum", archive=False)
        few = os.path.join(tmp, "few.csv")
        rows = open(os.path.join(HERE, "practice", "export_4_revote_two_candidates.csv"),
                    encoding="utf-8").read().splitlines()
        write_text(few, "\n".join(rows[:8]) + "\n")   # 5 ballots
        c8 = run_ballot(s8.start_revote(), few)
        check("a revote below quorum decides nothing either",
              c8.meta["result"]["status"].startswith("NO DECISION")
              and c8.meta["result"]["quorum_met"] is False)
        s8 = Session.load(s8.folder, operator_name=ADMIN)
        check("so the first vote still cannot be sealed",
              "still level" in refused(s8.archive))
        e8 = s8.start_revote()
        check("and the revote is held again", e8.meta["session_id"] == "revote-2"
              and e8.meta["candidates"] == ["Ana Rivera", "Ben Osei"])

        print("\nA vote on one candidate")
        s9 = build_session(os.path.join(tmp, "one"), "export_8_one_candidate.csv", "One candidate")
        check("it has the offer question only, and says whether the candidate qualifies",
              s9.meta["ballot_parts"] == ["offer"] and s9.meta["result"]["order"] == ["Ana Rivera"]
              and s9.meta["result"]["status"].startswith("Ana Rivera qualifies"))
        code, out = verify(s9.folder)
        check("its record verifies", code == 0, f"exit {code}")
        check("a ballot needs a candidate", "at least one candidate" in refused(
            lambda: Session.create(os.path.join(tmp, "none"), "None", [], 5, ADMIN)))
        check("a candidate cannot be listed twice", "listed twice" in refused(
            lambda: Session.create(os.path.join(tmp, "twice"), "Twice", ["A", "a"], 5, ADMIN)))

        root4 = os.path.join(tmp, "norevote")
        s4 = build_session(root4, "export_1_clear_winner.csv", "Clear", archive=False)
        try:
            s4.start_revote()
            check("a revote is refused when nothing is tied", False, "it was allowed")
        except StepError as e:
            check("a revote is refused when nothing is tied", True, str(e)[:34] + "…")

        # ------------------------------------------------------- forgeries
        print("\nAttempts to forge a record")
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
            lines = read_text(f.path("audit.jsonl")).splitlines()
            e = json.loads(lines[3]); e["summary"] = "something else"
            lines[3] = json.dumps(e, ensure_ascii=False)
            write_text(f.path("audit.jsonl"), "\n".join(lines) + "\n")

        def delete_log_line(f):
            lines = read_text(f.path("audit.jsonl")).splitlines()
            del lines[4]
            write_text(f.path("audit.jsonl"), "\n".join(lines) + "\n")

        def rehash_after_edit(f):
            lines = read_text(f.path("audit.jsonl")).splitlines()
            e = json.loads(lines[3]); e["summary"] = "something else"
            e.pop("hash"); e["hash"] = audit.digest(e)
            lines[3] = json.dumps(e, ensure_ascii=False)
            write_text(f.path("audit.jsonl"), "\n".join(lines) + "\n")

        def unlock(p):
            """A forger would of course remove the read-only flag first."""
            os.chmod(p, 0o644)
            return p

        def swap_ballots(f):
            p = unlock(f.path("responses.csv"))
            shutil.copyfile(os.path.join(HERE, "practice", "export_6_no_qualifier.csv"), p)

        def edit_a_vote(f):
            p = unlock(f.path("responses.csv"))
            rows = read_text(p).splitlines()
            rows[4] = rows[4].replace("Yes", "No", 1)
            write_text(p, "\n".join(rows) + "\n")

        def rewrite_result(f):
            txt = read_text(f.path("result.txt")).replace("Ana Rivera", "Chen Wu")
            write_text(f.path("result.txt"), txt)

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

        def edit_session_json(change):
            def go(f):
                meta = load_json(f.path("session.json"))
                change(meta)
                dump_json(meta, f.path("session.json"))
            return go

        def refingerprint(f):
            """The careful forger again: alter the result, then give the manifest the new
            file's checksum."""
            rewrite_result(f)
            man = load_json(f.path("manifest.json"))
            for item in man["files"]:
                if item["file"] == "result.txt":
                    item["sha256"] = audit.file_digest(f.path("result.txt"))
                    item["bytes"] = os.path.getsize(f.path("result.txt"))
            dump_json(man, f.path("manifest.json"))

        def drop_manifest(f):
            rewrite_result(f)
            os.remove(f.path("manifest.json"))

        forged("the order changed in session.json",
               edit_session_json(lambda m: m["result"].update(order=["Chen Wu", "Ana Rivera"])),
               "FAIL 3. session.json agrees with the log")
        forged("the electorate changed in session.json",
               edit_session_json(lambda m: m.update(eligible=60, quorum=30)),
               "FAIL 3. session.json agrees with the log")
        forged("the result altered and the manifest given its new checksum", refingerprint,
               "FAIL 6. sealed record")
        forged("the result altered and the manifest removed", drop_manifest,
               "FAIL 6. sealed record")

        print("\nFiles that are not part of the record do not spoil it")
        dstray = os.path.join(tmp, "stray")
        os.makedirs(dstray)
        for name in (".DS_Store", "audit_report.html", "Thumbs.db"):
            write_text(os.path.join(dstray, name), "made before sealing")
        fs = build_session(dstray, "export_1_clear_winner.csv", "Stray files")
        man = load_json(fs.path("manifest.json"))
        listed = {item["file"] for item in man["files"]}
        check("the manifest leaves out the system's files and the rendered report",
              not listed & {".DS_Store", "audit_report.html", "Thumbs.db", "session.json",
                            "audit.jsonl"} and "responses.csv" in listed, str(sorted(listed)))
        write_text(os.path.join(dstray, ".DS_Store"), "Finder was here")
        write_text(os.path.join(dstray, "audit_report.html"), "rendered")
        code, out = verify(fs.folder)
        check("so a later Finder visit, or rendering the report, leaves it verified",
              code == 0 and "PASS 6. sealed record" in out, f"exit {code}")

        print("\nA step interrupted between saving and logging is mended, not a dead end")
        fi = Session.create(os.path.join(tmp, "stopped"), "Stopped", ["A", "B"], 5, ADMIN)
        real = fi.log.state
        def stop(*a, **k):
            raise KeyboardInterrupt("the program was closed here")
        fi.log.state = stop
        try:
            fi.complete("build", survey_id="SV_stopped")
        except KeyboardInterrupt:
            pass
        fi.log.state = real
        code, out = verify(fi.folder)
        check("the gap is there: session.json is a step ahead of the log",
              "FAIL 3. session.json agrees with the log" in out)
        fi2 = Session.load(fi.folder, operator_name=ADMIN)
        code, out = verify(fi.folder)
        check("reopening the vote writes the missing entry, saying so",
              fi2.state == "built" and "PASS 3. session.json agrees with the log" in out
              and "PASS 2. steps taken in a legal order" in out
              and any("entered late" in en["summary"]
                      for en in fi2.log.entries()), f"exit {code}")
        check("and the vote goes on", fi2.can("preflight")[0])

        fl = Session.create(os.path.join(tmp, "leftover"), "Leftover", ["A", "B"], 5, ADMIN)
        src = os.path.join(HERE, "practice", "export_1_clear_winner.csv")
        shutil.copyfile(src, fl.path("responses.csv"))
        os.chmod(fl.path("responses.csv"), 0o444)        # stored, then the program stopped
        check("ballots stored but never recorded are not yet the record",
              not fl.responses_stored())
        fl.record_responses(src)
        check("so they are stored afresh, and recorded", fl.responses_stored()
              and any("left by an earlier attempt" in en["summary"] for en in fl.log.entries()))
        check("after which a second copy is refused",
              "already holds" in refused(lambda: fl.record_responses(src)))

        # ----------------------------------------- the deepest check of all
        print("\nThe recount catches a result that does not follow from the ballots")
        d = os.path.join(tmp, "liar")
        f = build_session(d, "export_1_clear_winner.csv", "Liar", archive=False)
        # Rewrite the logged result to name the wrong winner, re-hashing the whole chain so
        # the chain itself is perfectly consistent. Only re-counting can catch this.
        lines = read_text(f.path("audit.jsonl")).splitlines()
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
        write_text(f.path("audit.jsonl"), "\n".join(out_lines) + "\n")
        meta = load_json(f.path("session.json"))
        meta["result"]["order"] = ["Chen Wu", "Ana Rivera"]
        dump_json(meta, f.path("session.json"))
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
        sealed = build_session(os.path.join(tmp, "sealedhands"), "export_1_clear_winner.csv",
                               "Sealed")
        before = len(sealed.log.entries())
        again = Session.load(sealed.folder, operator_name=CHAIR)
        check("opening a sealed vote under another name adds nothing to its record",
              len(again.log.entries()) == before and again.operator_name == ADMIN)
        check("a session that changed hands still verifies",
              "PASS 7. every action names" in out, f"exit {code}")
        check("the verifier names both operators",
              ADMIN in out and CHAIR in out)

        print("\nA forged name does not survive verification")
        df = os.path.join(tmp, "fakename")
        ff = build_session(df, "export_1_clear_winner.csv", "Fake name")
        lines = read_text(ff.path("audit.jsonl")).splitlines()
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
        write_text(ff.path("audit.jsonl"), "\n".join(out_lines) + "\n")
        code, out = verify(ff.folder)
        check("the re-hashed chain still looks intact", "PASS 1. audit chain" in out)
        check("but the unrecorded change of hands is caught",
              "FAIL 7. every action names" in out, f"exit {code}")

        # --------------------------- the final ranking and the revotes, forged
        print("\nThe final ranking and the list of revotes cannot be changed in session.json")
        sv = build_session(os.path.join(tmp, "finalforge"), "export_3_tie_revote_needed.csv",
                           "Final forged", archive=False)
        run_ballot(sv.start_revote(), "export_9_revote_still_level.csv")
        sv.record_chair_decision(["Ben Osei", "Ana Rivera"], "Closer fit.", CHAIR)
        sv.archive()
        code, out = verify(sv.folder)
        check("the sealed vote, its revote and the chair's decision verify", code == 0,
              f"exit {code}")
        forged = {}
        for what in ("order", "revotes", "folder"):
            forged[what] = os.path.join(tmp, "finalforge-" + what)
            shutil.copytree(sv.folder, forged[what])
        m = load_json(os.path.join(forged["order"], "session.json"))
        m["final"]["order"] = list(reversed(m["final"]["order"]))
        dump_json(m, os.path.join(forged["order"], "session.json"))
        code, out = verify(forged["order"])
        check("a final ranking turned round in session.json is caught",
              code == 1 and "the final ranking in session.json is not the one the log "
              "records" in out, f"exit {code}")
        m = load_json(os.path.join(forged["revotes"], "session.json"))
        m["revotes"] = []
        dump_json(m, os.path.join(forged["revotes"], "session.json"))
        code, out = verify(forged["revotes"])
        check("a revote struck from session.json's list is caught, and still checked",
              code == 1 and "the log records ['revote-1']" in out and "── revote-1" in out,
              f"exit {code}")
        remove_tree(os.path.join(forged["folder"], "revote-1"))
        code, out = verify(forged["folder"])
        check("a revote's folder removed is caught",
              code == 1 and "the record of revote-1 is missing" in out, f"exit {code}")

        # ------------------------------------------- a write that fails, then a retry
        print("\nA step that cannot be saved has not been taken, and may be tried again")
        fw = Session.create(os.path.join(tmp, "failwrite"), "Fail write", ["A", "B"], 5, ADMIN)
        real_replace, tries = os.replace, []
        keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, (0, 0)

        def in_use(src, dst):
            tries.append(dst)
            raise PermissionError(13, "the file is in use")

        def in_use_once(src, dst):
            tries.append(dst)
            if len(tries) == 1:
                raise PermissionError(13, "the file is in use")
            return real_replace(src, dst)
        os.replace = in_use_once
        try:
            fw.complete("build", survey_id="SV_once")
        finally:
            os.replace = real_replace
        check("a write refused for a moment is tried again, and the step is taken",
              fw.state == "built" and len(tries) == 2
              and load_json(fw.path("session.json"))["state"] == "built", f"{len(tries)} tries")
        tries.clear()
        was = json.dumps(fw.meta, sort_keys=True)
        os.replace = in_use
        try:
            fw.record_preflight(True, [{"check": "everything", "ok": True}])
            raised = False
        except OSError:
            raised = True
        finally:
            os.replace = real_replace
        check("a write that keeps failing stops the step, and leaves the vote as it was",
              raised and len(tries) == 3 and fw.state == "built"
              and json.dumps(fw.meta, sort_keys=True) == was
              and load_json(fw.path("session.json")) == fw.meta, f"{len(tries)} tries")
        session_mod.SAVE_PAUSES = keep_pauses
        run_ballot(fw, "export_1_clear_winner.csv")
        check("trying again in the same window takes the step, and the vote seals and "
              "verifies", fw.state == "archived" and not failures_in(fw.folder),
              "; ".join(failures_in(fw.folder))[:90])

        fg = Session.create(os.path.join(tmp, "faillog"), "Fail log", ["A", "B"], 5, ADMIN)
        fg.complete("build", survey_id="SV_log")
        real_state = fg.log.state

        def no_room(*a, **k):
            raise OSError(28, "no space left on device")
        fg.log.state = no_room
        try:
            fg.record_preflight(True, [{"check": "everything", "ok": True}])
            raised = False
        except OSError:
            raised = True
        fg.log.state = real_state
        check("a step saved whose log entry could not be written is saved all the same",
              raised and fg.state == "preflighted"
              and load_json(fg.path("session.json"))["state"] == "preflighted")
        run_ballot(fg, "export_1_clear_winner.csv")
        check("the next step enters it in the log first, and the vote seals and verifies",
              not failures_in(fg.folder)
              and sum("entered late" in en["summary"] for en in fg.log.entries()) == 1,
              "; ".join(failures_in(fg.folder))[:90])

        # ----------------------------------------------- two copies of one vote
        print("\nTwo copies of one vote open: the one left behind cannot undo the other")
        ta = Session.create(os.path.join(tmp, "twocopies"), "Two copies", NAMES3, 25, ADMIN)
        while ta.state != "invited":
            next_step(ta, "")
        tb = Session.load(ta.folder, operator_name=ADMIN)     # a second window, left open
        run_ballot(ta, "export_1_clear_winner.csv")
        check("the other copy still shows the vote as it was", tb.state == "invited")
        why = refused(lambda: tb.complete("abandon", abandon_reason="stale window"))
        check("abandoning from it is refused: the vote is sealed",
              bool(why) and tb.state == "archived"
              and load_json(ta.path("session.json"))["state"] == "archived", why[:60])
        check("and the sealed record is untouched", not failures_in(ta.folder),
              "; ".join(failures_in(ta.folder))[:90])

        tc = Session.create(os.path.join(tmp, "refusal"), "Refusal", NAMES3, 25, ADMIN)
        while tc.state != "invited":
            next_step(tc, "")
        td = Session.load(tc.folder, operator_name=ADMIN)
        run_ballot(tc, "export_1_clear_winner.csv", archive=False)
        why = refused(lambda: td.complete("invite", distribution_id="EMD_2"))
        check("a step refused in the copy left behind does not put the vote back",
              bool(why) and load_json(tc.path("session.json"))["state"] == "counted"
              and td.state == "counted", why[:60])
        te = Session.load(tc.folder)                       # read, and then left behind
        tc.log.note("something happens in the first copy")
        tc.meta["note"] = "moved on"
        tc.save()
        te.meta["note"] = "from the copy left behind"
        why = refused(te.save)
        check("nor can it write over what the other copy has saved",
              "Another copy of the program" in why
              and load_json(tc.path("session.json")).get("note") == "moved on", why[:60])
        tf = Session.load(tc.folder, operator_name=CHAIR)   # someone else takes the vote over
        tc.archive()                                        # and the first copy carries on
        check("a copy that carries on after another took the vote over says so in the log",
              tc.state == "archived" and not failures_in(tc.folder)
              and tc.meta["operator_name"] == ADMIN and tf.meta["operator_name"] == CHAIR,
              "; ".join(failures_in(tc.folder))[:90])

        # A second copy that looks at the vote in the instant between the first copy's
        # saving something and logging it finds it saved and not logged, and enters it. The
        # log holds it once all the same (the third review, 15 December 2026: it held it
        # twice, and the vote could never be sealed).
        print("\nA second copy looks between a save and its log entry: entered once")
        src3 = os.path.join(HERE, "practice", "export_3_tie_revote_needed.csv")
        with open(src3, encoding="utf-8-sig") as fh:
            names3 = tally.read_qualtrics(fh, quiet=True)[0]
        pa = Session.create(os.path.join(tmp, "peek"), "Peek", names3, 25, ADMIN, "pdx1")
        while not (pa.state == "invited" and pa.meta.get("invitations_sent")):
            next_step(pa, src3)
        pb = Session.load(pa.folder, operator_name=ADMIN)       # the second copy

        def looking(real):
            """One of the first copy's log writes, with the second copy looking just before
            it: after the save, before the entry."""
            def write(*a, **k):
                if not pb.refresh():
                    pb.reconcile()
                return real(*a, **k)
            return write

        def entered(test):
            return [en for en in pa.log.entries() if test(en)]
        pa.log.state = looking(pa.log.state)
        next_step(pa, src3)                                     # closes the ballot
        del pa.log.state
        got = entered(lambda en: en["kind"] == "state" and en["data"]["to"] == "closed")
        check("a step the second copy entered late is not entered again by the first",
              pa.state == "closed" and len(got) == 1 and "entered late" in got[0]["summary"],
              f"{len(got)} entries")
        while pa.state != "counted":
            next_step(pa, src3)
        pa.log.action = looking(pa.log.action)
        pc = pa.start_revote()
        del pa.log.action
        got = entered(lambda en: en["summary"].startswith("revote started"))
        check("nor the start of a revote", len(got) == 1 and pa.meta["revotes"] == ["revote-1"],
              f"{len(got)} entries")
        run_ballot(pc, "export_9_revote_still_level.csv")
        pa.log.append = looking(pa.log.append)
        pa.record_chair_decision(["Ben Osei", "Ana Rivera"], "Closer fit.", CHAIR)
        del pa.log.append
        got = entered(lambda en: en["kind"] == "chair")
        check("nor a decision of the chair", len(got) == 1, f"{len(got)} entries")
        pa.archive()
        check("and the vote seals and verifies", pa.state == "archived"
              and not failures_in(pa.folder), "; ".join(failures_in(pa.folder))[:90])

        # The other way round: the second copy read the log before the first copy logged
        # its step, and acts on what it read only afterwards.
        qa = build_session(os.path.join(tmp, "peek2"), "export_1_clear_winner.csv",
                           "Peek, the other way", archive=False)
        qb = Session.load(qa.folder, operator_name=ADMIN)
        earlier = qa.log.entries()                  # what the second copy read
        qa.archive()                                # the first seals, and logs it
        real_entries, reads = qb.log.entries, []

        def read_earlier():
            reads.append(1)
            return earlier if len(reads) == 1 else real_entries()
        qb.log.entries = read_earlier
        qb.refresh()
        del qb.log.entries
        got = [en for en in qa.log.entries()
               if en["kind"] == "state" and en["data"]["to"] == "archived"]
        check("a second copy acting on a log it read earlier does not enter a step the first "
              "has logged since", len(got) == 1 and qb.state == "archived"
              and not failures_in(qa.folder), "; ".join(failures_in(qa.folder))[:90])

        # ------------------------------ session.json held by something else for a moment
        print("\nsession.json cannot be read for a moment: read again, and not misreported")
        ua = Session.create(os.path.join(tmp, "held"), "Held", NAMES3, 25, ADMIN, "pdx1")
        while not (ua.state == "invited" and ua.meta.get("invitations_sent")):
            next_step(ua, "")
        held = {"left": 1, "times": 0}

        def held_open(path, mode="r", *a, **k):
            if os.path.basename(str(path)) == "session.json" and "r" in mode \
                    and held["left"]:
                held["left"] -= 1
                held["times"] += 1
                raise PermissionError(13, "The process cannot access the file")
            return open(path, mode, *a, **k)
        keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, (0, 0)
        session_mod.open = held_open                # session.py's own open(), for this test
        try:
            ua.meta["note"] = "kept"
            why = refused(ua.save)
            check("a read that fails once is tried again, and the save goes through",
                  why == "" and held["times"] == 1
                  and load_json(ua.path("session.json")).get("note") == "kept", why[:60])
            held["left"] = -1                       # held for good
            why = refused(lambda: ua.require("close"))
            check("held for good, a step is refused saying the file could not be read: not "
                  "that nothing was done, nor that another copy changed the vote",
                  "could not be read just now" in why and "nothing was done" not in why
                  and "Another copy" not in why and ua.state == "invited", why[:60])
            ua.meta["note"] = "not kept"
            why = refused(ua.save)
            check("and so is a save", "could not be read just now" in why
                  and "Another copy" not in why, why[:60])
        finally:
            del session_mod.open
            session_mod.SAVE_PAUSES = keep_pauses
        check("nothing was written meanwhile",
              load_json(ua.path("session.json")).get("note") == "kept")
        run_ballot(ua, "export_1_clear_winner.csv")
        check("and the vote goes on, seals and verifies", ua.state == "archived"
              and not failures_in(ua.folder), "; ".join(failures_in(ua.folder))[:90])

        # ------------------------------------------ stopped part-way through a step
        print("\nThe program stopped between two writes of one step: the vote goes on")
        k1 = build_session(os.path.join(tmp, "k1"), "export_3_tie_revote_needed.csv",
                           "Orphan revote", archive=False)
        real_save = k1.save

        def stop(*a, **k):
            raise KeyboardInterrupt("the program was closed here")
        k1.save = stop
        try:
            k1.start_revote()
        except KeyboardInterrupt:
            pass
        k1.save = real_save
        check("a revote's folder made, and the first vote stopped before recording it",
              os.path.exists(k1.path("revote-1", "session.json"))
              and load_json(k1.path("session.json"))["revotes"] == [])
        k1 = Session.load(k1.folder, operator_name=ADMIN)
        c1 = k1.start_revote()
        check("starting the revote again takes that folder up",
              c1.meta["session_id"] == "revote-1" and k1.meta["revotes"] == ["revote-1"]
              and sum(en["summary"] == "this is a revote" for en in c1.log.entries()) == 1)
        run_ballot(c1, "export_4_revote_two_candidates.csv")
        k1.archive()
        check("and the vote and its revote seal and verify", not failures_in(k1.folder),
              "; ".join(failures_in(k1.folder))[:90])

        k2 = build_session(os.path.join(tmp, "k2"), "export_3_tie_revote_needed.csv",
                           "Unlogged revote", archive=False)
        real_action = k2.log.action
        k2.log.action = stop
        try:
            k2.start_revote()
        except KeyboardInterrupt:
            pass
        k2.log.action = real_action
        k2 = Session.load(k2.folder, operator_name=ADMIN)
        check("a revote saved and not logged is entered in the log on reopening",
              sum(en["summary"].startswith("revote started") and "entered late" in
                  en["summary"] for en in k2.log.entries()) == 1)
        run_ballot(Session.load(k2.path("revote-1"), operator_name=ADMIN),
                   "export_9_revote_still_level.csv")
        real_append = k2.log.append

        def stop_chair(kind, *a, **k):
            if kind == "chair":
                raise KeyboardInterrupt("the program was closed here")
            return real_append(kind, *a, **k)
        k2.log.append = stop_chair
        try:
            k2.record_chair_decision(["Ben Osei", "Ana Rivera"], "Closer fit.", CHAIR)
        except KeyboardInterrupt:
            pass
        k2.log.append = real_append
        k2 = Session.load(k2.folder, operator_name=ADMIN)
        check("so is a decision of the chair saved and not logged, and it is not asked again",
              sum(en["kind"] == "chair" for en in k2.log.entries()) == 1
              and len(k2.meta["chair_decisions"]) == 1 and k2.final()["complete"])
        real_replace = os.replace

        def no_manifest(src, dst):
            if os.path.basename(dst) == "manifest.json":
                raise KeyboardInterrupt("the program was closed here")
            return real_replace(src, dst)
        os.replace = no_manifest
        try:
            k2.archive()
        except KeyboardInterrupt:
            pass
        finally:
            os.replace = real_replace
        code, out = verify(k2.folder)
        check("a sealing stopped before its manifest is reported as not finished, not as a "
              "fault", k2.state == "counted" and code == 0
              and "sealing was begun and did not finish" in out, f"exit {code}")
        k2 = Session.load(k2.folder, operator_name=ADMIN)
        k2.archive()
        code, out = verify(k2.folder)
        check("sealing again finishes it, and the record verifies",
              k2.state == "archived" and code == 0
              and out.count("PASS 6. sealed record") == 2,
              f"exit {code}")

        k4 = build_session(os.path.join(tmp, "k4"), "export_1_clear_winner.csv",
                           "Unlogged sealing", archive=False)
        k4.log.state = stop
        try:
            k4.archive()
        except KeyboardInterrupt:
            pass
        check("a sealing saved and not logged leaves the record a step ahead of its log",
              bool(failures_in(k4.folder)))
        k4 = Session.load(k4.folder, operator_name=CHAIR)
        check("opening the sealed vote enters the step, and takes nothing else over",
              k4.state == "archived" and not failures_in(k4.folder)
              and k4.meta["operator_name"] == ADMIN, "; ".join(failures_in(k4.folder))[:90])

        print("\nA write that fails, or the program stopping, at any point of a whole vote")
        real_append_cls, real_replace = audit.AuditLog.append, os.replace
        keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, ()
        count = {"n": 0, "at": None, "raise": None}

        def tick():
            count["n"] += 1
            if count["n"] == count["at"]:
                raise count["raise"](f"write {count['n']} did not happen")

        def counted_append(self, kind, summary, **data):
            tick()
            return real_append_cls(self, kind, summary, **data)

        def counted_replace(src, dst):
            tick()
            return real_replace(src, dst)
        audit.AuditLog.append, os.replace = counted_append, counted_replace
        try:
            whole_vote(os.path.join(tmp, "sweep-clean"), lambda: False)
            writes = count["n"]
            bad = []
            for kind, exc, fresh in (("fails", OSError, False), ("stops", KeyboardInterrupt,
                                                                 True)):
                for at in range(1, writes + 1):
                    count.update(n=0, at=at)
                    count["raise"] = exc
                    folder = os.path.join(tmp, f"sweep-{kind}-{at}")
                    try:
                        if fresh:
                            # the stop: everything in hand is dropped, the folder reopened
                            try:
                                whole_vote(folder, lambda: False)
                            except KeyboardInterrupt:
                                count["at"] = None
                                whole_vote(folder, lambda: True)
                        else:
                            whole_vote(folder, lambda: False, trouble=(OSError, StepError))
                            # The last entry of all may be the one not written: the next
                            # person to open the sealed vote has it entered.
                            Session.load(folder, operator_name=ADMIN)
                        failed = failures_in(folder)
                    except (Exception, KeyboardInterrupt) as e:   # noqa: BLE001
                        failed = [f"{type(e).__name__}: {e}"]
                    if failed:
                        bad.append(f"write {at} {kind}: {failed[0][:120]}")
                check(f"each of the {writes} writes of a vote with a tie, a revote and the "
                      f"chair's decision {kind} in turn, and the vote still seals and verifies",
                      not [b for b in bad if f" {kind}:" in b],
                      f"{len([b for b in bad if f' {kind}:' in b])} did not; first: "
                      + next((b for b in bad if f" {kind}:" in b), "")[:150])
        finally:
            audit.AuditLog.append, os.replace = real_append_cls, real_replace
            session_mod.SAVE_PAUSES = keep_pauses

        # -------------------------------------------------------- secrets
        print("\nSecrets never reach the log")
        d2 = os.path.join(tmp, "secrets")
        f2 = Session.create(d2, "Secrets", ["A", "B"], 10, ADMIN)
        f2.log.api("POST", "/oauth2/token", 200,
                   request={"client_secret": "TOPSECRET", "grant_type": "client_credentials"},
                   response={"access_token": "ALSOSECRET", "scope": "read:surveys"})
        blob = read_text(f2.path("audit.jsonl"))
        check("the client secret is not in the log", "TOPSECRET" not in blob)
        check("the bearer token is not in the log", "ALSOSECRET" not in blob)
        check("the harmless parts are kept", "client_credentials" in blob)

        # ------------------------------------------------ two writers, one log
        print("\nTwo writers cannot break one log's chain")
        import threading
        d3 = os.path.join(tmp, "writers")
        os.makedirs(d3)
        path3 = os.path.join(d3, "audit.jsonl")
        one, two = audit.AuditLog(path3, ADMIN), audit.AuditLog(path3, ADMIN)
        for i in range(6):                       # turn about: each has a stale last entry
            (one if i % 2 else two).note(f"entry {i}")
        ok3, msgs3, n3 = audit.verify_chain(path3)
        check("two copies of a vote's log, writing in turn, keep one unbroken chain",
              ok3 and n3 == 6, "; ".join(msgs3)[:80])

        def many(log, who):
            for i in range(25):
                log.note(f"{who} {i}")
        threads = [threading.Thread(target=many, args=(log, who))
                   for log, who in ((one, "one"), (two, "two"),
                                    (audit.AuditLog(path3, ADMIN), "three"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        ok3, msgs3, n3 = audit.verify_chain(path3)
        check("and so do three writing at once, on threads of their own",
              ok3 and n3 == 81, f"{n3} entries; " + "; ".join(msgs3)[:80])
        # A vote open in two copies of the program (two windows, or two people): each is
        # a process of its own, and the file is held between them while an entry is added.
        writer = ("import sys, audit\n"
                  "log = audit.AuditLog(sys.argv[1], 'Writer ' + sys.argv[2])\n"
                  "for i in range(60):\n"
                  "    log.note(sys.argv[2] + ' ' + str(i))\n")
        procs = [subprocess.Popen([sys.executable, "-c", writer, path3, str(k)], cwd=HERE)
                 for k in range(3)]
        codes = [pr.wait() for pr in procs]
        ok3, msgs3, n3 = audit.verify_chain(path3)
        check("and so do three copies of the program writing at once, each a process of "
              "its own", ok3 and n3 == 261 and codes == [0, 0, 0],
              f"{n3} entries; " + "; ".join(msgs3)[:80])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
