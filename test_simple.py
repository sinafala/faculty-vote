"""
test_simple.py — the simple window and its driver (autopilot.py), against the stand-in.

    python3 test_simple.py

The driver: a whole vote from the inputs alone; a tie, its revote and the sealing of both;
a revote that leaves them level, and the chair's decision; two tied groups, a revote each;
a vote and a revote below quorum; a vote on one candidate; a revote's sending that fails
and is tried again; invitations that do not all go out; a vote carried on after the program
was closed, from every stage; a ballot check that fails at first. Then the window: the
inputs and their errors, sending, voting, closing, the result, the problems shown before
sealing, the chair's decision, and the window cleared at the end.
"""
import os
import shutil
import sys
import tempfile

import audit
import config
import fake_qualtrics
import session as session_mod
import verify_audit
import votecontrol
from qualtrics import QualtricsError

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import autopilot as ap
from autopilot import NeedsAttention

PASSED = FAILED = 0
NAMES = ["Ana Rivera", "Ben Osei", "Chen Wu"]
ADMIN = "Dana Whitfield"
VOTERS = "\n".join(f"voter.{1000 + i}@osu.edu" for i in range(25))


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


def no_wait(_):
    pass


def practice(name):
    return os.path.join(HERE, "practice", name)


def stop_if_stuck(seconds=300):
    """A window suite that waits for something that never comes would wait for good, and
    print nothing (on GitHub's Macs, 15 December 2026, for 47 minutes). After five minutes
    it says where every thread is, and stops. A whole run takes about a minute. Inside Tk
    no Python line shows where, so on a Mac it also prints what macOS finds there."""
    import faulthandler
    import subprocess
    import threading

    def stop():
        sys.stderr.write(f"\nNo end after {seconds} seconds. Where every thread is:\n")
        faulthandler.dump_traceback(all_threads=True)
        if sys.platform == "darwin":
            try:
                found = subprocess.run(["sample", str(os.getpid()), "1", "-file", "/dev/stdout"],
                                       capture_output=True, text=True, encoding="utf-8",
                                       errors="replace", timeout=90, check=False).stdout
                sys.stderr.write("\n".join(found.splitlines()[:160]) + "\n")
            except (OSError, subprocess.SubprocessError) as e:
                sys.stderr.write(f"(macOS's sample could not be run: {e})\n")
        sys.stderr.flush()
        os._exit(1)
    guard = threading.Timer(seconds, stop)
    guard.daemon = True
    guard.start()


