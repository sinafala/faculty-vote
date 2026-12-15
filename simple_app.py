"""
simple_app.py — Faculty Vote, the simple window.

The whole vote, asking a person only for what a person must give: who is running it, the
Qualtrics keys (once, if they are not kept), the vote's title, its candidates and its
voters. Then one click sends the ballot: the program builds it, checks it, loads the voters,
opens it, sends the invitations and confirms they all went out, with none of those steps
shown. It stops only to say what went wrong, if something did, and what may be done. When
the time comes the operator closes the vote; the program counts it, seals it (deleting it
from Qualtrics once the record verifies) and shows the result. If the count calls for a
revote, one click sends it to the same voters. When the vote is over the window is
cleared, and the vote's folder is the only place it can be found.

The record is the full window's, step for step (autopilot.py drives votecontrol.VoteRun),
so any vote can be opened in the full window (ballot_app.py) too, and verify_audit.py
checks it alike. A vote left open when the program closes is carried on when it starts.

    python3 simple_app.py
    python3 simple_app.py --stand-in          # the stand-in Qualtrics: nobody is emailed
    python3 simple_app.py --stand-in tie      # the same, with a tie and its revote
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
import config
import keystore
import votecontrol
from autopilot import ABANDON, RETRY, NeedsAttention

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
        self.run = None                   # the vote under way, once there is one
        self.voters = None                # its voters (autopilot.Voters), until loaded
        self.file_source = None           # (path, the addresses read from it)
        self.pending = None               # a vote left under way, found at the start
        self.kept = None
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
        self._build_result()
        self.clear()
        self._tick()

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
        ttk.Button(self.pending_box, text="Carry it on", command=self.do_carry_on).pack(
            anchor="w")

        self.new_box = ttk.Frame(f)
        n = self.new_box
        ttk.Label(n, text="Title of the vote").pack(anchor="w", pady=(12, 2))
        ttk.Entry(n, textvariable=self.title).pack(fill="x")
        ttk.Label(n, text="Candidates, one per line").pack(anchor="w", pady=(10, 2))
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
        """The window as when the program starts: nothing of any vote in it."""
        self.run = self.voters = self.file_source = None
        self.confirm_text = self.result_text = ""
        for v in (self.operator, self.title):
            v.set("")
        for box in (self.cands, self.voters_box, self.result_box):
            box.config(state="normal")
            box.delete("1.0", "end")
        self.load_keys()
        found = ap.unfinished(self.votes_root)
        self.pending = found[0] if found else None
        if self.pending:
            self.new_box.pack_forget()
            self.pending_lbl.config(text=f"A vote is under way: {self.pending['title']} "
                                         f"(begun {self.pending['created'][:10]}). Type your "
                                         f"name, then carry it on.")
            self.pending_box.pack(fill="x")
        else:
            self.pending_box.pack_forget()
            self.new_box.pack(fill="both", expand=True)
        self.show("start")

    def load_keys(self):
        """The keys kept in the system's store, if any; otherwise ask for them."""
        self.kept = None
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
        if not messagebox.askyesno(APP, f"Forget the Qualtrics keys kept in "
                                        f"{keystore.where()}?\n\nThey are removed from this "
                                        f"computer, and will need typing again."):
            return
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
        time (busy), so no two ever write to a vote's record at once. quiet: show nothing
        while it runs (the turnout, asked for every few minutes)."""
        self.busy = True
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
            except Exception:  # noqa: BLE001 -- shown to the operator, never swallowed
                self.q.put(("crash", job, traceback.format_exc()))
        threading.Thread(target=worker, daemon=True).start()

    def drain_once(self):
        try:
            kind, job, out = self.q.get_nowait()
        except queue.Empty:
            return
        self.busy = False
        self.bar.stop()
        if kind == "ok":
            job[2](out)
        elif kind == "attention":
            self.attention(out, job)
        else:
            messagebox.showerror(APP, "Something unexpected went wrong. Nothing more was done."
                                      "\n\n" + out[-1500:])
            self.route()

    def _tick(self):
        self.drain_once()
        self.root.after(100, self._tick)

    def attention(self, e, job):
        """Say what went wrong, and do what the operator chooses."""
        if e.run is not None:
            self.run = e.run
        if getattr(e, "keys", False):              # Qualtrics refused the keys: show them
            self.checked_keys = None
            self.set_keys_shown(True)
        choice = ask_what_now(self.root, e.message, e.options)
        if choice == RETRY:
            self.work(*job)
        elif choice == ABANDON:
            first = e.message.strip().splitlines()[0] if e.message.strip() else "an error"
            self.abandon(self.run, f"it could not go on: {first}")
        else:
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
        self.confirm_text = (
            f"Send the ballot for “{title}” to {len(people)} faculty?\n\n"
            f"Candidates: {', '.join(names)}.\n"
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
        if not messagebox.askyesno(APP, f"Keep these Qualtrics keys in {keystore.where()}, so "
                                        f"they need not be typed again on this computer?"):
            return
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
        """Show the screen for where the vote stands (the start, if there is none)."""
        if self.run is None:
            self.show("start")
            return
        op = self.operator.get().strip()
        self.run, stage = ap.where(self.run, op)
        m = self.run.s.meta
        if stage in (ap.UNSENT, ap.READY):
            if self.voters is None and m.get("parent"):
                path = ap.voters_file(os.path.dirname(self.run.folder))
                if path:
                    self.voters = ap.Voters(votecontrol.read_voters(path)[0], path)
            if self.voters is None and stage == ap.UNSENT:
                self.abandon(self.run, "the program was closed before the ballot was sent",
                             note="This vote was begun but its ballot was never sent. It "
                                  "will be abandoned (deleted from Qualtrics, its record "
                                  "kept), so it can be begun again.")
                return
            self.confirm_text = (f"Send the ballot for “{m['title']}” to {m['eligible']} "
                                 f"faculty?\n\nCandidates: {', '.join(m['candidates'])}.\n"
                                 f"The quorum is {m['quorum']}.\n\nOnce sent, it cannot be "
                                 f"taken back.")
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
            res = m.get("result") or {}
            tied = (res.get("tied") or [[]])[0]
            self.revote_lbl.config(
                text=f"{res.get('status', '')}\n\nThe procedure calls for a revote between "
                     f"{' and '.join(tied)}. Send it to the same {m['eligible']} faculty? Once "
                     f"sent, it cannot be taken back.")
            self.show("revote")
        elif stage == ap.SEALING:
            run, op_ = self.run, op
            self.work("Sealing the record…", lambda: ap.seal(run, op_), self.finished)
        elif stage == ap.DONE:
            top = self.run
            while top.s.meta.get("parent"):
                top = ap.resume(os.path.dirname(top.folder), op or top.s.operator_name,
                                *self.keys(), self.base_url)
            self.finished(top)
        else:                                       # abandoned
            self.clear()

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
        lines, problems = ap.outcome(top, self.operator.get().strip())
        text = "\n".join(lines)
        if problems:
            text += "\n\nProblems found in the ballots:\n" + "\n".join(f"  {p}" for p in problems)
        text += (f"\n\nThe record is sealed and verified, and the vote is deleted from "
                 f"Qualtrics. Everything about it is in its folder:\n\n{top.folder}\n\n"
                 f"When you click Done, the window is cleared, so nothing of this vote is left "
                 f"in it.")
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
        title, names = self.title.get().strip(), getattr(self, "names", None)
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
        if getattr(self, "_turnout_job", None):
            self.root.after_cancel(self._turnout_job)
            self._turnout_job = None
        if self.screen != "voting" or self.run is None:
            return
        self._turnout_job = self.root.after(TURNOUT_EVERY, self.refresh_turnout)
        if self.busy:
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

    def do_close(self):
        if self.busy or self.run is None:
            return
        if not messagebox.askyesno(
                APP, "Close the vote now? Nobody can vote after this. The ballots are then "
                     "counted, and the record is sealed: the vote is deleted from Qualtrics "
                     "once its record verifies."):
            return
        run = self.run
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

    def do_abandon(self):
        if self.busy or self.run is None:
            return
        reason = simpledialog.askstring(APP, "Why is this vote being abandoned? It goes in "
                                             "the record.", parent=self.root)
        if (reason or "").strip():
            self.abandon(self.run, reason.strip())

    def abandon(self, run, reason, note=None):
        """Abandon the vote, after asking; then clear the window (or, for a revote, go back
        to the vote it was for, so another revote can be sent)."""
        if run is None:
            self.clear()
            return
        ask = (note + "\n\n" if note else "") + (
            "Abandon this vote? It is deleted from Qualtrics, and any ballots already cast are "
            "lost. Its folder keeps the record.")
        if not messagebox.askyesno(APP, ask):
            self.route()
            return
        op = self.operator.get().strip()

        def done(deleted):
            if run.s.meta.get("parent"):
                self.run = ap.resume(os.path.dirname(run.folder), op or run.s.operator_name,
                                     *self.keys(), self.base_url)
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
        if self.run is not None:
            p = os.path.join(self.run.folder, "result.html")
            open_path(p if os.path.exists(p) else self.run.folder)

    def do_done(self):
        self.clear()


def stand_in(tie=False):
    """Run against the stand-in Qualtrics, with practice ballots: nobody is emailed, nothing
    reaches the real account, and the votes go in a folder of their own."""
    import tempfile

    import fake_qualtrics
    here = os.path.dirname(os.path.abspath(__file__))
    first = "export_3_tie_revote_needed.csv" if tie else "export_1_clear_winner.csv"
    url, _ = fake_qualtrics.serve(0, "good", os.path.join(here, "practice", first))
    tmp = tempfile.mkdtemp(prefix="faculty-vote-stand-in-")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    keystore.use_memory()
    keystore.save("STAND-IN", "STAND-IN")
    if tie:                                   # the revote's ballots break the tie
        real = ap.revote

        def revote(*a, **k):
            fake_qualtrics.EXPORT_CSV = os.path.join(here, "practice",
                                                     "export_4_revote_two_candidates.csv")
            return real(*a, **k)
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
    if argv and argv[0] == "--stand-in":
        url, votes = stand_in(tie="tie" in argv[1:])
        banner = ("STAND-IN: nothing reaches Qualtrics and nobody is emailed. The ballots "
                  "are practice ones, for Ana Rivera, Ben Osei and Chen Wu.")

        def fast(_):
            time.sleep(0.2)
    root = tk.Tk()
    app = SimpleApp(root, base_url=url, votes_root=votes, wait=fast, banner=banner)
    if url and not app.pending:
        app.title.set("Stand-in vote")
        app.cands.insert("1.0", "Ana Rivera\nBen Osei\nChen Wu")
        app.voters_box.insert("1.0", "\n".join(f"voter.{1000 + i}@osu.edu" for i in range(25)))
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
