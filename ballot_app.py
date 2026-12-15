#!/usr/bin/env python3
"""
ballot_app.py — the whole faculty-candidate vote in one window.

Tabs follow the order of the vote, and a button is live only when the procedure allows its
step now. That is not politeness: the record is built so that a vote counted
before it closed, or invitations sent before the ballot was checked, cannot be written down,
because they cannot happen.

    1 Start     who is running this, the Qualtrics credentials, and which vote
    2 Build     create the ballot and check it against every requirement
    3 Voters    load the eligible faculty
    4 Run       open it, invite them, watch the count, close it
    5 Result    download the ballots, count them, read the result
    6 Revote    if two or more candidates are level, run the tie-break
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
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

import chairbox
import config
import guide as guide_mod
import keystore
import session as session_mod
import votecontrol
from qualtrics import QualtricsError
from session import StepError
from votecontrol import VoteRun

APP = "Faculty candidate vote"
#: Each state a vote can be in, as the window says it.
STATE_WORDS = {"created": "begun", "built": "ballot built", "preflighted": "ballot checked",
               "voters_loaded": "voters loaded", "open": "ballot open",
               "invited": "invitations sent", "closed": "ballot closed",
               "downloaded": "ballots downloaded", "counted": "counted", "archived": "sealed",
               "abandoned": "abandoned"}
MONO = ("Menlo", 11) if sys.platform == "darwin" else ("Consolas", 10)


def mono():
    """The font of every read-out (the log, the checks, the result, the record, the address
    box): a point smaller than the window's ordinary text, all the same."""
    return (MONO[0], max(font()[1] - 1, 9))
MAXC = 6
#: A task's button, by where its task stands, as (fill, edge, fill under the pointer): light
#: coral while it is still to do, light yellow once it is done (Sam, 14 December 2026).
TASK = {"todo": ("#f8c8ba", "#d88a74", "#f3b5a3"),
        "done": ("#fbefb0", "#cdb24c", "#f6e38c")}
#: The strip under each tab's buttons, as (fill, edge): the same colours, paler, while the
#: tab has tasks still to do and once they are done; grey when it has none at present.
STRIP = {"todo": ("#fdebe5", "#e3a593"), "done": ("#fdf8dc", "#d8c578"),
         "idle": ("#f2f2f2", "#cfcfcf")}
#: The ink on those colours: set by hand, so it reads in light and dark mode alike.
INK, GREYED = "#222222", "#8f8f8f"


def font(more=0, bold=False):
    """A font `more` points larger than the window's ordinary text, so every size keeps its
    proportion to that text on every system. Fixed sizes do not: the ordinary text is 13
    points in Tk 8.6 on a Mac (the released program), 10 in Tk 9 (which counts points
    differently: the same size on screen), and 9 on Windows.

    The scale: ordinary text and the strips +0; a guide's or dialog's titles +1, bold; the
    tabs' headings and the log's title +2, bold; the vote's title +4, bold; the count +7."""
    size = abs(tkfont.nametofont("TkDefaultFont").actual("size")) or 13
    return ("", size + more, "bold" if bold else "normal")


