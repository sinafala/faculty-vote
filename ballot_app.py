#!/usr/bin/env python3
"""
ballot_app.py — the whole faculty-candidate vote in one window.

Tabs follow the order of the vote, and a button is only live when its step is the one the
procedure allows next. That is not politeness: the record is built so that a vote counted
before it closed, or invitations sent before the ballot was checked, cannot be written down,
because they cannot happen.

    1 Start     who is running this, the Qualtrics credentials, and which vote
    2 Build     create the ballot and check it against every requirement
    3 Voters    load the eligible faculty
    4 Run       open it, invite them, watch the count, close it
    5 Result    download the ballots, count them, read the result
    6 Revote    if two candidates are level, run the tie-break
    7 Record    seal the record and verify it

Everything that happens is written to a tamper-evident log inside the vote's own folder.
Counting happens here in Python; no spreadsheet is involved.

Run it by double-clicking, or:   python3 ballot_app.py
"""
import os
import queue
import sys
import threading
import traceback
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import config
import guide as guide_mod
import session as session_mod
import votecontrol
from qualtrics import QualtricsError
from session import StepError
from votecontrol import VoteRun

APP = "Faculty candidate vote"
MONO = ("Menlo", 11) if sys.platform == "darwin" else ("Consolas", 10)
NAVY = "#1f3864"
MAXC = 6
#: A step still to do, a step done, and a step that is not a task at present: the edge round
#: a step's button, and the strip under each tab's buttons. (The words say it too.)
TODO, DONE, IDLE = "#f2c94c", "#6fcf97", "#d3d3d3"


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.run = None                       # the VoteRun, once a vote is open
        root.title(APP)
        root.minsize(940, 700)

        self.operator = tk.StringVar(value=config.default_operator())
        self.client_id = tk.StringVar(value=os.environ.get("QUALTRICS_CLIENT_ID", ""))
        self.secret = tk.StringVar(value=os.environ.get("QUALTRICS_CLIENT_SECRET", ""))
        self.datacenter = tk.StringVar(
            value=config.get("datacenter") or os.environ.get("QUALTRICS_DATACENTER", "pdx1"))
        self.records = tk.StringVar(value=votecontrol.default_sessions_root())
        self.voters_path = tk.StringVar()
        self.subject = tk.StringVar()
        self.from_name = tk.StringVar(value="Department of Sociology")
        # The guide starts on each tab as it is reached unless it has been turned off, so a
        # first-time user meets it without looking for it.
        self.guide_each = tk.BooleanVar(value=config.get("guide", "on") != "off")
        self.typed_voters = ""                # what was last typed into the voter-list box
        self.connected = False                # the credentials have been checked this session
        self.step_name = ""                   # the step last started, for the line by the log
        self.halos, self.strips, self.next_btns = {}, {}, {}
        self.fields = {}
        self.guides = {}

        # banner --------------------------------------------------------------
        top = ttk.Frame(root, padding=(12, 10, 12, 0))
        top.pack(fill="x")
        self.title_lbl = ttk.Label(top, text="No vote open", font=("", 14, "bold"),
                                   foreground=NAVY)
        self.title_lbl.pack(anchor="w")
        self.next_lbl = ttk.Label(top, text="Start on the Start tab.", foreground="#444",
                                  wraplength=880, justify="left")
        self.next_lbl.pack(anchor="w", pady=(2, 8))

        self.nb = ttk.Notebook(root)
        self.nb.pack(fill="both", expand=True, padx=12)
        self.tabs = {}
        for key, label in [("start", "1  Start"), ("build", "2  Build"),
                           ("voters", "3  Voters"), ("run", "4  Run"),
                           ("result", "5  Result"), ("revote", "6  Revote"),
                           ("rec", "7  Record")]:
            f = ttk.Frame(self.nb, padding=12)
            self.nb.add(f, text=label)
            self.tabs[key] = f
            self.guides[key] = GuidePanel(self, f, key)      # packed first: the top of the tab

        self.buttons = {}
        self.build_start()
        self.build_build()
        self.build_voters()
        self.build_run()
        self.build_result()
        self.build_revote()
        self.build_record()

        box = ttk.LabelFrame(root, text="What has happened")
        # The line about the step now running belongs with the log it describes, and names
        # its step: "Checking the ballot: finished." A bare "Done." in a corner of the window
        # read as "this tab is done".
        self.state_lbl = ttk.Label(box, text="No step is running.", foreground="#444")
        self.state_lbl.pack(anchor="w", padx=6, pady=(2, 2))
        logbox = ttk.Frame(box)
        logbox.pack(fill="both", expand=True)
        self.log = tk.Text(logbox, height=6, wrap="word", font=MONO)
        sb = ttk.Scrollbar(logbox, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # The bottom bar, then the log, are given their room first, from the bottom up; the
        # tabs take what is left. On a short screen the tabs' text areas shrink, rather than
        # the buttons at the bottom falling off the window.
        bar = ttk.Frame(root)
        bar.pack(side="bottom", fill="x", padx=12, pady=(0, 10))
        box.pack(side="bottom", fill="both", expand=True, padx=12, pady=(8, 4))
        self.nb.pack_forget()
        self.nb.pack(fill="both", expand=True, padx=12)
        ttk.Button(bar, text="About", command=self.show_about).pack(side="right")
        ttk.Button(bar, text="Copy", command=self.copy_log).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text="Clear", command=lambda: self.log.delete("1.0", "end")).pack(
            side="right", padx=6)
        ttk.Button(bar, text="Quick guide", command=self.show_quick_guide).pack(
            side="right", padx=6)
        ttk.Checkbutton(bar, text="Start the guide on each tab", variable=self.guide_each,
                        command=self.guide_switched).pack(side="right", padx=12)

        self.say("Enter your name and the Qualtrics credentials on the Start tab, then "
                 "either begin a new vote or open one already under way.")
        import qualtrics as qualtrics_mod
        if not qualtrics_mod.certificates_found():
            self.say("WARNING: this computer offers the program no trusted certificate "
                     "authorities, so every connection to Qualtrics will be refused. Send this "
                     "message to whoever looks after the program.")
        self.nb.bind("<<NotebookTabChanged>>", self.tab_changed)
        self.refresh()
        if self.guide_each.get():
            self.guides["start"].start()
        # A fixed starting size, no taller than the screen, so the window neither runs off a
        # laptop's screen nor jumps in height as a guide opens and closes.
        root.update_idletasks()
        height = min(root.winfo_reqheight(), root.winfo_screenheight() - 100)
        root.geometry(f"{max(root.winfo_reqwidth(), 940)}x{max(height, 700)}")
        root.after(120, self.drain)

    # ------------------------------------------------------------------ helpers
    def head(self, parent, text):
        ttk.Label(parent, text=text, font=("", 13, "bold"), foreground=NAVY).pack(
            anchor="w", pady=(0, 2))

    def body(self, parent, text):
        ttk.Label(parent, text=text, wraplength=860, justify="left",
                  foreground="#444").pack(anchor="w", pady=(0, 10))

    def grid(self, parent):
        f = ttk.Frame(parent)
        f.pack(fill="x")
        f.columnconfigure(1, weight=1)
        return f

    def field(self, parent, r, label, var, show=None, button=None, cmd=None, hint=None,
              key=None):
        ttk.Label(parent, text=label).grid(row=r * 2, column=0, sticky="w", pady=4)
        e = ttk.Entry(parent, textvariable=var, show=show)
        e.grid(row=r * 2, column=1, sticky="we", pady=4, padx=6)
        if key:
            self.fields[key] = e
        if button:
            ttk.Button(parent, text=button, command=cmd).grid(row=r * 2, column=2, padx=4)
        if hint and not button:               # beside the box: a line of its own costs height
            ttk.Label(parent, text=hint, foreground="#666").grid(
                row=r * 2, column=2, sticky="w", padx=(4, 0))
        elif hint:
            ttk.Label(parent, text=hint, foreground="#666").grid(
                row=r * 2 + 1, column=1, columnspan=2, sticky="w", pady=(0, 4))
        return e

    def button(self, parent, key, text, cmd, step=None, side="left"):
        """A button of the window. One that is a task of its tab sits in a coloured edge:
        yellow while the task is to do, green once done (see refresh_flow)."""
        holder = parent
        if key == "open" or any(key in keys for keys in guide_mod.REQUIRED.values()):
            holder = tk.Frame(parent, bg=TODO, padx=3, pady=3)
            holder.pack(side=side, padx=(0, 8), pady=4)
            self.halos[key] = holder
        b = ttk.Button(holder, text=text, command=cmd)
        if holder is parent:
            b.pack(side=side, padx=(0, 8), pady=6)
        else:
            b.pack()
        self.buttons[key] = (b, step)
        return b

    def strip(self, parent, tab):
        """The place under a tab's buttons that says what is still to do on the tab, or that
        its tasks are complete, with the Next button (filled in by refresh_flow)."""
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=(6, 4))
        self.strips[tab] = f
        return f

    def say(self, text):
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")

    def copy_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log.get("1.0", "end"))
        self.state_lbl.config(text="The log was copied.")

    def show_about(self):
        import version as version_mod
        text = version_mod.about_text()
        messagebox.showinfo(f"About {version_mod.APP_NAME}", text)
        return text

    # ------------------------------------------------------------------ the guide
    def progress(self):
        """(session steps done, the step due next), for marking the guide's steps."""
        if self.run is None:
            return set(), "create"
        done = {h["step"] for h in self.run.s.meta.get("history", [])}
        return done, self.run.next_step()[0]

    def widget_for(self, key):
        if key in self.buttons:
            return self.buttons[key][0]
        return self.fields.get(key)

    def goto(self, tab):
        """Go to a tab and start its guide."""
        self.nb.select(self.tabs[tab])
        self.guides[tab].start()

    def tab_changed(self, _event=None):
        key = self.current_tab()
        if key and self.guide_each.get() and not self.guides[key].running:
            self.guides[key].start()

    def current_tab(self):
        selected = self.nb.select()
        return next((k for k, f in self.tabs.items() if str(f) == selected), None)

    def guide_switched(self):
        on = self.guide_each.get()
        config.save(guide="on" if on else "off")
        key = self.current_tab()
        if on and key:
            self.guides[key].start()

    def show_quick_guide(self):
        """Write the one-page Quick Guide beside this program's settings, and open it."""
        path = os.path.join(config.app_dir(), "Quick Guide.html")
        os.makedirs(config.app_dir(), exist_ok=True)
        guide_mod.write_quick_guide(path)
        self._open(path)
        return path

    # ------------------------------------------------------------------- tabs
    def build_start(self):
        t = self.tabs["start"]
        self.head(t, "Who is running this vote")
        self.body(t, "Your name goes on every entry in the record. Qualtrics will show the "
                     "service account as the actor on everything it does, so this is the only "
                     "place the person actually running the vote is written down. It is asked "
                     "each time rather than assumed.")
        g = self.grid(t)
        self.field(g, 0, "Your name", self.operator,
                   hint="normally the department's administrative assistant", key="operator")
        self.field(g, 1, "Qualtrics client id", self.client_id, key="client_id")
        self.field(g, 2, "Qualtrics client secret", self.secret, show="•",
                   hint="held in this window only, never written to disk", key="secret")
        self.field(g, 3, "Data centre", self.datacenter, hint="pdx1 for Ohio State",
                   key="datacenter")

        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "check", "Check the connection", self.do_check)
        self.button(bar, "new", "Begin a new vote…", self.do_new)
        self.button(bar, "open", "Open a vote already under way…", self.do_open)
        self.strip(t, "start")

    def build_build(self):
        t = self.tabs["build"]
        self.head(t, "Build the ballot")
        self.body(t, "This creates the survey in Qualtrics with a Yes/No/Abstain question for "
                     "each candidate and one ranking question, then applies the security "
                     "settings: invitation only, one vote per person, anonymous, and hidden "
                     "from search engines. The check afterwards reads the survey back out of "
                     "Qualtrics and confirms each of those, one at a time. Nothing is sent to "
                     "any voter until that check passes.")
        self.cand_lbl = ttk.Label(t, text="", foreground=NAVY, wraplength=860,
                                  justify="left")
        self.cand_lbl.pack(anchor="w", pady=(0, 8))
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "build", "Create the ballot in Qualtrics", self.do_build, "build")
        self.button(bar, "preflight", "Check the ballot", self.do_preflight, "preflight")
        self.strip(t, "build")
        self.checks = tk.Text(t, height=6, wrap="word", font=MONO)
        self.checks.pack(fill="both", expand=True, pady=(10, 0))

    def build_voters(self):
        t = self.tabs["voters"]
        self.head(t, "The eligible voters")
        self.body(t, "An Excel workbook (.xlsx) or a CSV file with one row per eligible faculty "
                     "member and a column of email addresses; or, for a short list, type the "
                     "addresses in. Columns for first and last name are used if they are "
                     "there. Any row without a usable address is reported rather than quietly "
                     "dropped. The list is loaded into a contact list of its own, used for "
                     "this vote only.")
        g = self.grid(t)
        self.field(g, 0, "Voter list", self.voters_path, button="Choose…", cmd=self.pick_voters,
                   key="voters_path")
        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(8, 0))
        self.button(bar, "typevoters", "Type the addresses instead…", self.do_type_voters)
        self.button(bar, "preview", "Look at the file first", self.do_preview)
        self.button(bar, "loadvoters", "Load them into Qualtrics", self.do_load_voters,
                    "load_voters")
        self.strip(t, "voters")

    def build_run(self):
        t = self.tabs["run"]
        self.head(t, "Run the vote")
        self.body(t, "Opening the ballot makes it live. Each voter is then emailed a link of "
                     "their own, which works once. While the vote is running you can refresh "
                     "the count at any time; every refresh is written to the record, so the "
                     "file shows what was known when.")
        g = self.grid(t)
        self.field(g, 0, "Invitation subject", self.subject, key="subject")
        self.field(g, 1, "From name", self.from_name, key="from_name")
        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(8, 0))
        self.button(bar, "open_ballot", "Open the ballot", self.do_open_ballot, "open")
        self.button(bar, "invite", "Send the invitations", self.do_invite, "invite")
        self.button(bar, "progress", "Refresh the count", self.do_progress)
        self.button(bar, "close", "Close the ballot", self.do_close, "close")
        self.strip(t, "run")
        self.count_lbl = ttk.Label(t, text="", font=("", 20, "bold"), foreground=NAVY)
        self.count_lbl.pack(anchor="w", pady=(16, 2))
        self.quorum_lbl = ttk.Label(t, text="", foreground="#444")
        self.quorum_lbl.pack(anchor="w")

    def build_result(self):
        t = self.tabs["result"]
        self.head(t, "The result")
        self.body(t, "The ballots are downloaded once and then left alone. The times they were "
                     "cast are taken out, so nothing kept here can be matched to a voter; the "
                     "file is made read-only and its fingerprint recorded, so anyone can "
                     "confirm later that what was counted is what was stored. Counting applies "
                     "the rule the faculty adopted and writes the result out in full.")
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "download", "Download the ballots", self.do_download, "download")
        self.button(bar, "checkdata", "Look them over", self.do_check_data)
        self.button(bar, "count", "Count them", self.do_count, "count")
        self.button(bar, "openreport", "Open the written result", self.do_open_result)
        self.strip(t, "result")
        self.result_txt = tk.Text(t, height=6, wrap="word", font=MONO)
        self.result_txt.pack(fill="both", expand=True, pady=(10, 0))

    def build_revote(self):
        t = self.tabs["revote"]
        self.head(t, "Revote")
        self.body(t, "Only needed when two or more candidates finish level on all three "
                     "tests — head-to-head wins, then total head-to-head votes, then Yes "
                     "votes. The revote is a fresh ballot between just those candidates, "
                     "recorded inside this vote's own folder, and it runs through the same "
                     "steps from the beginning.")
        self.revote_lbl = ttk.Label(t, text="", wraplength=860, justify="left",
                                    foreground=NAVY)
        self.revote_lbl.pack(anchor="w", pady=(0, 10))
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "revote", "Start the revote", self.do_revote, "revote")
        self.strip(t, "revote")

    def build_record(self):
        t = self.tabs["rec"]
        self.head(t, "The record")
        self.body(t, "Sealing first deletes the vote from Qualtrics: the ballot (the survey, "
                     "with its responses and invitation records) and the voter list. The "
                     "ballots are kept here, in this vote's folder. It then writes a list of "
                     "every file with its fingerprint, and checks the whole record: that "
                     "nothing has been altered since it was written, that the steps were taken "
                     "in a legal order, that the ballots are untouched, and — the one that "
                     "matters — that counting them again from scratch gives the result that "
                     "was reported.")
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "archive", "Seal and verify the record", self.do_archive, "archive")
        self.button(bar, "openaudit", "Open the audit report", self.do_open_audit)
        self.button(bar, "openfolder", "Show the folder", self.do_open_folder)
        self.strip(t, "rec")
        self.rec_txt = tk.Text(t, height=6, wrap="word", font=MONO)
        self.rec_txt.pack(fill="both", expand=True, pady=(10, 0))

    # -------------------------------------------------------------- the engine
    def refresh(self):
        """Light up exactly the buttons the procedure allows next, and say what that is."""
        r = self.run
        for key, (btn, step) in self.buttons.items():
            if step is None:
                on = r is not None or key in ("check", "new", "open")
            elif r is None:
                on = False
            else:
                on = r.can(step)[0]
            btn.state(["!disabled"] if (on and not self.busy) else ["disabled"])
        self.refresh_flow()
        if r is None:
            self.title_lbl.config(text="No vote open")
            self.next_lbl.config(text="Begin a new vote, or open one already under way.")
            self.refresh_guides()
            return
        m = r.s.meta
        self.title_lbl.config(text=f"{m['title']}  —  {', '.join(m['candidates'])}")
        step, what = r.next_step()
        where = f"Where this has got to: {m['state']}."
        tab = guide_mod.tab_for(step)
        on = f", on the {guide_mod.BY_TAB[tab].name} tab" if tab else ""
        self.next_lbl.config(
            text=f"{where}   Next: {what}{on}." if step else f"{where}   {what}")
        self.refresh_guides()
        self.cand_lbl.config(
            text="Candidates: " + ", ".join(m["candidates"]) +
                 f"\nEligible to vote: {m['eligible']}    Quorum: {m['quorum']}" +
                 (f"\nSurvey: {m['survey_id']}" if m.get("survey_id") else ""))
        if not self.subject.get():
            self.subject.set(f"Faculty vote: {m['title']}")
        res = m.get("result") or {}
        if res.get("tied"):
            self.revote_lbl.config(
                text="A revote is required between " + " and ".join(res["tied"][0]) +
                     ". They are level on all three tests.")
        elif res:
            self.revote_lbl.config(text="No revote is needed for this vote.")
        else:
            self.revote_lbl.config(text="")

    def flow_facts(self):
        """What guide.py needs to know to say where each tab stands."""
        m = self.run.s.meta if self.run else {}
        return {"vote_open": self.run is not None, "connected": self.connected,
                "done": self.progress()[0], "result": m.get("result"),
                "revotes": m.get("revotes") or []}

    def refresh_flow(self):
        """Colour each task's button (yellow to do, green done), and under each tab's buttons
        say what is still to do, or that the tab's tasks are complete with a Next button."""
        facts = self.flow_facts()
        colour = {"todo": TODO, "done": DONE, "idle": IDLE}
        for key, halo in self.halos.items():
            halo.config(bg=colour[guide_mod.button_state(key, **facts)])
        self.next_btns = {}
        for tab, frame in self.strips.items():
            for w in frame.winfo_children():
                w.destroy()
            st = guide_mod.tab_status(tab, **facts)
            bg = colour[st["state"]]
            box = tk.Frame(frame, bg=bg, padx=10, pady=6)
            box.pack(fill="x")
            text = ("✓  " if st["state"] == "done" else "") + st["text"]
            if st["todo"]:
                text += "   " + "   ·   ".join(
                    guide_mod.TASK_NAME.get(k) or self.buttons[k][0].cget("text").rstrip("…")
                    for k in st["todo"])
            tk.Label(box, text=text, bg=bg, fg="#222222", font=("", 13, "bold"), anchor="w",
                     justify="left", wraplength=600 if st["next"] else 860).pack(side="left")
            if st["next"]:
                name = guide_mod.BY_TAB[st["next"]].name
                b = tk.Label(box, text=f"Next: the {name} tab  ▸", bg="#1b6e3c", fg="white",
                             font=("", 14, "bold"), padx=18, pady=7, cursor="hand2",
                             takefocus=1)
                b.pack(side="right")
                for event in ("<Button-1>", "<Return>", "<space>"):
                    b.bind(event, lambda _e, t=st["next"]: self.go_to_tab(t))
                self.next_btns[tab] = b

    def go_to_tab(self, tab):
        """Show a tab (its guide opens if the guide is set to start on each tab)."""
        self.nb.select(self.tabs[tab])

    def refresh_guides(self):
        """Redraw any guide that is open, so its 'done' and 'do this now' marks stay true."""
        for g in self.guides.values():
            if g.running:
                g.render(focus=False)

    def work(self, label, fn, then=None, needs_run=True):
        """Do something slow on a background thread, then come back to the window."""
        if self.busy:
            messagebox.showinfo(APP, "Something is still running — wait for it to finish.")
            return
        if needs_run and self.run is None:
            messagebox.showinfo(APP, "Open or begin a vote first, on the Start tab.")
            return
        self.busy = True
        self.refresh()
        self.step_name = label
        self.state_lbl.config(text=f"{label}: working…")
        self.say(f"\n— {label}")

        def worker():
            try:
                self.q.put((None, then, fn()))
            except (StepError, QualtricsError) as e:
                self.q.put((str(e), None, None))
            except Exception:
                self.q.put((traceback.format_exc(), None, None))
        threading.Thread(target=worker, daemon=True).start()

    def drain(self):
        try:
            while True:
                err, then, out = self.q.get_nowait()
                self.busy = False
                if err:
                    self.say("PROBLEM — " + err.rstrip())
                    self.state_lbl.config(
                        text=f"{self.step_name}: stopped. The reason is below.")
                    messagebox.showerror(APP, err[:1500])
                else:
                    self.state_lbl.config(text=f"{self.step_name}: finished.")
                    if then:
                        try:
                            then(out)
                        except Exception:
                            self.say(traceback.format_exc())
                self.refresh()
        except queue.Empty:
            pass
        self.root.after(120, self.drain)

    # ------------------------------------------------------------------ actions
    def pick_voters(self):
        f = filedialog.askopenfilename(
            title="The list of eligible voters",
            initialdir=(self.run.folder if self.run else self.records.get()),
            filetypes=[("Excel workbook or CSV", ("*.xlsx", "*.csv")),
                       ("All files", "*.*")])
        if f:
            self.voters_path.set(f)

    def credentials_ok(self):
        if not self.client_id.get().strip() or not self.secret.get().strip():
            messagebox.showinfo(APP, "Enter the Qualtrics client id and client secret on the "
                                     "Start tab first.")
            return False
        return True

    def do_check(self):
        if not self.credentials_ok():
            return
        from qualtrics import Qualtrics
        q = Qualtrics(self.client_id.get(), self.secret.get(), self.datacenter.get())

        def go():
            return q.check_access()

        def then(who):
            self.connected = True
            config.save(datacenter=self.datacenter.get().strip())
            self.say(f"Connected as {who['user']} ({who['email']}) in {who['datacenter']}.")
            self.say("Credentials are good. You can begin a vote.")
        self.work("Checking the connection", go, then, needs_run=False)

    def do_new(self):
        if not self.operator.get().strip():
            messagebox.showinfo(APP, "Enter your name on the Start tab first.")
            return
        if not self.credentials_ok():
            return
        dlg = NewVoteDialog(self.root, self.records.get(), guide=self.guide_each.get())
        self.root.wait_window(dlg.top)
        if not dlg.result:
            return
        title, names, eligible, folder = dlg.result
        try:
            os.makedirs(folder, exist_ok=True)
            run = VoteRun.start(None, title, names, eligible,
                                self.operator.get(), self.client_id.get(),
                                self.secret.get(), self.datacenter.get().strip() or "pdx1",
                                folder=folder)
        except (StepError, OSError) as e:
            messagebox.showerror(APP, str(e))
            return
        self.run = run
        self.records.set(os.path.dirname(folder.rstrip(os.sep)) or folder)
        config.save(sessions_root=self.records.get(),
                    datacenter=self.datacenter.get().strip())
        self.subject.set(f"Faculty vote: {title}")
        self.say(f"Started: {run.s.meta['session_id']}")
        self.say(f"Its folder is {run.folder}")
        self.nb.select(self.tabs["build"])
        self.refresh()

    def do_open(self):
        if not self.operator.get().strip():
            messagebox.showinfo(APP, "Enter your name on the Start tab first.")
            return
        d = filedialog.askdirectory(title="Choose the folder of the vote",
                                    initialdir=self.records.get())
        if not d:
            return
        try:
            self.run = VoteRun.resume(d, self.operator.get(), self.client_id.get(),
                                      self.secret.get())
        except StepError as e:
            messagebox.showerror(APP, str(e))
            return
        self.say(f"Opened: {self.run.s.meta['session_id']}  ({self.run.state})")
        self.say(self.run.summary())
        self.nb.select(self.tabs["build"])
        self.refresh()

    def do_build(self):
        def then(sid):
            self.say(f"The ballot is built: {sid}")
            self.say("Now check it — nothing goes to any voter until that check passes.")
            self.nb.select(self.tabs["build"])
        self.work("Building the ballot", self.run.build, then)

    def do_preflight(self):
        def then(out):
            passed, checks = out
            self.checks.delete("1.0", "end")
            for c in checks:
                mark = "  ok    " if c["ok"] else "  FAILED "
                self.checks.insert("end", mark + c["check"] +
                                   ("" if c["ok"] else f"   ({c['detail']})") + "\n")
            n = sum(1 for c in checks if c["ok"])
            self.checks.insert("end", f"\n{n} of {len(checks)} checks passed.\n")
            if passed:
                self.say(f"All {len(checks)} checks passed. The ballot is fit to use.")
            else:
                self.say("The ballot is NOT fit to use. The failures are listed on the Build "
                         "tab. Wait a minute and check again. If it still fails, this ballot "
                         "cannot be used: copy this log to whoever looks after the program, "
                         "and begin the vote again in a new folder.")
        self.work("Checking the ballot", self.run.preflight, then)

    def do_type_voters(self):
        """Type or paste the voters' addresses, instead of choosing a file."""
        if self.run is None:
            messagebox.showinfo(APP, "Open or begin a vote first, on the Start tab.")
            return
        dlg = TypeVotersDialog(self.root, self.typed_voters)
        self.root.wait_window(dlg.top)
        if dlg.result:
            people, self.typed_voters = dlg.result
            self.use_typed_voters(people)

    def use_typed_voters(self, people):
        """Keep the typed list as a file in the vote's folder and make it the voter list, so
        the two buttons that follow treat it exactly as a file that was chosen."""
        path = self.run.save_typed_voters(people)
        self.voters_path.set(path)
        self.say(f"{len(people)} voter(s) typed in, and saved as {os.path.basename(path)} in "
                 f"this vote's folder. Look at the file first, then load them.")
        return path

    def do_preview(self):
        p = self.voters_path.get().strip()
        if not p or not os.path.exists(p):
            messagebox.showinfo(APP, "Choose the voter list first.")
            return
        people, problems = votecontrol.read_voters(p)
        self.say(f"{len(people)} voter(s) found in {os.path.basename(p)}.")
        for m in problems:
            self.say("  " + m)
        if people:
            self.say("  first few: " + ", ".join(x["email"] for x in people[:4]))

    def do_load_voters(self):
        p = self.voters_path.get().strip()
        if not p:
            messagebox.showinfo(APP, "Choose the voter list first.")
            return

        def then(out):
            added, problems = out
            self.say(f"{added} voter(s) loaded into Qualtrics.")
            for m in problems:
                self.say("  " + m)
            if added != self.run.s.meta["eligible"]:
                self.say(f"NOTE: {added} loaded, but {self.run.s.meta['eligible']} were "
                         f"recorded as eligible for this vote. Check that before inviting.")
        self.work("Loading the voters", lambda: self.run.load_voters(p), then)

    def do_open_ballot(self):
        self.work("Opening the ballot", self.run.open_ballot,
                  lambda _: self.say("The ballot is open."))

    def do_invite(self):
        n = self.run.s.meta.get("voters_loaded", 0)
        if not messagebox.askyesno(
                APP, f"Send the ballot to {n} voter(s) now?\n\n"
                     f"Each gets a link that works once. This cannot be undone."):
            self.run.s.log.confirm(f"Send the ballot to {n} voters now?", "no")
            self.say("Not sent.")
            return

        # Read the boxes here, on the main thread. A tkinter variable touched from a worker
        # thread raises "main thread is not in main loop", so every value a background step
        # needs is captured before the thread starts.
        subject = self.subject.get().strip() or None
        from_name = self.from_name.get().strip() or "Department of Sociology"

        def go():
            return self.run.invite(subject=subject, from_name=from_name, confirmed_by="yes")

        def then(did):
            self.say(f"Invitations sent to {n} voter(s). Distribution {did}.")
            self.say("Refresh the count to watch them come in.")
        self.work("Sending the invitations", go, then)

    def do_progress(self):
        def then(c):
            self.count_lbl.config(text=f"{c['finished']} of {c['eligible']} have voted")
            test = (f"    {c['test']} test response(s) in Qualtrics, not counted."
                    if c.get("test") else "")
            self.quorum_lbl.config(
                text=(f"Quorum is {c['quorum']} — "
                      + ("met." if c["quorum_met"] else "NOT met yet.") + test))
            self.say(f"{c['finished']} voted." + test)
        self.work("Checking how the vote is going", self.run.progress, then)

    def do_close(self):
        if not messagebox.askyesno(APP, "Close the ballot to new votes?\n\n"
                                        "Anyone who has not voted will no longer be able to."):
            return

        def then(c):
            self.say(f"The ballot is closed. {c['finished']} ballot(s) were received.")
            if c["finished"] < self.run.s.meta["quorum"]:
                self.say(f"WARNING: that is below the quorum of "
                         f"{self.run.s.meta['quorum']}. The vote cannot decide anything.")
        self.work("Closing the ballot", self.run.close_ballot, then)

    def do_download(self):
        def then(out):
            path, n = out
            self.say(f"Downloaded {n:,} bytes to {os.path.basename(path)}.")
            self.say("That file is now read-only, without the times the ballots were cast, "
                     "and its fingerprint is in the record.")
        self.work("Downloading the ballots", self.run.download, then)

    def do_check_data(self):
        def then(checks):
            for level, msg in checks:
                self.say(f"  {level}: {msg}")
        self.work("Looking over the ballots", self.run.check_data, then)

    def do_count(self):
        def then(out):
            a, status = out
            self.result_txt.delete("1.0", "end")
            self.result_txt.insert("end", open(self.run.s.path("result.txt"),
                                               encoding="utf-8").read())
            self.say(status)
            if self.run.needs_revote():
                self.say("A revote is needed. Go to the Revote tab.")
                self.nb.select(self.tabs["revote"])
            else:
                self.say("Seal the record on the Record tab when you are finished.")
        self.work("Counting the ballots", self.run.count, then)

    def do_open_result(self):
        self._open(self.run.s.path("result.html") if self.run else None)

    def do_revote(self):
        tied = (self.run.s.meta.get("result") or {}).get("tied") or [[]]
        if not messagebox.askyesno(APP, "Start a revote between "
                                        + " and ".join(tied[0]) + "?"):
            return

        def then(child):
            self.run = child
            self.say(f"The revote is open: {child.s.meta['session_id']}")
            self.say("It runs through the same steps from the beginning. Go to the Build tab.")
            self.nb.select(self.tabs["build"])
        self.work("Starting the revote", self.run.start_revote, then)

    def do_archive(self):
        if not messagebox.askyesno(
                APP, "Seal the record?\n\nThis deletes the ballot and the voter list from "
                     "Qualtrics, for good. The ballots are kept here, in this vote's folder, "
                     "and the result is final."):
            return

        def then(out):
            self.rec_txt.delete("1.0", "end")
            if out["verified"]:
                self.rec_txt.insert("end",
                                    "VERIFIED\n\nThe record has not been altered since it was "
                                    "written, and counting the stored ballots again gives the "
                                    "result that was reported.\n\n")
            else:
                self.rec_txt.insert("end", "VERIFICATION FAILED\n\n")
                for _, c, d in out["failures"]:
                    self.rec_txt.insert("end", f"  {c}: {d}\n")
                self.rec_txt.insert("end", "\nDo not rely on this record until each failure "
                                           "is explained.\n\n")
            self.rec_txt.insert("end", f"{out['sessions']} session(s) checked.\n"
                                       f"{len(out['manifest']['files'])} files sealed.\n\n")
            if out.get("deleted"):
                self.rec_txt.insert("end", "Deleted from Qualtrics:\n" + "".join(
                    f"  {d}\n" for d in out["deleted"]) + "\n")
            self.rec_txt.insert("end", f"Folder: {self.run.folder}\n")
            self.say("Sealed and verified." if out["verified"]
                     else "SEALED, BUT VERIFICATION FAILED — see the Record tab.")
        self.work("Sealing and verifying the record", self.run.archive, then)

    def do_open_audit(self):
        self._open(os.path.join(self.run.folder, "audit_report.html") if self.run else None)

    def do_open_folder(self):
        if self.run:
            self._open(self.run.folder)

    def _open(self, path):
        if not path or not os.path.exists(path):
            messagebox.showinfo(APP, "That has not been made yet.")
            return
        if sys.platform == "darwin":
            os.system(f'open "{path}"')
        elif os.name == "nt":
            os.startfile(path)                                  # noqa: S606
        else:
            webbrowser.open("file://" + path)