def main():
    import textout
    textout.utf8()
    stop_if_stuck()
    tmp = tempfile.mkdtemp(prefix="simpletest_")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    url, httpd = fake_qualtrics.serve(0, "good", practice("export_1_clear_winner.csv"))
    root = os.path.join(tmp, "votes")
    try:
        print("\nThe inputs")
        names, people, problems = ap.check_inputs(ADMIN, "Search", "\n".join(NAMES), VOTERS)
        check("good inputs pass", not problems and names == NAMES and len(people) == 25,
              "; ".join(problems))
        _, _, p = ap.check_inputs("", "", "", "")
        check("each missing input is named", len(p) == 4, "; ".join(p))
        n1, _, p = ap.check_inputs(ADMIN, "S", "Ana Rivera", VOTERS)
        check("one candidate is a vote (the procedure holds it)", not p and n1 == ["Ana Rivera"],
              "; ".join(p))
        _, _, p = ap.check_inputs(ADMIN, "S", "Ana | Rivera\nBen", VOTERS)
        check("a name with | in it is refused", any("|" in x for x in p), "; ".join(p))
        _, _, p = ap.check_inputs(ADMIN, "S", "Ana\nana\nNo one", "x@gmail.com\nnot an address")
        check("a repeated candidate, No one, a non-OSU address and a line with no address "
              "are each refused", any("twice" in x for x in p) and any("No one" in x for x in p)
              and any("gmail" in x for x in p) and any("Line 2" in x for x in p), "; ".join(p))
        _, _, p = ap.check_inputs(ADMIN, "S", "A\nB", "a.1@osu.edu\na.1@osu.edu")
        check("an address given twice is refused, not quietly dropped",
              any("more than once" in x for x in p), "; ".join(p))
        check("the folder is the date and the title, made unique",
              os.path.basename(ap.new_folder(tmp, "Search: 2027/A")).endswith("Search 2027 A"))
        os.makedirs(ap.new_folder(tmp, "Twice"))
        check("and a second vote of the same name gets its own",
              ap.new_folder(tmp, "Twice").endswith("Twice (2)"))
        check("the quorum is the procedure's", (ap.quorum(25), ap.quorum(1)) == (13, 1))

        print("\nA whole vote, from the inputs alone")
        voters = ap.Voters(people)
        run = ap.begin("Search", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        check("it begins in a folder of its own under the votes folder",
              os.path.dirname(run.folder) == root and run.state == "created")
        check("the number who may vote is the number of voters listed",
              run.s.meta["eligible"] == 25 and run.s.meta["quorum"] == 13)
        ap.send(run, voters, ADMIN, no_wait)
        check("sending takes it to every invitation confirmed sent",
              run.state == "invited" and run.s.meta.get("invitations_sent"), run.state)
        check("the typed list is kept in the vote's folder, and was loaded",
              os.path.exists(os.path.join(run.folder, "typed voter list.csv"))
              and run.s.meta["voters_loaded"] == 25)
        check("the sending was confirmed by the operator, on the record",
              any(e.get("kind") == "confirm" and e.get("data", {}).get("by") == ADMIN
                  or (e.get("kind") == "confirm" and ADMIN in str(e))
                  for e in run.s.log.entries()))
        check("its stage is now voting", ap.where(run, ADMIN)[1] == ap.VOTING)
        c = ap.turnout(run)
        check("the turnout can be read", c["eligible"] == 25, str(c))
        res = ap.close_and_count(run)
        check("closing counts it", run.state == "counted" and res.get("order"), run.state)
        check("its stage is now sealing", ap.where(run, ADMIN)[1] == ap.SEALING)
        sid = run.s.meta["survey_id"]
        check("the checks found no problem, so nothing waits to be seen",
              ap.problems_found(run) == [])
        top = ap.seal(run, ADMIN)
        check("sealing seals it, and deletes it from Qualtrics",
              top.state == "archived" and sid not in fake_qualtrics.STATE["surveys"])
        check("sealed, its stage is done", ap.where(top, ADMIN)[1] == ap.DONE)
        lines, probs, fails = ap.outcome(top, ADMIN)
        check("the outcome gives the ranking first, then the result, with no problem and a "
              "record that verifies",
              lines[:3] == ["The final ranking:", "    1. Ana Rivera", "    2. Ben Osei"]
              and any(x.startswith("The vote") and "Order decided" in x for x in lines)
              and not probs and not fails, " | ".join(lines[:6] + probs + fails))
        check("and gives the ranking, with what decided each position",
              "The final ranking:" in lines and any(
                  "Ana Rivera above Ben Osei: decided by head-to-head wins" in x
                  for x in lines), " | ".join(lines))
        with open(os.path.join(top.folder, "result.txt"), "a", encoding="utf-8") as fh:
            fh.write("altered after sealing\n")
        _, _, fails = ap.outcome(top, ADMIN)
        check("a sealed record that no longer verifies is said to have failed, not verified",
              any("manifest" in f for f in fails), "; ".join(fails)[:90])
        check("a vote sealed is no longer unfinished", not ap.unfinished(root))
        check("the votes folder is remembered", config.get("sessions_root") == root)

        print("\nA tie, its revote, and the sealing of both")
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        tied = ap.begin("Tied", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(tied, voters, ADMIN, no_wait)
        res = ap.close_and_count(tied)
        check("the count calls for a revote", bool(res.get("tied")), res.get("status"))
        check("its stage is revote", ap.where(tied, ADMIN)[1] == ap.REVOTE)
        check("the revote to send is named", ap.next_revote(tied) == (res["tied"][0], 1))
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        child = ap.revote(tied, ADMIN, no_wait)
        check("the revote is sent to the same 25 voters",
              child.state == "invited" and child.s.meta["voters_loaded"] == 25
              and sorted(child.s.meta["candidates"]) == sorted(res["tied"][0]), child.state)
        check("it asks for the ranking only", child.s.meta["ballot_parts"] == ["ranking"])
        at, stage = ap.where(tied, ADMIN)
        check("the first vote's stage leads to the revote, which is voting",
              at.folder == child.folder and stage == ap.VOTING, stage)
        at, stage = ap.where(child, ADMIN)
        check("and so does the revote's own", at.folder == child.folder and stage == ap.VOTING)
        ap.close_and_count(child)
        at, stage = ap.where(tied, ADMIN)
        check("the revote is counted, and is sealed next",
              at.folder == child.folder and stage == ap.SEALING, stage)
        up = ap.seal(child, ADMIN)
        check("sealing the revote returns to the first vote, which is sealed next",
              up.folder == tied.folder and up.state == "counted"
              and ap.where(up, ADMIN)[1] == ap.SEALING, up.state)
        top = ap.seal(up, ADMIN)
        check("then the first vote is sealed", top.folder == tied.folder
              and top.state == "archived"
              and ap.resume(child.folder, ADMIN, "CID", "SECRET", url).state == "archived")
        lines, _, fails = ap.outcome(top, ADMIN)
        at = {k: next(i for i, x in enumerate(lines) if x.startswith(k))
              for k in ("The final ranking:", "The vote", "The revote")}
        check("the outcome gives the final ranking first, then the vote, then the revote",
              at["The final ranking:"] == 0 < at["The vote"] < at["The revote"]
              and any("decided by the revote" in x for x in lines[:at["The vote"]])
              and not fails, " | ".join(lines))
        check("the final ranking is written in the first vote's folder",
              os.path.exists(os.path.join(top.folder, "final_result.txt")))

        print("\nA revote that leaves them level: the chair decides")
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        twice = ap.begin("Tied twice", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(twice, voters, ADMIN, no_wait)
        ap.close_and_count(twice)
        fake_qualtrics.EXPORT_CSV = practice("export_9_revote_still_level.csv")
        child2 = ap.revote(twice, ADMIN, no_wait)
        res2 = ap.close_and_count(child2)
        check("a revote still level is sealed, not revoted again",
              bool(res2.get("tied")) and ap.where(child2, ADMIN)[1] == ap.SEALING
              and "The chair decides" in res2.get("status", ""), res2.get("status"))
        up2 = ap.seal(child2, ADMIN)
        at, stage = ap.where(up2, ADMIN)
        check("then the first vote waits for the chair's decision",
              at.folder == twice.folder and stage == ap.CHAIR, stage)
        again = ap.resume(twice.folder, ADMIN, "CID", "SECRET", url)
        check("and still does when the program is opened again",
              ap.where(again, ADMIN)[1] == ap.CHAIR)
        try:
            ap.seal(again, ADMIN)
            check("it cannot be sealed without the decision", False, "it was sealed")
        except NeedsAttention as e:
            check("it cannot be sealed without the decision", "chair" in e.message,
                  e.message[:70])
        level = again.needs_chair()[0]
        try:
            ap.chair_decides(again, list(reversed(level)), "", "Pat Chair")
            check("a decision with no reasons is refused", False)
        except NeedsAttention as e:
            check("a decision with no reasons is refused", "reasons" in e.message,
                  e.message[:70])
        ap.chair_decides(again, list(reversed(level)), "The stronger teaching record.",
                         "Pat Chair")
        check("with the decision recorded, it is sealed next",
              ap.where(again, ADMIN)[1] == ap.SEALING)
        top2 = ap.seal(again, ADMIN)
        lines2, _, fails2 = ap.outcome(top2, ADMIN)
        check("the outcome gives the chair's decision, the reasons, and the final ranking",
              top2.state == "archived" and not fails2
              and any("The chair (Pat Chair) decided" in x for x in lines2)
              and any("teaching record" in x for x in lines2)
              and any("decided by the chair" in x for x in lines2), " | ".join(lines2)[:200])
        check("in the chair's order",
              lines2.index(f"    1. {level[1]}") < lines2.index(f"    2. {level[0]}"))

        print("\nTwo tied groups: a revote for each, one at a time")
        four = [*NAMES, "Dee Park"]
        fake_qualtrics.EXPORT_CSV = practice("export_7_two_ties.csv")
        both = ap.begin("Two ties", four, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(both, voters, ADMIN, no_wait)
        resb = ap.close_and_count(both)
        group, waiting = ap.next_revote(both)
        check("both groups need a revote, and the first is named",
              len(resb["tied"]) == 2 and waiting == 2 and group == resb["tied"][0],
              resb.get("status"))
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        first = ap.revote(both, ADMIN, no_wait)
        ap.close_and_count(first)
        back = ap.seal(first, ADMIN)
        at, stage = ap.where(back, ADMIN)
        group, waiting = ap.next_revote(back)
        check("with the first sealed, the second group's revote is next",
              stage == ap.REVOTE and waiting == 1 and group == resb["tied"][1], stage)
        fake_qualtrics.EXPORT_CSV = practice("export_10_revote_lower_pair.csv")
        second = ap.revote(back, ADMIN, no_wait)
        check("it is a revote of its own, between the other two",
              second.folder != first.folder
              and sorted(second.s.meta["candidates"]) == sorted(resb["tied"][1]))
        ap.close_and_count(second)
        back = ap.seal(second, ADMIN)
        check("with both sealed, the first vote is sealed next",
              ap.where(back, ADMIN)[1] == ap.SEALING)
        topb = ap.seal(back, ADMIN)
        linesb, _, failsb = ap.outcome(topb, ADMIN)
        check("the outcome gives both revotes and a ranking of all four",
              topb.state == "archived" and not failsb
              and sum(1 for x in linesb if x.startswith("The revote")) == 2
              and all(any(x.strip().endswith(f". {n}") for x in linesb) for n in four),
              " | ".join(linesb)[:200])

        print("\nBelow quorum: shown before anything is sealed")
        many = ap.Voters(ap.read_voter_text(
            "\n".join(f"voter.{2000 + i}@osu.edu" for i in range(60)))[0])
        fake_qualtrics.EXPORT_CSV = practice("export_1_clear_winner.csv")
        short = ap.begin("Short", NAMES, many, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(short, many, ADMIN, no_wait)
        ress = ap.close_and_count(short)
        check("25 ballots of 60 eligible decide nothing",
              ress.get("quorum_met") is False and ress["status"].startswith("NO DECISION"),
              ress.get("status", "")[:60])
        seen = ap.problems_found(short)
        check("its stage is review, not sealing: the problem is shown first",
              ap.where(short, ADMIN)[1] == ap.REVIEW and any("quorum" in x.lower() for x in seen),
              "; ".join(seen)[:80])
        check("nothing is deleted from Qualtrics meanwhile",
              short.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"])
        tops = ap.seal(short, ADMIN, seen)
        check("sealed once seen, and the record says the operator saw the problems",
              tops.state == "archived" and any(
                  e.get("kind") == "confirm" and "quorum" in str(e.get("data")).lower()
                  for e in tops.s.log.entries()))
        liness, probss, failss = ap.outcome(tops, ADMIN)
        check("the outcome says no decision, gives no ranking, and names the problem",
              "NO DECISION" in liness[0] and "The final ranking:" not in liness
              and any("quorum" in x.lower() for x in probss) and not failss,
              " | ".join(liness)[:120])

        print("\nA revote below quorum decides nothing, and is held again")
        import csv
        with open(practice("export_4_revote_two_candidates.csv"), newline="",
                  encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        few = os.path.join(tmp, "export_revote_few.csv")
        with open(few, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(rows[:3 + 5])            # five ballots of 25 eligible
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        thin = ap.begin("Thin revote", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(thin, voters, ADMIN, no_wait)
        rest = ap.close_and_count(thin)
        fake_qualtrics.EXPORT_CSV = few
        r1 = ap.revote(thin, ADMIN, no_wait)
        ap.close_and_count(r1)
        check("the revote below quorum is shown before it is sealed",
              ap.where(thin, ADMIN)[1] == ap.REVIEW and ap.where(thin, ADMIN)[0].folder == r1.folder)
        back = ap.seal(r1, ADMIN, ap.problems_found(r1))
        check("sealed, it leaves the tie as it was: the revote is held again",
              ap.where(back, ADMIN)[1] == ap.REVOTE and ap.held_again(back, rest["tied"][0]) == 1)
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        r2 = ap.revote(back, ADMIN, no_wait)
        ap.close_and_count(r2)
        back = ap.seal(r2, ADMIN)
        topt = ap.seal(back, ADMIN)
        linest, _, failst = ap.outcome(topt, ADMIN)
        check("the second revote decides it, and the record of both is kept",
              topt.state == "archived" and not failst and r2.folder != r1.folder
              and sum(1 for x in linest if x.startswith("The revote")) == 2
              and any("decided by the revote" in x for x in linest), " | ".join(linest)[:200])

        print("\nA vote on one candidate")
        fake_qualtrics.EXPORT_CSV = practice("export_8_one_candidate.csv")
        solo = ap.begin("One", ["Ana Rivera"], voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(solo, voters, ADMIN, no_wait)
        reso = ap.close_and_count(solo)
        check("it has the Yes/No question only, and says whether the candidate qualifies",
              solo.s.meta["ballot_parts"] == ["offer"] and "qualifies" in reso["status"],
              reso.get("status"))
        topo = ap.seal(solo, ADMIN)
        lineso, _, failso = ap.outcome(topo, ADMIN)
        check("it is sealed, with no ranking to give",
              topo.state == "archived" and not failso and "The final ranking:" not in lineso)

        print("\nA revote whose sending fails is tried again, not begun twice")
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        retry = ap.begin("Retry", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(retry, voters, ADMIN, no_wait)
        ap.close_and_count(retry)
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        fake_qualtrics.MODE = "badtoken"
        try:
            ap.revote(retry, ADMIN, no_wait)
            check("the sending fails", False, "it went through")
        except NeedsAttention as e:
            stopped = e.run
            check("the sending fails, naming the revote it happened to",
                  stopped is not None and stopped.s.meta.get("parent")
                  and e.options == (ap.RETRY, ap.ABANDON), e.message[:60])
        fake_qualtrics.MODE = "good"
        at, stage = ap.where(retry, ADMIN)
        check("the vote's stage leads to the revote, not yet sent",
              at.folder == stopped.folder and stage in (ap.UNSENT, ap.READY), stage)
        carried = ap.revote(retry, ADMIN, no_wait)
        check("trying again carries the same revote on: no second one is begun",
              carried.folder == stopped.folder and carried.state == "invited"
              and len(retry.s._read().get("revotes", [])) == 1, carried.state)
        ap.abandon(carried, "test", ADMIN)
        check("a revote abandoned leaves the tie to another revote",
              ap.where(retry, ADMIN)[1] == ap.REVOTE)
        again3 = ap.revote(ap.where(retry, ADMIN)[0], ADMIN, no_wait)
        ap.close_and_count(again3)
        ap.seal(ap.seal(again3, ADMIN), ADMIN)
        check("and that one settles it", ap.where(retry, ADMIN)[1] == ap.DONE)

        print("\nThe voter list a revote goes to is the one loaded last")
        both_lists = os.path.join(tmp, "two lists")
        os.makedirs(both_lists)
        import audit
        log = audit.AuditLog(os.path.join(both_lists, "audit.jsonl"), ADMIN)
        for name in ("voters.xlsx", "voters.csv"):
            with open(os.path.join(both_lists, name), "w", encoding="utf-8") as fh:
                fh.write("Email\n")
        log.file(os.path.join(both_lists, "voters.csv"), note="the eligible-voter list")
        log.file(os.path.join(both_lists, "voters.xlsx"), note="the eligible-voter list")
        check("the list loaded last is chosen, whichever sorts first",
              os.path.basename(ap.voters_file(both_lists)) == "voters.xlsx")
        log.file(os.path.join(both_lists, "voters.csv"), note="the eligible-voter list")
        check("and it follows the record", os.path.basename(ap.voters_file(both_lists))
              == "voters.csv")
        fake_qualtrics.EXPORT_CSV = practice("export_1_clear_winner.csv")

        print("\nInvitations that do not all go out")
        bounced = ap.begin("Bounced", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        fake_qualtrics.MODE = "bounce"
        try:
            ap.send(bounced, voters, ADMIN, no_wait)
            check("the vote stops", False, "it went on")
        except NeedsAttention as e:
            check("the vote stops, saying why, and offers only to abandon it",
                  "bounced" in e.message and e.options == (ap.ABANDON,), e.message[:60])
        fake_qualtrics.MODE = "good"
        ap.abandon(bounced, "invitations bounced", ADMIN)
        check("abandoning it deletes it from Qualtrics",
              bounced.state == "abandoned"
              and bounced.s.meta["survey_id"] not in fake_qualtrics.STATE["surveys"])

        print("\nQualtrics still sending, then done")
        slow = ap.begin("Slow", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        fake_qualtrics.MODE = "mailslow"
        waited = []
        ap.send(slow, voters, ADMIN, waited.append)
        fake_qualtrics.MODE = "good"
        check("it waits and looks again until every invitation is sent",
              slow.s.meta.get("invitations_sent") and len(waited) >= 2, str(waited))
        ap.abandon(slow, "test", ADMIN)

        print("\nA ballot check that fails at first")
        flaky = ap.begin("Flaky", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        real, calls = flaky.preflight, []

        def fails_twice():
            calls.append(1)
            if len(calls) < 3:
                return False, [{"check": "Qualtrics is still indexing", "ok": False,
                                "detail": ""}]
            return real()
        flaky.preflight = fails_twice
        ap.send(flaky, voters, ADMIN, no_wait)
        check("it is checked again, and the vote goes on once it passes",
              len(calls) == 3 and flaky.state == "invited", f"{len(calls)} checks")
        ap.abandon(flaky, "test", ADMIN)
        never = ap.begin("Never", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        never.preflight = lambda: (False, [{"check": "Ballots are anonymous", "ok": False,
                                            "detail": "Qualtrics reports 'No'"}])
        try:
            ap.send(never, voters, ADMIN, no_wait)
            check("a ballot that never passes stops the vote", False)
        except NeedsAttention as e:
            check("a ballot that never passes stops the vote before anything is sent, saying "
                  "what failed", never.state == "built" and "anonymous" in e.message
                  and e.options == (ap.RETRY, ap.ABANDON), e.message[:60])
        ap.abandon(never, "test", ADMIN)

        print("\nCarried on after the program was closed")
        later = ap.begin("Later", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        check("a vote begun is unfinished, and found",
              [v["title"] for v in ap.unfinished(root)] == ["Later"])
        check("before its voters are loaded, its stage is unsent",
              ap.where(later, ADMIN)[1] == ap.UNSENT)
        try:
            ap.send(later, None, ADMIN, no_wait)
            check("without the voter list, it cannot be sent", False)
        except NeedsAttention as e:
            check("without the voter list, it cannot be sent: abandon it",
                  e.options == (ap.ABANDON,) and later.state == "preflighted", later.state)
        ap.send(later, voters, ADMIN, no_wait)
        again = ap.resume(later.folder, ADMIN, "CID", "SECRET", url)
        check("opened again, it is voting", ap.where(again, ADMIN)[1] == ap.VOTING)
        again.close_ballot()
        again = ap.resume(later.folder, ADMIN, "CID", "SECRET", url)
        check("closed but not counted, it is counting", ap.where(again, ADMIN)[1] == ap.COUNTING)
        ap.close_and_count(again)
        ap.seal(again, ADMIN)
        check("and it is carried through to the end", again.state == "archived")

        print("\nAn export the count cannot read stops the step, and says so")
        bad = os.path.join(tmp, "export_bad.csv")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("this,is,not\na,Qualtrics,export\nat,all,no\n1,2,3\n")
        fake_qualtrics.EXPORT_CSV = bad
        unread = ap.begin("Unreadable", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(unread, voters, ADMIN, no_wait)
        try:
            ap.close_and_count(unread)
            check("the count stops", False, "it went on: " + unread.state)
        except NeedsAttention as e:
            check("the count stops with what is wrong, and nothing is sealed or deleted",
                  unread.state in ("closed", "downloaded")
                  and unread.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"]
                  and e.options == (ap.RETRY,), e.message[:80])
        fake_qualtrics.EXPORT_CSV = practice("export_1_clear_winner.csv")

        print("\nA problem in a vote that is also tied is shown before the revote is sent")
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        late = ap.begin("Late and tied", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root,
                        url)
        ap.send(late, voters, ADMIN, no_wait)
        sid_l = late.s.meta["survey_id"]
        fake_qualtrics.STATE["surveys"][sid_l]["finished"] = 23
        late.close_ballot()
        fake_qualtrics.STATE["surveys"][sid_l]["finished"] = 24   # one more, after closing
        ap.close_and_count(late)
        seen_l = ap.problems_found(late)
        check("a ballot that arrived after closing is a problem, and the vote is tied",
              any("after the vote was closed" in x for x in seen_l)
              and bool(late.s.meta["result"]["tied"]), "; ".join(seen_l)[:80])
        check("its stage is review, with the revote to come after",
              ap.where(late, ADMIN)[1] == ap.REVIEW and ap.after_review(late) == ap.REVOTE)
        ap.acknowledge(late, seen_l)
        check("once the operator goes on, the record says so, and the revote is next",
              ap.where(late, ADMIN)[1] == ap.REVOTE and ap.problems_seen(late)
              and sum(e.get("kind") == "confirm" and ap.SEEN in e["data"]["question"]
                      for e in late.s.log.entries()) == 1)
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        child_l = ap.revote(late, ADMIN, no_wait)
        ap.close_and_count(child_l)
        up_l = ap.seal(child_l, ADMIN)
        check("it is not shown again before sealing: it was seen",
              ap.where(up_l, ADMIN)[1] == ap.SEALING)
        top_l = ap.seal(up_l, ADMIN, seen_l)
        _, probs_l, fails_l = ap.outcome(top_l, ADMIN)
        check("the sealed vote's outcome still names it, and the operator was asked once",
              top_l.state == "archived" and not fails_l
              and any("after the vote was closed" in x for x in probs_l)
              and sum(e.get("kind") == "confirm" and ap.SEEN in e["data"]["question"]
                      for e in top_l.s.log.entries()) == 1)

        print("\nA vote from the full window, where fewer are listed than may vote")
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        few = ap.Voters(ap.read_voter_text(
            "\n".join(f"voter.{3000 + i}@osu.edu" for i in range(24)))[0])
        full = votecontrol.VoteRun.start(None, "Full window", NAMES, 25, ADMIN, "CID",
                                         "SECRET", "pdx1", base_url=url,
                                         folder=os.path.join(root, "full window vote"))
        lists_before = len(fake_qualtrics.STATE["lists"])
        ap.send(full, few, ADMIN, no_wait)
        check("24 listed of 25 who may vote: the ballot goes out, with one voter list",
              full.state == "invited" and full.s.meta["voters_loaded"] == 24
              and full.s.meta["eligible"] == 25
              and len(fake_qualtrics.STATE["lists"]) == lists_before + 1, full.state)
        ap.close_and_count(full)
        ap.acknowledge(full, ap.problems_found(full))
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        lists_before = len(fake_qualtrics.STATE["lists"])
        child_f = ap.revote(full, ADMIN, no_wait)
        check("its revote goes to the same 24, without stopping over the 25",
              child_f.state == "invited" and child_f.s.meta["voters_loaded"] == 24
              and child_f.s.meta["eligible"] == 25
              and len(fake_qualtrics.STATE["lists"]) == lists_before + 1, child_f.state)
        ap.close_and_count(child_f)
        check("and both seal", ap.seal(ap.seal(child_f, ADMIN), ADMIN).state == "archived")
        fake_qualtrics.EXPORT_CSV = practice("export_1_clear_winner.csv")
        loaded = votecontrol.VoteRun.start(None, "Loaded there", NAMES, 25, ADMIN, "CID",
                                           "SECRET", "pdx1", base_url=url,
                                           folder=os.path.join(root, "loaded there"))
        loaded.build()
        loaded.preflight()
        loaded.load_voters(loaded.save_typed_voters(few.people))
        check("a vote whose voters the full window loaded is ready, not unsent",
              ap.where(loaded, ADMIN)[1] == ap.READY)
        ap.send(loaded, None, ADMIN, no_wait)
        check("and is sent as it stands, with no list at hand", loaded.state == "invited"
              and loaded.s.meta["voters_loaded"] == 24)
        ap.close_and_count(loaded)
        ap.seal(loaded, ADMIN, ap.problems_found(loaded))

        print("\nAn abandonment that deleted the ballot and then stopped")
        half = ap.begin("Half abandoned", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root,
                        url)
        ap.send(half, voters, ADMIN, no_wait)
        real_list = half.q.delete_contact_list

        def no_list(*a, **k):
            raise QualtricsError("Qualtrics could not delete the list", status=500)
        half.q.delete_contact_list = no_list
        try:
            ap.abandon(half, "the invitations were wrong", ADMIN)
            check("the abandonment stops", False)
        except NeedsAttention:
            check("the abandonment stops with the ballot deleted and the vote not abandoned",
                  half.state == "invited" and bool(half.s.meta.get("survey_id_deleted")))
        half.q.delete_contact_list = real_list
        check("its stage is abandoning, not voting: there is no ballot to vote on",
              ap.where(half, ADMIN)[1] == ap.ABANDONING)
        ap.abandon(half, "the invitations were wrong", ADMIN)
        check("abandoning again finishes it", ap.where(half, ADMIN)[1] == ap.ABANDONED)

        print("\nA second window looks while the first is between saving and logging")
        one = ap.begin("Two windows", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(one, voters, ADMIN, no_wait)
        other = votecontrol.VoteRun.resume(one.folder, ADMIN, "CID", "SECRET", base_url=url)
        real_state, looked = one.s.log.state, []

        def peeked(*a, **k):
            looked.append(ap.where(other, ADMIN)[1])    # the other window's timer fires here
            return real_state(*a, **k)
        one.s.log.state = peeked
        ap.close_and_count(one)
        del one.s.log.state
        steps_to = [e["data"]["to"] for e in one.s.log.entries() if e.get("kind") == "state"]
        check("each step is in the log once, whichever window entered it",
              len(looked) == 3 and all(steps_to.count(st) == 1
                                       for st in ("closed", "downloaded", "counted")),
              ", ".join(steps_to))
        _, _, fails_t = ap.outcome(ap.seal(one, ADMIN), ADMIN)
        check("and the vote seals and verifies", one.state == "archived" and not fails_t,
              "; ".join(fails_t)[:90])

        print("\nSealed, and then the readable copy or the log's last entry cannot be written")
        nr = ap.begin("No readable copy", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root,
                      url)
        ap.send(nr, voters, ADMIN, no_wait)
        ap.close_and_count(nr)
        real_render = ap.audit_report.render

        def no_room(folder):
            raise OSError(28, "No space left on device")
        ap.audit_report.render = no_room
        try:
            ap.seal(nr, ADMIN)
            said = ""
        except NeedsAttention as e:
            said = e.message
        finally:
            ap.audit_report.render = real_render
        check("the readable copy cannot be written: the vote is sealed all the same, and "
              "nothing says it could not be", said == "" and nr.state == "archived", said[:80])
        _, _, fails_n = ap.outcome(nr, ADMIN)
        check("and showing the result writes it", not fails_n
              and os.path.exists(os.path.join(nr.folder, "audit_report.html")),
              "; ".join(fails_n)[:90])
        hl = ap.begin("Log held", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(hl, voters, ADMIN, no_wait)
        ap.close_and_count(hl)

        def log_held(*a, **k):
            raise PermissionError(13, "the log is in use")
        hl.s.log.state = log_held
        try:
            ap.seal(hl, ADMIN)
            said = ""
        except NeedsAttention as e:
            said = e.message
        del hl.s.log.state
        check("the log's last entry cannot be written: it says the record was sealed, and "
              "that the entry is written when the vote is next opened",
              "was sealed" in said and "next opened" in said and "Could not seal" not in said
              and hl.state == "archived", said[:80])
        again, stage = ap.where(votecontrol.VoteRun.resume(hl.folder, ADMIN, "CID", "SECRET",
                                                           base_url=url), ADMIN)
        _, _, fails_h = ap.outcome(again, ADMIN)
        check("opened again, it is done and verifies, with its readable copy",
              stage == ap.DONE and not fails_h
              and os.path.exists(os.path.join(hl.folder, "audit_report.html")),
              "; ".join(fails_h)[:90])

        print("\nThe outcome says who qualifies")
        import csv
        with open(practice("export_1_clear_winner.csv"), encoding="utf-8-sig",
                  newline="") as fh:
            table = list(csv.reader(fh))
        col = table[0].index("OFFER2")
        for row in table[3:]:
            row[col] = "No"
        sole = os.path.join(tmp, "export_sole.csv")
        with open(sole, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(table)
        fake_qualtrics.EXPORT_CSV = sole
        only = ap.begin("One qualifies", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root,
                        url)
        ap.send(only, voters, ADMIN, no_wait)
        ap.close_and_count(only)
        lines_o, _, fails_o = ap.outcome(ap.seal(only, ADMIN), ADMIN)
        check("one of three qualifies: the result names the one, and those who do not",
              "Ana Rivera is the only candidate who qualifies" in lines_o[0]
              and any("Qualifies: Ana Rivera. Does not qualify: Ben Osei, Chen Wu." in x
                      for x in lines_o) and not fails_o, " | ".join(lines_o)[:160])
        fake_qualtrics.EXPORT_CSV = practice("export_1_clear_winner.csv")

        print("\nA file that cannot be written, or the program stopping, at any point")
        bad = swept(tmp, url, voters, every=9)
        fake_qualtrics.EXPORT_CSV = practice("export_1_clear_winner.csv")
        check("at every ninth write of a vote with a tie, a revote and the chair's decision, "
              "a write that fails and then a stop: the vote still seals and verifies, with "
              "one mailing for each ballot", not bad, "; ".join(bad)[:300])

        print("\nThe window")
        failed_window = window_tests(tmp, url)
        check("the window's tests ran", failed_window is not None)
    finally:
        httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


def swept(tmp, url, voters, every=1):
    """Take a whole vote (a tie, a revote that leaves it level, the chair's decision, the
    sealing) through the driver once for each write to the vote's folder in turn (every:
    each n-th), with that write failing, and again with the program stopping there. After
    a failure the same step is tried again, as Try again does; after a stop the vote is
    reopened from its folder. Returns what went wrong, as text: nothing, if every vote
    sealed and verified with one mailing for each ballot."""
    import contextlib
    import io
    real_append, real_replace = audit.AuditLog.append, os.replace
    keep = session_mod.SAVE_PAUSES, audit.OPEN_PAUSES, votecontrol.RESEND_AFTER
    session_mod.SAVE_PAUSES, audit.OPEN_PAUSES, votecontrol.RESEND_AFTER = (), (), 0
    count = {"n": 0, "at": None, "raise": None}

    def tick():
        count["n"] += 1
        if count["n"] == count["at"]:
            raise count["raise"](f"write {count['n']} did not happen")

    def counted_append(self, kind, summary, **data):
        tick()
        return real_append(self, kind, summary, **data)

    def counted_replace(src, dst):
        tick()
        return real_replace(src, dst)

    def drive(run, reopen):
        for _ in range(300):
            if reopen:
                run = ap.resume(run.folder, ADMIN, "CID", "SECRET", url)
            run, stage = ap.where(run, ADMIN)
            revote = bool(run.s.meta.get("parent"))
            if stage in (ap.UNSENT, ap.READY):
                v = voters
                if revote:
                    path = ap.voters_file(os.path.dirname(run.folder))
                    v = ap.Voters(votecontrol.read_voters(path)[0], path)
                ap.send(run, v, ADMIN, no_wait)
            elif stage == ap.SENDING:
                ap.confirm_sent(run, no_wait)
            elif stage in (ap.VOTING, ap.COUNTING):
                fake_qualtrics.EXPORT_CSV = practice(
                    "export_9_revote_still_level.csv" if revote
                    else "export_3_tie_revote_needed.csv")
                ap.close_and_count(run)
            elif stage == ap.REVIEW:
                ap.acknowledge(run, ap.problems_found(run))
            elif stage == ap.REVOTE:
                run = ap.revote(run, ADMIN, no_wait)
            elif stage == ap.CHAIR:
                ap.chair_decides(run, ["Ben Osei", "Ana Rivera"], "Closer fit.", "The Chair")
            elif stage == ap.SEALING:
                run = ap.seal(run, ADMIN)
            elif stage == ap.DONE:
                return run
            else:
                raise AssertionError(f"stage {stage}")
        raise AssertionError("the vote did not finish")

    def one(at, exc, name):
        count.update(n=0, at=None)
        run = ap.begin("Swept", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1",
                       os.path.join(tmp, "swept", name), url)
        mailings = len(fake_qualtrics.STATE["distributions"])
        count.update(n=0, at=at)
        count["raise"] = exc
        top = None
        for attempt in range(40):
            try:
                top = drive(run, reopen=exc is KeyboardInterrupt and attempt > 0)
                break
            except NeedsAttention as e:
                run = e.run or run
            except KeyboardInterrupt:
                count["at"] = None
        writes, count["at"] = count["n"], None
        if top is None:
            return ["it did not finish"], writes
        found = []
        with contextlib.redirect_stdout(io.StringIO()):
            for f, rep in verify_audit.verify_session(top.folder):
                found += [f"{os.path.basename(f)}: {c}: {d}" for level, c, d in rep.rows
                          if level == verify_audit.FAIL]
        sent = len(fake_qualtrics.STATE["distributions"]) - mailings
        if sent != 2:
            found.append(f"{sent} mailings for a vote and its one revote")
        if top.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"]:
            found.append("the vote is still in Qualtrics")
        return found, writes

    bad = []
    audit.AuditLog.append, os.replace = counted_append, counted_replace
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            found, writes = one(None, None, "clean")
        bad += [f"with nothing failing: {x}" for x in found]
        for kind, exc in (("fails", OSError), ("stops", KeyboardInterrupt)):
            for at in range(1, writes + 1, every):
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        found, _ = one(at, exc, f"{kind}-{at}")
                except Exception as e:  # noqa: BLE001 -- reported as this write's failure
                    found = [f"{type(e).__name__}: {e}"]
                bad += [f"write {at} {kind}: {x}" for x in found]
    finally:
        audit.AuditLog.append, os.replace = real_append, real_replace
        session_mod.SAVE_PAUSES, audit.OPEN_PAUSES, votecontrol.RESEND_AFTER = keep
    return bad


def window_tests(tmp, url):
    """The simple window, driven as an operator would, with the stand-in."""
    try:
        import tkinter as tk
        import tkinter.messagebox as mb
    except ImportError:
        print("  (no Tk here: the window is not tested)")
        return None
    import keystore
    import simple_app
    keystore.use_memory()
    told, asked, answers = [], [], []          # answers: what to say next (default yes)
    mb.showinfo = lambda t, m=None, **k: told.append(str(m))
    mb.showerror = lambda t, m=None, **k: told.append("ERROR " + str(m))
    mb.askyesno = lambda t, m=None, **k: (asked.append(str(m)),
                                          answers.pop(0) if answers else True)[1]
    choices = []
    simple_app.ask_what_now = lambda parent, message, options: (
        choices.append((message, options)), None)[1]
    for k in ("QUALTRICS_CLIENT_ID", "QUALTRICS_CLIENT_SECRET"):
        os.environ.pop(k, None)
    root = tk.Tk()
    root.withdraw()

    # For an error in one of its own scripts Tk puts up a dialog, and waits for a click: in
    # a test run, a wait for good. The error is printed and counted as a failure instead.
    def tk_error(*words):
        check("Tk reports no error of its own", False, " ".join(str(w) for w in words)[:400])
    root.tk.createcommand("bgerror", tk_error)
    votes = os.path.join(tmp, "window votes")
    app = simple_app.SimpleApp(root, base_url=url, votes_root=votes, wait=no_wait)

    def settle(until=None, limit=400):
        for _ in range(limit):
            root.update()
            app.drain_once()
            if not app.busy and (until is None or until()):
                return True
            root.after(5)
        return False

    settle()
    check("it opens on the inputs, asking for the keys (none kept)",
          app.screen == "start" and app.keys_shown, app.screen)
    app.do_continue()
    settle()
    check("missing inputs are named, and nothing begins",
          app.screen == "start" and told and "Type your name" in told[-1])
    app.operator.set(ADMIN)
    app.client_id.set("CID")
    app.secret.set("SECRET")
    app.title.set("Window vote")
    app.cands.insert("1.0", "\n".join(NAMES))
    app.voters_box.insert("1.0", VOTERS)
    app.do_continue()
    settle()
    check("with the inputs given, the keys are checked and kept, then it asks to send",
          app.screen == "confirm" and keystore.load() == ("CID", "SECRET"), app.screen)
    check("the confirmation says who gets it, what it asks, and the quorum",
          "25 faculty" in app.confirm_text and "quorum is 13" in app.confirm_text
          and "basic requirements of the search" in app.confirm_text
          and "random order" in app.confirm_text, app.confirm_text[:80])
    check("nothing has been created yet", not os.path.isdir(votes)
          or not os.listdir(votes))
    app.do_send()
    settle(lambda: app.screen == "voting")
    check("sending runs every step out of sight, and voting is open",
          app.screen == "voting" and app.run.state == "invited", app.screen)
    check("the steps are not shown: no log of them in the window",
          not hasattr(app, "log"))
    check("it says how many have voted", "of 25 have voted" in app.turnout_lbl.cget("text"),
          app.turnout_lbl.cget("text"))
    app.refresh_btn.invoke()
    asking = app.turnout_lbl.cget("text")
    greyed = app.refresh_btn.instate(["disabled"])
    settle()
    check("Refresh the count asks Qualtrics again, greyed while it asks",
          asking == "Asking Qualtrics…" and greyed
          and "of 25 have voted" in app.turnout_lbl.cget("text")
          and not app.refresh_btn.instate(["disabled"]), (asking, greyed))
    check("the vote is closed with Close the vote and tally",
          any(getattr(w, "cget", None) and w.winfo_class() == "TButton"
              and w.cget("text") == "Close the vote and tally"
              for w in app.frames["voting"].winfo_children()))
    print("  (one thing at a time)")
    app.asking = True
    app.refresh_turnout()
    check("while a question is on the screen, the turnout is not asked for",
          not app.busy)
    app.asking = False
    order = []
    import threading
    hold = threading.Event()
    app.work("first", lambda: (hold.wait(5), order.append("first ran"))[1],
             lambda _: order.append("first done"), quiet=True)
    app.work("second", lambda: order.append("second ran"),
             lambda _: order.append("second done"), quiet=True)
    check("work asked for while another runs waits: no second worker is started",
          app.busy and order == [] and len(app.waiting) == 1, str(order))
    was = len(told)
    check("the window will not close while a step runs, and says why",
          app.on_close() is False and len(told) == was + 1 and "still running" in told[-1])
    hold.set()
    settle(lambda: "second done" in order)
    check("then it runs in its turn",
          order == ["first ran", "first done", "second ran", "second done"], str(order))
    app.work("exit", lambda: sys.exit("the count gave up"), lambda _: None, quiet=True)
    settle(lambda: any("the count gave up" in t for t in told))
    check("a step that ends the thread outright is shown as an error, and the window goes on",
          not app.busy and any("ERROR" in t and "the count gave up" in t for t in told)
          and app.screen == "voting", app.screen)

    was = len(told)
    app.work("after", lambda: 1, lambda _: 1 / 0, quiet=True)
    settle(lambda: len(told) > was)
    check("an error in what follows a step is shown too, and the window is not left waiting",
          not app.busy and "ERROR" in told[-1] and "ZeroDivisionError" in told[-1]
          and app.screen == "voting", app.screen)

    print("  (a step the program takes by itself that keeps failing)")
    fake_qualtrics.MODE = "nodelete"            # Qualtrics fails to delete: no sealing
    shown_before = len(choices)
    app.do_close()
    settle(lambda: app.screen == "stopped")
    check("sealing that fails stops the vote, with the reason, shown once and not again "
          "and again",
          app.screen == "stopped" and len(choices) == shown_before + 1
          and choices[-1][1] == ("retry",)
          and "Could not seal the record" in app.stopped_box.get("1.0", "end")
          and not app.busy, f"{app.screen}, {len(choices) - shown_before} message(s)")
    check("the vote is counted, nothing is sealed, and the window can be closed",
          app.run.state == "counted"
          and app.run.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"]
          and "offered again when the program starts" in app.stopped_box.get("1.0", "end"))
    fake_qualtrics.MODE = "good"

    folder = app.run.folder
    app.do_try_again()
    settle(lambda: app.screen == "result")
    check("Try again, with the fault put right, seals it and shows the result",
          app.screen == "result" and "Order decided" in app.result_text, app.result_text[:60])
    check("with the folder where the record is, said to be verified because it was checked",
          folder in app.result_text and "sealed and verified" in app.result_text
          and "The final ranking:" in app.result_text)
    real_outcome = ap.outcome
    failed = "6. sealed record matches its manifest: result.txt has changed"
    ap.outcome = lambda run, op: (["The vote: x"], [], [failed])
    app.finished(app.run)
    ap.outcome = real_outcome
    check("a record that does not verify is never called verified",
          "DID NOT VERIFY" in app.result_text and "sealed and verified" not in app.result_text
          and "result.txt has changed" in app.result_text)
    app.finished(app.run)
    app.do_done()
    settle()
    check("Done clears the window: no vote, no name, nothing typed",
          app.run is None and app.operator.get() == "" and app.title.get() == ""
          and not app.cands.get("1.0", "end").strip()
          and not app.voters_box.get("1.0", "end").strip() and app.screen == "start")
    check("nor anything of it out of sight: the hidden screens' words, the candidates, the "
          "keys checked",
          app.names is None and app.checked_keys is None and app.voters is None
          and not any(w.cget("text") for w in (app.confirm_lbl, app.revote_lbl,
                                               app.chair_lbl, app.turnout_lbl, app.busy_lbl))
          and not app.review_box.get("1.0", "end").strip()
          and not app.result_box.get("1.0", "end").strip() and not app.result_text
          and not app.confirm_text)
    check("the keys kept are filled in again, and not asked for",
          not app.keys_shown and app.client_id.get() == "CID")

    print("  (an error, offering what may be done)")
    fake_qualtrics.MODE = "bounce"
    app.operator.set(ADMIN)
    app.title.set("Bounced in the window")
    app.cands.insert("1.0", "\n".join(NAMES))
    app.voters_box.insert("1.0", VOTERS)
    app.do_continue()
    settle()
    simple_app.ask_what_now = lambda parent, message, options: (
        choices.append((message, options)), "abandon")[1]
    app.do_send()
    settle(lambda: app.screen == "start" and not app.busy)
    fake_qualtrics.MODE = "good"
    check("a failed step shows only its error, offering to abandon",
          choices and "bounced" in choices[-1][0] and choices[-1][1] == ("abandon",),
          choices[-1][1] if choices else "none")
    check("abandoning clears the window, saying where the record is",
          app.run is None and app.screen == "start" and any("abandoned" in t for t in told))

    print("  (a vote under way when the program starts)")
    ap.begin("Left open", NAMES, ap.Voters(ap.read_voter_text(VOTERS)[0]), ADMIN, "CID",
             "SECRET", "pdx1", votes, url)
    run = ap.resume(ap.unfinished(votes)[0]["folder"], ADMIN, "CID", "SECRET", url)
    ap.send(run, ap.Voters(ap.read_voter_text(VOTERS)[0]), ADMIN, no_wait)
    top2 = tk.Toplevel(root)
    top2.withdraw()                           # nothing shows on the screen
    app2 = simple_app.SimpleApp(top2, base_url=url, votes_root=votes, wait=no_wait)
    root.update()
    check("it offers to carry on the vote under way, not to begin another",
          app2.screen == "start" and app2.pending and "Left open" in app2.pending_lbl.cget("text"))
    app2.operator.set(ADMIN)
    app2.do_carry_on()
    for _ in range(200):
        root.update()
        app2.drain_once()
        if app2.screen == "voting":
            break
    check("carrying it on goes straight to voting", app2.screen == "voting", app2.screen)

    print("  (a vote begun but never sent, found when the program starts)")
    lost = os.path.join(tmp, "lost votes")
    ap.begin("Never sent", NAMES, ap.Voters(ap.read_voter_text(VOTERS)[0]), ADMIN, "CID",
             "SECRET", "pdx1", lost, url)
    ap.begin("Also never sent", NAMES, ap.Voters(ap.read_voter_text(VOTERS)[0]), ADMIN,
             "CID", "SECRET", "pdx1", lost, url)
    top4 = tk.Toplevel(root)
    top4.withdraw()
    app4 = simple_app.SimpleApp(top4, base_url=url, votes_root=lost, wait=no_wait)

    def settle4(until=None):
        for _ in range(400):
            root.update()
            app4.drain_once()
            if not app4.busy and (until is None or until()):
                return True
        return False
    check("with two votes under way, both are listed to choose from",
          len(app4.pending_pick.cget("values")) == 2 and app4.pending_pick.winfo_manager()
          and "2 votes are under way" in app4.pending_lbl.cget("text"))
    app4.pending_pick.current(1)
    app4.pick_pending()
    chosen = app4.pending["title"]
    check("and the one chosen is the one carried on", chosen in app4.pending_lbl.cget("text"))
    app4.operator.set(ADMIN)
    was, answers[:] = len(asked), [False]
    app4.do_carry_on()
    settle4(lambda: len(asked) > was)
    settle4()
    check("it can only be abandoned; saying no asks once, and returns to the start",
          len(asked) == was + 1 and "never sent" in asked[-1] and app4.screen == "start"
          and app4.run is None and app4.pending, f"asked {len(asked) - was} time(s)")
    check("the vote is left as it was",
          len(ap.unfinished(lost)) == 2)
    app4.do_new_instead()
    check("Begin a new vote instead leaves it as it is, and shows the form for a new one",
          "Nothing about it changes" in asked[-1] and app4.pending is None
          and app4.new_box.winfo_manager() and not app4.pending_box.winfo_manager()
          and len(ap.unfinished(lost)) == 2)
    bad = os.path.join(lost, "broken")
    os.makedirs(bad)
    with open(os.path.join(bad, "session.json"), "w", encoding="utf-8") as fh:
        fh.write("{ this is not a vote's record")
    top5 = tk.Toplevel(root)
    top5.withdraw()
    app5 = simple_app.SimpleApp(top5, base_url=url, votes_root=lost, wait=no_wait)
    check("a record that cannot be read does not stop the window starting",
          app5.screen == "start" and len(app5.unfinished) == 2)

    def practice_window(kind):
        """A window on the stand-in's practice vote of this kind, and a way to run it."""
        url_k, votes_k = simple_app.stand_in(kind)
        top = tk.Toplevel(root)
        top.withdraw()
        a = simple_app.SimpleApp(top, base_url=url_k, votes_root=votes_k, wait=no_wait)
        a.operator.set(ADMIN)
        a.title.set("Stand-in vote")
        a.cands.insert("1.0", "\n".join(simple_app.PRACTICE[kind][1]))
        a.voters_box.insert("1.0", "\n".join(f"voter.{1000 + i}@osu.edu"
                                             for i in range(simple_app.PRACTICE[kind][2])))

        def go(action, until):
            action()
            for _ in range(900):
                root.update()
                a.drain_once()
                if not a.busy and until():
                    return True
            return False
        go(a.do_continue, lambda: a.screen == "confirm")
        go(a.do_send, lambda: a.screen == "voting")
        return a, go

    print("  (the stand-in, with a tie and its revote, as --stand-in tie runs it)")
    app3, run3 = practice_window("tie")
    check("the stand-in's keys are kept, so they are not asked for",
          not app3.keys_shown and app3.client_id.get() == "STAND-IN")
    run3(app3.do_close, lambda: app3.screen in ("revote", "result"))
    check("closing a tied vote asks to send the revote, which ranks only",
          app3.screen == "revote" and "Ana Rivera and Ben Osei" in app3.revote_lbl.cget("text")
          and "ranking only" in app3.revote_lbl.cget("text"), app3.screen)
    run3(app3.do_revote, lambda: app3.screen == "voting")
    check("the revote is sent, and open", app3.screen == "voting"
          and app3.voting_head.cget("text") == "The revote is open"
          and app3.run.s.meta.get("parent"), app3.screen)
    run3(app3.do_close, lambda: app3.screen == "result")
    check("closing the revote seals both, and the result gives each and the final ranking",
          app3.screen == "result" and "The revote" in app3.result_text
          and "decided by the revote" in app3.result_text
          and "sealed and verified" in app3.result_text
          and app3.run.state == "archived" and not app3.run.s.meta.get("parent"),
          app3.result_text[:80])
    run3(app3.do_done, lambda: app3.screen == "start")
    check("Forget the kept Qualtrics keys… is offered while keys are kept",
          app3.forget_btn.winfo_manager() == "pack")
    app3.do_forget_keys()
    check("forgetting them removes them, empties the boxes and asks for them again",
          keystore.load() is None and not app3.client_id.get() and app3.keys_shown
          and not app3.forget_btn.winfo_manager())

    print("  (keys another copy of the program kept: saying why before the Mac asks)")
    real_store, keep_info, events, up = keystore._memory, mb.showinfo, [], []

    class Guarded(keystore._Memory):
        """A store that asks its user before it opens, replaces or removes what another
        copy of the program kept, as a Mac's Keychain does, and can be forbidden to."""
        trusted = quiet = False

        def quietly(self, read):
            self.quiet = True
            try:
                return read()
            finally:
                self.quiet = False

        def _ask(self, service, account):
            if (service, account) in self.items and not self.trusted:
                if self.quiet:
                    raise keystore.WouldAsk
                events.append("the system asks")

        def get_password(self, service, account):
            self._ask(service, account)
            return super().get_password(service, account)

        def set_password(self, service, account, value):
            self._ask(service, account)
            super().set_password(service, account, value)
            self.trusted = True              # what this copy kept is its own

        def delete_password(self, service, account):
            self._ask(service, account)
            super().delete_password(service, account)

    def short():
        return " | ".join(e[:38] for e in events)
    g = keystore._memory = Guarded()
    keystore.save("CID", "SECRET")
    g.trusted = False                            # as another copy of the program finds them
    mb.showinfo = lambda t, m=None, **k: events.append(str(m))
    top7 = tk.Toplevel(root)
    top7.withdraw()
    app7 = simple_app.SimpleApp(top7, base_url=url, votes_root=votes, wait=no_wait)
    check("at the start, the program says why, and only then does the system ask",
          len(events) == 2
          and "Faculty Vote Simple is about to read the Qualtrics keys" in events[0]
          and "login password" in events[0] and events[1] == "the system asks", short())
    check("and the keys are then used, not asked for",
          not app7.keys_shown and app7.client_id.get() == "CID")
    del events[:]
    mb.showinfo = lambda t, m=None, **k: (events.append(str(m)), up.append(app7.asking))
    app7.clear()
    check("when the window is cleared after a vote, it says the keys are read again",
          len(events) == 2 and "cleared for the next vote" in events[0]
          and events[1] == "the system asks" and not app7.keys_shown, short())
    check("while that message is up nothing else can start, and afterwards it can",
          up == [True] and not app7.asking, str(up))
    del events[:]
    app7.kept = None                             # as when the request was refused: Deny
    app7.set_keys_shown(True)
    app7.offer_to_keep(("CID", "SECRET5"))
    check("before typed keys replace them, it says so first",
          len(events) == 2 and "in place of the ones kept there" in events[0]
          and events[1] == "the system asks" and keystore.load() == ("CID", "SECRET5")
          and not app7.keys_shown, short())
    g.trusted = False
    del events[:]
    app7.do_forget_keys()
    check("before the keys are forgotten, it says so first, and the system asks once",
          len(events) == 2 and "about to remove the Qualtrics keys" in events[0]
          and events[1] == "the system asks" and not g.items and app7.keys_shown, short())
    keystore.save("CID", "SECRET")               # this copy's own: the system will not ask
    del events[:]
    app7.clear()
    check("about keys this copy kept, nothing is said, and they are used",
          not events and not app7.keys_shown and app7.client_id.get() == "CID", short())
    keystore._memory, mb.showinfo = real_store, keep_info

    print("  (a revote that leaves them level: the chair's decision)")
    import chairbox
    app6, run6 = practice_window("chair")
    run6(app6.do_close, lambda: app6.screen == "revote")
    run6(app6.do_revote, lambda: app6.screen == "voting")
    run6(app6.do_close, lambda: app6.screen in ("chair", "result"))
    check("a revote still level leads to the chair's decision, not to another revote or "
          "to sealing",
          app6.screen == "chair" and "Ana Rivera and Ben Osei" in app6.chair_lbl.cget("text")
          and app6.run.state == "counted" and not app6.run.s.meta.get("parent"), app6.screen)
    given = []
    chairbox.ask = lambda parent, candidates, title: (given.append(list(candidates)), None)[1]
    app6.do_chair()
    check("the dialog is given the candidates left level; cancelled, nothing changes",
          given and sorted(given[0]) == ["Ana Rivera", "Ben Osei"] and app6.screen == "chair"
          and not app6.busy)
    chairbox.ask = lambda parent, candidates, title: (
        ["Ben Osei", "Ana Rivera"], "Ben Osei's research fits the search better.", "Pat Chair")
    run6(app6.do_chair, lambda: app6.screen == "result")
    check("with the decision taken down, the vote is sealed, and the result gives the "
          "chair's order and reasons",
          app6.screen == "result" and app6.run.state == "archived"
          and "The chair (Pat Chair) decided" in app6.result_text
          and "fits the search better" in app6.result_text
          and app6.result_text.index("1. Ben Osei") < app6.result_text.index("2. Ana Rivera")
          and "decided by the chair" in app6.result_text, app6.result_text[:120])
    check("the final ranking is the result that Open the result opens",
          os.path.exists(os.path.join(app6.run.folder, "final_result.html")))

    print("  (two tied groups: a revote each)")
    app7, run7 = practice_window("two")
    run7(app7.do_close, lambda: app7.screen == "revote")
    first_ask = app7.revote_lbl.cget("text")
    check("the first group's revote is asked for, saying two groups are level",
          "between Ana Rivera and Ben Osei" in first_ask and "2 groups" in first_ask,
          first_ask[-200:])
    run7(app7.do_revote, lambda: app7.screen == "voting")
    run7(app7.do_close, lambda: app7.screen in ("revote", "result"))
    second_ask = app7.revote_lbl.cget("text")
    check("then the second group's",
          app7.screen == "revote" and "between Chen Wu and Dee Park" in second_ask
          and "groups of candidates are still level" not in second_ask, app7.screen)
    check("which says the first pair is already revoted, not that it still needs one",
          "Already revoted: Ana Rivera and Ben Osei" in second_ask
          and "REVOTE REQUIRED between Ana Rivera" not in second_ask, second_ask[:160])
    run7(app7.do_revote, lambda: app7.screen == "voting")
    run7(app7.do_close, lambda: app7.screen == "result")
    check("and with both sealed the result ranks all four",
          app7.screen == "result" and app7.run.state == "archived"
          and all(f". {n}" in app7.result_text for n in simple_app.PRACTICE["two"][1])
          and "sealed and verified" in app7.result_text, app7.result_text[:120])

    print("  (a click while the turnout is being asked for is not lost)")
    import threading
    app10, run10 = practice_window("")
    wait10 = threading.Event()
    real_progress = app10.run.progress
    app10.run.progress = lambda: (wait10.wait(5), real_progress())[1]
    app10.refresh_turnout()
    check("the turnout is being asked for", app10.busy and app10.quiet_busy)
    before = len(asked)
    app10.do_close()
    check("Close the vote and tally asks, and waits its turn",
          len(asked) == before + 1 and len(app10.waiting) == 1 and app10.screen == "voting")
    app10.do_close()
    app10.do_abandon()
    check("a second click meanwhile starts nothing more",
          len(asked) == before + 1 and len(app10.waiting) == 1)
    wait10.set()
    run10(lambda: None, lambda: app10.screen == "result")
    check("when the turnout has answered, the vote is closed, counted and sealed",
          app10.screen == "result" and app10.run.state == "archived", app10.screen)

    print("  (a problem in a tied vote: shown, then on to the revote)")
    app11, run11 = practice_window("tie")
    sid11 = app11.run.s.meta["survey_id"]
    fake_qualtrics.STATE["surveys"][sid11]["finished"] = 23
    app11.run.close_ballot()
    fake_qualtrics.STATE["surveys"][sid11]["finished"] = 24
    run11(app11.route, lambda: app11.screen in ("review", "revote"))
    shown11 = app11.review_box.get("1.0", "end")
    check("the late ballot is shown before the revote is offered, and the button goes on",
          app11.screen == "review" and "after the vote was closed" in shown11
          and "a revote comes next" in shown11 and "deletes the vote" not in shown11
          and app11.review_btn.cget("text") == "Go on", app11.screen)
    before = len(asked)
    run11(app11.do_seal_seen, lambda: app11.screen == "revote")
    check("Go on records that it was seen, asks nothing about sealing, and offers the revote",
          app11.screen == "revote" and len(asked) == before and ap.problems_seen(app11.run)
          and sid11 in fake_qualtrics.STATE["surveys"], app11.screen)
    run11(app11.do_revote, lambda: app11.screen == "voting")
    run11(app11.do_close, lambda: app11.screen == "result")
    check("and the vote runs on to its sealed result, which names the problem",
          app11.screen == "result" and "after the vote was closed" in app11.result_text
          and "sealed and verified" in app11.result_text, app11.result_text[:100])

    print("  (below quorum: shown before anything is sealed)")
    app8, run8 = practice_window("quorum")
    check("the confirmation gives the quorum for 60 voters", "quorum is 30" in app8.confirm_text)
    run8(app8.do_close, lambda: app8.screen in ("review", "result"))
    shown = app8.review_box.get("1.0", "end")
    sid8 = app8.run.s.meta["survey_id"]
    check("the count below quorum stops at the problem, with nothing sealed or deleted",
          app8.screen == "review" and "NO DECISION" in shown and "quorum" in shown.lower()
          and app8.run.state == "counted" and sid8 in fake_qualtrics.STATE["surveys"]
          and app8.review_btn.cget("text") == "Seal the record"
          and "still in Qualtrics" in shown, app8.screen)
    answers[:] = [False]
    app8.do_seal_seen()
    check("Seal the record asks first; no leaves it as it is",
          app8.screen == "review" and not app8.busy and app8.run.state == "counted")
    run8(app8.do_seal_seen, lambda: app8.screen == "result")
    check("yes seals it, and the result says no decision was made",
          app8.screen == "result" and "NO DECISION" in app8.result_text
          and "The final ranking:" not in app8.result_text
          and "Problems found in the ballots" in app8.result_text
          and sid8 not in fake_qualtrics.STATE["surveys"], app8.result_text[:100])

    print("  (a vote on one candidate)")
    app9, run9 = practice_window("one")
    check("the confirmation says there is nothing to rank",
          "nothing to rank" in app9.confirm_text and "Candidate: Ana Rivera" in app9.confirm_text,
          app9.confirm_text[:120])
    run9(app9.do_close, lambda: app9.screen == "result")
    check("it is counted and sealed, saying whether the candidate qualifies",
          app9.screen == "result" and "qualifies" in app9.result_text
          and "sealed and verified" in app9.result_text, app9.result_text[:100])
    root.destroy()

    print("\nThe built program's self-test")
    import io
    import json
    import tempfile
    from contextlib import redirect_stdout
    with tempfile.TemporaryDirectory() as scratch:
        where = os.path.join(scratch, "self-test.json")
        with redirect_stdout(io.StringIO()):
            code = simple_app.main(["--self-test", "--report", where])
        with open(where, encoding="utf-8") as fh:
            rep = json.load(fh)
    check("it passes, names this program, and checks this window's driver",
          code == 0 and rep["passed"] and rep["program"] == "Faculty Vote Simple"
          and any("simple window" in c["check"] for c in rep["checks"]),
          [c for c in rep["checks"] if not c["ok"]])
    return FAILED


if __name__ == "__main__":
    sys.exit(main())
