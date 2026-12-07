#!/usr/bin/env python3
"""
test_app.py — drive a whole vote through the app's own logic, with no window and no Qualtrics.

The window in ballot_app.py only calls the methods tested here, so a vote that works in this
file works in the app. Covers a clean vote end to end, a tie and its revote, every refusal
the state machine makes, the voter-list reader, and what happens when Qualtrics says no
half way through.

    python3 test_app.py
"""
import os
import shutil
import sys
import tempfile

import audit
import config
import fake_qualtrics
import verify_audit
import votecontrol
from session import StepError
from qualtrics import QualtricsError
from votecontrol import VoteRun, read_voters

PASSED = FAILED = 0
HERE = os.path.dirname(os.path.abspath(__file__))
ADMIN = "Dana Whitfield"
NAMES = ["Ana Rivera", "Ben Osei", "Chen Wu"]


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


def unnamed_encodings():
    """Every place in the program's Python that reads or writes text without naming an
    encoding, as 'file:line'. Windows would use cp1252 there, which has no arrows, ticks or
    many names' letters (the first Windows build failed on exactly this)."""
    import ast
    import subprocess
    found = []
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=HERE, capture_output=True,
                           text=True, encoding="utf-8", check=False).stdout.split()
    if not files:                                     # not a git checkout: every .py file
        files = [os.path.relpath(os.path.join(b, f), HERE) for b, _, fs in os.walk(HERE)
                 for f in fs if f.endswith(".py")]
    for name in files:
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for c in ast.walk(tree):
            if not isinstance(c, ast.Call) or any(k.arg == "encoding" for k in c.keywords):
                continue
            f = c.func
            if isinstance(f, ast.Name) and f.id == "open":
                mode = c.args[1] if len(c.args) > 1 else next(
                    (k.value for k in c.keywords if k.arg == "mode"), None)
                text_mode = mode is None or (isinstance(mode, ast.Constant)
                                             and "b" not in str(mode.value))
            elif isinstance(f, ast.Attribute) and f.attr in ("read_text", "write_text"):
                text_mode = True
            elif isinstance(f, ast.Attribute) and f.attr == "run" and any(
                    k.arg in ("text", "universal_newlines") for k in c.keywords):
                text_mode = True                      # subprocess.run(..., text=True)
            else:
                continue
            if text_mode:
                found.append(f"{name}:{c.lineno}")
    return found


def voters_csv(path, rows=None, header="email,firstName,lastName"):
    rows = rows if rows is not None else [
        f"voter{i}@osu.edu,Voter,Number{i}" for i in range(1, 26)]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(header + "\n" + "\n".join(rows) + "\n")
    return path


def run_vote(tmp, export, title, mode="good", operator=ADMIN, eligible=25):
    """Everything the operator would click, in order."""
    url, httpd = fake_qualtrics.serve(0, mode, os.path.join(HERE, "practice", export))
    root = os.path.join(tmp, "records")
    r = VoteRun.start(root, title, NAMES, eligible, operator, "CID", "SECRET", "pdx1", url)
    r.check_access()
    r.build()
    r.preflight()
    r.load_voters(voters_csv(os.path.join(tmp, "voters.csv")))
    r.open_ballot()
    r.invite(confirmed_by="yes")
    r.progress()
    r.close_ballot()
    r.download()
    r.check_data()
    r.count()
    return r, httpd