class GuidePanel:
    """A tab's guide, at the top of the tab.

    Idle, it is one button: "Guide me through this tab". Running, it shows one step at a time
    (what to prepare before the tab, then what to do on it) with Back, Next and Leave, each
    step marked done or "do this now" from the vote's own record, and the button or box it
    is about given the keyboard focus. Its last step offers the tab where the vote goes next.
    The words are in guide.py.
    """
    BG, EDGE, INK = "#e9f5ec", "#9cc9a4", "#222222"

    def __init__(self, app, parent, key):
        self.app, self.key = app, key
        self.g = guide_mod.BY_TAB[key]
        self.i = -1
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill="x", pady=(0, 8))
        self.title_lbl = None
        self.render()

    @property
    def running(self):
        return self.i >= 0

    def start(self):
        done, nxt = self.app.progress()
        self.i = guide_mod.first_step(self.g, done, nxt)
        self.render()

    def leave(self):
        self.i = -1
        self.render()

    def back(self):
        if self.i > 0:
            self.i -= 1
            self.render()

    def next(self):
        if self.i + 1 < len(self.g.steps):
            self.i += 1
            self.render()
        else:
            self.leave()

    def label(self, parent, text, **kw):
        kw.setdefault("fg", self.INK)
        lbl = tk.Label(parent, text=text, bg=self.BG, justify="left", anchor="w", **kw)
        lbl.pack(anchor="w", fill="x")
        return lbl

    def render(self, focus=True):
        for w in self.frame.winfo_children():
            w.destroy()
        self.title_lbl = None
        if not self.running:
            ttk.Button(self.frame, text="▶  Guide me through this tab",
                       command=self.start).pack(anchor="e")
            return
        n, s = len(self.g.steps), self.g.steps[self.i]
        done, nxt = self.app.progress()
        mark = {"done": "   ✓ done", "next": "   ← do this now",
                "": ""}[guide_mod.status(s, done, nxt)]
        box = tk.Frame(self.frame, bg=self.BG, highlightbackground=self.EDGE,
                       highlightthickness=1, padx=12, pady=8)
        box.pack(fill="x")
        when = "before you use this tab" if s.before else "on this tab"
        top = tk.Frame(box, bg=self.BG)
        top.pack(fill="x")
        self.title_lbl = tk.Label(top, text=s.title + mark, bg=self.BG, fg=NAVY,
                                  font=("", 13, "bold"), anchor="w")
        self.title_lbl.pack(side="left")
        tk.Label(top, text=f"Guide: the {self.g.name} tab — step {self.i + 1} of {n}, {when}",
                 bg=self.BG, fg="#555555").pack(side="right")
        self.label(box, s.text, wraplength=820).pack_configure(pady=(2, 6))
        bar = tk.Frame(box, bg=self.BG)
        bar.pack(anchor="w", fill="x")
        self.back_btn = ttk.Button(bar, text="Back", command=self.back)
        self.back_btn.pack(side="left")
        if self.i == 0:
            self.back_btn.state(["disabled"])
        last = self.i + 1 == n
        self.next_btn = ttk.Button(bar, text="Finish" if last else "Next", command=self.next)
        self.next_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Leave the guide", command=self.leave).pack(side="left")
        where = guide_mod.tab_for(nxt)
        self.goto_btn = None
        if last and where and where != self.key:
            self.goto_btn = ttk.Button(
                bar, text=f"Go to the {guide_mod.BY_TAB[where].name} tab ▸",
                command=lambda: self.app.goto(where))
            self.goto_btn.pack(side="right")
        widget = self.app.widget_for(s.points_to) if s.points_to else None
        if focus and widget is not None and self.app.current_tab() == self.key:
            widget.focus_set()