def notebook_inset(root):
    """How far inside a notebook's own edges the system draws its panel: (left, right).
    The theme's padding for a notebook: 18 each side on a Mac, none on Windows."""
    pad = ttk.Style(root).lookup("TNotebook", "padding")
    try:
        nums = [int(float(str(v))) for v in
                (pad if isinstance(pad, (tuple, list)) else str(pad).split())]
    except ValueError:
        nums = []
    if not nums:
        return 0, 0
    return nums[0], nums[2] if len(nums) >= 3 else nums[0]


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.run = None                       # the VoteRun, once a vote is open
        root.title(APP)
        root.minsize(940, 700)

        # No name is filled in: whoever runs the vote types their own, every time.
        self.operator = tk.StringVar(value="")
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
        self.kept = None                      # the keys kept in the system's store, if any
        self.keep_declined = None             # keys the operator chose not to keep
        self.step_name = ""                   # the step last started, for the line by the log
        self.strips, self.next_btns = {}, {}
        self.fields = {}
        self.guides = {}

        # banner --------------------------------------------------------------
        top = ttk.Frame(root, padding=(12, 10, 12, 0))
        top.pack(fill="x")
        self.title_lbl = ttk.Label(top, text="No vote open", font=font(4, bold=True))
        self.title_lbl.pack(anchor="w")
        self.next_lbl = ttk.Label(top, text="Start on the Start tab.",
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

        # The log: its title, a heading like the tabs' own, sits above its box at the box's
        # left edge (a frame's own title is small print, set in from the edge); then the box,
        # holding the line about the step now running and the read-out, with a little room
        # all round.
        logarea = ttk.Frame(root)
        self.log_title = ttk.Label(logarea, text="What is/has happened",
                                   font=font(2, bold=True))
        self.log_title.pack(anchor="w", pady=(0, 3))
        box = self.log_box = ttk.LabelFrame(logarea)
        box.pack(fill="both", expand=True)
        # The line about the step now running belongs with the log it describes, and names
        # its step: "Checking the ballot: finished." A bare "Done." in a corner of the window
        # read as "this tab is done".
        self.state_lbl = ttk.Label(box, text="No step is running.")
        self.state_lbl.pack(anchor="w", padx=6, pady=(4, 2))
        logbox = ttk.Frame(box)
        logbox.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        # The read-out has no focus ring, border or scroll bar (it scrolls with the trackpad
        # or mouse wheel, and always shows the newest line).
        self.log = tk.Text(logbox, height=6, wrap="word", font=mono(), borderwidth=0,
                           highlightthickness=0)
        self.log.pack(fill="both", expand=True)

        # The bottom bar, then the log, are given their room first, from the bottom up; the
        # tabs take what is left. On a short screen the tabs' text areas shrink, rather than
        # the buttons at the bottom falling off the window.
        # The log and the bar line up with the tabs' panel, which the system draws inside the
        # notebook's own edges (18 points in from each side on a Mac).
        left, right = notebook_inset(root)
        bar = ttk.Frame(root)
        bar.pack(side="bottom", fill="x", padx=(12 + left, 12 + right), pady=(0, 10))
        logarea.pack(side="bottom", fill="both", expand=True, padx=(12 + left, 12 + right),
                     pady=(8, 4))
        self.nb.pack_forget()
        self.nb.pack(fill="both", expand=True, padx=12)
        ttk.Button(bar, text="About", command=self.show_about).pack(side="right")
        ttk.Button(bar, text="Copy", command=self.copy_log).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text="Clear", command=lambda: self.log.delete("1.0", "end")).pack(
            side="right", padx=6)
        ttk.Button(bar, text="Quick guide", command=self.show_quick_guide).pack(
            side="right", padx=6)
        ttk.Checkbutton(bar, text="Show the guide", variable=self.guide_each,
                        command=self.guide_switched).pack(side="right", padx=12)

        self.load_kept_keys()
        for var in (self.client_id, self.secret):
            var.trace_add("write", lambda *_: self.show_key_status())
        self.show_key_status()
        if self.kept and (self.client_id.get(), self.secret.get()) == self.kept:
            self.say(f"The Qualtrics keys were filled in from {keystore.where()}. Enter your "
                     f"name on the Start tab, then either begin a new vote or open one "
                     f"already under way.")
        else:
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
        # Closing the window while a step is talking to Qualtrics could leave it half done.
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if sys.platform == "darwin":
            try:
                root.createcommand("tk::mac::Quit", self.on_close)
            except tk.TclError:
                pass
        root.after(120, self.drain)

    # ------------------------------------------------------------------ helpers
    def head(self, parent, text):
        ttk.Label(parent, text=text, font=font(2, bold=True)).pack(
            anchor="w", pady=(0, 2))

    def body(self, parent, text):
        ttk.Label(parent, text=text, wraplength=860, justify="left").pack(anchor="w", pady=(0, 10))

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
            ttk.Label(parent, text=hint).grid(
                row=r * 2, column=2, sticky="w", padx=(4, 0))
        elif hint:
            ttk.Label(parent, text=hint).grid(
                row=r * 2 + 1, column=1, columnspan=2, sticky="w", pady=(0, 4))
        return e

    def button(self, parent, key, text, cmd, step=None, side="left", number=None):
        """A button of the window. A tab's tasks are numbered, in the order they are done,
        and coloured by where they stand (TaskButton); its other buttons are plain."""
        b = TaskButton(parent, number, text, cmd) if number else \
            ttk.Button(parent, text=text, command=cmd)
        b.pack(side=side, padx=(0, 8) if side == "left" else (8, 0), pady=6)
        self.buttons[key] = (b, step)
        return b

    def strip(self, parent, tab):
        """The place under a tab's buttons that says what is still to do on the tab, or that
        its tasks are complete, with the Next button (filled in by refresh_flow)."""
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=(6, 4))
        self.strips[tab] = f
        return f

    def on_close(self):
        """Close the program, unless a step is running: then say so and stay open."""
        if self.busy:
            messagebox.showinfo(
                APP, f"{self.step_name or 'A step'} is still running, and closing now could "
                     "leave it half done. Wait for it to finish, then close the window. Most "
                     "steps take seconds; checking that the invitations were sent can take "
                     "several minutes.")
            return False
        self.root.destroy()
        return True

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
        """Show the guide on every tab, starting it on the tab in view, or hide it on every
        tab; and remember which."""
        on = self.guide_each.get()
        config.save(guide="on" if on else "off")
        for g in self.guides.values():
            g.show() if on else g.hide()
        key = self.current_tab()
        if on and key:
            self.guides[key].start()

    def hide_guide(self):
        """The guide's own Hide button: as unticking Show the guide."""
        self.guide_each.set(False)
        self.guide_switched()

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
        self.field(g, 0, "Your name", self.operator, key="operator")
        self.field(g, 1, "Qualtrics client id", self.client_id, key="client_id")
        self.field(g, 2, "Qualtrics client secret", self.secret, show="•", key="secret")
        self.key_note = ttk.Label(g, text="")
        self.key_note.grid(row=4, column=2, sticky="w", padx=(4, 0))
        self.forget_btn = ttk.Button(g, text="Forget them…", command=self.do_forget_keys)
        self.forget_btn.grid(row=4, column=3, sticky="w", padx=(6, 0))
        self.field(g, 3, "Data centre", self.datacenter, hint="pdx1 for Ohio State",
                   key="datacenter")

        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(10, 0))
        self.button(bar, "check", "Check the connection", self.do_check, number=1)
        self.button(bar, "new", "Begin a new vote…", self.do_new, number=2)
        self.button(bar, "open", "Open a vote already under way…", self.do_open)
        self.button(bar, "abandon", "Abandon this vote…", self.do_abandon, side="right")
        self.strip(t, "start")

    def build_build(self):
        t = self.tabs["build"]
        self.head(t, "Build the ballot")
        self.body(t, "This creates the survey in Qualtrics with a Yes/No/Abstain question for "
                     "each candidate and a ranking question for each place (1st choice, 2nd "
                     "choice, …), each on a page of its own that lists only the candidates "
                     "not yet ranked, then applies the security "
                     "settings: invitation only, one vote per person, anonymous, and hidden "
                     "from search engines. The check afterwards reads the survey back out of "
                     "Qualtrics and confirms each of those, one at a time. Nothing is sent to "
                     "any voter until that check passes.")
        self.cand_lbl = ttk.Label(t, text="", wraplength=860,
                                  justify="left")
        self.cand_lbl.pack(anchor="w", pady=(0, 8))
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "build", "Create the ballot in Qualtrics", self.do_build, "build",
                    number=1)
        self.button(bar, "preflight", "Check the ballot", self.do_preflight, "preflight",
                    number=2)
        self.strip(t, "build")
        self.checks = tk.Text(t, height=6, wrap="word", font=mono())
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
        self.field(g, 0, "Voter list", self.voters_path, key="voters_path")
        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(8, 0))
        self.button(bar, "choose", "Choose the voter list…", self.pick_voters, number=1)
        self.button(bar, "typevoters", "Type the addresses instead…", self.do_type_voters)
        self.button(bar, "preview", "Look at the file first", self.do_preview)
        self.button(bar, "loadvoters", "Load them into Qualtrics", self.do_load_voters,
                    "load_voters", number=2)
        self.strip(t, "voters")

    def build_run(self):
        t = self.tabs["run"]
        self.head(t, "Run the vote")
        self.body(t, "Opening the ballot makes it live, but nobody has a link until you send "
                     "the invitations: each voter is then emailed a link of their own, which "
                     "works once. Then check they were sent: the ballot can be closed only "
                     "once Qualtrics reports every invitation sent. While the vote "
                     "is running you can refresh the count at any time; every refresh is "
                     "written to the record, so the file shows what was known when.")
        g = self.grid(t)
        self.field(g, 0, "Invitation subject", self.subject, key="subject")
        self.field(g, 1, "From name", self.from_name, key="from_name")
        bar = ttk.Frame(t)
        bar.pack(fill="x", pady=(8, 0))
        self.button(bar, "open_ballot", "Open the ballot", self.do_open_ballot, "open",
                    number=1)
        self.button(bar, "invite", "Send the invitations", self.do_invite, "invite", number=2)
        self.button(bar, "checksent", "Check they were sent", self.do_check_sent,
                    "confirm_sent", number=3)
        self.button(bar, "close", "Close the ballot", self.do_close, "close", number=4)
        self.button(bar, "progress", "Refresh the count", self.do_progress)
        self.strip(t, "run")
        self.count_lbl = ttk.Label(t, text="", font=font(7, bold=True))
        self.count_lbl.pack(anchor="w", pady=(16, 2))
        self.quorum_lbl = ttk.Label(t, text="")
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
        self.button(bar, "download", "Download the ballots", self.do_download, "download",
                    number=1)
        self.button(bar, "count", "Count them", self.do_count, "count", number=2)
        self.button(bar, "checkdata", "Look them over", self.do_check_data)
        self.button(bar, "openreport", "Open the written result", self.do_open_result)
        self.strip(t, "result")
        self.result_txt = tk.Text(t, height=6, wrap="word", font=mono())
        self.result_txt.pack(fill="both", expand=True, pady=(10, 0))

    def build_revote(self):
        t = self.tabs["revote"]
        self.head(t, "Revote")
        self.body(t, "Only needed when two or more candidates finish level on all three "
                     "tests — head-to-head wins, then total head-to-head votes, then Yes "
                     "votes — wherever in the order they sit. The revote is a fresh ballot "
                     "between just those candidates, asking for the ranking only; it is "
                     "recorded inside this vote's own folder, and runs through the same "
                     "steps from the beginning. Candidates a revote still leaves level are "
                     "placed by the chair, whose decision and written reasons are recorded "
                     "here.")
        self.revote_lbl = ttk.Label(t, text="", wraplength=860, justify="left")
        self.revote_lbl.pack(anchor="w", pady=(0, 10))
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "revote", "Start the revote", self.do_revote, "revote", number=1)
        self.button(bar, "chair", "Record the chair's decision…", self.do_chair, number=2)
        self.strip(t, "revote")

    def build_record(self):
        t = self.tabs["rec"]
        self.head(t, "The record")
        self.body(t, "Sealing first checks the record in this folder: that nothing has been "
                     "altered since it was written, that the steps were taken in a legal "
                     "order, that the ballots are untouched, and — the one that matters — "
                     "that counting them again from scratch gives the result that was "
                     "reported. Only if it verifies does it delete the vote from Qualtrics: "
                     "the ballot (the survey, with its responses and invitation records) and "
                     "the voter list. The ballots are kept here. It then writes a list of "
                     "every file with its fingerprint, and checks the whole record again.")
        bar = ttk.Frame(t)
        bar.pack(fill="x")
        self.button(bar, "archive", "Seal and verify the record", self.do_archive, "archive",
                    number=1)
        self.button(bar, "openaudit", "Open the audit report", self.do_open_audit)
        self.button(bar, "openfolder", "Show the folder", self.do_open_folder)
        self.strip(t, "rec")
        self.rec_txt = tk.Text(t, height=6, wrap="word", font=mono())
        self.rec_txt.pack(fill="both", expand=True, pady=(10, 0))

    # -------------------------------------------------------------- the engine
    def live_now(self, key, step):
        """Whether a button may be used now. A task's button is live while its step is
        allowed: not before the steps it follows, and not again once done, unless doing it
        again corrects something (the voter list, until the ballot opens). session.can()
        decides, so the window cannot offer what the record would refuse."""
        r = self.run
        if key in ("check", "new", "open"):
            return True
        if r is None:
            return False
        if step:
            return r.can(step)[0]
        if key in ("choose", "typevoters", "preview"):    # the list, until it is in use
            return r.can("load_voters")[0]
        if key == "chair":
            return bool(r.needs_chair())
        if key == "progress":
            return r.state in ("open", "invited")
        if key == "checkdata":
            return r.state in ("downloaded", "counted", "archived")
        if key == "openreport":
            return bool(r.s.meta.get("result"))
        if key == "openaudit":      # a sealed record's is written on asking, if missing
            return r.state == "archived" or os.path.exists(
                os.path.join(r.folder, "audit_report.html"))
        if key == "abandon":
            return r.can("abandon")[0]
        return True

    def refresh(self):
        """Light up exactly the buttons the procedure allows now, colour each task by where
        it stands, and say what comes next."""
        r = self.run
        facts = self.flow_facts()
        for key, (btn, step) in self.buttons.items():
            on = self.live_now(key, step)
            btn.state(["!disabled"] if (on and not self.busy) else ["disabled"])
            if isinstance(btn, TaskButton):
                btn.mark(guide_mod.button_state(key, **facts))
        self.refresh_flow()
        if r is None:
            self.title_lbl.config(text="No vote open")
            self.next_lbl.config(text="Begin a new vote, or open one already under way.")
            self.refresh_guides()
            return
        m = r.s.meta
        self.title_lbl.config(text=f"{m['title']}  —  {', '.join(m['candidates'])}"
                                   + ("   (abandoned)" if r.state == "abandoned" else ""))
        step, what = r.next_step()
        where = f"Where this vote stands: {STATE_WORDS.get(m['state'], m['state'])}."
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
        self.revote_lbl.config(text=self.tie_words())

    def tie_words(self):
        """What the Revote tab says about candidates left level, for the vote open."""
        r = self.run
        res = r.s.meta.get("result") or {}
        stage = r.tie_stage()
        both = lambda groups: "; and ".join(" and ".join(g) for g in groups)
        if stage is None:
            return ""
        if res.get("quorum_met") is False and r.s.meta.get("parent"):
            return ("This revote did not reach quorum, so it decides nothing. Seal its "
                    "record; the revote is then held again, from the first vote.")
        if res.get("quorum_met") is False:
            return ("This ballot did not reach quorum, so it decides nothing and there is no "
                    "revote. Seal the record; the vote is held again, as a new vote.")
        if stage == "level":
            return ("Still level after the revote: " + both(res["tied"]) + ". The chair "
                    "decides their order. Seal this revote's record; the chair's decision is "
                    "then recorded in the first vote.")
        if stage == "start":
            waiting = [g for g, st, _ in r.s.revote_groups() if st == "open"]
            return ("A revote is required between " + " and ".join(waiting[0]) + ": they are "
                    "level on all three tests."
                    + (f" ({len(waiting) - 1} more level group(s) follow, each with a revote "
                       f"of its own.)" if len(waiting) > 1 else ""))
        if stage == "under_way":
            return ("A revote is under way, in a folder inside this one. Finish it and seal "
                    "it; then return here.")
        if stage == "chair":
            return ("Still level after the revote: " + both(r.needs_chair()) + ". The chair "
                    "decides their order and explains the reasons in writing. Record the "
                    "chair's decision here, then seal the record.")
        if stage == "done":
            final = r.s.meta.get("final") or r.s.final() or {}
            return ("Every tie has been decided. The final ranking: "
                    + ", then ".join(final.get("order") or []) + ".")
        return "No revote is needed for this vote."

    def flow_facts(self):
        """What guide.py needs to know to say where each tab stands."""
        m = self.run.s.meta if self.run else {}
        return {"vote_open": self.run is not None, "connected": self.connected,
                "done": self.progress()[0], "result": m.get("result"),
                "tie_stage": self.run.tie_stage() if self.run else None,
                "voters_chosen": bool(self.voters_path.get().strip()),
                "abandoned": bool(self.run) and self.run.state == "abandoned"}

    def refresh_flow(self):
        """Under each tab's buttons, say what is still to do on the tab (a pale coral strip),
        or that its tasks are complete (pale yellow), with a Next button beside it."""
        facts = self.flow_facts()
        self.next_btns = {}
        for tab, frame in self.strips.items():
            for w in frame.winfo_children():
                w.destroy()
            st = guide_mod.tab_status(tab, **facts)
            fill, edge = STRIP[st["state"]]
            if st["next"]:                    # an ordinary button, beside the strip
                name = guide_mod.BY_TAB[st["next"]].name
                b = ttk.Button(frame, text=f"Next: the {name} tab  ▸",
                               command=lambda t=st["next"]: self.go_to_tab(t))
                b.pack(side="right", padx=(8, 0))
                self.next_btns[tab] = b
            box = tk.Frame(frame, bg=fill, highlightbackground=edge, highlightcolor=edge,
                           highlightthickness=1, padx=8, pady=3)
            box.pack(side="left", fill="x", expand=True)
            text = ("✓  " if st["state"] == "done" else "") + st["text"]
            if st["todo"]:
                text += "  " + "  ·  ".join(
                    guide_mod.TASK_NAME.get(k) or self.buttons[k][0].cget("text").rstrip("…")
                    for k in st["todo"])
            tk.Label(box, text=text, bg=fill, fg=INK, font=font(), anchor="w",
                     justify="left", wraplength=640 if st["next"] else 860).pack(side="left")

    def move_on(self):
        """When the task just finished completes its tab, go to the tab where the vote goes
        next (Sam, 14 December 2026: "when tasks for each tab are done, move automatically
        to next tab"). Not when the task left the operator somewhere else on purpose."""
        tab, was = getattr(self, "before", (None, None))
        self.before = (None, None)
        if tab is None or tab != self.current_tab() or was != "todo":
            return
        st = guide_mod.tab_status(tab, **self.flow_facts())
        if st["state"] != "done":
            return
        to = guide_mod.tab_for(self.run.next_step()[0] if self.run else None) or st["next"]
        if to and to != tab:
            self.say(f"The {guide_mod.BY_TAB[tab].name} tab's tasks are complete; on to the "
                     f"{guide_mod.BY_TAB[to].name} tab.")
            self.go_to_tab(to)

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
        tab = self.current_tab()
        self.before = (tab, guide_mod.tab_status(tab, **self.flow_facts())["state"]
                       if tab else None)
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
            except BaseException:     # noqa: BLE001
                # Everything, a SystemExit included: an error that escaped here would end
                # the thread without a word and leave the window waiting for good.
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
                    self.move_on()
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
            self.say(f"The voter list is {os.path.basename(f)}. Look at it first, then load "
                     f"it.")
            self.refresh()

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
            self.offer_to_keep()
        self.work("Checking the connection", go, then, needs_run=False)

    # -------------------------------------------------------- the kept keys
    def before_the_store_asks(self, doing):
        """Say why macOS is about to ask for the login password, when it is about to: its
        own dialog says only which program wants which Keychain item."""
        if keystore.will_ask():
            messagebox.showinfo(APP, keystore.why_asked("Faculty Vote", doing))

    def load_kept_keys(self, doing="read"):
        """Fill in the Qualtrics keys kept in the system's store, unless the boxes were
        filled in already (from the environment)."""
        if not keystore.available():
            return
        self.before_the_store_asks(doing)
        try:
            self.kept = keystore.load()
        except keystore.KeystoreError as e:
            self.say(f"The Qualtrics keys kept in {keystore.where()} could not be read: {e}. "
                     f"Type them on the Start tab.")
            return
        if self.kept and not (self.client_id.get().strip() or self.secret.get().strip()):
            self.client_id.set(self.kept[0])
            self.secret.set(self.kept[1])

    def typed_keys(self):
        return self.client_id.get().strip(), self.secret.get().strip()

    def show_key_status(self):
        """Say beside the secret whether the keys in the boxes are the ones kept."""
        if not hasattr(self, "key_note"):
            return
        keys = self.typed_keys()
        if not keystore.available():
            text = "held in this window only"
        elif self.kept and keys == self.kept:
            text = f"kept in {keystore.where()}"
        elif all(keys):
            text = "can be kept once the connection check passes"
        else:
            text = ""
        self.key_note.config(text=text)
        self.forget_btn.state(["!disabled"] if self.kept else ["disabled"])

    def offer_to_keep(self):
        """Once the keys have passed the connection check: offer to keep them in the system's
        store, or to put them in place of the ones kept there. Keys already kept are never
        offered again; nor, until the window closes, keys the operator declined to keep."""
        keys = self.typed_keys()
        if not keystore.available() or keys == self.kept or keys == self.keep_declined:
            return
        where = keystore.where()
        ask = (f"Use these Qualtrics keys in place of the ones kept in {where}?"
               if self.kept else f"Keep these Qualtrics keys in {where}?")
        if not messagebox.askyesno(
                APP, ask + "\n\nThey are filled in each time this program starts, for "
                           "this computer's user account only. To use others, type them and "
                           "check the connection; Forget them… on the Start tab removes them."):
            self.keep_declined = keys
            self.say("The keys are held in this window only.")
            return
        self.before_the_store_asks("replace")
        try:
            keystore.save(*keys)
            if keystore.load() != keys:           # read back: kept means kept
                raise keystore.KeystoreError("they were not there when read back")
        except keystore.KeystoreError as e:
            self.keep_declined = keys             # not asked again until the window closes
            why = (f"The keys could not be kept in {where}: {e}. They are held in this "
                   f"window only, and will need typing again next time.")
            self.say(why)
            messagebox.showinfo(APP, why)
            return
        replaced, self.kept = bool(self.kept), keys
        self.say(f"The Qualtrics keys are kept in {where}"
                 + (", in place of the ones kept before." if replaced else "."))
        self.show_key_status()

    def do_forget_keys(self):
        where = keystore.where()
        if not self.kept:
            return
        if not messagebox.askyesno(
                APP, f"Forget the Qualtrics keys kept in {where}?\n\nThey are removed from "
                     f"this computer, and the boxes are emptied. A vote already open keeps "
                     f"its connection until this window closes."):
            return
        self.before_the_store_asks("remove")
        try:
            keystore.forget()
        except keystore.KeystoreError as e:
            messagebox.showerror(APP, f"The keys could not be removed from {where}: {e}.")
            return
        self.kept = self.keep_declined = None
        self.client_id.set("")
        self.secret.set("")
        self.connected = False
        self.say(f"The Qualtrics keys were removed from {where}, and the boxes emptied.")
        self.refresh()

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
        self.forget_vote()                    # nothing of another vote carries over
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
            run = VoteRun.resume(d, self.operator.get(), self.client_id.get(),
                                 self.secret.get())
            # A vote whose revote is under way is waiting on it: open the revote.
            waiting = run.s.open_revotes() if run.state == "counted" else []
            first = run if waiting else None
            if waiting:
                run = VoteRun.resume(os.path.join(run.folder, waiting[-1]),
                                     self.operator.get(), self.client_id.get(),
                                     self.secret.get())
        except StepError as e:
            messagebox.showerror(APP, str(e))
            return
        except (OSError, ValueError, KeyError) as e:
            messagebox.showerror(APP, "This vote's record could not be read, so it was not "
                                      f"opened. Nothing in the folder was changed.\n\n{e}")
            return
        self.run = run
        self.forget_vote()                    # nothing of another vote carries over
        self.show_result()                    # its result, if it has been counted
        if first:
            self.say(f"{first.s.meta['session_id']} has a revote under way, so the revote "
                     f"was opened: finish it and seal it first.")
        self.say(f"Opened: {self.run.s.meta['session_id']}  ({self.run.state})")
        self.say(self.run.summary())
        self.refresh()
        step = self.run.next_step()[0]            # the tab where the vote is waiting
        tab = guide_mod.tab_for(step) or ("rec" if self.run.state == "archived" else "start")
        self.nb.select(self.tabs[tab])

    def back_to_first_vote(self, run):
        """After a revote is sealed (or abandoned): open the vote it was for, and go to
        where that vote now waits. Returns False if that vote is itself already sealed."""
        self.run = VoteRun.resume(os.path.dirname(run.folder),
                                  self.operator.get().strip() or run.s.operator_name,
                                  run.q.client_id, run.q.client_secret,
                                  base_url=run.q._base_url or None)
        if self.run.state == "archived":
            return False
        self.forget_vote(keep_voters=True)
        self.show_result()
        stage = self.run.tie_stage()
        if stage == "start":
            self.say("Back to the vote this revote was for. Candidates are still level and "
                     "need a revote: start it on the Revote tab.")
            self.nb.select(self.tabs["revote"])
        elif stage == "chair":
            self.say("Back to the vote this revote was for. The revote left candidates "
                     "level: record the chair's decision on the Revote tab, then seal the "
                     "record.")
            self.nb.select(self.tabs["revote"])
        else:
            self.say("Back to the vote this revote was for: seal it too, here on the Record "
                     "tab. Its record includes the revote's, and the final ranking.")
            self.nb.select(self.tabs["rec"])
        return True

    # ------------------------------------------------------ starting from scratch
    def forget_vote(self, keep_voters=False):
        """Clear everything the window shows or holds about a vote, but the vote it has open:
        the voter list chosen, the addresses typed, the invitation's subject, the ballot's
        check, the counts, the result and the record. Called when another vote is begun or
        opened, so nothing of one vote carries over to the next. keep_voters: keep the voter
        list and the from name, for a revote and the vote it is for (the same voters)."""
        if not keep_voters:
            self.voters_path.set("")
            self.typed_voters = ""
            self.from_name.set("Department of Sociology")
        self.subject.set(f"Faculty vote: {self.run.s.meta['title']}" if self.run else "")
        for box in (self.checks, self.result_txt, self.rec_txt):
            box.delete("1.0", "end")
        for lbl in (self.cand_lbl, self.count_lbl, self.quorum_lbl, self.revote_lbl):
            lbl.config(text="")

    def clear_window(self):
        """Put the window back as it is when the program starts, once a vote is over (sealed,
        or abandoned): no vote open, no name, the log empty, nothing of the vote anywhere in
        the window, and the Qualtrics keys as at the start (those kept in the system's store,
        or none). Its folder is then the only place the vote can be found (Sam, 14 December
        2026: "clear the whole app when a vote is complete and sealed ... a new vote has to
        absolutely start from scratch")."""
        self.run = None
        self.forget_vote()
        self.operator.set("")
        self.connected = False
        self.keep_declined = None
        self.step_name = ""
        self.client_id.set(os.environ.get("QUALTRICS_CLIENT_ID", ""))
        self.secret.set(os.environ.get("QUALTRICS_CLIENT_SECRET", ""))
        self.kept = None
        self.load_kept_keys("again")
        self.show_key_status()
        self.log.delete("1.0", "end")
        self.state_lbl.config(text="No step is running.")
        self.nb.select(self.tabs["start"])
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
                self.say("The ballot is NOT fit to use. The failures are listed above. Wait a "
                         "minute and check again. If it still fails, this ballot cannot be "
                         "used: abandon the vote (on the Start tab), and begin it again.")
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
        bad = votecontrol.osu_problems(people)
        if bad:
            self.say(f"  {len(bad)} address(es) are not OSU name.# addresses (such as "
                     f"rivera.1234@osu.edu), and must be corrected before loading:")
            for m in bad:
                self.say("    " + m)
            self.say("  Load them into Qualtrics opens the list to correct them.")

    def correct_voters(self, people, path):
        """Show the whole list in the address box, with the addresses that are not OSU
        name.# addresses named above it, to correct in place. Returns the corrected list's
        path in the vote's folder, or None if the operator cancelled."""
        bad = votecontrol.osu_problems(people)
        dlg = TypeVotersDialog(self.root, votecontrol.as_lines(people), problems=bad)
        self.root.wait_window(dlg.top)
        if not dlg.result:
            return None
        fixed, self.typed_voters = dlg.result
        out = self.run.save_corrected_voters(fixed, path)
        self.voters_path.set(out)
        self.say(f"The voter list was corrected ({len(fixed)} voters) and saved as "
                 f"{os.path.basename(out)} in this vote's folder; the list as supplied is "
                 f"kept beside it.")
        return out

    def do_load_voters(self):
        p = self.voters_path.get().strip()
        if not p:
            messagebox.showinfo(APP, "Choose the voter list first.")
            return
        if self.run is not None and os.path.exists(p) and self.run.can("load_voters")[0]:
            people, _ = votecontrol.read_voters(p)
            if votecontrol.osu_problems(people):     # put right first, then load
                p = self.correct_voters(people, p)
                if not p:
                    self.say("Not loaded: the voter list still has addresses that are not "
                             "OSU name.# addresses.")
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
            self.say("In a minute, click Check they were sent: the ballot can be closed only "
                     "once every invitation has gone out. Refresh the count to watch the "
                     "votes come in.")
        self.work("Sending the invitations", go, then)

    def do_check_sent(self):
        def then(out):
            passed, text, t = out
            self.say(text)
            if passed:
                return
            if not votecontrol.sent_failed(t):    # still sending: check again shortly
                messagebox.showwarning(APP, text)
            elif messagebox.askyesno(APP, text + "\n\nAbandon this vote now? Its folder "
                                     "stays, as the record of what happened."):
                why = "; ".join(f"{t[k]} {k}" for k in votecontrol.UNSENT_WHY if t.get(k))
                self.do_abandon(f"not every invitation was sent ({why})", asked=True)
            else:
                self.say("When you are ready: Abandon this vote…, on the Start tab.")
        self.work("Checking the invitations were sent", self.run.check_sent, then)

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
                                        "Anyone who has not voted will no longer be able to. "
                                        "This cannot be undone."):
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
            self.show_result()
            self.say(status)
            if self.run.needs_revote():
                self.say("A revote is needed. Go to the Revote tab.")
                self.nb.select(self.tabs["revote"])
            elif (self.run.s.meta.get("result") or {}).get("quorum_met") is False:
                self.say("Quorum was not met, so this revote decides nothing. Seal its "
                         "record on the Record tab; the revote is then held again, from the "
                         "first vote." if self.run.s.meta.get("parent") else
                         "Quorum was not met, so this ballot decides nothing. Seal the "
                         "record on the Record tab; the vote is held again, as a new vote.")
            else:
                self.say("Seal the record on the Record tab when you are finished.")
        self.work("Counting the ballots", self.run.count, then)

    def result_file(self, kind):
        """The open vote's result as a file of this kind ("txt" or "html"): the whole
        vote's result where one was written (a revote or the chair settled a position),
        otherwise the vote's own. None if it has not been counted."""
        for name in ("final_result", "result"):
            path = self.run.s.path(f"{name}.{kind}") if self.run else None
            if path and os.path.exists(path):
                return path
        return None

    def show_result(self):
        """Put the open vote's result, if it has been counted, in the Result tab's box."""
        self.result_txt.delete("1.0", "end")
        path = self.result_file("txt")
        if path:
            with open(path, encoding="utf-8") as fh:
                self.result_txt.insert("end", fh.read())

    def do_open_result(self):
        self._open(self.result_file("html") or (self.run.s.path("result.html")
                                                if self.run else None))

    def do_chair(self, decision=None):
        """Record the chair's decision between candidates a revote left level. decision:
        (order, reasons, chair's name), for the tests; otherwise the dialog asks."""
        waiting = self.run.needs_chair() if self.run else []
        if not waiting:
            messagebox.showinfo(APP, "No decision by the chair is awaited for this vote.")
            return
        if decision is None:
            decision = chairbox.ask(self.root, waiting[0], APP)
            if not decision:
                return
        try:
            self.run.record_chair_decision(*decision)
        except StepError as e:
            messagebox.showerror(APP, str(e))
            return
        self.say("The chair's decision is recorded: " + ", then ".join(decision[0])
                 + f" (decided by {decision[2]}).")
        self.refresh()
        if not self.run.needs_chair():
            self.say("Seal the record on the Record tab: that writes the final ranking.")
            self.nb.select(self.tabs["rec"])

    def do_revote(self):
        waiting = [g for g, st, _ in self.run.s.revote_groups() if st == "open"] or [[]]
        if not messagebox.askyesno(
                APP, "Start a revote between " + " and ".join(waiting[0]) + "?\n\nIt asks "
                     "for the ranking only: who qualifies was settled by this vote."):
            return

        def then(child):
            self.run = child
            self.forget_vote(keep_voters=True)    # nothing of the first vote's read-outs
            self.say(f"The revote is open: {child.s.meta['session_id']}")
            self.say("It runs through the same steps from the beginning. Go to the Build tab.")
            self.nb.select(self.tabs["build"])
        self.work("Starting the revote", self.run.start_revote, then)

    def do_archive(self):
        if not messagebox.askyesno(
                APP, "Seal the record?\n\nThe record in this vote's folder is checked "
                     "first. Only if it verifies are the ballot and the voter list deleted "
                     "from Qualtrics, for good. The ballots are kept here, and the result is "
                     "final."):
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
            for note in out.get("notes") or []:
                self.rec_txt.insert("end", f"\n{note}\n")
                self.say(note.split("\n")[0])
            self.say("Sealed and verified." if out["verified"]
                     else "SEALED, BUT VERIFICATION FAILED — see the Record tab.")
            if not out["verified"]:               # left on screen, to be looked into
                return
            if self.run.s.meta.get("parent") and self.back_to_first_vote(self.run):
                return                            # a revote: back to the vote it decides
            final = ("\n\nThe final ranking: " + ", then ".join(out["final"]["order"])
                     + ". It is written out in final_result.html in the vote's folder: "
                       "the final result first, then every step in full." if out.get("final")
                     else "")
            self.vote_over(
                "The vote is sealed, and its record verified: it has not been altered since "
                "it was written, and counting the stored ballots again gives the result that "
                "was reported. Its ballot and voter list are deleted from Qualtrics." + final,
                sealed=True)
        self.work("Sealing and verifying the record", self.run.archive, then)

    def vote_over(self, what, sealed=False):
        """Say where the finished vote's record is, then clear the window of it."""
        folder = self.run.folder
        if not sealed:
            readable = "Its log, audit.jsonl, is the record of what happened."
        elif os.path.exists(os.path.join(folder, "audit_report.html")):
            readable = "audit_report.html there is the readable record."
        else:               # sealed all the same: the readable copy is only a copy
            readable = ("Its readable copy, audit_report.html, could not be written just "
                        "now. To write it, open the vote again and choose Open the audit "
                        "report, on the Record tab.")
        messagebox.showinfo(APP, f"{what}\n\nEverything about this vote is in its folder:\n\n"
                                 f"{folder}\n\n({readable})\n\nThe window is now cleared, as "
                                 f"when the program starts, so nothing of this vote is left in "
                                 f"it. A new vote begins from scratch.")
        self.clear_window()

    def do_abandon(self, reason=None, asked=False):
        """Abandon a vote that cannot go on: delete it from Qualtrics and record why. Unless it
        is a revote, the window is then cleared: the vote is begun again from scratch."""
        run = self.run
        if run is None or not run.can("abandon")[0]:
            messagebox.showinfo(APP, run.can("abandon")[1] if run else
                                "Open or begin a vote first, on the Start tab.")
            return
        if reason is None:
            reason = simpledialog.askstring(
                APP, "Why is this vote being abandoned? It goes in the record.",
                parent=self.root)
            if not (reason or "").strip():
                return
        m = run.s.meta
        after = ("The window then returns to the vote it was for, where a new revote can be "
                 "started." if m.get("parent") else
                 "The window is then cleared. To hold the vote, begin it again, in a new "
                 "folder.")
        if not asked and not messagebox.askyesno(
                APP, "Abandon this vote?\n\nIt deletes the ballot and the voter list from "
                     "Qualtrics; any ballots already cast are lost. This vote's folder stays, "
                     "as the record of what happened. " + after):
            return

        def then(done):
            for line in done:
                self.say("  deleted from Qualtrics: " + line)
            self.say("The vote is abandoned; its folder keeps the record.")
            if m.get("parent"):                   # a revote: back to the vote it decides
                self.back_to_first_vote(run)
            else:
                self.vote_over("The vote is abandoned, and deleted from Qualtrics"
                               + (": " + "; ".join(done) if done else "") + ". To hold it, "
                               "begin it again, in a new folder.")
        self.work("Abandoning the vote", lambda: run.abandon(reason, confirmed_by="yes"), then)

    def do_open_audit(self):
        self._open(self.run.readable_report() if self.run else None)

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


