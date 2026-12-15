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
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import tkinter as tk
    import tkinter.messagebox as mb
    from tkinter import ttk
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
    import keystore
    keystore.use_memory()                     # never the computer's real Keychain
    for k in ("QUALTRICS_CLIENT_ID", "QUALTRICS_CLIENT_SECRET", "QUALTRICS_BASE_URL"):
        os.environ.pop(k, None)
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

    # For an error in one of its own scripts Tk puts up a dialog, and waits for a click: in
    # a test run, a wait for good. The error is printed and counted as a failure instead.
    def tk_error(*words):
        check("Tk reports no error of its own", False, " ".join(str(w) for w in words)[:400])
    root.tk.createcommand("bgerror", tk_error)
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

    def strip_state(tab):
        """Whether a tab's strip is gold (todo), green (done) or grey (idle), by its edge."""
        box = app.strips[tab].winfo_children()[-1]
        return next(k for k, (_, e) in ballot_app.STRIP.items()
                    if box.cget("highlightbackground") == e)

    def task(key):
        """Where a task's button stands: (its words, 'todo' or 'done', live?)."""
        b = app.buttons[key][0]
        return b.cget("text"), b.where, live(key)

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

    import guide as guide_mod
    try:
        print("\nBefore a vote is open")
        check("with no keys kept, the key boxes are empty and Forget them… is greyed",
              app.typed_keys() == ("", "") and app.forget_btn.instate(["disabled"]))
        check("no step button is live",
              not any(live(k) for k, (_, s) in app.buttons.items() if s))
        check("the banner says so", "No vote open" in app.title_lbl.cget("text"))

        print("\nEach tab's tasks, before a vote is open")
        check("the Start tab says what is still to do on it",
              "Still to do on this tab" in strip_text("start")
              and "Check the connection" in strip_text("start")
              and "Begin a new vote" in strip_text("start"), strip_text("start"))
        check("its strip is gold while tasks remain", strip_state("start") == "todo")
        tasks = {t: [app.buttons[k][0].cget("text") for k in guide_mod.REQUIRED[t]]
                 for t in guide_mod.REQUIRED}
        check("each tab's tasks are numbered buttons, in the order they are done",
              all(isinstance(app.buttons[k][0], ballot_app.TaskButton)
                  and app.buttons[k][0].cget("text").startswith(f"{i}  ")
                  for t in guide_mod.REQUIRED
                  for i, k in enumerate(guide_mod.REQUIRED[t], start=1)), str(tasks))
        check("the Start tab's are 1 Check the connection, 2 Begin a new vote",
              tasks["start"] == ["1  Check the connection", "2  Begin a new vote…"],
              str(tasks["start"]))
        check("a task still to do is light coral, in dark ink that reads in dark mode too",
              task("check")[1] == "todo"
              and app.buttons["check"][0].lbl.cget("bg") == ballot_app.TASK["todo"][0]
              and app.buttons["check"][0].lbl.cget("fg") == ballot_app.INK)
        check("one that cannot be used yet is greyed", not live("build")
              and app.buttons["build"][0].lbl.cget("fg") == ballot_app.GREYED)
        check("the other buttons are plain",
              all(isinstance(app.buttons[k][0], ttk.Button)
                  for k in ("open", "abandon", "typevoters", "preview", "progress",
                            "checkdata", "openreport", "openaudit", "openfolder")))
        check("there is no Next button yet", "start" not in app.next_btns)
        check("the other tabs say to begin a vote first",
              "Begin or open a vote on the Start tab first" in strip_text("build"))
        check("the line by the log says no step is running",
              app.state_lbl.cget("text") == "No step is running.")

        print("\nText sizes, in proportion to the system's ordinary text")
        from tkinter import font as tkfont
        body = abs(tkfont.nametofont("TkDefaultFont").actual("size"))
        logbox = app.log_box
        log_title = tkfont.Font(font=app.log_title.cget("font"))
        check("the log's title is 'What is/has happened', as large as the tabs' headings",
              app.log_title.cget("text") == "What is/has happened"
              and log_title.actual("size") == body + 2
              and log_title.actual("weight") == "bold",
              f"{app.log_title.cget('text')}: {log_title.actual()}")
        pump()
        check("it sits above the log's box, flush with its left edge, a little above it",
              app.log_title.winfo_rootx() == logbox.winfo_rootx()
              and 0 < logbox.winfo_rooty() - (app.log_title.winfo_rooty()
                                             + app.log_title.winfo_height()) <= 6)
        strip_lbl = app.strips["start"].winfo_children()[-1].winfo_children()[0]
        size = tkfont.Font(font=strip_lbl.cget("font")).actual("size")
        check("the strips' words are the ordinary size", size == body, f"{size} vs {body}")

        print("\nLight and dark mode, and the log's frame")

        def every(w):
            for c in w.winfo_children():
                yield c
                yield from every(c)
        coloured = [str(w) for w in every(root)
                    if isinstance(w, ttk.Label) and str(w.cget("foreground"))]
        check("no text on the window's own background has a colour set by hand "
              "(it would vanish in dark mode)", not coloured, ", ".join(coloured[:4]))
        g0 = app.guides["start"]
        g0.start()
        pump()
        def on_colour(w):
            while w is not g0.frame:
                if not isinstance(w, ttk.Widget):
                    return True
                w = w.master
            return False
        buttons = [w for w in every(g0.frame) if isinstance(w, ttk.Button)]
        check("the guide's words are on light green, in dark ink",
              any(isinstance(w, tk.Frame) and w.cget("bg") == ballot_app.GuidePanel.BG
                  for w in every(g0.frame)))
        check("its buttons sit on the window's own background, not on the green "
              "(where dark mode draws dark bands round them)",
              buttons and not any(on_colour(w) for w in buttons),
              ", ".join(str(w.cget("text")) for w in buttons if on_colour(w)))
        left, right = ballot_app.notebook_inset(root)
        check("the log's frame lines up with the tabs' panel",
              logbox.winfo_rootx() == app.nb.winfo_rootx() + left
              and logbox.winfo_width() == app.nb.winfo_width() - left - right,
              f"log {logbox.winfo_rootx()}+{logbox.winfo_width()}, "
              f"notebook {app.nb.winfo_rootx()}+{app.nb.winfo_width()}, inset {left},{right}")
        check("the log's read-out has no border or focus ring inside its frame",
              int(app.log.cget("highlightthickness")) == 0
              and int(app.log.cget("borderwidth")) == 0)
        check("and no scroll bar beside it", app.log.winfo_width() == app.log.master.winfo_width(),
              f"{app.log.winfo_width()} of {app.log.master.winfo_width()}")
        gap = (app.log.winfo_rootx() - logbox.winfo_rootx(),
               logbox.winfo_rootx() + logbox.winfo_width()
               - app.log.winfo_rootx() - app.log.winfo_width(),
               logbox.winfo_rooty() + logbox.winfo_height()
               - app.log.winfo_rooty() - app.log.winfo_height())
        check("it has a little room all round inside its box", all(4 <= g <= 12 for g in gap),
              f"left, right, bottom: {gap}")
        log_size = tkfont.Font(font=app.log.cget("font")).actual("size")
        check("its text is a point smaller than the ordinary text",
              log_size == max(body - 1, 9), f"{log_size} vs {body}")
        check("every read-out (checks, result, record) has the log's font",
              all(w.cget("font") == app.log.cget("font")
                  for w in (app.checks, app.result_txt, app.rec_txt)))
        check("no name is filled in for whoever runs the vote", app.operator.get() == "")
        g0.start()                            # as it was: open at its first step
        pump()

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
        while g.g.steps[g.i].title != "Begin the vote":
            g.next()
        pump()
        check("beginning the vote is marked as the thing to do now",
              "Begin the vote   ← do this now" in guide_text("start"))
        g.next()
        pump()
        check("its last step is the way out of a vote that cannot go on",
              "If a vote cannot go on" in guide_text("start")
              and "Abandon this vote" in guide_text("start"))
        check("the last step finishes", "Finish" in guide_text("start"))
        check("it offers to hide the guide", "Hide the guide" in guide_text("start"))
        g.next()
        pump()
        check("Finish closes it, leaving the buttons to start it again or hide it",
              not g.running and "Guide me through this tab" in guide_text("start")
              and "Hide the guide" in guide_text("start"))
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
              strip_state("start") == "todo"
              and "Check the connection" in strip_text("start")
              and "Begin a new vote" not in strip_text("start")
              and "start" not in app.next_btns, strip_text("start"))
        app.connected = True                  # as a passed "Check the connection" leaves it
        app.refresh()
        pump()
        check("with both done, the Start tab says its tasks are complete",
              "Tab tasks complete" in strip_text("start")
              and strip_state("start") == "done", strip_text("start"))
        check("and only now offers Next, naming the tab",
              "start" in app.next_btns
              and "Next: the Build tab" in app.next_btns["start"].cget("text"))
        app.nb.select(app.tabs["start"])
        pump()
        app.next_btns["start"].invoke()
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
        check("its task turns light yellow, and is switched off: it is done once",
              task("build")[1:] == ("done", False)
              and app.buttons["build"][0].lbl.cget("bg") == ballot_app.TASK["done"][0],
              str(task("build")))
        check("the next task, 2 Check the ballot, is live and still coral",
              task("preflight") == ("2  Check the ballot", "todo", True), str(task("preflight")))
        check("opening the ballot is still locked", not live("open_ballot"))
        check("the line by the log names the step it reports",
              app.state_lbl.cget("text") == "Building the ballot: finished.",
              app.state_lbl.cget("text"))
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
        pump()
        check("with the Build tab's tasks complete, the window moves to the Voters tab "
              "by itself", app.current_tab() == "voters", str(app.current_tab()))
        check("and says so", "on to the Voters tab" in app.log.get("1.0", "end"))
        check("a ballot that passed its check cannot be checked again",
              task("preflight")[1:] == ("done", False))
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
        td.text.insert("1.0", "Ana Rivera <rivera.1234@osu.edu>\nnot an address\nosei.2741@osu.edu\n")
        td.ok()                               # the question about the bad line is answered yes
        check("typed addresses are read, the bad line set aside",
              td.result is not None and [p_["email"] for p_ in td.result[0]]
              == ["rivera.1234@osu.edu", "osei.2741@osu.edu"], f"{td.result}")
        typed_path = app.use_typed_voters(td.result[0])
        pump()
        check("they become the voter list, as a file in the vote's folder",
              app.voters_path.get() == typed_path
              and os.path.dirname(typed_path) == app.run.folder, typed_path)
        app.do_preview()
        pump()
        check("and 'Look at the file first' describes them",
              "2 voter(s) found in typed voter list.csv" in app.log.get("1.0", "end"))
        warned = []
        mb.showwarning = lambda t, m=None, **k: warned.append(str(m))
        td3 = ballot_app.TypeVotersDialog(root, "")
        td3.text.insert("1.0", "rivera.1234@osu.edu\nben.osei@gmail.com\n")
        td3.ok()
        check("a typed address that is not an OSU name.# address must be corrected first",
              td3.result is None and warned and "ben.osei@gmail.com" in warned[0]
              and "name.#" in warned[0], warned[0][:60] if warned else "no warning")
        td3.top.destroy()
        td4 = ballot_app.TypeVotersDialog(root, "Ben Osei <ben.osei@gmail.com>",
                                          problems=["ben.osei@gmail.com is not an OSU address"])
        pump()
        shown = " ".join(str(c.cget("text")) for c in td4.top.winfo_children()[0].winfo_children()
                         if isinstance(c, ttk.Label))
        check("when correcting a list, the box names what is wrong above the list",
              "1 address(es) need correcting" in shown and "is not an OSU address" in shown
              and td4.top.title() == "Correct the voters' addresses", shown[:60])
        td4.top.destroy()
        mb.showwarning = lambda t, m=None, **k: None
        td2 = ballot_app.TypeVotersDialog(root, td.result[1])
        pump()
        check("opening the box again shows what was typed, to correct it",
              "rivera.1234@osu.edu" in td2.text.get("1.0", "end"))
        td2.top.destroy()

        v = os.path.join(tmp, "voters.csv")
        with open(v, "w", encoding="utf-8") as fh:
            fh.write("email,firstName,lastName\n"
                     + "\n".join(f"voter.{1000 + i}@osu.edu,Voter,N{i}" for i in range(25)) + "\n")
        app.voters_path.set(v)
        app.do_preview()
        pump()
        check("the file is described before it is used",
              "25 voter(s) found" in app.log.get("1.0", "end"))
        app.do_load_voters()
        settle()
        check("the voters are loaded", app.run.state == "voters_loaded", app.run.state)
        pump()
        check("choosing the list and loading it are both done (light yellow)",
              task("choose")[1] == "done" and task("loadvoters")[1] == "done")
        check("and the window has moved on to the Run tab", app.current_tab() == "run",
              str(app.current_tab()))
        check("the list can still be loaded again, to correct it, until the ballot opens",
              live("loadvoters") and live("choose"))

        app.do_open_ballot()
        settle()
        check("the ballot opens", app.run.state == "open", app.run.state)
        check("now the voter list can no longer be changed",
              not live("loadvoters") and not live("choose") and not live("typevoters"))
        app.do_invite()
        settle()
        check("the invitations go out", app.run.state == "invited", app.run.state)
        check("sending is done once: its button is switched off",
              task("invite")[1:] == ("done", False))
        check("closing waits until they are checked as sent", not live("close"))
        check("the Run tab names that check as still to do",
              "Check the invitations were sent" in strip_text("run"), strip_text("run"))
        app.do_check_sent()
        settle()
        check("once every one is reported sent, the ballot can be closed", live("close"))
        check("and the check is done, not offered again", task("checksent")[1:] == ("done", False))
        app.do_progress()
        settle()
        check("the count is displayed", "have voted" in app.count_lbl.cget("text"),
              app.count_lbl.cget("text"))
        check("the quorum is displayed", "Quorum" in app.quorum_lbl.cget("text"))
        app.do_close()
        settle()
        check("the ballot closes", app.run.state == "closed", app.run.state)
        pump()
        check("and the window moves to the Result tab", app.current_tab() == "result",
              str(app.current_tab()))

        app.do_download()
        settle()
        check("the ballots download", app.run.state == "downloaded", app.run.state)
        app.do_check_data()
        settle()
        app.do_count()
        settle()
        check("they are counted", app.run.state == "counted", app.run.state)
        pump()
        check("downloading and counting are each done once", task("download")[1:] ==
              ("done", False) and task("count")[1:] == ("done", False))
        check("with no tie, the window moves to the Record tab", app.current_tab() == "rec",
              str(app.current_tab()))
        check("the result appears on screen",
              "Ana Rivera" in app.result_txt.get("1.0", "end"))
        check("after a clear result, the Result tab's Next leads to Record",
              "Next: the Record tab" in app.next_btns["result"].cget("text"))
        check("the Revote tab says none is needed, in a green strip",
              "No revote is needed" in strip_text("revote")
              and strip_state("revote") == "done", strip_text("revote"))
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

        sealed, told = app.run, []
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        app.typed_voters = "rivera.1234@osu.edu"  # as if typed in for this vote
        app.do_archive()
        settle()
        mb.showinfo = lambda t, m=None, **k: None
        check("the record is sealed", sealed.state == "archived", sealed.state)
        check("the program says it verified, and where its folder is",
              bool(told) and "record verified" in told[-1] and sealed.folder in told[-1],
              told[-1][:70] if told else "nothing said")
        check("then the window is cleared, as when the program starts",
              app.run is None and app.operator.get() == "" and app.current_tab() == "start"
              and app.title_lbl.cget("text") == "No vote open" and not app.connected)
        check("nothing of the vote is left in it: the log, the checks, the result, the record",
              not any(w.get("1.0", "end").strip()
                      for w in (app.log, app.checks, app.result_txt, app.rec_txt)))
        check("nor the voter list, the typed addresses, the subject or the candidates",
              app.voters_path.get() == "" and app.typed_voters == "" and app.subject.get() == ""
              and app.cand_lbl.cget("text") == "" and app.count_lbl.cget("text") == "")
        check("the keys are as at the start: those kept, or none",
              (app.client_id.get(), app.secret.get()) == (keystore.load() or ("", "")))
        check("every tab waits for a vote to be begun or opened, with no step live",
              "Begin or open a vote" in strip_text("rec")
              and not any(live(k) for k, (_, s) in app.buttons.items() if s),
              strip_text("rec"))

        print("\nA vote whose invitations do not all go out is abandoned, and begun again")
        app.operator.set(ADMIN)               # the next operator types their name, as always
        app.run = VoteRun.start(records, "GUI vote, second", NAMES, 25, ADMIN,
                                "CID", "SECRET", "pdx1", url)
        app.voters_path.set("")
        app.refresh()
        app.do_build()
        settle()
        app.do_preflight()
        settle()
        app.voters_path.set(v)                # the same 25 voters as the vote above
        app.do_load_voters()
        settle()
        app.do_open_ballot()
        settle()
        app.do_invite()
        settle()
        fake_qualtrics.MODE = "bounce"        # one address does not accept its invitation
        sid2 = app.run.s.meta["survey_id"]
        gone, told = app.run, []
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        app.do_check_sent()                   # asks whether to abandon: answered yes
        settle()
        settle()
        fake_qualtrics.MODE = "good"
        mb.showinfo = lambda t, m=None, **k: None
        pump()
        check("the program offers to abandon it, and does", gone.state == "abandoned",
              gone.state)
        check("it is deleted from Qualtrics", sid2 not in fake_qualtrics.STATE["surveys"])
        check("it says where the record is, then clears the window, on the Start tab",
              bool(told) and gone.folder in told[-1] and "abandoned" in told[-1]
              and app.run is None and app.current_tab() == "start"
              and app.title_lbl.cget("text") == "No vote open" and app.voters_path.get() == "",
              told[-1][:70] if told else "nothing said")
        check("it names the log as the record, not a report that only sealing writes",
              bool(told) and "audit.jsonl" in told[-1] and "audit_report.html" not in told[-1])
        check("Begin a new vote is the task to do again (coral)", task("new")[1] == "todo"
              and live("new"))
        d0 = ballot_app.NewVoteDialog(root, tmp)
        pump()
        check("and Begin a new vote… starts empty: nothing carries over from the abandoned vote",
              d0.title.get() == "Sociology faculty search" and not any(c.get() for c in d0.cands)
              and d0.eligible.get() == "25", d0.title.get())
        d0.top.destroy()
        check("the earlier vote's invitations still all went out: each vote's text is its own",
              fake_qualtrics.STATE["distributions"] and all(
                  d_["blocked"] == 0 for d_ in fake_qualtrics.STATE["distributions"].values()))

        print("\nAfter a revote is sealed, the window returns to the first vote")
        app.operator.set(ADMIN)

        def whole_vote(run):
            run.check_access()
            run.build()
            run.preflight()
            run.load_voters(os.path.join(tmp, "voters.csv"))
            run.open_ballot()
            run.invite(confirmed_by="yes")
            run.check_sent()
            run.close_ballot()
            run.download()
            run.count()
            return run
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_3_tie_revote_needed.csv")
        first = whole_vote(VoteRun.start(records, "Tied vote", NAMES, 25, ADMIN, "CID", "SECRET",
                                         "pdx1", url, folder=os.path.join(tmp, "tied vote")))
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice",
                                                 "export_4_revote_two_candidates.csv")
        child = whole_vote(first.start_revote())
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_1_clear_winner.csv")
        app.run = child
        app.refresh()
        app.operator.set("")                  # even with the name box emptied meanwhile
        app.do_archive()
        settle()
        app.operator.set(ADMIN)
        check("sealing the revote seals it", child.s.meta["state"] == "archived")
        check("then the window holds the first vote, on the Record tab, to be sealed too",
              app.run.folder == first.folder and app.current_tab() == "rec"
              and app.run.state == "counted"
              and "seal it too" in app.log.get("1.0", "end"), app.run.folder)
        check("showing the first vote's own result and subject, not the revote's record",
              "REVOTE REQUIRED" in app.result_txt.get("1.0", "end")
              and not app.rec_txt.get("1.0", "end").strip()
              and app.subject.get() == "Faculty vote: Tied vote", app.subject.get())
        check("and saying where it stands in plain words",
              "Where this vote stands: counted." in app.next_lbl.cget("text"),
              app.next_lbl.cget("text")[:60])
        told = []
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        app.do_archive()
        settle()
        mb.showinfo = lambda t, m=None, **k: None
        with open(os.path.join(first.folder, "session.json"), encoding="utf-8") as fh:
            first_state = json.load(fh)["state"]
        check("sealing the first vote then verifies both, and says where its folder is",
              first_state == "archived" and bool(told) and "record verified" in told[-1]
              and first.folder in told[-1], first_state)
        check("and it wrote the final ranking, the revote's order first, and says so",
              os.path.exists(os.path.join(first.folder, "final_result.html"))
              and "The final ranking: Ana Rivera, then Ben Osei" in told[-1]
              and "final_result.html" in told[-1], told[-1][-200:])
        check("and only then is the window cleared", app.run is None
              and not app.rec_txt.get("1.0", "end").strip())
        check("the message names the readable report sealing wrote",
              bool(told) and "audit_report.html" in told[-1])

        print("\nA revote that leaves them level: the chair's decision, then the seal")
        app.operator.set(ADMIN)
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_3_tie_revote_needed.csv")
        lvl = whole_vote(VoteRun.start(records, "Level twice", NAMES, 25, ADMIN, "CID", "SECRET",
                                       "pdx1", url, folder=os.path.join(tmp, "level twice")))
        app.run = lvl
        app.refresh()
        check("with a tie, the Revote tab's task is to start the revote, not the chair's",
              live("revote") and not live("chair") and not live("archive")
              and "A revote is required between Ana Rivera and Ben Osei"
              in app.revote_lbl.cget("text"), app.revote_lbl.cget("text")[:60])
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice",
                                                 "export_9_revote_still_level.csv")
        kid = whole_vote(lvl.start_revote())
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_1_clear_winner.csv")
        app.run = kid
        app.refresh()
        check("in the revote, the tab says they are still level and the chair decides",
              "Still level after the revote" in app.revote_lbl.cget("text")
              and not live("revote") and live("archive"))
        app.do_archive()
        settle()
        check("sealing the revote returns to the first vote, on the Revote tab, for the chair",
              app.run.folder == lvl.folder and app.current_tab() == "revote"
              and live("chair") and not live("revote") and not live("archive")
              and "record the chair's decision" in app.log.get("1.0", "end"),
              app.current_tab())
        check("the strip names the chair's decision as what is still to do",
              "Record the chair's decision" in strip_text("revote"), strip_text("revote"))
        errors.clear()
        app.do_chair((["Ben Osei", "Ana Rivera"], "", "Maria Delgado"))
        check("a decision without written reasons is refused",
              bool(errors) and "reasons in writing" in errors[-1] and live("chair"))
        errors.clear()
        app.do_chair((["Ben Osei", "Ana Rivera"], "The stronger fit with the search.",
                      "Maria Delgado"))
        pump()
        check("with the decision recorded, the window moves to the Record tab to seal",
              app.current_tab() == "rec" and live("archive") and not live("chair")
              and "Every tie has been decided" in app.revote_lbl.cget("text"))
        told = []
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        app.do_archive()
        settle()
        mb.showinfo = lambda t, m=None, **k: None
        with open(os.path.join(lvl.folder, "final_result.txt"), encoding="utf-8") as fh:
            final_text = fh.read()
        check("sealing writes the final ranking with the chair's order, name and reasons",
              "1. Ben Osei" in final_text and "Maria Delgado" in final_text
              and "The stronger fit with the search." in final_text and app.run is None)
        opened, keep_open = [], app._open
        app._open = opened.append
        app.run = lvl                             # the sealed vote, opened again
        app.show_result()
        app.do_open_result()
        shown = app.result_txt.get("1.0", "end")
        check("opened again, the Result tab shows the whole vote's result, the final result "
              "first, and Open the written result opens that page",
              shown.splitlines()[3] == "FINAL RESULT: The order is decided."
              and "3. The chair's decision between" in shown
              and opened == [os.path.join(lvl.folder, "final_result.html")], str(opened))
        app.run, app._open = None, keep_open
        app.show_result()

        print("\nOpening a vote whose revote is under way opens the revote")
        app.operator.set(ADMIN)
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_3_tie_revote_needed.csv")
        par = whole_vote(VoteRun.start(records, "Waiting on a revote", NAMES, 25, ADMIN, "CID",
                                       "SECRET", "pdx1", url,
                                       folder=os.path.join(tmp, "waiting")))
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_1_clear_winner.csv")
        kid2 = par.start_revote()
        keep_ask = ballot_app.filedialog.askdirectory
        ballot_app.filedialog.askdirectory = lambda **k: par.folder
        app.client_id.set("CID")
        app.secret.set("SECRET")
        keep_resume = VoteRun.resume
        VoteRun.resume = classmethod(lambda cls, folder, operator, cid="", sec="", base_url=None:
                                     keep_resume(folder, operator, cid, sec, base_url=url))
        app.do_open()
        VoteRun.resume = keep_resume
        ballot_app.filedialog.askdirectory = keep_ask
        check("the window holds the revote, and says why",
              app.run is not None and app.run.folder == kid2.folder
              and "has a revote under way" in app.log.get("1.0", "end"),
              app.run.folder if app.run else None)
        check("where the first vote could not have been sealed anyway",
              not par.can("archive")[0] and "is not finished" in par.can("archive")[1])
        app.do_abandon(reason="test over", asked=True)
        settle()

        print("\nNothing can stop a step without the window saying so")
        app.run = par
        app.refresh()
        errors.clear()
        def exits():
            raise SystemExit("an exit from inside a step")
        app.work("A step that exits", exits)
        settle()
        check("an exit raised inside a step is reported, and the window is free again",
              not app.busy and bool(errors) and "SystemExit" in errors[-1],
              errors[-1][-60:] if errors else "")
        errors.clear()
        gate = __import__("threading").Event()
        app.work("A slow step", gate.wait)
        pump(5)
        told = []
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        closed = app.on_close()
        mb.showinfo = lambda t, m=None, **k: None
        check("the window will not close while a step is running, and says so",
              closed is False and bool(told) and "still running" in told[-1]
              and root.winfo_exists())
        gate.set()
        settle()
        app.run = None
        app.forget_vote()
        app.refresh()

        print("\nStarting a revote clears the first vote's read-outs, but not its voters")
        app.operator.set(ADMIN)
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_3_tie_revote_needed.csv")
        tied = whole_vote(VoteRun.start(records, "Tied again", NAMES, 25, ADMIN, "CID", "SECRET",
                                        "pdx1", url, folder=os.path.join(tmp, "tied again")))
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_1_clear_winner.csv")
        app.run = tied
        app.voters_path.set(os.path.join(tmp, "voters.csv"))
        app.refresh()
        app.checks.insert("end", "the first ballot's checks")
        app.count_lbl.config(text="25 of 25 have voted")
        app.do_revote()
        settle()
        check("the revote is open, with none of the first vote's checks or counts",
              app.run.s.meta.get("parent") and not app.checks.get("1.0", "end").strip()
              and app.count_lbl.cget("text") == "", app.run.folder)
        check("its invitation names the revote, and the same voter list is ready",
              app.subject.get().startswith("Faculty vote: Tied again — revote")
              and app.voters_path.get() == os.path.join(tmp, "voters.csv"), app.subject.get())
        app.do_abandon(reason="test over", asked=True)
        settle()

        print("\nThe 'begin a new vote' dialog")
        d = ballot_app.NewVoteDialog(root, tmp)
        pump()
        d.ok()
        check("it will not begin without a folder", d.result is None)
        d.folder.set(os.path.join(tmp, "another vote"))
        for v in d.cands:
            v.set("")
        d.ok()
        check("it will not begin with no candidate", d.result is None)
        d.cands[0].set("Only One")
        d.cands[1].set("Only One")
        d.ok()
        check("it will not accept two candidates with the same name", d.result is None)
        d.cands[1].set("Some|One")
        d.ok()
        check("nor a name with the | character, which the record uses", d.result is None)
        d.cands[1].set("Someone Else")
        d.eligible.set("nonsense")
        d.ok()
        check("it will not accept a nonsense electorate", d.result is None)
        d.eligible.set("0")
        d.ok()
        check("nor an electorate of nobody", d.result is None)
        d.eligible.set("1")
        d.ok()
        check("one eligible voter is accepted, and it begins", d.result is not None
              and d.result[2] == 1, str(d.result))
        if d.result:
            check("it hands back the folder the operator chose",
                  d.result[3].endswith("another vote"), d.result[3])
        d2 = ballot_app.NewVoteDialog(root, tmp)
        d2.folder.set(gone.folder)                # the vote abandoned above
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

        print("\nHiding the guide, and the Quick Guide")
        app.nb.select(app.tabs["run"])
        pump()
        app.guides["run"].start()
        pump()
        app.guides["run"].hide_btn.invoke()
        pump()
        check("Hide the guide hides it on every tab",
              not any(g.shown or g.running for g in app.guides.values()))
        check("and is remembered, with Show the guide unticked",
              config.get("guide") == "off" and not app.guide_each.get(),
              str(config.get("guide")))
        app.nb.select(app.tabs["voters"])
        pump()
        check("with it hidden, arriving at a tab does not bring it back",
              not app.guides["voters"].shown and not app.guides["voters"].running)
        app.guide_each.set(True)
        app.guide_switched()
        pump()
        check("Show the guide puts it back at the top of every tab",
              all(g.shown and g.frame.master.pack_slaves()[0] is g.frame
                  for g in app.guides.values()))
        check("and starts the guide of the tab in view",
              app.guides["voters"].running and config.get("guide") == "on")
        opened = []
        app._open = opened.append
        qg = app.show_quick_guide()
        with open(qg, encoding="utf-8") as fh:
            page = fh.read()
        check("the Quick guide button writes the guide and opens it",
              opened == [qg] and all(t.name in page for t in guide_mod.GUIDES), qg)
        check("the Quick Guide is short enough for one page",
              guide_mod.quick_guide_words() <= 540, f"{guide_mod.quick_guide_words()} words")

        print("\nKeeping the Qualtrics keys on this computer")
        os.environ["QUALTRICS_BASE_URL"] = url
        app.client_id.set("CID")
        app.secret.set("SECRET")
        pump()
        check("typed keys can be kept once the connection check passes",
              "once the connection check passes" in app.key_note.cget("text"),
              app.key_note.cget("text"))
        app.do_check()
        settle()
        check("after the check passes, they are kept (the operator agreeing)",
              keystore.load() == ("CID", "SECRET") and app.kept == ("CID", "SECRET"))
        check("the Start tab says where, and Forget them… is live",
              keystore.where() in app.key_note.cget("text")
              and not app.forget_btn.instate(["disabled"]), app.key_note.cget("text"))
        app.client_id.set("")
        app.secret.set("")
        app.kept = None
        app.load_kept_keys()
        check("the next time the program starts, they are filled in",
              app.typed_keys() == ("CID", "SECRET"))
        asked = []
        mb.askyesno = lambda *a, **k: (asked.append(a), True)[1]
        app.do_check()
        settle()
        check("checking the connection with the kept keys does not offer to keep them again",
              not asked and keystore.load() == ("CID", "SECRET"))
        mb.askyesno = lambda *a, **k: True
        app.secret.set("SECRET2")
        pump()
        check("other keys typed over them are not yet kept",
              "once the connection check passes" in app.key_note.cget("text"))
        app.do_check()
        settle()
        check("once checked, they replace the kept ones",
              keystore.load() == ("CID", "SECRET2")
              and "in place of the ones kept before" in app.log.get("1.0", "end"))
        mb.askyesno = lambda *a, **k: False
        app.secret.set("SECRET3")
        app.do_check()
        settle()
        mb.askyesno = lambda *a, **k: True
        check("keys the operator chooses not to keep are not kept",
              keystore.load() == ("CID", "SECRET2")
              and "held in this window only" in app.log.get("1.0", "end"))
        told, asked = [], []
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        mb.askyesno = lambda *a, **k: (asked.append(a), True)[1]
        real = keystore._memory

        class Refusing(keystore._Memory):
            def set_password(self, service, account, value):
                raise RuntimeError("refused")
        keystore._memory = Refusing()
        app.secret.set("SECRET4")
        app.do_check()
        settle()
        check("if the keys cannot be kept, a message says so",
              any("could not be kept" in m for m in told), " | ".join(told)[:80])
        app.do_check()
        settle()
        check("and the same keys are not offered again until the window closes",
              len(asked) == 1, f"asked {len(asked)} times")
        keystore._memory = real
        mb.showinfo = lambda t, m=None, **k: None
        mb.askyesno = lambda *a, **k: True
        app.secret.set("SECRET2")
        app.do_forget_keys()
        pump()
        check("Forget them… removes them, empties the boxes, and greys itself",
              keystore.load() is None and app.typed_keys() == ("", "")
              and app.forget_btn.instate(["disabled"]) and not app.connected)

        print("\nSaying why, when the Mac is about to ask for the login password")
        real, events = keystore._memory, []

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
        g.trusted = False                        # as another copy of the program finds them
        mb.showinfo = lambda t, m=None, **k: events.append(str(m))
        mb.askyesno = lambda *a, **k: True
        app.kept = None
        app.load_kept_keys()
        check("at the start, the program says why, and only then does the system ask",
              len(events) == 2 and "Faculty Vote is about to read the Qualtrics keys" in events[0]
              and "login password" in events[0] and events[1] == "the system asks", short())
        check("and the keys are then filled in", app.typed_keys() == ("CID", "SECRET"))
        del events[:]
        app.clear_window()
        check("when the window is cleared after a vote, it says the keys are read again",
              len(events) == 2 and "cleared for the next vote" in events[0]
              and events[1] == "the system asks" and app.typed_keys() == ("CID", "SECRET"),
              short())
        del events[:]
        app.secret.set("SECRET5")
        app.do_check()
        settle()
        check("before other keys replace them, it says so first",
              len(events) == 2 and "in place of the ones kept there" in events[0]
              and events[1] == "the system asks" and keystore.load() == ("CID", "SECRET5"),
              short())
        g.trusted = False
        del events[:]
        app.do_forget_keys()
        pump()
        check("before Forget them… removes them, it says so first, and the system asks once",
              len(events) == 2 and "about to remove the Qualtrics keys" in events[0]
              and events[1] == "the system asks" and not g.items
              and app.typed_keys() == ("", ""), short())
        keystore.save("CID", "SECRET")           # this copy's own: the system will not ask
        del events[:]
        app.load_kept_keys()
        check("about keys this copy kept, nothing is said, and they are filled in",
              not events and app.typed_keys() == ("CID", "SECRET"), short())
        check("no message carried a key", not any("SECRET" in e for e in events))
        keystore._memory = real
        mb.showinfo = lambda t, m=None, **k: None
        app.client_id.set("")
        app.secret.set("")
        app.kept = None
        app.connected = False
        app.show_key_status()
        os.environ.pop("QUALTRICS_BASE_URL", None)

        print("\nA sealed vote whose readable copy could not be written")
        import audit_report
        keep_csv = fake_qualtrics.EXPORT_CSV
        fake_qualtrics.EXPORT_CSV = os.path.join(HERE, "practice", "export_1_clear_winner.csv")
        nocopy = whole_vote(VoteRun.start(records, "No readable copy", NAMES, 25, ADMIN, "CID",
                                          "SECRET", "pdx1", url,
                                          folder=os.path.join(tmp, "no readable copy")))
        fake_qualtrics.EXPORT_CSV = keep_csv
        copy_path = os.path.join(nocopy.folder, "audit_report.html")
        keep_render = audit_report.render

        def no_room(folder):
            raise OSError(28, "No space left on device")
        audit_report.render = no_room
        app.run, told = nocopy, []
        app.refresh()
        mb.showinfo = lambda t, m=None, **k: told.append(str(m))
        app.do_archive()
        settle()
        mb.showinfo = lambda t, m=None, **k: None
        audit_report.render = keep_render
        check("the vote is sealed, and the window says so: not that it could not be sealed",
              nocopy.state == "archived" and bool(told) and "record verified" in told[-1],
              told[-1][:70] if told else "nothing said")
        check("it does not point to a readable copy that is not there, and says how to "
              "write it", bool(told) and "could not be written just now" in told[-1]
              and "is the readable record" not in told[-1] and not os.path.exists(copy_path))
        app.run = VoteRun.resume(nocopy.folder, ADMIN, "CID", "SECRET", base_url=url)
        app.refresh()
        pump()
        check("opened again, Open the audit report is live", live("openaudit"))
        opened.clear()
        app.do_open_audit()
        check("and it writes the readable copy, then opens it",
              opened == [copy_path] and os.path.exists(copy_path), str(opened))
        app.run = None
        app.refresh()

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