class TypeVotersDialog:
    """A box to type or paste the voters' email addresses into, for a list too short to be
    worth a file. What the text means is decided by votecontrol.voters_from_text."""

    def __init__(self, parent, text=""):
        self.result = None
        self.top = tk.Toplevel(parent)
        self.top.title("Type the voters' addresses")
        self.top.transient(parent)
        self.top.grab_set()
        f = ttk.Frame(self.top, padding=16)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="The email addresses of the faculty who may vote, one per line.",
                  font=("", 13, "bold"), foreground=NAVY).pack(anchor="w")
        ttk.Label(f, text="A name may go with an address, as an email program writes it: "
                          "Ana Rivera <ana@osu.edu>. Addresses pasted from an email's To line "
                          "work too. Each voter once, and nobody else.",
                  foreground="#444", wraplength=520, justify="left").pack(anchor="w",
                                                                           pady=(2, 8))
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.text = tk.Text(box, width=64, height=14, wrap="none", font=MONO)
        sb = ttk.Scrollbar(box, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.text.insert("1.0", text)
        self.text.focus_set()
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="Cancel", command=self.top.destroy).pack(side="right", padx=4)
        ttk.Button(bar, text="Use these", command=self.ok).pack(side="right")

    def ok(self):
        text = self.text.get("1.0", "end").strip()
        people, problems = votecontrol.voters_from_text(text)
        shown = "\n".join(problems[:8]) + ("\n…" if len(problems) > 8 else "")
        if not people:
            messagebox.showinfo(APP, "There is no email address here yet. Type one address "
                                     "per line." + (f"\n\n{shown}" if problems else ""))
            return
        if problems and not messagebox.askyesno(
                APP, f"{len(people)} address(es) found.\n\n{len(problems)} line(s) could not "
                     f"be used:\n{shown}\n\nUse the {len(people)} anyway?"):
            return
        self.result = (people, text)
        self.top.destroy()


