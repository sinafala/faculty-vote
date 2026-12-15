"""
simple_app.py — Faculty Vote, the simple window.

The whole vote, asking a person only for what a person must give: who is running it, the
Qualtrics keys (once, if they are not kept), the vote's title, its candidates and its
voters. Then one click sends the ballot: the program builds it, checks it, loads the voters,
opens it, sends the invitations and confirms they all went out, with none of those steps
shown. It stops only to say what went wrong, if something did, and what may be done. When
the time comes the operator closes the vote; the program counts it, seals it (deleting it
from Qualtrics once the record verifies) and shows the result. If the checks on the ballots
find a problem (below quorum, say), it shows that first, and seals only when told to. If
the count leaves candidates level, one click sends each group's revote to the same voters;
if a revote leaves them level again, it takes down the chair's decision. When the vote is
over the window is cleared, and the vote's folder is the only place it can be found.

The record is the full window's, step for step (autopilot.py drives votecontrol.VoteRun),
so any vote can be opened in the full window (ballot_app.py) too, and verify_audit.py
checks it alike. A vote left open when the program closes is carried on when it starts.

    python3 simple_app.py
    python3 simple_app.py --stand-in          # the stand-in Qualtrics: nobody is emailed
    python3 simple_app.py --stand-in tie      # the same, with a tie and its revote
    python3 simple_app.py --stand-in chair    # a revote that leaves them level: the chair
    python3 simple_app.py --stand-in two      # two tied groups, a revote for each
    python3 simple_app.py --stand-in one      # a vote on one candidate
    python3 simple_app.py --stand-in quorum   # a vote below quorum: no decision
"""
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, simpledialog, ttk

import autopilot as ap
import chairbox
import config
import keystore
import votecontrol
from autopilot import ABANDON, RETRY, NeedsAttention
from qualtrics import QualtricsError
from session import StepError

APP = "Faculty Vote Simple"
TURNOUT_EVERY = 5 * 60 * 1000          # how often the turnout is asked for, in ms


def open_path(path):
    """Open a file or folder with the system's own program."""
    if sys.platform == "darwin":
        subprocess.run(["open", path], check=False)
    elif os.name == "nt":
        os.startfile(path)
    else:
        subprocess.run(["xdg-open", path], check=False)


def ask_what_now(parent, message, options):
    """Show what went wrong, with a button for each thing that may be done now (RETRY,
    ABANDON) and one to close. Returns the choice, or None."""
    words = {RETRY: "Try again", ABANDON: "Abandon this vote…"}
    top = tk.Toplevel(parent)
    top.title(APP)
    top.transient(parent)
    top.grab_set()
    choice = {"v": None}
    f = ttk.Frame(top, padding=18)
    f.pack(fill="both", expand=True)
    ttk.Label(f, text="Something went wrong", font=("TkDefaultFont", 14, "bold")).pack(
        anchor="w")
    box = tk.Text(f, width=72, height=min(16, 4 + message.count("\n")), wrap="word",
                  borderwidth=0, highlightthickness=0)
    box.insert("1.0", message)
    box.config(state="disabled")
    box.pack(fill="both", expand=True, pady=(8, 12))
    bar = ttk.Frame(f)
    bar.pack(fill="x")

    def pick(v):
        choice["v"] = v
        top.destroy()
    ttk.Button(bar, text="Close", command=lambda: pick(None)).pack(side="right")
    for o in reversed(options):
        ttk.Button(bar, text=words[o], command=lambda o=o: pick(o)).pack(side="right",
                                                                        padx=(0, 8))
    parent.wait_window(top)
    return choice["v"]


