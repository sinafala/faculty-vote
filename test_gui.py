#!/usr/bin/env python3
"""
test_gui.py — open the real window and run a whole vote through it.

Not a mock of the window: this builds the actual App, clicks its actual buttons in order,
and reads what it puts on screen. It catches the kind of fault the other tests cannot — a
button live when it should not be, a value read from the wrong thread, a result that never
reaches the display.

Needs a screen. On a machine without one:   xvfb-run -a python3 test_gui.py

    python3 test_gui.py
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import tkinter as tk
    import tkinter.messagebox as mb
except ImportError:
    print("tkinter is not installed for this Python, so the window cannot be tested here.")
    raise SystemExit(0)

import config
import fake_qualtrics
from votecontrol import VoteRun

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


def main():
    import textout
    textout.utf8()
    tmp = tempfile.mkdtemp(prefix="guitest_")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    url, httpd = fake_qualtrics.serve(
        0, "good", os.path.join(HERE, "practice", "export_1_clear_winner.csv"))

    # No dialog may block a test run, and an error must be visible rather than modal.
    errors = []
    mb.showerror = lambda t, m=None, **k: (errors.append(str(m)),
                                           print("  !! " + str(m)[:400]))
    mb.showinfo = lambda t, m=None, **k: None
    mb.askyesno = lambda *a, **k: True

    import ballot_app
    try:
        root = tk.Tk()
    except tk.TclError as e:
        # A Python whose Tcl/Tk cannot find its own library is broken, not screenless: fail,
        # or a test run from such an environment looks green with nothing tested. (A uv venv
        # needs TCL_LIBRARY and TK_LIBRARY pointed at its base Python; venv-setup does that.)
        if "usable init.tcl" in str(e) or "usable tk.tcl" in str(e):
            print(f"FAIL: this Python's Tcl/Tk is not usable ({e}).")
            return 1
        print(f"No screen available ({e}). Run under xvfb-run to test the window.")
        return 0
    app = ballot_app.App(root)

    def pump(n=30):
        for _ in range(n):
            root.update_idletasks()
            root.update()
            time.sleep(0.01)

    def settle(limit=900):
        for _ in range(limit):
            pump(2)
            if not app.busy:
                return True
        print("  !! a step never finished")
        return False

    def live(key):
        return "disabled" not in str(app.buttons[key][0].state())

    def strip_text(tab):
        """What the strip under a tab's buttons says."""
        return " ".join(str(c.cget("text")) for box in app.strips[tab].winfo_children()
                        for c in box.winfo_children())

    def edge(key):
        """The colour of the edge round a task's button."""
        return app.halos[key].cget("bg")

    def guide_text(key):
        """Everything the tab's guide panel shows, as one string."""
        out = []

        def walk(w):
            for c in w.winfo_children():
                try:
                    out.append(str(c.cget("text")))
                except tk.TclError:
                    pass
                walk(c)
        walk(app.guides[key].frame)
        return " | ".join(out)

    try:
        print("\nBefore a vote is open")
        check("no step button is live",
              not any(live(k) for k, (_, s) in app.buttons.items() if s))
        check("the banner says so", "No vote open" in app.title_lbl.cget("text"))

        print("\nEach tab's tasks, before a vote is open")
        check("the Start tab says what is still to do on it",
              "Still to do on this tab" in strip_text("start")
              and "Check the connection" in strip_text("start")
              and "Begin a new vote" in strip_text("start"), strip_text("start"))
        check("its tasks' buttons have a yellow edge",
              edge("check") == ballot_app.TODO and edge("new") == ballot_app.TODO)
        check("an optional button has no edge", "preview" not in app.halos)
        check("there is no Next button yet", "start" not in app.next_btns)
        check("the other tabs say to begin a vote first",
              "Begin or open a vote on the Start tab first" in strip_text("build"))
        check("the line by the log says no step is running",
              app.state_lbl.cget("text") == "No step is running.")

        print("\nThe guide, before a vote is open")
        import guide as guide_mod
        import session as session_mod
        pump()
        g = app.guides["start"]
        n_start = len(guide_mod.BY_TAB["start"].steps)
        check("it starts by itself on the Start tab, at the beginning", g.running and g.i == 0,
              f"step {g.i}")
        check("it says which step of how many, and that this one is to prepare",
              f"step 1 of {n_start}, before you use this tab" in guide_text("start"),
              guide_text("start")[:70])
        check("Back is not offered on the first step", "disabled" in str(g.back_btn.state()))
        g.next()
        g.next()
        pump()
        check("Next moves on, to what is done on the tab",
              g.i == 2 and "Type your name" in guide_text("start") and "on this tab"
              in guide_text("start"), guide_text("start")[:80])
        check("the box it is about has the keyboard focus",
              root.focus_lastfor() is app.fields["operator"], str(root.focus_lastfor()))
        g.back()
        check("Back goes back", g.i == 1)
        while g.i < n_start - 1:
            g.next()
        pump()
        check("beginning the vote is marked as the thing to do now",
              "Begin the vote   ← do this now" in guide_text("start"))
        check("the last step finishes", "Finish" in guide_text("start"))
        g.leave()
        pump()
        check("Leave closes it, leaving the button to start it again",
              not g.running and "Guide me through this tab" in guide_text("start"))
        check("every step points at a box or button that exists",
              all(app.widget_for(s.points_to) is not None
                  for t in guide_mod.GUIDES for s in t.steps if s.points_to),
              ", ".join(s.points_to for t in guide_mod.GUIDES for s in t.steps
                        if s.points_to and app.widget_for(s.points_to) is None))
        check("every step it marks is a step of the procedure",
              all(s.step in session_mod.STEPS for t in guide_mod.GUIDES for s in t.steps
                  if s.step))
        check("every tab has a guide", set(guide_mod.BY_TAB) == set(app.tabs))

        print("\nBeginning a vote")
        app.operator.set(ADMIN)
        records = os.path.join(tmp, "records")
        os.makedirs(records, exist_ok=True)
        app.run = VoteRun.start(records, "GUI vote", NAMES, 25, ADMIN,
                                "CID", "SECRET", "pdx1", url)
        app.refresh()
        pump()
        check("the banner names the vote", "GUI vote" in app.title_lbl.cget("text"))
        check("the vote is open, but the connection is still to check",
              edge("new") == ballot_app.DONE and edge("check") == ballot_app.TODO
              and "Check the connection" in strip_text("start")
              and "start" not in app.next_btns, strip_text("start"))
        app.connected = True                  # as a passed "Check the connection" leaves it
        app.refresh()
        pump()
        check("with both done, the Start tab says its tasks are complete",
              "Tab tasks complete" in strip_text("start")
              and edge("check") == ballot_app.DONE, strip_text("start"))
        check("and only now offers Next, naming the tab",
              "start" in app.next_btns
              and "Next: the Build tab" in app.next_btns["start"].cget("text"))
        app.nb.select(app.tabs["start"])
        pump()
        app.next_btns["start"].event_generate("<Button-1>")
        pump()
        check("clicking Next goes to the Build tab", app.current_tab() == "build",
              str(app.current_tab()))
        check("it says what to do next", "create the ballot" in app.next_lbl.cget("text"))
        check("Build is live", live("build"))
        for k in ("invite", "count", "close", "download", "archive"):
            check(f"{k} is not live yet", not live(k))

        print("\nWorking through the vote")
        app.do_build()
        settle()
        check("the ballot is built", app.run.state == "built", app.run.state)
        check("opening the ballot is still locked", not live("open_ballot"))
        check("the line by the log names the step it reports",
              app.state_lbl.cget("text") == "Building the ballot: finished.",
              app.state_lbl.cget("text"))
        check("the step done has a green edge, the one to do a yellow one",
              edge("build") == ballot_app.DONE and edge("preflight") == ballot_app.TODO)
        check("the Build tab names what is still to do, and offers no Next",
              "Still to do on this tab" in strip_text("build")
              and "Check the ballot" in strip_text("build")
              and "Create the ballot" not in strip_text("build")
              and "build" not in app.next_btns, strip_text("build"))
        check("the banner names the tab where the next step is",
              "on the Build tab" in app.next_lbl.cget("text"), app.next_lbl.cget("text"))
        app.guides["build"].start()
        pump()
        check("the Build tab's guide opens at the step due next",
              "Check the ballot   ← do this now" in guide_text("build"),
              guide_text("build")[:90])
        app.guides["build"].back()
        pump()
        check("and marks the step already taken as done",
              "Create the ballot   ✓ done" in guide_text("build"))

        app.do_preflight()
        settle()
        check("the checks are shown on screen", "ok" in app.checks.get("1.0", "end"))
        check("the ballot passed", app.run.state == "preflighted", app.run.state)
        check("now the voters can be loaded", live("loadvoters"))
        check("the Build tab's tasks are complete, and Next leads to Voters",
              "Tab tasks complete" in strip_text("build")
              and "Next: the Voters tab" in app.next_btns["build"].cget("text"))
        check("and the banner moves on to them (not to checking again)",
              "on the Voters tab" in app.next_lbl.cget("text"), app.next_lbl.cget("text"))
        app.nb.select(app.tabs["voters"])
        pump()
        check("arriving at a tab starts its guide, at what to prepare",
              app.guides["voters"].running and app.guides["voters"].i == 0
              and "Prepare the voter list" in guide_text("voters")
              and ".xlsx" in guide_text("voters"), guide_text("voters")[:80])

        print("\nTyping the voters' addresses in")
        check("the button to type them in is live once a vote is open", live("typevoters"))
        td = ballot_app.TypeVotersDialog(root, "")
        pump()
        td.ok()
        check("an empty box is not accepted", td.result is None)
        td.text.insert("1.0", "Ana Rivera <ana@osu.edu>\nnot an address\nben@osu.edu\n")
        td.ok()                               # the question about the bad line is answered yes
        check("typed addresses are read, the bad line set aside",
              td.result is not None and [p_["email"] for p_ in td.result[0]]
              == ["ana@osu.edu", "ben@osu.edu"], f"{td.result}")
        typed_path = app.use_typed_voters(td.result[0])
        pump()
        check("they become the voter list, as a file in the vote's folder",
              app.voters_path.get() == typed_path
              and os.path.dirname(typed_path) == app.run.folder, typed_path)
        app.do_preview()
        pump()
        check("and 'Look at the file first' describes them",
              "2 voter(s) found in typed voter list.csv" in app.log.get("1.0", "end"))
        td2 = ballot_app.TypeVotersDialog(root, td.result[1])
        pump()
        check("opening the box again shows what was typed, to correct it",
              "ana@osu.edu" in td2.text.get("1.0", "end"))
        td2.top.destroy()

        v = os.path.join(tmp, "voters.csv")
        with open(v, "w", encoding="utf-8") as fh:
            fh.write("email,firstName,lastName\n"
                     + "\n".join(f"voter{i}@osu.edu,Voter,N{i}" for i in range(25)) + "\n")
        app.voters_path.set(v)
        app.do_preview()
        pump()
        check("the file is described before it is used",
              "25 voter(s) found" in app.log.get("1.0", "end"))
        app.do_load_voters()
        settle()
        check("the voters are loaded", app.run.state == "voters_loaded", app.run.state)

        app.do_open_ballot()
        settle()
        check("the ballot opens", app.run.state == "open", app.run.state)
        app.do_invite()
        settle()
        check("the invitations go out", app.run.state == "invited", app.run.state)
        app.do_progress()
        settle()
        check("the count is displayed", "have voted" in app.count_lbl.cget("text"),
              app.count_lbl.cget("text"))
        check("the quorum is displayed", "Quorum" in app.quorum_lbl.cget("text"))
        app.do_close()
        settle()
        check("the ballot closes", app.run.state == "closed", app.run.state)

        app.do_download()
        settle()
        check("the ballots download", app.run.state == "downloaded", app.run.state)
        app.do_check_data()
        settle()
        app.do_count()
        settle()
        check("they are counted", app.run.state == "counted", app.run.state)
        check("the result appears on screen",
              "Ana Rivera" in app.result_txt.get("1.0", "end"))
        check("after a clear result, the Result tab's Next leads to Record",
              "Next: the Record tab" in app.next_btns["result"].cget("text"))
        check("the Revote tab says none is needed, and its button is not a task",
              "No revote is needed" in strip_text("revote")
              and edge("revote") == ballot_app.IDLE, strip_text("revote"))
        gr = app.guides["result"]
        gr.start()
        while gr.i < len(gr.g.steps) - 1:
            gr.next()
        pump()
        check("the Result tab's last step offers the tab where the vote goes next",
              gr.goto_btn is not None and "Record" in gr.goto_btn.cget("text"),
              gr.goto_btn.cget("text") if gr.goto_btn else "none")
        gr.goto_btn.invoke()
        pump()
        check("and goes there, with that tab's guide open",
              app.current_tab() == "rec" and app.guides["rec"].running
              and "Seal and verify the record   ← do this now" in guide_text("rec"),
              guide_text("rec")[:80])

        app.do_archive()
        settle()
        check("the record is sealed", app.run.state == "archived", app.run.state)
        check("the window reports it verified", "VERIFIED" in app.rec_txt.get("1.0", "end"))
        check("the Record tab says the vote is finished, and offers no Next",
              "The vote is finished" in strip_text("rec") and "rec" not in app.next_btns,
              strip_text("rec"))
        check("every task's button now has a green edge",
              all(edge(k) == ballot_app.DONE for k in app.halos if k != "revote"),
              ", ".join(k for k in app.halos if edge(k) != ballot_app.DONE))
        check("every step is now spent",
              not any(live(k) for k, (_, s) in app.buttons.items() if s))

        print("\nThe 'begin a new vote' dialog")
        d = ballot_app.NewVoteDialog(root, tmp)
        pump()
        d.ok()
        check("it will not begin without a folder", d.result is None)
        d.folder.set(os.path.join(tmp, "another vote"))
        d.cands[0].set("Only One")
        d.ok()
        check("it will not begin with one candidate", d.result is None)
        d.cands[1].set("Only One")
        d.ok()
        check("it will not accept two candidates with the same name", d.result is None)
        d.cands[1].set("Someone Else")
        d.eligible.set("nonsense")
        d.ok()
        check("it will not accept a nonsense electorate", d.result is None)
        d.eligible.set("30")
        d.ok()
        check("with everything filled in, it begins", d.result is not None)
        if d.result:
            check("it hands back the folder the operator chose",
                  d.result[3].endswith("another vote"), d.result[3])
        d2 = ballot_app.NewVoteDialog(root, tmp)
        d2.folder.set(app.run.folder)             # the vote already finished above
        d2.cands[0].set("A")
        d2.cands[1].set("B")
        d2.ok()
        check("it refuses a folder that already holds a vote", d2.result is None)
        d3 = ballot_app.NewVoteDialog(root, tmp, guide=True)
        pump()
        shown = " ".join(c.cget("text") for c in d3.guide_box.winfo_children())
        check("with the guide on, it says what goes in each box",
              all(s.title in shown for s in guide_mod.NEW_VOTE), shown[:60])
        check("with the guide off, it does not", d.guide_box is None)
        pump()
        for x in (d, d2, d3):
            try:
                x.top.destroy()
            except Exception:
                pass

        print("\nTurning the guide off, and the Quick Guide")
        app.guide_each.set(False)
        app.guide_switched()
        check("turning it off is remembered", config.get("guide") == "off",
              str(config.get("guide")))
        app.guides["run"].leave()
        app.nb.select(app.tabs["run"])
        pump()
        check("with it off, arriving at a tab does not start its guide",
              not app.guides["run"].running)
        check("the button to start it is still there",
              "Guide me through this tab" in guide_text("run"))
        app.guide_each.set(True)
        app.guide_switched()
        pump()
        check("turning it on starts the guide of the tab in view",
              app.guides["run"].running and config.get("guide") == "on")
        opened = []
        app._open = opened.append
        qg = app.show_quick_guide()
        with open(qg, encoding="utf-8") as fh:
            page = fh.read()
        check("the Quick guide button writes the guide and opens it",
              opened == [qg] and all(t.name in page for t in guide_mod.GUIDES), qg)
        check("the Quick Guide is short enough for one page",
              guide_mod.quick_guide_words() <= 540, f"{guide_mod.quick_guide_words()} words")

        print("\nThe About box")
        shown = []
        mb.showinfo = lambda t, m=None, **k: shown.append((t, str(m)))
        app.show_about()
        mb.showinfo = lambda t, m=None, **k: None
        about = shown[0][1] if shown else ""
        check("it opens", bool(shown))
        check("it names the author and the version",
              "Samuel J. Clark" in about and "3." in about, about.split("\n")[0])
        check("it acknowledges the AI assistance", "Claude (Anthropic)" in about)

        print("\nThroughout")
        check("no error dialog appeared", not errors, errors[0][:60] if errors else "")
        check("no secret reached the screen", "SECRET" not in app.log.get("1.0", "end"))
    finally:
        httpd.shutdown()
        try:
            root.destroy()
        except Exception:
            pass
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