class TaskButton(tk.Frame):
    """One of a tab's tasks, as a button: numbered, light coral until the task is done, light
    yellow once it is, its words greyed when it cannot be used (not yet, or not again).

    Drawn as a label inside a one-pixel frame, because a Mac draws its own buttons and will
    not colour them. Its colours and ink are set by hand, so it reads in light and dark mode
    alike. It answers as a ttk button does (state, instate, invoke, cget("text")), so the
    rest of the window and the tests treat it as one. With the keyboard focus its edge turns
    dark; Return or the space bar presses it."""

    def __init__(self, parent, number, text, command):
        super().__init__(parent, padx=1, pady=1, takefocus=1)
        self.command, self.where, self.disabled, self.inside = command, "todo", False, False
        self.lbl = tk.Label(self, text=f"{number}  {text}", font=font(), padx=12, pady=4)
        self.lbl.pack()
        for w in (self, self.lbl):
            w.bind("<Enter>", lambda _e: self._hover(True))
            w.bind("<Leave>", lambda _e: self._hover(False))
            w.bind("<ButtonRelease-1>", lambda _e: self.inside and self.invoke())
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda _e: self.invoke())
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _hover(self, inside):
        self.inside = inside
        self._draw()

    def _draw(self):
        fill, edge, hover = TASK.get(self.where, TASK["todo"])
        focused = self.focus_get() is self
        bg = hover if (self.inside and not self.disabled) else fill
        self.configure(bg=INK if focused else edge)
        self.lbl.configure(bg=bg, fg=GREYED if self.disabled else INK,
                           cursor="" if self.disabled else "hand2")

    def mark(self, where):
        """'todo' or 'done': the task's colour. ('idle', not a task now, shows as to do.)"""
        self.where = where if where in TASK else "todo"
        self._draw()

    def state(self, spec=None):
        if spec is None:
            return ("disabled",) if self.disabled else ()
        for item in spec:
            if item in ("disabled", "!disabled"):
                self.disabled = item == "disabled"
        self._draw()
        return ()

    def instate(self, spec):
        return all((self.disabled if s == "disabled" else not self.disabled)
                   for s in spec if s in ("disabled", "!disabled"))

    def invoke(self):
        if not self.disabled:
            return self.command()
        return None

    def cget(self, key):
        return self.lbl.cget(key) if key == "text" else super().cget(key)