class SimpleApp:
    def __init__(self, root, base_url=None, votes_root=None, wait=time.sleep, banner=""):
        self.root, self.base_url, self.wait = root, base_url, wait
        self.votes_root = votes_root or ap.records_root()
        self.datacenter = (config.get("datacenter") or os.environ.get("QUALTRICS_DATACENTER")
                           or "pdx1")
        self.q = queue.Queue()
        self.busy = False
        self.quiet_busy = False           # what is running is only the turnout being asked
        self.asking = False               # a question is on the screen: nothing starts
        self.waiting = []                 # work asked for while another was running
        self.run = None                   # the vote under way, once there is one
        self.voters = None                # its voters (autopilot.Voters), until loaded
        self.names = None                 # its candidates, until it is begun
        self.file_source = None           # (path, the addresses read from it)
        self.pending = None               # a vote left under way, found at the start
        self.unfinished = []              # every vote left under way
        self.seen = None                  # the problems shown before sealing
        self.review_next = None           # what comes once they have been seen
        self._turnout_job = None
        self.kept = None
        self.keys_read = False            # the kept keys have been read once (at the start)
        self.keys_shown = True
        self.checked_keys = None          # the keys Qualtrics accepted this session
        self.screen = None
        self.confirm_text = self.result_text = ""
        root.title(APP)
        root.minsize(620, 560)

        self.operator = tk.StringVar()
        self.client_id = tk.StringVar()
        self.secret = tk.StringVar()
        self.title = tk.StringVar()

        outer = ttk.Frame(root, padding=18)
        outer.pack(fill="both", expand=True)
        if banner:
            tk.Label(outer, text=banner, bg="#fdebe5", fg="#222222", anchor="w",
                     padx=8, pady=4).pack(fill="x", pady=(0, 10))
        self.body = ttk.Frame(outer)
        self.body.pack(fill="both", expand=True)
        self.frames = {}
        self._build_start()
        self._build_confirm()
        self._build_busy()
        self._build_voting()
        self._build_revote()
        self._build_chair()
        self._build_review()
        self._build_stopped()
        self._build_result()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if sys.platform == "darwin":
            try:                              # Quit from the menu, and Cmd-Q
                root.tk.createcommand("tk::mac::Quit", self.on_close)
            except (tk.TclError, AttributeError):
                pass
        self.clear()
        self._tick()

    def on_close(self):
        """Close the program, unless a step is running: then say so and stay open."""
        if self.busy:
            messagebox.showinfo(
                APP, "A step is still running, and closing now could leave it half done. "
                     "Wait for it to finish, then close the window. Most steps take "
                     "seconds; making sure every invitation was sent can take several "
                     "minutes.")
            return False
        self.root.destroy()
        return True

    def ask_yes_no(self, text):
        """Ask, with nothing else started while the question is up (the turnout waits)."""
        self.asking = True
        try:
            return messagebox.askyesno(APP, text)
        finally:
            self.asking = False

    # --------------------------------------------------------------- layout
    def heading(self, parent, text):
        ttk.Label(parent, text=text, font=("TkDefaultFont", 16, "bold")).pack(
            anchor="w", pady=(0, 10))

    def frame(self, name):
        f = ttk.Frame(self.body)
        self.frames[name] = f
        return f

    def show(self, name):
        for f in self.frames.values():
            f.pack_forget()
        self.frames[name].pack(fill="both", expand=True)
        self.screen = name

    def _build_start(self):
        f = self.frame("start")
        self.heading(f, "A faculty vote")
        foot = ttk.Frame(f)                   # packed first, so it stays at the foot
        foot.pack(side="bottom", fill="x")
        self.forget_btn = ttk.Button(foot, text="Forget the kept Qualtrics keys…",
                                     command=self.do_forget_keys)
        g = self.name_grid = ttk.Frame(f)
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="Your name").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=self.operator).grid(row=0, column=1, sticky="we", pady=3)
        self.keys_box = ttk.Frame(f)
        k = self.keys_box
        k.columnconfigure(1, weight=1)
        ttk.Label(k, text="Qualtrics client id").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(k, textvariable=self.client_id).grid(row=0, column=1, sticky="we", pady=3)
        ttk.Label(k, text="Qualtrics client secret").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(k, textvariable=self.secret, show="•").grid(row=1, column=1, sticky="we",
                                                             pady=3)

        self.pending_box = ttk.Frame(f)
        self.pending_lbl = ttk.Label(self.pending_box, text="", wraplength=560,
                                     justify="left")
        self.pending_lbl.pack(anchor="w", pady=(12, 8))
        self.pending_pick = ttk.Combobox(self.pending_box, state="readonly", width=60)
        self.pending_pick.bind("<<ComboboxSelected>>", lambda _e: self.pick_pending())
        row = ttk.Frame(self.pending_box)
        row.pack(anchor="w", fill="x")
        ttk.Button(row, text="Carry it on", command=self.do_carry_on).pack(side="left")
        ttk.Button(row, text="Begin a new vote instead…", command=self.do_new_instead).pack(
            side="left", padx=(8, 0))

        self.new_box = ttk.Frame(f)
        n = self.new_box
        ttk.Label(n, text="Title of the vote").pack(anchor="w", pady=(12, 2))
        ttk.Entry(n, textvariable=self.title).pack(fill="x")
        ttk.Label(n, text="Candidates, one per line (the ballot lists them in a random "
                          "order)").pack(anchor="w", pady=(10, 2))
        self.cands = tk.Text(n, height=4, wrap="none")
        self.cands.pack(fill="x")
        row = ttk.Frame(n)
        row.pack(fill="x", pady=(10, 2))
        ttk.Label(row, text="Voters: their OSU addresses, one per line").pack(side="left")
        ttk.Button(row, text="Choose a file…", command=self.do_choose_file).pack(side="right")
        self.voters_box = tk.Text(n, height=8, wrap="none")
        self.voters_box.pack(fill="both", expand=True)
        ttk.Button(n, text="Continue", command=self.do_continue).pack(anchor="e", pady=(12, 0))

    def _build_confirm(self):
        f = self.frame("confirm")
        self.heading(f, "Send the ballot?")
        self.confirm_lbl = ttk.Label(f, text="", wraplength=560, justify="left")
        self.confirm_lbl.pack(anchor="w")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(18, 0))
        self.send_btn = ttk.Button(bar, text="Send the ballot", command=self.do_send)
        self.send_btn.pack(side="right")
        self.back_btn = ttk.Button(bar, text="Back", command=lambda: self.show("start"))
        self.back_btn.pack(side="right", padx=(0, 8))

    def _build_busy(self):
        f = self.frame("busy")
        self.busy_lbl = ttk.Label(f, text="", font=("TkDefaultFont", 14))
        self.busy_lbl.pack(anchor="w", pady=(40, 12))
        self.bar = ttk.Progressbar(f, mode="indeterminate", length=420)
        self.bar.pack(anchor="w")
        ttk.Label(f, text="This can take a few minutes. Leave the window open.").pack(
            anchor="w", pady=(12, 0))

    def _build_voting(self):
        f = self.frame("voting")
        self.voting_head = ttk.Label(f, text="Voting is open",
                                     font=("TkDefaultFont", 16, "bold"))
        self.voting_head.pack(anchor="w", pady=(0, 10))
        row = ttk.Frame(f)
        row.pack(anchor="w")
        self.refresh_btn = ttk.Button(row, text="Refresh the count",
                                      command=self.refresh_turnout)
        self.refresh_btn.pack(side="left", padx=(0, 12))
        self.turnout_lbl = ttk.Label(row, text="", font=("TkDefaultFont", 14))
        self.turnout_lbl.pack(side="left")
        ttk.Label(f, text="Every voter has their invitation. The program can be closed and "
                          "opened again: the vote stays open until you close it here.",
                  wraplength=560, justify="left").pack(anchor="w", pady=(12, 18))
        ttk.Button(f, text="Close the vote and tally", command=self.do_close).pack(anchor="w")
        ttk.Button(f, text="Abandon this vote…", command=self.do_abandon).pack(
            anchor="w", pady=(30, 0))

    def _build_revote(self):
        f = self.frame("revote")
        self.heading(f, "A revote is needed")
        self.revote_lbl = ttk.Label(f, text="", wraplength=560, justify="left")
        self.revote_lbl.pack(anchor="w")
        ttk.Button(f, text="Send the revote", command=self.do_revote).pack(anchor="w",
                                                                          pady=(18, 0))

    def _build_chair(self):
        f = self.frame("chair")
        self.heading(f, "The chair decides")
        self.chair_lbl = ttk.Label(f, text="", wraplength=560, justify="left")
        self.chair_lbl.pack(anchor="w")
        ttk.Button(f, text="Record the chair's decision…", command=self.do_chair).pack(
            anchor="w", pady=(18, 0))

    def _build_review(self):
        f = self.frame("review")
        self.heading(f, "The count found a problem")
        self.review_box = tk.Text(f, height=14, wrap="word", borderwidth=0,
                                  highlightthickness=0)
        self.review_box.pack(fill="both", expand=True)
        self.review_btn = ttk.Button(f, text="Seal the record", command=self.do_seal_seen)
        self.review_btn.pack(anchor="w", pady=(12, 0))

    def _build_stopped(self):
        f = self.frame("stopped")
        self.heading(f, "The vote has stopped")
        self.stopped_box = tk.Text(f, height=12, wrap="word", borderwidth=0,
                                   highlightthickness=0)
        self.stopped_box.pack(fill="both", expand=True)
        ttk.Button(f, text="Try again", command=self.do_try_again).pack(anchor="w",
                                                                         pady=(12, 0))

    def _build_result(self):
        f = self.frame("result")
        self.heading(f, "The vote is over")
        self.result_box = tk.Text(f, height=16, wrap="word", borderwidth=0,
                                  highlightthickness=0)
        self.result_box.pack(fill="both", expand=True)
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="Done", command=self.do_done).pack(side="right")
        ttk.Button(bar, text="Open the result", command=self.do_open_result).pack(
            side="right", padx=(0, 8))

    # -------------------------------------------------------- starting afresh
    def clear(self):
        """The window as when the program starts: nothing of any vote in it, shown or
        hidden (the labels of screens not on show are emptied too)."""
        self.run = self.voters = self.file_source = self.names = self.seen = None
        self.review_next = None
        self.checked_keys = None
        self.waiting.clear()
        if self._turnout_job:
            self.root.after_cancel(self._turnout_job)
            self._turnout_job = None
        self.confirm_text = self.result_text = ""
        for v in (self.operator, self.title):
            v.set("")
        for box in (self.cands, self.voters_box, self.result_box, self.review_box,
                    self.stopped_box):
            box.config(state="normal")
            box.delete("1.0", "end")
        for lbl in (self.confirm_lbl, self.revote_lbl, self.chair_lbl, self.turnout_lbl,
                    self.busy_lbl, self.pending_lbl):
            lbl.config(text="")
        self.load_keys()
        self.unfinished = ap.unfinished(self.votes_root)
        self.pending = self.unfinished[0] if self.unfinished else None
        if self.pending:
            self.new_box.pack_forget()
            self.pending_pick.pack_forget()
            if len(self.unfinished) > 1:
                self.pending_pick.config(values=[f"{v['title']} (begun {v['created'][:10]})"
                                                 for v in self.unfinished])
                self.pending_pick.current(0)
                self.pending_pick.pack(anchor="w", pady=(0, 8), before=self.pending_lbl)
            self.pick_pending()
            self.pending_box.pack(fill="x")
        else:
            self.pending_box.pack_forget()
            self.new_box.pack(fill="both", expand=True)
        self.show("start")

    def pick_pending(self):
        """Say which vote under way is to be carried on (the one chosen, if several are)."""
        if len(self.unfinished) > 1 and self.pending_pick.current() >= 0:
            self.pending = self.unfinished[self.pending_pick.current()]
        more = (f" {len(self.unfinished)} votes are under way; choose one above."
                if len(self.unfinished) > 1 else "")
        self.pending_lbl.config(text=f"A vote is under way: {self.pending['title']} "
                                     f"(begun {self.pending['created'][:10]}).{more} Type your "
                                     f"name, then carry it on.")

    def do_new_instead(self):
        """Leave the vote under way as it is, and show the form for a new one."""
        if self.busy or not self.pending:
            return
        if not self.ask_yes_no(
                f"Begin a new vote, and leave “{self.pending['title']}” as it is?\n\n"
                "Nothing about it changes: it is not closed, sealed or deleted, in Qualtrics "
                "or in its folder. It is offered again each time the program starts, until "
                "it is carried on to its end."):
            return
        self.pending = None
        self.pending_box.pack_forget()
        self.new_box.pack(fill="both", expand=True)

    def load_keys(self):
        """The keys kept in the system's store, if any; otherwise ask for them."""
        self.kept = None
        self.before_the_store_asks("again" if self.keys_read else "read")
        self.keys_read = True
        try:
            self.kept = keystore.load()
        except keystore.KeystoreError:
            pass
        cid = os.environ.get("QUALTRICS_CLIENT_ID", "")
        secret = os.environ.get("QUALTRICS_CLIENT_SECRET", "")
        if not (cid and secret) and self.kept:
            cid, secret = self.kept
        self.client_id.set(cid)
        self.secret.set(secret)
        self.set_keys_shown(not (cid and secret))

    def before_the_store_asks(self, doing):
        """Say why macOS is about to ask for the login password, when it is about to: its
        own dialog says only which program wants which Keychain item."""
        if keystore.will_ask():
            self.asking = True                    # nothing else starts while it is up
            try:
                messagebox.showinfo(APP, keystore.why_asked(APP, doing))
            finally:
                self.asking = False

    def set_keys_shown(self, shown):
        self.keys_shown = shown
        if shown:
            self.keys_box.pack(fill="x", after=self.name_grid)
        else:
            self.keys_box.pack_forget()
        if self.kept and not shown:
            self.forget_btn.pack(anchor="w", pady=(16, 0))
        else:
            self.forget_btn.pack_forget()

    def do_forget_keys(self):
        """Remove the kept keys from this computer; they are asked for again."""
        if self.busy or not self.kept:
            return
        if not self.ask_yes_no(f"Forget the Qualtrics keys kept in {keystore.where()}?\n\n"
                               f"They are removed from this computer, and will need typing "
                               f"again."):
            return
        self.before_the_store_asks("remove")
        try:
            keystore.forget()
        except keystore.KeystoreError as e:
            messagebox.showinfo(APP, f"The keys could not be removed: {e}")
            return
        self.kept = None
        self.checked_keys = None
        self.client_id.set("")
        self.secret.set("")
        self.set_keys_shown(True)

    def keys(self):
        return self.client_id.get().strip(), self.secret.get().strip()

    # ----------------------------------------------------------- background
    def work(self, label, fn, then, quiet=False):
        """Run fn away from the window, showing only label; then(result) when it is done.
        A step that goes wrong shows its error, and what may be done. One thing runs at a
        time (busy), so no two ever write to a vote's record at once: work asked for while
        another runs waits its turn. quiet: show nothing while it runs (the turnout, asked
        for every few minutes)."""
        if self.busy:
            self.waiting.append((label, fn, then, quiet))
            return
        self.busy = True
        self.quiet_busy = quiet           # only the turnout is being asked for
        if not quiet:
            self.busy_lbl.config(text=label)
            self.show("busy")
            self.bar.start(12)
        job = (label, fn, then)

        def worker():
            try:
                self.q.put(("ok", job, fn()))
            except NeedsAttention as e:
                self.q.put(("attention", job, e))
            except BaseException:  # noqa: BLE001 -- everything, a SystemExit included:
                # shown to the operator, never swallowed (or the window would wait for good)
                self.q.put(("crash", job, traceback.format_exc()))
        threading.Thread(target=worker, daemon=True).start()

    def drain_once(self):
        try:
            kind, job, out = self.q.get_nowait()
        except queue.Empty:
            return
        self.busy = self.quiet_busy = False
        self.bar.stop()
        if kind == "ok":
            try:
                job[2](out)
            except Exception:  # noqa: BLE001 -- shown, so the window is never left waiting
                kind, out = "crash", traceback.format_exc()
        if kind == "ok":
            pass
        elif kind == "attention":
            self.waiting.clear()             # what waited was asked for before this
            self.attention(out, job)
        else:
            self.waiting.clear()
            messagebox.showerror(APP, "Something unexpected went wrong. Nothing more was done."
                                      "\n\n" + out[-1500:])
            self.after_failure("Something unexpected went wrong.\n\n" + out[-1500:])
        if not self.busy and self.waiting:
            self.work(*self.waiting.pop(0))

    def _tick(self):
        try:
            self.drain_once()
        finally:                              # whatever happened, keep listening
            self.root.after(100, self._tick)

    def attention(self, e, job):
        """Say what went wrong, and do what the operator chooses."""
        if e.run is not None:
            self.run = e.run
        if getattr(e, "keys", False):              # Qualtrics refused the keys: show them
            self.checked_keys = None
            self.set_keys_shown(True)
        self.asking = True
        try:
            choice = ask_what_now(self.root, e.message, e.options)
        finally:
            self.asking = False
        if choice == RETRY:                        # each job goes on from where the vote
            # stands now, by its record, so the same job is the right one to run again
            self.work(*job)
        elif choice == ABANDON:
            first = e.message.strip().splitlines()[0] if e.message.strip() else "an error"
            self.abandon(self.run, f"it could not go on: {first}")
        else:
            self.after_failure(e.message)

    def after_failure(self, message):
        """A step failed and the operator closed the message. Show the vote where it
        stands; but where the next step is one the program takes by itself (confirming the
        invitations, counting, sealing), stop and say so, or the same failure would come
        straight back without end."""
        if self.run is None:
            self.route()
            return
        try:
            _, stage = ap.where(self.run, self.operator.get().strip())
        except (StepError, QualtricsError, OSError, ValueError, KeyError, AttributeError,
                TypeError):
            stage = None
        if stage not in (ap.SENDING, ap.COUNTING, ap.SEALING):
            self.route()
            return
        text = (message.strip() + "\n\nNothing more has been done. Try again when what went "
                "wrong is put right. The program can be closed meanwhile: the vote stays as "
                "it is, and is offered again when the program starts.\n\nThe vote's "
                f"folder:\n{self.run.folder}")
        self.stopped_box.config(state="normal")
        self.stopped_box.delete("1.0", "end")
        self.stopped_box.insert("1.0", text)
        self.stopped_box.config(state="disabled")
        self.show("stopped")

    def do_try_again(self):
        if not self.busy:
            self.route()

    # ------------------------------------------------------------ the inputs
    def do_choose_file(self):
        path = filedialog.askopenfilename(
            title="The list of voters", initialdir=os.path.expanduser("~"),
            filetypes=[("Excel workbook or CSV", ("*.xlsx", "*.csv")), ("All files", "*.*")])
        if not path:
            return
        people, problems = votecontrol.read_voters(path)
        text = votecontrol.as_lines(people)
        self.voters_box.delete("1.0", "end")
        self.voters_box.insert("1.0", text)
        self.file_source = (path, text)
        if problems:
            messagebox.showinfo(APP, "Some rows of the file were not used:\n\n"
                                + "\n".join(problems[:15]))

    def do_continue(self):
        if self.busy:
            return
        names, people, problems = ap.check_inputs(
            self.operator.get(), self.title.get(), self.cands.get("1.0", "end"),
            self.voters_box.get("1.0", "end"))
        if not all(self.keys()):
            problems.append("Type the Qualtrics client id and secret.")
            self.set_keys_shown(True)
        if problems:
            messagebox.showinfo(APP, "Before the vote can begin:\n\n" + "\n\n".join(problems))
            return
        text = self.voters_box.get("1.0", "end").strip()
        if self.file_source:
            path, read = self.file_source
            self.voters = ap.Voters(people, path, edited=text != read.strip())
        else:
            self.voters = ap.Voters(people)
        self.names = names
        title = self.title.get().strip()
        asks = ("The ballot asks whether each candidate meets the basic requirements of the "
                "search, then for a ranking; it lists the candidates in a random order."
                if len(names) > 1 else
                "With one candidate, the ballot asks only whether the candidate meets the "
                "basic requirements of the search: there is nothing to rank.")
        self.confirm_text = (
            f"Send the ballot for “{title}” to {len(people)} faculty?\n\n"
            f"Candidate{'' if len(names) == 1 else 's'}: {', '.join(names)}.\n{asks}\n"
            f"{len(people)} faculty may vote; the quorum is {ap.quorum(len(people))}.\n\n"
            f"Each voter gets one email with a link of their own. Once sent, it cannot be "
            f"taken back.")
        self.with_keys(self.show_confirm)

    def with_keys(self, then):
        """Check the keys with Qualtrics (once a session), offer to keep new ones, then go on."""
        keys = self.keys()
        if keys == self.checked_keys:
            then()
            return
        dc, url = self.datacenter, self.base_url

        def done(_):
            self.checked_keys = keys
            self.offer_to_keep(keys)
            then()
        self.work("Checking the Qualtrics keys…",
                  lambda: ap.check_keys(keys[0], keys[1], dc, url), done)

    def offer_to_keep(self, keys):
        if keys == self.kept or not keystore.available() or not self.keys_shown:
            return
        if not self.ask_yes_no(f"Keep these Qualtrics keys in {keystore.where()}, so they "
                               f"need not be typed again on this computer?"):
            return
        self.before_the_store_asks("replace")
        try:
            keystore.save(*keys)
            if keystore.load() != keys:
                raise keystore.KeystoreError("they were not there when read back")
            self.kept = keys
            self.set_keys_shown(False)
        except keystore.KeystoreError as e:
            messagebox.showinfo(APP, f"The keys could not be kept ({e}). They will need "
                                     f"typing again next time.")

    # ----------------------------------------------------------- the stages
    def route(self):
        """Show the screen for where the vote stands (the start, if there is none). Where
        it stands is read from its record each time, from the first vote down."""
        if self.run is None:
            self.show("start")
            return
        op = self.operator.get().strip()
        try:
            self.run, stage = ap.where(self.run, op)
        except (StepError, QualtricsError, OSError, ValueError, KeyError, AttributeError,
                TypeError) as e:
            messagebox.showerror(APP, "The vote's record could not be read, so the program "
                                      f"cannot go on with it.\n\n{e}\n\nChange nothing in its "
                                      "folder, and tell whoever looks after the program.")
            self.clear()
            return
        m = self.run.s.meta
        res = m.get("result") or {}
        if stage == ap.ABANDONING:
            self.abandon(self.run, m.get("abandon_reason")
                         or "an earlier attempt to abandon it did not finish",
                         note="An earlier attempt to abandon this vote deleted its ballot "
                              "from Qualtrics and then stopped, so the vote cannot go on. "
                              "Abandoning it again finishes the job.", declined=self.clear)
        elif stage in (ap.UNSENT, ap.READY):
            if self.voters is None and m.get("parent"):
                path = ap.voters_file(os.path.dirname(self.run.folder))
                if path:
                    self.voters = ap.Voters(votecontrol.read_voters(path)[0], path)
            if self.voters is None and stage == ap.UNSENT:
                self.abandon(self.run, "the program was closed before the ballot was sent",
                             note="This vote was begun but its ballot was never sent, and "
                                  "its voter list is no longer at hand. It can only be "
                                  "abandoned (deleted from Qualtrics, its record kept), and "
                                  "begun again.", declined=self.clear)
                return
            if m.get("parent"):
                self.confirm_text = (
                    f"Send the revote between {' and '.join(m['candidates'])} to "
                    f"{m['eligible']} faculty?\n\nIt asks for the ranking only. The quorum "
                    f"is {m['quorum']}.\n\nOnce sent, it cannot be taken back.")
            else:
                self.confirm_text = (
                    f"Send the ballot for “{m['title']}” to {m['eligible']} faculty?\n\n"
                    f"Candidate{'' if len(m['candidates']) == 1 else 's'}: "
                    f"{', '.join(m['candidates'])}.\nThe quorum is {m['quorum']}.\n\nOnce "
                    f"sent, it cannot be taken back.")
            self.show_confirm()
        elif stage == ap.SENDING:
            run = self.run
            self.work("Making sure every invitation was sent…",
                      lambda: ap.confirm_sent(run, self.wait), lambda _: self.route())
        elif stage == ap.VOTING:
            self.voting_head.config(text="Voting is open" if not m.get("parent")
                                    else "The revote is open")
            self.show("voting")
            self.refresh_turnout()
        elif stage == ap.COUNTING:
            run = self.run
            self.work("Counting the votes…", lambda: ap.close_and_count(run),
                      lambda _: self.route())
        elif stage == ap.REVOTE:
            group, groups = ap.next_revote(self.run)
            again = ap.held_again(self.run, group)
            settled = [g for g, st_, _ in self.run.s.revote_groups() if st_ == "settled"]
            if settled:                 # the count's own sentence is no longer the whole of it
                text = ("The count left more than one group of candidates level. Already "
                        "revoted: " + "; and ".join(" and ".join(g) for g in settled)
                        + ".\n\n")
            else:
                text = res.get("status", "") + "\n\n"
            if again:
                text += (f"The revote between {' and '.join(group)} fell below quorum, so it "
                         f"decided nothing, and it is held again.\n\n")
            text += f"The procedure calls for a revote between {' and '.join(group)}"
            if groups > 1:
                text += (f" ({groups} groups of candidates are still level; their revotes "
                         f"are taken one at a time, and this is the next)")
            text += (f". It asks for the ranking only, and goes to the same {m['eligible']} "
                     f"faculty. Once sent, it cannot be taken back.")
            self.revote_lbl.config(text=text)
            self.show("revote")
        elif stage == ap.CHAIR:
            groups = self.run.needs_chair()
            who = "; and ".join(" and ".join(g) for g in groups)
            self.chair_lbl.config(
                text=f"The revote left {who} level. Voting cannot separate them, so the "
                     f"chair decides their order, and explains the reasons in writing.\n\n"
                     f"Record the decision here once the chair has made it: the order, the "
                     f"chair's name and the reasons go in the vote's record. Until then the "
                     f"program can be closed; the vote is offered again when it starts.")
            self.show("chair")
        elif stage == ap.REVIEW:
            self.seen = ap.problems_found(self.run)
            self.review_next = ap.after_review(self.run)
            what = "The revote" if m.get("parent") else "The vote"
            text = (f"{what} ({', '.join(m['candidates'])}): {res.get('status', '')}\n\n"
                    "The checks on the ballots found:\n\n"
                    + "\n\n".join(f"  {p}" for p in self.seen) + "\n\n")
            if self.review_next == ap.SEALING and m.get("survey_id_deleted"):
                text += ("The ballots are counted and stored in the vote's folder. An "
                         "earlier attempt to seal the record has already deleted the vote "
                         "from Qualtrics; sealing the record finishes the job.")
            elif self.review_next == ap.SEALING:
                text += ("The ballots are counted and stored in the vote's folder, and they "
                         "are still in Qualtrics. Sealing the record deletes the vote from "
                         "Qualtrics, once the record in the folder verifies. If you are not "
                         "sure, close the program and ask first: nothing is deleted until "
                         "the record is sealed, and the vote is offered again when the "
                         "program starts.")
            else:
                text += ("The ballots are counted and stored in the vote's folder. "
                         + ("The count left candidates level, so a revote comes next"
                            if self.review_next == ap.REVOTE else
                            "A revote left candidates level, so the chair's decision comes "
                            "next")
                         + ": it rests on this count, so the chair should know what the "
                           "checks found before going on. If you are not sure, close the "
                           "program and ask first: the vote is offered again when the "
                           "program starts. Going on is entered in the record.")
            text += f"\n\nThe folder:\n{self.run.folder}"
            self.review_btn.config(text="Seal the record" if self.review_next == ap.SEALING
                                   else "Go on")
            self.review_box.config(state="normal")
            self.review_box.delete("1.0", "end")
            self.review_box.insert("1.0", text)
            self.review_box.config(state="disabled")
            self.show("review")
        elif stage == ap.SEALING:
            run, op_ = self.run, op
            self.work("Sealing the record…", lambda: ap.seal(run, op_), self.sealed)
        elif stage == ap.DONE:
            self.finished(self.run)
        else:                                       # abandoned
            self.clear()

    def sealed(self, run):
        """A vote was sealed: go on with the vote it leads to (a revote's first vote)."""
        self.run = run
        self.route()

    def show_confirm(self):
        """Ask to send. Before the vote is begun, Back returns to the inputs; once it is
        begun (carried on, or after an error), the way out is to abandon it."""
        self.confirm_lbl.config(text=self.confirm_text)
        if self.run is None:
            self.back_btn.config(text="Back", command=lambda: self.show("start"))
        else:
            self.back_btn.config(text="Abandon this vote…", command=self.do_abandon)
        self.show("confirm")

    def finished(self, top):
        """Show what the vote decided, and where its record is."""
        self.run = top
        try:
            lines, problems, failures = ap.outcome(top, self.operator.get().strip())
        except Exception as e:  # noqa: BLE001 -- the screen must still say where the record is
            lines, problems = ["The vote's result could not be read back from its record."], []
            failures = [f"the record could not be read: {type(e).__name__}: {e}"]
        text = "\n".join(lines)
        if problems:
            text += "\n\nProblems found in the ballots:\n" + "\n".join(f"  {p}" for p in problems)
        if failures:                         # said as it is: never "verified" by rote
            text += ("\n\nTHE RECORD IS SEALED, BUT IT DID NOT VERIFY:\n"
                     + "\n".join(f"  {f}" for f in failures)
                     + "\n\nDo not rely on it until each failure is explained. Change nothing "
                       "in its folder, and tell whoever looks after the program. The vote is "
                       f"deleted from Qualtrics; its folder is all there is:\n\n{top.folder}")
        else:
            text += ("\n\nThe record is sealed and verified, and the vote is deleted from "
                     f"Qualtrics. Everything about it is in its folder:\n\n{top.folder}")
        text += ("\n\nWhen you click Done, the window is cleared, so nothing of this vote is "
                 "left in it.")
        self.result_text = text
        self.result_box.config(state="normal")
        self.result_box.delete("1.0", "end")
        self.result_box.insert("1.0", text)
        self.result_box.config(state="disabled")
        self.show("result")

    # ------------------------------------------------------------ the actions
    def do_send(self):
        if self.busy:
            return
        op, keys, voters = self.operator.get().strip(), self.keys(), self.voters
        title, names = self.title.get().strip(), self.names
        dc, url, root, wait = self.datacenter, self.base_url, self.votes_root, self.wait

        def go():
            if self.run is None:
                self.run = ap.begin(title, names, voters, op, keys[0], keys[1], dc, root, url)
            return ap.send(self.run, voters, op, wait)
        self.work("Sending the ballot…", go, lambda _: self.route())

    def refresh_turnout(self):
        """Ask how many have voted (never who), now, every few minutes while voting is
        open, and whenever Refresh the count is clicked. A failure is said on the screen,
        not as an error: it is asked again."""
        if self._turnout_job:
            self.root.after_cancel(self._turnout_job)
            self._turnout_job = None
        if self.screen != "voting" or self.run is None:
            return
        self._turnout_job = self.root.after(TURNOUT_EVERY, self.refresh_turnout)
        if self.busy or self.asking:          # not while a step runs or a question is up
            return
        run = self.run
        self.refresh_btn.state(["disabled"])
        self.turnout_lbl.config(text="Asking Qualtrics…")

        def go():
            try:
                return run.progress()
            except Exception as e:  # noqa: BLE001 -- said in the window, not a stop
                return e

        def show(c):
            self.refresh_btn.state(["!disabled"])
            if isinstance(c, dict):
                self.turnout_lbl.config(text=f"{c['finished']} of {c['eligible']} have voted. "
                                             f"The quorum is {c['quorum']}.")
            else:
                self.turnout_lbl.config(text="Qualtrics could not be asked how many have "
                                             "voted just now. It will be asked again.")
        self.work("", go, show, quiet=True)

    def held_up(self):
        """Whether a click must be ignored: a step is running, or one is already waiting
        its turn. The turnout being asked for is not a step: what is clicked meanwhile
        waits for it (work), and is not lost."""
        return (self.busy and not self.quiet_busy) or bool(self.waiting)

    def do_close(self):
        if self.held_up() or self.run is None:
            return
        if not self.ask_yes_no(
                "Close the vote now? Nobody can vote after this, and a ballot not yet "
                "submitted is not counted. The ballots are then counted, and the record is "
                "sealed: the vote is deleted from Qualtrics once its record verifies. (If "
                "the checks on the ballots find a problem, you are shown it first.)"):
            return
        run = self.run
        if run is None or self.screen != "voting":
            return
        self.work("Counting the votes…", lambda: ap.close_and_count(run), lambda _: self.route())

    def do_revote(self):
        if self.busy or self.run is None:
            return
        run, op, wait = self.run, self.operator.get().strip(), self.wait

        def go():
            child = ap.revote(run, op, wait)
            self.run = child
            return child
        self.voters = None
        self.work("Sending the revote…", go, lambda _: self.route())

    def do_chair(self):
        """Take down the chair's decision between candidates a revote left level."""
        if self.busy or self.run is None:
            return
        groups = self.run.needs_chair()
        if not groups:
            self.route()
            return
        self.asking = True
        try:
            decision = chairbox.ask(self.root, groups[0], APP)
        finally:
            self.asking = False
        if not decision:
            return
        run, (order, reasons, chair) = self.run, decision
        self.work("Recording the chair's decision…",
                  lambda: ap.chair_decides(run, order, reasons, chair), lambda _: self.route())

    def do_seal_seen(self):
        """Go on, the operator having been shown the problems the checks found: to sealing
        the record, or to the revote or the chair's decision that comes first."""
        if self.busy or self.run is None or self.screen != "review":
            return
        run, op, seen = self.run, self.operator.get().strip(), list(self.seen or [])
        if self.review_next not in (None, ap.SEALING):
            self.work("Recording that the problems were seen…",
                      lambda: ap.acknowledge(run, seen), lambda _: self.route())
            return
        if not self.ask_yes_no("Seal the record now? The vote is deleted from Qualtrics once "
                               "the record in its folder verifies. This cannot be undone."):
            return
        self.work("Sealing the record…", lambda: ap.seal(run, op, seen), self.sealed)

    def do_abandon(self):
        if self.held_up() or self.run is None:
            return
        self.asking = True
        try:
            reason = simpledialog.askstring(APP, "Why is this vote being abandoned? It goes "
                                                 "in the record.", parent=self.root)
        finally:
            self.asking = False
        if (reason or "").strip():
            self.abandon(self.run, reason.strip())

    def abandon(self, run, reason, note=None, declined=None):
        """Abandon the vote, after asking; then clear the window (or, for a revote, go back
        to the vote it was for, so another revote can be sent). declined: what to do if the
        operator says no (by default, show the vote where it stands)."""
        if run is None:
            self.clear()
            return
        ask = (note + "\n\n" if note else "") + (
            "Abandon this vote? It is deleted from Qualtrics, and any ballots already cast are "
            "lost. Its folder keeps the record.")
        if not self.ask_yes_no(ask):
            (declined or self.route)()
            return
        op = self.operator.get().strip()

        def done(deleted):
            if run.s.meta.get("parent"):       # back to the vote it was for
                self.run = run
                self.route()
                return
            messagebox.showinfo(APP, "The vote is abandoned, and deleted from Qualtrics. Its "
                                     f"record is in its folder:\n\n{run.folder}\n\nThe window "
                                     "is now cleared: a new vote begins from scratch.")
            self.clear()
        self.work("Abandoning the vote…", lambda: ap.abandon(run, reason, op or None), done)

    def do_carry_on(self):
        if self.busy or not self.pending:
            return
        op = self.operator.get().strip()
        if len(op) < 2 or not all(self.keys()):
            self.set_keys_shown(not all(self.keys()))
            messagebox.showinfo(APP, "Type your name" + ("" if all(self.keys()) else
                                ", and the Qualtrics client id and secret") + " first.")
            return
        folder, keys, url = self.pending["folder"], self.keys(), self.base_url

        def go():
            return ap.resume(folder, op, keys[0], keys[1], url)

        def then(run):
            self.run = run
            self.route()
        self.with_keys(lambda: self.work("Opening the vote…", go, then))

    def do_open_result(self):
        """Open the final ranking where one was written (a revote or the chair settled a
        position); otherwise the vote's own result."""
        if self.run is not None:
            for name in ("final_result.html", "result.html"):
                p = os.path.join(self.run.folder, name)
                if os.path.exists(p):
                    open_path(p)
                    return
            open_path(self.run.folder)

    def do_done(self):
        self.clear()


