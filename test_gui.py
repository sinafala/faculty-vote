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

    try:
        print("\nBefore a vote is open")
        check("no step button is live",
              not any(live(k) for k, (_, s) in app.buttons.items() if s))
        check("the banner says so", "No vote open" in app.title_lbl.cget("text"))

        print("\nBeginning a vote")
        app.operator.set(ADMIN)
        records = os.path.join(tmp, "records")
        os.makedirs(records, exist_ok=True)
        app.run = VoteRun.start(records, "GUI vote", NAMES, 25, ADMIN,
                                "CID", "SECRET", "pdx1", url)
        app.refresh()
        pump()
        check("the banner names the vote", "GUI vote" in app.title_lbl.cget("text"))
        check("it says what to do next", "create the ballot" in app.next_lbl.cget("text"))
        check("Build is live", live("build"))
        for k in ("invite", "count", "close", "download", "archive"):
            check(f"{k} is not live yet", not live(k))

        print("\nWorking through the vote")
        app.do_build()
        settle()
        check("the ballot is built", app.run.state == "built", app.run.state)
        check("opening the ballot is still locked", not live("open_ballot"))

        app.do_preflight()
        settle()
        check("the checks are shown on screen", "ok" in app.checks.get("1.0", "end"))
        check("the ballot passed", app.run.state == "preflighted", app.run.state)
        check("now the voters can be loaded", live("loadvoters"))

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

        app.do_archive()
        settle()
        check("the record is sealed", app.run.state == "archived", app.run.state)
        check("the window reports it verified", "VERIFIED" in app.rec_txt.get("1.0", "end"))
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
        pump()
        for x in (d, d2):
            try:
                x.top.destroy()
            except Exception:
                pass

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