class GuidePanel:
    """A tab's guide, at the top of the tab.

    Idle, it is one button: "Guide me through this tab". Running, it shows one step at a time
    (what to prepare before the tab, then what to do on it) with Back and Next, each step
    marked done or "do this now" from the vote's own record, and the button or box it is
    about given the keyboard focus. Its last step offers the tab where the vote goes next.
    Either way it offers "Hide the guide", which hides it on every tab until Show the guide
    (at the bottom of the window) is ticked again. The words are in guide.py.

    The words sit in a light green box, in dark ink that reads in light and dark mode alike.
    The buttons sit under the box, on the window's own background: a button drawn on a
    background coloured by hand gets dark bands above and below it in dark mode.
    """
    BG, EDGE, INK, TITLE = "#e9f5ec", "#9cc9a4", "#222222", "#1f3864"

    def __init__(self, app, parent, key):
        self.app, self.key, self.parent = app, key, parent
        self.g = guide_mod.BY_TAB[key]
        self.i = -1
        self.frame = ttk.Frame(parent)
        if app.guide_each.get():              # packed first, so at the top of the tab
            self.frame.pack(fill="x", pady=(0, 8))
        self.title_lbl = None
        self.render()

    @property
    def running(self):
        return self.i >= 0

    @property
    def shown(self):
        return bool(self.frame.winfo_manager())

    def hide(self):
        self.i = -1
        self.frame.pack_forget()

    def show(self):
        """Put the guide back at the top of its tab (above whatever was packed first)."""
        if not self.shown:
            first = [w for w in self.parent.pack_slaves() if w is not self.frame]
            self.frame.pack(fill="x", pady=(0, 8), **({"before": first[0]} if first else {}))
        self.render()

    def start(self):
        if not self.shown:
            self.show()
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

    def render(self, focus=True):
        for w in self.frame.winfo_children():
            w.destroy()
        self.title_lbl = None
        if not self.running:
            self.hide_btn = ttk.Button(self.frame, text="Hide the guide",
                                       command=self.app.hide_guide)
            self.hide_btn.pack(side="right")
            ttk.Button(self.frame, text="▶  Guide me through this tab",
                       command=self.start).pack(side="right", padx=(0, 6))
            return
        n, s = len(self.g.steps), self.g.steps[self.i]
        done, nxt = self.app.progress()
        mark = {"done": "   ✓ done", "next": "   ← do this now",
                "": ""}[guide_mod.status(s, done, nxt)]
        when = "before you use this tab" if s.before else "on this tab"
        box = tk.Frame(self.frame, bg=self.BG, highlightbackground=self.EDGE,
                       highlightcolor=self.EDGE, highlightthickness=1, padx=12, pady=8)
        box.pack(fill="x")
        top = tk.Frame(box, bg=self.BG)
        top.pack(fill="x")
        self.title_lbl = tk.Label(top, text=s.title + mark, bg=self.BG, fg=self.TITLE,
                                  font=font(1, bold=True), anchor="w")
        self.title_lbl.pack(side="left")
        tk.Label(top, text=f"Guide: the {self.g.name} tab — step {self.i + 1} of {n}, {when}",
                 bg=self.BG, fg="#555555").pack(side="right")
        tk.Label(box, text=s.text, bg=self.BG, fg=self.INK, wraplength=820, justify="left",
                 anchor="w").pack(anchor="w", fill="x", pady=(2, 0))
        bar = ttk.Frame(self.frame)           # under the box, on the window's background
        bar.pack(anchor="w", fill="x", pady=(4, 0))
        self.back_btn = ttk.Button(bar, text="Back", command=self.back)
        self.back_btn.pack(side="left")
        if self.i == 0:
            self.back_btn.state(["disabled"])
        last = self.i + 1 == n
        self.next_btn = ttk.Button(bar, text="Finish" if last else "Next", command=self.next)
        self.next_btn.pack(side="left", padx=6)
        self.hide_btn = ttk.Button(bar, text="Hide the guide", command=self.app.hide_guide)
        self.hide_btn.pack(side="right")
        where = guide_mod.tab_for(nxt)
        self.goto_btn = None
        if last and where and where != self.key:
            self.goto_btn = ttk.Button(
                bar, text=f"Go to the {guide_mod.BY_TAB[where].name} tab ▸",
                command=lambda: self.app.goto(where))
            self.goto_btn.pack(side="right", padx=(0, 6))
        widget = self.app.widget_for(s.points_to) if s.points_to else None
        if focus and widget is not None and self.app.current_tab() == self.key:
            widget.focus_set()