class NewVoteDialog:
    """The folder for this vote, its title, the candidates, and the size of the electorate."""

    def __init__(self, parent, suggest_parent="", guide=False):
        self.result = None
        self.suggest_parent = suggest_parent
        self.top = tk.Toplevel(parent)
        self.top.title("Begin a new vote")
        self.top.transient(parent)
        self.top.grab_set()
        self.guide_box = None
        if guide:                                     # what goes in each box (guide.py)
            bg = GuidePanel.BG
            self.guide_box = tk.Frame(self.top, bg=bg, highlightbackground=GuidePanel.EDGE,
                                      highlightthickness=1, padx=12, pady=8)
            self.guide_box.pack(fill="x", padx=16, pady=(16, 0))
            tk.Label(self.guide_box, text="Guide: what goes in each box", bg=bg, fg=NAVY,
                     font=("", 13, "bold"), anchor="w").pack(anchor="w", fill="x")
            for s in guide_mod.NEW_VOTE:
                tk.Label(self.guide_box, text=f"{s.title}: {s.text}", bg=bg,
                         fg=GuidePanel.INK, wraplength=560, justify="left",
                         anchor="w").pack(anchor="w", fill="x", pady=(2, 0))
        f = ttk.Frame(self.top, padding=16)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Folder for this vote").grid(row=0, column=0, sticky="w", pady=4)
        self.folder = tk.StringVar()
        fr = ttk.Frame(f)
        fr.grid(row=0, column=1, sticky="we", pady=4, padx=6)
        fr.columnconfigure(0, weight=1)
        ttk.Entry(fr, textvariable=self.folder).grid(row=0, column=0, sticky="we")
        ttk.Button(fr, text="Choose\u2026", command=self.pick).grid(row=0, column=1,
                                                                   padx=(6, 0))
        ttk.Label(f, text="Everything to do with this vote lives here \u2014 the voter list "
                          "going in, and the ballots, result and record coming out. Use a "
                          "new, empty folder for each vote.",
                  foreground="#666", wraplength=470, justify="left").grid(
            row=1, column=1, sticky="w", padx=6, pady=(0, 10))

        ttk.Label(f, text="What is this vote called?").grid(row=2, column=0, sticky="w",
                                                            pady=4)
        self.title = tk.StringVar(value="Sociology faculty search")
        ttk.Entry(f, textvariable=self.title, width=42).grid(row=2, column=1, sticky="we",
                                                             pady=4, padx=6)

        ttk.Label(f, text="Candidates, one per line:").grid(row=3, column=0, sticky="nw",
                                                            pady=(10, 4))
        self.cands = []
        box = ttk.Frame(f)
        box.grid(row=3, column=1, sticky="we", pady=(10, 4), padx=6)
        for i in range(MAXC):
            v = tk.StringVar()
            ttk.Entry(box, textvariable=v, width=40).pack(fill="x", pady=2)
            self.cands.append(v)

        ttk.Label(f, text="How many faculty may vote?").grid(row=4, column=0, sticky="w",
                                                             pady=4)
        self.eligible = tk.StringVar(value="25")
        ttk.Entry(f, textvariable=self.eligible, width=8).grid(row=4, column=1, sticky="w",
                                                               pady=4, padx=6)
        ttk.Label(f, text="The quorum is worked out from this and is shown on the Build tab.",
                  foreground="#666", wraplength=440,
                  justify="left").grid(row=5, column=1, sticky="w", padx=6)

        bar = ttk.Frame(f)
        bar.grid(row=6, column=0, columnspan=2, sticky="e", pady=(16, 0))
        ttk.Button(bar, text="Cancel", command=self.top.destroy).pack(side="right", padx=4)
        ttk.Button(bar, text="Begin", command=self.ok).pack(side="right")

    def pick(self):
        d = filedialog.askdirectory(
            title="Choose an empty folder for this vote",
            initialdir=self.folder.get() or self.suggest_parent or os.path.expanduser("~"),
            mustexist=False)
        if d:
            self.folder.set(d)

    def ok(self):
        folder = self.folder.get().strip()
        if not folder:
            messagebox.showinfo(APP, "Choose a folder for this vote first. Everything to do "
                                     "with it is kept there.")
            return
        folder = os.path.abspath(os.path.expanduser(folder))
        if os.path.exists(os.path.join(folder, "session.json")):
            messagebox.showinfo(APP, "That folder already holds a vote.\n\nA vote's folder is "
                                     "never reused. Choose a new, empty one — or use "
                                     "'Open a vote already under way' instead.")
            return
        names = [v.get().strip() for v in self.cands if v.get().strip()]
        if len(names) < 2:
            messagebox.showinfo(APP, "A ballot needs at least two candidates.")
            return
        if len(set(n.lower() for n in names)) != len(names):
            messagebox.showinfo(APP, "Two candidates have the same name.")
            return
        try:
            n = int(self.eligible.get())
            if n < 2:
                raise ValueError
        except ValueError:
            messagebox.showinfo(APP, "How many faculty may vote? Enter a whole number.")
            return
        self.result = (self.title.get().strip() or "Faculty vote", names, n, folder)
        self.top.destroy()