def main():
    import textout
    textout.utf8()
    tmp = tempfile.mkdtemp(prefix="apptest_")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    try:
        # --------------------------------------------------------- a whole vote
        print("\nA whole vote, start to finish")
        r, httpd = run_vote(tmp, "export_1_clear_winner.csv", "Clear winner")
        check("it ends up counted", r.state == "counted", r.state)
        res = r.s.meta["result"]
        check("it names a winner", res["order"][0] == "Ana Rivera",
              " > ".join(res["order"]))
        check("no revote is needed", not r.needs_revote())
        r.share_back("UR_testOperator01")
        out = r.archive()
        check("the record seals", r.state == "archived", r.state)
        check("it verifies", out["verified"],
              "; ".join(f"{c}" for _, c, _ in out["failures"]))
        check("the readable report is written", os.path.exists(out["report"]))
        for f in ("audit.jsonl", "session.json", "responses.csv", "result.txt",
                  "result.html", "audit_report.html", "manifest.json"):
            check(f"the record contains {f}", os.path.exists(r.s.path(f)))
        check("the ballots are read-only",
              oct(os.stat(r.s.path("responses.csv")).st_mode)[-3:] == "444")
        blob = open(r.s.path("audit.jsonl"), encoding="utf-8").read()
        check("no secret reached the record", "SECRET" not in blob and "FAKE-TOKEN" not in blob)
        check("the operator is named throughout",
              all(e["operator_name"] == ADMIN for e in r.s.log.entries()))
        httpd.shutdown()

        # ------------------------------------------------------------- a revote
        print("\nA tie, and the revote it causes")
        r2, httpd2 = run_vote(tmp, "export_3_tie_revote_needed.csv", "Tied vote")
        check("the tie is recognised", r2.needs_revote(),
              r2.s.meta["result"].get("status", "")[:46])
        child = r2.start_revote()
        check("the revote carries only the tied candidates",
              child.s.meta["candidates"] == r2.s.meta["result"]["tied"][0],
              ", ".join(child.s.meta["candidates"]))
        check("the revote sits inside the parent record",
              os.path.dirname(child.folder) == r2.folder)
        check("the revote starts at the beginning", child.state == "created", child.state)
        check("the revote keeps the same operator", child.s.operator_name == ADMIN)
        out2 = r2.archive()
        check("parent and revote verify together", out2["verified"] and out2["sessions"] == 2,
              f"{out2['sessions']} session(s)")
        httpd2.shutdown()

        # -------------------------------------------------- what cannot be done
        print("\nThe app cannot be made to skip a step")
        url, httpd3 = fake_qualtrics.serve(0, "good",
                                           os.path.join(HERE, "practice",
                                                        "export_1_clear_winner.csv"))
        r3 = VoteRun.start(os.path.join(tmp, "records"), "Order", NAMES, 25, ADMIN,
                           "CID", "SECRET", "pdx1", url)
        for step, fn, word in (("invite", r3.invite, "invite anyone"),
                               ("open", r3.open_ballot, "open the ballot"),
                               ("close", r3.close_ballot, "close the ballot"),
                               ("download", r3.download, "download ballots"),
                               ("count", r3.count, "count ballots")):
            try:
                fn()
                check(f"it will not {word} yet", False, "it was allowed")
            except (StepError, KeyError, TypeError) as e:
                check(f"it will not {word} yet", isinstance(e, StepError), type(e).__name__)
        step, what = r3.next_step()
        check("it says what to do next", step == "build", f"{step}: {what}")
        r3.build()
        try:
            r3.open_ballot()
            check("it will not open a ballot that has not passed preflight", False)
        except StepError:
            check("it will not open a ballot that has not passed preflight", True)
        check("next step is now the preflight check", r3.next_step()[0] == "preflight")
        httpd3.shutdown()

        # ------------------------------------------------- Qualtrics refuses
        print("\nWhen Qualtrics refuses half way through")
        url4, httpd4 = fake_qualtrics.serve(0, "noprivs",
                                            os.path.join(HERE, "practice",
                                                         "export_1_clear_winner.csv"))
        r4 = VoteRun.start(os.path.join(tmp, "records"), "Refused", NAMES, 25, ADMIN,
                           "CID", "SECRET", "pdx1", url4)
        r4.build()
        r4.preflight()
        before = r4.state
        try:
            r4.load_voters(voters_csv(os.path.join(tmp, "v2.csv")))
            check("the refusal stops the step", False, "it was allowed")
        except QualtricsError as e:
            check("the refusal stops the step", True)
            check("the message names the missing privilege", "AccessXMDirectory" in str(e))
        check("the session does not advance on a failure", r4.state == before, r4.state)
        check("the failure is in the record",
              any("FORBIDDEN" in str(e.get("data", {})) for e in r4.s.log.entries()))
        httpd4.shutdown()

        # ------------------------------------------------------- the voter list
        print("\nReading the list of eligible voters")
        p = voters_csv(os.path.join(tmp, "ok.csv"))
        people, probs = read_voters(p)
        check("a plain list reads", len(people) == 25 and not probs, f"{len(people)}")

        p = voters_csv(os.path.join(tmp, "odd.csv"),
                       ["Rivera,Ana,ana@osu.edu", "Osei,Ben,ben@osu.edu"],
                       "Last Name,First Name,E-Mail Address")
        people, probs = read_voters(p)
        check("unusual column headings still read", len(people) == 2, f"{len(people)}")
        check("names are picked up", people[0]["firstName"] == "Ana", people[0]["firstName"])

        p = voters_csv(os.path.join(tmp, "bad.csv"),
                       ["good@osu.edu,A,B", ",No,Email", "not-an-email,C,D",
                        "good@osu.edu,A,B", "second@osu.edu,E,F"])
        people, probs = read_voters(p)
        check("good rows are kept", len(people) == 2, f"{len(people)}")
        check("every bad row is reported", len(probs) == 3, f"{len(probs)}")
        check("the duplicate is named", any("more than once" in m for m in probs))
        check("the missing address is named", any("no email" in m for m in probs))
        check("the malformed address is named", any("not an email" in m for m in probs))

        p = voters_csv(os.path.join(tmp, "noemail.csv"), ["Ana,Rivera"], "first,last")
        people, probs = read_voters(p)
        check("a file with no email column says so", not people and "email" in probs[0],
              probs[0][:48])

        # -------------------------------------- one folder holds the whole vote
        print("\nThe operator nominates one folder, and everything lives in it")
        url5, httpd5 = fake_qualtrics.serve(
            0, "good", os.path.join(HERE, "practice", "export_1_clear_winner.csv"))
        nominated = os.path.join(tmp, "Feb 2027 search")
        os.makedirs(nominated)
        # the voter list is already sitting in the folder, as it would be in practice
        voters_csv(os.path.join(nominated, "eligible faculty.csv"))
        r5 = VoteRun.start(None, "Feb search", NAMES, 25, ADMIN, "CID", "SECRET", "pdx1",
                           url5, folder=nominated)
        check("the vote is created in the nominated folder",
              os.path.abspath(r5.folder) == os.path.abspath(nominated), r5.folder)
        check("the folder's own name identifies the vote",
              r5.s.meta["session_id"] == "Feb 2027 search", r5.s.meta["session_id"])
        check("a voter list already there is left alone",
              os.path.exists(os.path.join(nominated, "eligible faculty.csv")))
        r5.build()
        r5.preflight()
        r5.load_voters(os.path.join(nominated, "eligible faculty.csv"))
        check("the voter list is kept with the vote",
              os.path.exists(r5.s.path("voters.csv")))
        r5.open_ballot()
        r5.invite(confirmed_by="yes")
        r5.close_ballot()
        r5.download()
        r5.count()
        out5 = r5.archive()
        check("the sealed record verifies", out5["verified"])
        check("the voter list is sealed with everything else",
              any(f["file"] == "voters.csv" for f in out5["manifest"]["files"]))
        inside = sorted(os.listdir(nominated))
        check("inputs and outputs sit together",
              {"voters.csv", "responses.csv", "result.html", "audit.jsonl",
               "manifest.json", "eligible faculty.csv"} <= set(inside),
              ", ".join(inside))
        try:
            VoteRun.start(None, "Again", NAMES, 25, ADMIN, "CID", "SECRET", "pdx1", url5,
                          folder=nominated)
            check("a folder that already holds a vote is refused", False, "it was allowed")
        except StepError as e:
            check("a folder that already holds a vote is refused", True, str(e)[:34] + "…")
        httpd5.shutdown()

        # ---------------------------------------------- listing past votes
        print("\nFinding earlier votes")
        rows = votecontrol.list_sessions(os.path.join(tmp, "records"))
        check("every vote is listed", len(rows) >= 4, f"{len(rows)}")
        check("each shows where it got to", all(r_["state"] for r_ in rows))
        check("the newest is first", rows[0]["created"] >= rows[-1]["created"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nWindows: every text file names its encoding")
    bad = unnamed_encodings()
    check("no open(), read_text, write_text or text-mode subprocess without an encoding",
          not bad, ", ".join(bad[:8]) + (" …" if len(bad) > 8 else ""))

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