#: The stand-in's practice votes: the first vote's ballots, its candidates, and how many
#: voters are listed (60 puts 25 ballots below the quorum of 30).
PRACTICE = {
    "": ("export_1_clear_winner.csv", ("Ana Rivera", "Ben Osei", "Chen Wu"), 25),
    "tie": ("export_3_tie_revote_needed.csv", ("Ana Rivera", "Ben Osei", "Chen Wu"), 25),
    "chair": ("export_3_tie_revote_needed.csv", ("Ana Rivera", "Ben Osei", "Chen Wu"), 25),
    "two": ("export_7_two_ties.csv", ("Ana Rivera", "Ben Osei", "Chen Wu", "Dee Park"), 25),
    "one": ("export_8_one_candidate.csv", ("Ana Rivera",), 25),
    "quorum": ("export_1_clear_winner.csv", ("Ana Rivera", "Ben Osei", "Chen Wu"), 60),
}


def stand_in(kind=""):
    """Run against the stand-in Qualtrics, with practice ballots: nobody is emailed, nothing
    reaches the real account, and the votes go in a folder of their own. kind: one of
    PRACTICE (True, as before, is "tie")."""
    import tempfile

    import fake_qualtrics
    kind = "tie" if kind is True else (kind or "")
    here = os.path.dirname(os.path.abspath(__file__))
    url, _ = fake_qualtrics.serve(0, "good", os.path.join(here, "practice", PRACTICE[kind][0]))
    tmp = tempfile.mkdtemp(prefix="faculty-vote-stand-in-")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    keystore.use_memory()
    keystore.save("STAND-IN", "STAND-IN")
    real = getattr(ap.revote, "real", ap.revote)

    def revote(run, *a, **k):                 # each revote gets practice ballots of its own
        group, _ = ap.next_revote(run)
        if group and set(group) == {"Chen Wu", "Dee Park"}:
            name = "export_10_revote_lower_pair.csv"
        elif kind == "chair":
            name = "export_9_revote_still_level.csv"
        else:
            name = "export_4_revote_two_candidates.csv"
        if group:
            fake_qualtrics.EXPORT_CSV = os.path.join(here, "practice", name)
        return real(run, *a, **k)
    revote.real = real
    ap.revote = revote
    return url, os.path.join(tmp, "votes")


