"""
test_simple.py — the simple window and its driver (autopilot.py), against the stand-in.

    python3 test_simple.py

The driver: a whole vote from the inputs alone; a tie, its revote and the sealing of both;
invitations that do not all go out; a vote carried on after the program was closed, from
every stage; a ballot check that fails at first. Then the window: the inputs and their
errors, sending, voting, closing, the result, and the window cleared at the end.
"""
import os
import shutil
import sys
import tempfile

import config
import fake_qualtrics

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


def main():
    import textout
    textout.utf8()
    tmp = tempfile.mkdtemp(prefix="simpletest_")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    url, httpd = fake_qualtrics.serve(0, "good", practice("export_1_clear_winner.csv"))
    root = os.path.join(tmp, "votes")
    try:
        print("\nThe inputs")
        names, people, problems = ap.check_inputs(ADMIN, "Search", "\n".join(NAMES), VOTERS)
        check("good inputs pass", not problems and names == NAMES and len(people) == 25,
              "; ".join(problems))
        _, _, p = ap.check_inputs("", "", "Ana Rivera", "")
        check("each missing input is named", len(p) == 4, "; ".join(p))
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
        top = ap.seal(run, ADMIN)
        check("sealing seals it, and deletes it from Qualtrics",
              top.state == "archived" and sid not in fake_qualtrics.STATE["surveys"])
        lines, probs = ap.outcome(top, ADMIN)
        check("the outcome names the result, and the ballots' problems (none here but the "
              "practice file's quorum)", "Order decided" in lines[0]
              and all("quorum" in p.lower() or "ballots" in p.lower() for p in probs),
              lines[0] + " | " + "; ".join(probs))
        check("a vote sealed is no longer unfinished", not ap.unfinished(root))
        check("the votes folder is remembered", config.get("sessions_root") == root)

        print("\nA tie, its revote, and the sealing of both")
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        tied = ap.begin("Tied", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(tied, voters, ADMIN, no_wait)
        res = ap.close_and_count(tied)
        check("the count calls for a revote", bool(res.get("tied")), res.get("status"))
        check("its stage is revote", ap.where(tied, ADMIN)[1] == ap.REVOTE)
        fake_qualtrics.EXPORT_CSV = practice("export_4_revote_two_candidates.csv")
        child = ap.revote(tied, ADMIN, no_wait)
        check("the revote is sent to the same 25 voters",
              child.state == "invited" and child.s.meta["voters_loaded"] == 25
              and child.s.meta["candidates"] == res["tied"][0], child.state)
        at, stage = ap.where(tied, ADMIN)
        check("the first vote's stage leads to the revote, which is voting",
              at.folder == child.folder and stage == ap.VOTING, stage)
        ap.close_and_count(child)
        check("the revote is counted, and needs no more", ap.where(child, ADMIN)[1] == ap.SEALING)
        top = ap.seal(child, ADMIN)
        check("sealing the revote seals the first vote too, and returns it",
              top.folder == tied.folder and top.state == "archived"
              and ap.resume(child.folder, ADMIN, "CID", "SECRET", url).state == "archived")
        lines, _ = ap.outcome(top, ADMIN)
        check("the outcome gives the vote, then the revote",
              lines[0].startswith("The vote") and any(x.startswith("The revote") for x in lines),
              " | ".join(lines))

        print("\nOne revote, then the chair: a revote that is still tied")
        import csv
        with open(practice("export_4_revote_two_candidates.csv"), newline="",
                  encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        head, ballots = rows[:3], rows[3:]
        ballots = ballots[:len(ballots) // 2 * 2]
        cols = head[0]
        for i, b in enumerate(ballots):          # every Yes; half rank each first
            b[cols.index("OFFER1")] = b[cols.index("OFFER2")] = "Yes"
            pair = ("Ana Rivera", "Ben Osei") if i % 2 else ("Ben Osei", "Ana Rivera")
            b[cols.index("PLACE1")], b[cols.index("PLACE2")] = pair
        still = os.path.join(root, "export_still_tied.csv")
        with open(still, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(head + ballots)
        fake_qualtrics.EXPORT_CSV = practice("export_3_tie_revote_needed.csv")
        twice = ap.begin("Tied twice", NAMES, voters, ADMIN, "CID", "SECRET", "pdx1", root, url)
        ap.send(twice, voters, ADMIN, no_wait)
        ap.close_and_count(twice)
        fake_qualtrics.EXPORT_CSV = still
        child2 = ap.revote(twice, ADMIN, no_wait)
        res2 = ap.close_and_count(child2)
        check("a revote still tied goes to sealing, not to another revote",
              bool(res2.get("tied")) and ap.where(child2, ADMIN)[1] == ap.SEALING
              and "the chair decides" in res2.get("status", ""), res2.get("status"))
        top2 = ap.seal(child2, ADMIN)
        lines2, _ = ap.outcome(top2, ADMIN)
        check("both are sealed, and the outcome says the chair decides",
              top2.state == "archived" and any("the chair decides" in x for x in lines2),
              " | ".join(lines2)[:120])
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

        print("\nThe window")
        failed_window = window_tests(tmp, url)
        check("the window's tests ran", failed_window is not None)
    finally:
        httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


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
    told, asked = [], []
    mb.showinfo = lambda t, m=None, **k: told.append(str(m))
    mb.showerror = lambda t, m=None, **k: told.append("ERROR " + str(m))
    mb.askyesno = lambda t, m=None, **k: (asked.append(str(m)), True)[1]
    choices = []
    simple_app.ask_what_now = lambda parent, message, options: (
        choices.append((message, options)), None)[1]
    for k in ("QUALTRICS_CLIENT_ID", "QUALTRICS_CLIENT_SECRET"):
        os.environ.pop(k, None)
    root = tk.Tk()
    root.withdraw()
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
    check("the confirmation says who gets it and the quorum",
          "25 faculty" in app.confirm_text and "quorum is 13" in app.confirm_text,
          app.confirm_text[:80])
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
    folder = app.run.folder
    app.do_close()
    settle(lambda: app.screen == "result")
    check("closing counts and seals it, and shows the result",
          app.screen == "result" and "Order decided" in app.result_text, app.result_text[:60])
    check("with the folder where the record is", folder in app.result_text)
    app.do_done()
    settle()
    check("Done clears the window: no vote, no name, nothing typed",
          app.run is None and app.operator.get() == "" and app.title.get() == ""
          and not app.cands.get("1.0", "end").strip()
          and not app.voters_box.get("1.0", "end").strip() and app.screen == "start")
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

    print("  (the stand-in, with a tie and its revote, as --stand-in tie runs it)")
    url3, votes3 = simple_app.stand_in(tie=True)
    top3 = tk.Toplevel(root)
    top3.withdraw()
    app3 = simple_app.SimpleApp(top3, base_url=url3, votes_root=votes3, wait=no_wait)

    def run3(action, until):
        action()
        for _ in range(600):
            root.update()
            app3.drain_once()
            if not app3.busy and until():
                return True
        return False
    check("the stand-in's keys are kept, so they are not asked for",
          not app3.keys_shown and app3.client_id.get() == "STAND-IN")
    app3.operator.set(ADMIN)
    app3.title.set("Stand-in vote")
    app3.cands.insert("1.0", "\n".join(NAMES))
    app3.voters_box.insert("1.0", VOTERS)
    run3(app3.do_continue, lambda: app3.screen == "confirm")
    run3(app3.do_send, lambda: app3.screen == "voting")
    run3(app3.do_close, lambda: app3.screen in ("revote", "result"))
    check("closing a tied vote asks to send the revote",
          app3.screen == "revote" and "Ana Rivera and Ben Osei" in app3.revote_lbl.cget("text"),
          app3.screen)
    run3(app3.do_revote, lambda: app3.screen == "voting")
    check("the revote is sent, and open", app3.screen == "voting"
          and app3.voting_head.cget("text") == "The revote is open"
          and app3.run.s.meta.get("parent"), app3.screen)
    run3(app3.do_close, lambda: app3.screen == "result")
    check("closing the revote seals both, and the result gives each",
          app3.screen == "result" and "The revote" in app3.result_text
          and app3.run.state == "archived" and not app3.run.s.meta.get("parent"),
          app3.result_text[:80])
    run3(app3.do_done, lambda: app3.screen == "start")
    check("Forget the kept Qualtrics keys… is offered while keys are kept",
          app3.forget_btn.winfo_manager() == "pack")
    app3.do_forget_keys()
    check("forgetting them removes them, empties the boxes and asks for them again",
          keystore.load() is None and not app3.client_id.get() and app3.keys_shown
          and not app3.forget_btn.winfo_manager())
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
