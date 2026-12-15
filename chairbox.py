"""
chairbox.py — the dialog in which the chair's decision is recorded.

When a revote leaves candidates level, the procedure gives their order to the chair, who
explains the reasons in writing. Both windows use this dialog to take that down: the
candidates in the chair's order, the chair's name, and the reasons. What is entered goes
into the first vote's record (session.Session.record_chair_decision) and into the final
ranking written when the record is sealed.
"""
import tkinter as tk
from tkinter import messagebox, ttk


def problems(order, reasons, chair):
    """What is missing from a decision as entered, as sentences (none if it is complete)."""
    out = []
    if len((chair or "").strip()) < 2:
        out.append("Enter the chair's name.")
    if not (reasons or "").strip():
        out.append("Enter the chair's reasons: the procedure asks for them in writing, and "
                   "they go in the record.")
    if len(order) < 2:
        out.append("There is nobody to put in order.")
    return out


class ChairDialog(tk.Toplevel):
    """Ask for the chair's decision between these candidates. result: (order, reasons,
    chair's name), or None if the dialog was cancelled."""

    def __init__(self, parent, candidates, app_title="Faculty Vote"):
        super().__init__(parent)
        self.title(app_title)
        self.transient(parent)
        self.result = None
        self.app_title = app_title
        f = ttk.Frame(self, padding=18)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="The chair's decision", font=("TkDefaultFont", 14, "bold")).pack(
            anchor="w")
        ttk.Label(f, wraplength=520, justify="left",
                  text=("The revote left " + " and ".join(candidates) + " level, so the chair "
                        "decides their order and explains the reasons in writing. Put them in "
                        "the chair's order, first choice at the top.")).pack(
            anchor="w", pady=(6, 10))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.box = tk.Listbox(row, height=max(3, len(candidates)), exportselection=False,
                              activestyle="none")
        for c in candidates:
            self.box.insert("end", c)
        self.box.selection_set(0)
        self.box.pack(side="left", fill="x", expand=True)
        side = ttk.Frame(row)
        side.pack(side="left", padx=(8, 0))
        ttk.Button(side, text="Move up", command=lambda: self.move(-1)).pack(fill="x")
        ttk.Button(side, text="Move down", command=lambda: self.move(1)).pack(fill="x",
                                                                             pady=(6, 0))
        ttk.Label(f, text="The chair's name").pack(anchor="w", pady=(12, 2))
        self.chair = tk.StringVar()
        ttk.Entry(f, textvariable=self.chair, width=44).pack(anchor="w")
        ttk.Label(f, text="The chair's reasons, in writing").pack(anchor="w", pady=(12, 2))
        self.reasons = tk.Text(f, width=64, height=7, wrap="word")
        self.reasons.pack(fill="both", expand=True)
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="Record the decision", command=self.ok).pack(side="right")
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right", padx=(0, 8))
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.grab_set()

    def order(self):
        return list(self.box.get(0, "end"))

    def move(self, by):
        sel = self.box.curselection()
        if not sel:
            return
        i, j = sel[0], sel[0] + by
        if not 0 <= j < self.box.size():
            return
        name = self.box.get(i)
        self.box.delete(i)
        self.box.insert(j, name)
        self.box.selection_clear(0, "end")
        self.box.selection_set(j)

    def ok(self):
        order, reasons, chair = self.order(), self.reasons.get("1.0", "end").strip(), \
            self.chair.get().strip()
        bad = problems(order, reasons, chair)
        if bad:
            messagebox.showinfo(self.app_title, "\n\n".join(bad), parent=self)
            return
        if not messagebox.askyesno(
                self.app_title, "Record this as the chair's decision?\n\n"
                + "\n".join(f"{i}. {n}" for i, n in enumerate(order, 1))
                + f"\n\nDecided by {chair}. It goes in the vote's record and cannot be "
                  "changed afterwards.", parent=self):
            return
        self.result = (order, reasons, chair)
        self.destroy()


def ask(parent, candidates, app_title="Faculty Vote"):
    """Show the dialog and wait. Returns (order, reasons, chair's name), or None."""
    d = ChairDialog(parent, candidates, app_title)
    parent.wait_window(d)
    return d.result