def self_test(report_path=None):
    """Prove the frozen program actually works, without opening a window.

    The build runs this inside the finished .app or .exe. It is the check that catches what
    freezing breaks: a module PyInstaller failed to collect, a data path that only existed in
    the source tree, a Python that cannot open a window at all. Counting a known ballot and
    comparing the answer is the part that would catch a broken tally.
    """
    import json
    import tempfile
    import version as version_mod

    results, ok = [], True

    def step(label, fn):
        nonlocal ok
        try:
            detail = fn()
            results.append({"check": label, "ok": True, "detail": str(detail or "")})
        except Exception as e:
            ok = False
            results.append({"check": label, "ok": False,
                            "detail": f"{type(e).__name__}: {e}"})

    step("every module loads", lambda: ", ".join(
        m.__name__ for m in (config, session_mod, votecontrol)))
    step("the window toolkit is present", lambda: f"tkinter {tk.TkVersion}")

    def count_a_known_ballot():
        import report as report_mod
        import tally as tally_mod
        rows = []
        for i in range(9):
            rows.append({"yes_Ana": "Yes", "yes_Ben": "Yes",
                         "rank_Ana": "1", "rank_Ben": "2"})
        for i in range(4):
            rows.append({"yes_Ana": "No", "yes_Ben": "Yes",
                         "rank_Ana": "2", "rank_Ben": "1"})
        a = tally_mod.analyze(["Ana", "Ben"], rows)
        if list(a["order"]) != ["Ana", "Ben"]:
            raise AssertionError(f"counted {a['order']}, expected ['Ana', 'Ben']")
        report_mod.status_line(a)
        return " > ".join(a["order"])
    step("a known ballot counts correctly", count_a_known_ballot)

    def write_and_verify_a_record():
        import audit
        with tempfile.TemporaryDirectory() as d:
            log = audit.AuditLog(os.path.join(d, "t.jsonl"), operator_name="self test")
            log.action("self test", note="no vote involved")
            good, msgs, n = audit.verify_chain(log.path)
            if not good:
                raise AssertionError(msgs[0])
            return f"{n} entries, chain intact"
    step("the audit trail writes and verifies", write_and_verify_a_record)

    def can_check_certificates():
        # 3.0.0's Mac builds had none, and refused every connection to Qualtrics.
        import qualtrics
        n = qualtrics.certificates_found()
        if not n:
            raise AssertionError("no trusted certificate authorities: every connection to "
                                 "Qualtrics would be refused")
        return f"{n} trusted certificate authorities"
    step("it can check Qualtrics' certificate", can_check_certificates)

    def the_guide_is_there():
        page = guide_mod.quick_guide_html()
        missing = [g.name for g in guide_mod.GUIDES if g.name not in page]
        if missing:
            raise AssertionError(f"the Quick Guide lacks {', '.join(missing)}")
        return f"{len(guide_mod.GUIDES)} tabs, {guide_mod.quick_guide_words()} words"
    step("the guide and the Quick Guide are there", the_guide_is_there)

    out = {"program": version_mod.APP_NAME, "version": version_mod.__version__,
           "python": sys.version.split()[0], "platform": sys.platform,
           "frozen": bool(getattr(sys, "frozen", False)),
           "passed": ok, "checks": results}
    text = json.dumps(out, indent=2)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0 if ok else 1


def main():
    # The build runs the finished program this way to prove it works before it is wrapped up.
    import textout
    textout.utf8()
    if "--self-test" in sys.argv:
        where = None
        if "--report" in sys.argv:
            where = sys.argv[sys.argv.index("--report") + 1]
        return self_test(where)
    if "--version" in sys.argv:
        import version as version_mod
        print(f"{version_mod.APP_NAME} {version_mod.__version__}")
        return 0

    root = tk.Tk()
    try:
        ttk.Style().theme_use("aqua" if sys.platform == "darwin" else "vista")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