def self_test(report_path=None):
    """The built program's own check (the build runs it): the full window's checks, which
    cover the modules both share, and this window's driver."""
    import ballot_app
    return ballot_app.self_test(report_path, program=APP, extra=[
        ("the simple window and its driver load",
         lambda: f"{SimpleApp.__name__}, {ap.__name__}, {ap.send.__name__}")])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    import textout
    textout.utf8()
    if "--self-test" in argv:
        where = argv[argv.index("--report") + 1] if "--report" in argv else None
        return self_test(where)
    if "--version" in argv:
        import version as version_mod
        print(f"{APP} {version_mod.__version__}")
        return 0
    url = votes = None
    banner = ""
    fast = time.sleep
    kind = ""
    if argv and argv[0] == "--stand-in":
        kind = next((a for a in argv[1:] if a in PRACTICE), "")
        url, votes = stand_in(kind)
        banner = ("STAND-IN: nothing reaches Qualtrics and nobody is emailed. The ballots "
                  "are practice ones, for " + ", ".join(PRACTICE[kind][1]) + ".")

        def fast(_):
            time.sleep(0.2)
    root = tk.Tk()
    app = SimpleApp(root, base_url=url, votes_root=votes, wait=fast, banner=banner)
    if url and not app.pending:
        app.title.set("Stand-in vote")
        app.cands.insert("1.0", "\n".join(PRACTICE[kind][1]))
        app.voters_box.insert("1.0", "\n".join(f"voter.{1000 + i}@osu.edu"
                                               for i in range(PRACTICE[kind][2])))
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