class TypeVotersDialog:
    """A box to type or paste the voters' email addresses into, for a list too short to be
    worth a file. What the text means is decided by votecontrol.voters_from_text."""

    def __init__(self, parent, text="", problems=None):
        """problems: when correcting a list, the addresses that are wrong, shown above the
        box (the box then holds the whole list, to correct in place)."""
        self.result = None
        self.top = tk.Toplevel(parent)
        self.top.title("Correct the voters' addresses" if problems
                       else "Type the voters' addresses")
        self.top.transient(parent)
        self.top.grab_set()
        f = ttk.Frame(self.top, padding=16)
        f.pack(fill="both", expand=True)
        if problems:
            ttk.Label(f, text=f"{len(problems)} address(es) need correcting before the voters "
                              f"can be loaded.", font=font(1, bold=True)).pack(anchor="w")
            ttk.Label(f, text=votecontrol.OSU_RULE, wraplength=520, justify="left").pack(
                anchor="w", pady=(2, 4))
            ttk.Label(f, text="\n".join(problems[:10]) + ("\n…" if len(problems) > 10 else ""),
                      font=mono(), justify="left").pack(anchor="w", pady=(0, 6))
            ttk.Label(f, text="Correct them in the list below (each voter's own name.# "
                              "address), then click Use these.", wraplength=520,
                      justify="left").pack(anchor="w", pady=(0, 8))
        else:
            ttk.Label(f, text="The email addresses of the faculty who may vote, one per line.",
                      font=font(1, bold=True)).pack(anchor="w")
            ttk.Label(f, text="Each must be an OSU name.# address, such as rivera.1234@osu.edu. "
                              "A name may go with it, as an email program writes it: Ana Rivera "
                              "<rivera.1234@osu.edu>. Addresses pasted from an email's To line "
                              "work too. Each voter once, and nobody else.", wraplength=520,
                      justify="left").pack(anchor="w", pady=(2, 8))
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.text = tk.Text(box, width=64, height=14, wrap="none", font=mono())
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
        bad = votecontrol.osu_problems(people)
        if bad:                               # these must be put right: no "use them anyway"
            messagebox.showwarning(
                APP, votecontrol.OSU_RULE + f"\n\n{len(bad)} address(es) to correct:\n"
                + "\n".join(bad[:10]) + ("\n…" if len(bad) > 10 else ""))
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
            tk.Label(self.guide_box, text="Guide: what goes in each box", bg=bg,
                     fg=GuidePanel.TITLE, font=font(1, bold=True), anchor="w").pack(
                anchor="w", fill="x")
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
                          "new folder for each vote: empty, or holding only its voter list.",
                  wraplength=470, justify="left").grid(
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
            v = tk.StringVar(value="")
            ttk.Entry(box, textvariable=v, width=40).pack(fill="x", pady=2)
            self.cands.append(v)

        ttk.Label(f, text="How many faculty may vote?").grid(row=4, column=0, sticky="w",
                                                             pady=4)
        self.eligible = tk.StringVar(value="25")
        ttk.Entry(f, textvariable=self.eligible, width=8).grid(row=4, column=1, sticky="w",
                                                               pady=4, padx=6)
        ttk.Label(f, text="The quorum is worked out from this and is shown on the Build tab.", wraplength=440,
                  justify="left").grid(row=5, column=1, sticky="w", padx=6)

        bar = ttk.Frame(f)
        bar.grid(row=6, column=0, columnspan=2, sticky="e", pady=(16, 0))
        ttk.Button(bar, text="Cancel", command=self.top.destroy).pack(side="right", padx=4)
        ttk.Button(bar, text="Begin", command=self.ok).pack(side="right")

    def pick(self):
        d = filedialog.askdirectory(
            title="Choose a new folder for this vote",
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
        if not names:
            messagebox.showinfo(APP, "A ballot needs at least one candidate.")
            return
        if any("|" in n for n in names):
            messagebox.showinfo(APP, "A candidate's name cannot contain the character | .")
            return
        if len(set(n.lower() for n in names)) != len(names):
            messagebox.showinfo(APP, "Two candidates have the same name.")
            return
        if any(n.lower() == "no one" for n in names):
            messagebox.showinfo(APP, "A candidate cannot be called 'No one': it is the "
                                     "ranking's choice for an empty place.")
            return
        try:
            n = int(self.eligible.get())
            if n < 1:
                raise ValueError
        except ValueError:
            messagebox.showinfo(APP, "How many faculty may vote? Enter a whole number, 1 "
                                     "or more.")
            return
        self.result = (self.title.get().strip() or "Faculty vote", names, n, folder)
        self.top.destroy()


def self_test(report_path=None, program=None, extra=()):
    """Prove the frozen program actually works, without opening a window.

    The build runs this inside the finished .app or .exe. It is the check that catches what
    freezing breaks: a module PyInstaller failed to collect, a data path that only existed in
    the source tree, a Python that cannot open a window at all. Counting a known ballot and
    comparing the answer is the part that would catch a broken tally. program and extra:
    another window's name, and its own checks as (label, fn) (the simple window's build).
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
        m.__name__ for m in (config, session_mod, votecontrol, chairbox)))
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
        if not report_mod.status_line(a, False, 100).startswith("NO DECISION"):
            raise AssertionError("below quorum, the result still states a decision")
        final = report_mod.final_ranking({
            "order": ["Ana", "Ben"], "tied": [], "qualified": ["Ana", "Ben"],
            "pairwise": {"Ana|Ben": 9, "Ben|Ana": 4}, "yes": {"Ana": 9, "Ben": 13}})
        if (final["order"], final["decided_by"], final["complete"]) != (
                ["Ana", "Ben"], [tally_mod.TESTS[0]], True):
            raise AssertionError(f"the final ranking came out as {final}")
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

    def can_keep_the_keys():
        # keyring finds its stores through its package metadata, which a frozen program
        # lacks unless the build collected it. Nothing is read or written here.
        name = keystore.backend_name()
        if not keystore.available() and sys.platform in ("darwin", "win32"):
            raise AssertionError(f"no usable store for the Qualtrics keys ({name}): they "
                                 f"could not be kept on this computer")
        if keystore.can_look_quietly():           # a Mac; an error here fails this check
            name += "; the program can tell when macOS is about to ask for the password"
        return name
    step("it can keep the Qualtrics keys in the system's store", can_keep_the_keys)

    for label, fn in extra:
        step(label, fn)

    out = {"program": program or version_mod.APP_NAME, "version": version_mod.__version__,
           "python": sys.version.split()[0], "platform": sys.platform,
           "frozen": bool(getattr(sys, "frozen", False)),
           "passed": ok, "checks": results}
    text = json.dumps(out, indent=2)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0 if ok else 1


def keychain_probe():
    """Write a throwaway item to the system's store, read it back and delete it, from inside
    this program: whether the built program itself can keep the keys. Run by hand only
    (`"Faculty Vote.app/Contents/MacOS/Faculty Vote" --keychain-probe`); it never touches
    the kept keys."""
    service, account = "Faculty Vote: probe (safe to delete)", "probe"
    print(f"store: {keystore.backend_name()}")
    if not keystore.available():
        print("FAILED: no usable store")
        return 1
    try:
        import keyring
        keyring.set_password(service, account, "not a key")
        back = keyring.get_password(service, account)
        keyring.delete_password(service, account)
    except Exception as e:  # noqa: BLE001 -- a probe: report whatever the store says
        print(f"FAILED: {type(e).__name__}: {e}")
        return 1
    ok = back == "not a key"
    print("written, read back and deleted" if ok else "FAILED: read back something else")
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
    if "--keychain-probe" in sys.argv:
        return keychain_probe()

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
