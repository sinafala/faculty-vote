#!/usr/bin/env python3
"""
votecontrol.py — running a vote, step by step, with no window attached.

This is the whole procedure as a set of methods. Each one does the Qualtrics work, writes
what happened to the audit log, and moves the session on; each refuses to run out of turn,
because Session decides what is allowed, not the buttons. The window in ballot_app.py is a
face on top of this, and the offline tests drive the same methods directly — so what is
tested is what runs.

Nothing here imports tkinter.
"""
import csv
import datetime
import os
import shutil

import audit
import audit_report
import config
import report
import session as session_mod
import tally
import verify_audit
from qualtrics import Qualtrics, QualtricsError
from session import Session, StepError

# Column headings are matched with spaces, hyphens and underscores removed, so "E-Mail
# Address", "email_address" and "Email" all land on the same column. Whoever exports the
# faculty list should not have to know what this app expects.
EMAIL_KEYS = ("email", "emailaddress", "mail", "mailaddress", "osuemail", "address")
FIRST_KEYS = ("firstname", "first", "givenname", "forename", "given")
LAST_KEYS = ("lastname", "last", "surname", "familyname", "family")


def _norm(text):
    return "".join(c for c in str(text or "").lower() if c.isalnum())


def read_voters(path):
    """Read the eligible-voter list. Accepts any sensible column headings.

    Returns (people, problems). A row without a usable email address is a problem, named,
    rather than something quietly dropped — a missing voter is a missing vote.
    """
    people, problems = [], []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.DictReader(fh, dialect=dialect))
    if not rows:
        return [], ["The file has no rows in it."]
    headers = {}
    for k in rows[0]:
        headers.setdefault(_norm(k), k)

    def col(keys):
        for k in keys:                       # an exact match on the tidied heading first
            if k in headers:
                return headers[k]
        for k in keys:                       # then a heading that merely contains it
            for got, original in headers.items():
                if k in got:
                    return original
        return None

    ecol, fcol, lcol = col(EMAIL_KEYS), col(FIRST_KEYS), col(LAST_KEYS)
    if not ecol:
        return [], [f"No email column. The headings found were: "
                    f"{', '.join(str(h) for h in rows[0])}. One of them needs to be 'email'."]
    seen = set()
    for i, row in enumerate(rows, start=2):
        email = (row.get(ecol) or "").strip()
        if not email:
            problems.append(f"Row {i}: no email address — skipped.")
            continue
        if "@" not in email or email.count("@") != 1 or email.startswith("@") \
                or email.endswith("@"):
            problems.append(f"Row {i}: {email!r} is not an email address — skipped.")
            continue
        if email.lower() in seen:
            problems.append(f"Row {i}: {email} appears more than once — kept only once.")
            continue
        seen.add(email.lower())
        people.append({"email": email,
                       "firstName": (row.get(fcol) or "").strip() if fcol else "",
                       "lastName": (row.get(lcol) or "").strip() if lcol else ""})
    return people, problems


class VoteRun:
    """One vote in progress: a Session on disk and a Qualtrics client pointed at it."""

    def __init__(self, session, client_id="", client_secret="", datacenter=None,
                 base_url=None):
        self.s = session
        self.q = Qualtrics(client_id, client_secret,
                           datacenter or session.meta.get("datacenter") or "pdx1",
                           log=session.log, base_url=base_url)

    # ------------------------------------------------------------------ opening
    @classmethod
    def start(cls, root, title, candidates, eligible, operator_name, client_id="",
              client_secret="", datacenter="pdx1", base_url=None, folder=None):
        """Begin a vote. Give folder to use that folder outright — the usual case, where the
        operator nominates one folder to hold everything about this vote."""
        s = Session.create(root, title, candidates, eligible, operator_name, datacenter,
                           folder=folder)
        return cls(s, client_id, client_secret, datacenter, base_url)

    @classmethod
    def resume(cls, folder, operator_name, client_id="", client_secret="", base_url=None):
        s = Session.load(folder, operator_name=operator_name)
        return cls(s, client_id, client_secret, s.meta.get("datacenter"), base_url)

    # ------------------------------------------------------------------ helpers
    @property
    def state(self):
        return self.s.state

    @property
    def folder(self):
        return self.s.folder

    def can(self, step):
        return self.s.can(step)

    def next_step(self):
        """The step the operator should take next, and what it will do."""
        for step in session_mod.ORDER:
            if self.s.can(step)[0]:
                return step, session_mod.STEPS[step][2]
        if self.s.can("revote")[0]:
            return "revote", session_mod.STEPS["revote"][2]
        return None, "Nothing left to do — the record is sealed."

    def summary(self):
        return self.s.describe()

    # -------------------------------------------------------------------- steps
    def check_access(self):
        """Prove the credentials work before anything is created."""
        who = self.q.check_access()
        self.s.log.action("checked the Qualtrics credentials", **who)
        return who

    def build(self):
        self.s.require("build")
        title = f"{self.s.meta['title']} — {', '.join(self.s.meta['candidates'])}"
        sid = self.q.create_ballot(title, self.s.meta["candidates"])
        self.s.complete("build", survey_id=sid, survey_url=self.q.survey_url(sid))
        return sid

    def preflight(self):
        """Check the built ballot against every requirement. Only a pass moves things on."""
        self.s.require("preflight")
        passed, checks = self.q.preflight(self.s.meta["survey_id"],
                                          expected_names=self.s.meta["candidates"])
        self.s.record_preflight(passed, checks)
        return passed, checks

    def load_voters(self, csv_path):
        self.s.require("load_voters")
        people, problems = read_voters(csv_path)
        if not people:
            self.s.log.problem("the voter list could not be used", path=csv_path,
                               problems=problems)
            raise StepError("No usable voters in that file.\n\n" + "\n".join(problems))
        # The vote's folder holds what went in as well as what came out, so the list is
        # copied in beside the ballots rather than merely pointed at. A year later the
        # original may be anywhere, or gone.
        kept = self.s.path("voters.csv")
        if os.path.abspath(csv_path) != os.path.abspath(kept):
            shutil.copyfile(csv_path, kept)
            self.s.log.note("copied the voter list into this vote's folder",
                            came_from=os.path.abspath(csv_path))
        self.s.log.file(kept, note="the eligible-voter list, as supplied")
        if problems:
            self.s.log.note(f"{len(problems)} row(s) in the voter list were not used",
                            problems=problems)
        dirid, dirname = self.q.default_directory()
        lid = self.q.create_contact_list(
            dirid, f"{self.s.meta['session_id']} — eligible voters")
        added, bad = self.q.add_contacts(dirid, lid, people)
        self.s.log.action(f"loaded {added} voters into the contact list",
                          directory=dirname, contact_list=lid, loaded=added,
                          rejected=len(bad))
        self.s.complete("load_voters", directory_id=dirid, mailing_list_id=lid,
                        voters_loaded=added)
        return added, problems

    def open_ballot(self):
        self.s.require("open")
        self.q.activate(self.s.meta["survey_id"])
        self.s.complete("open")
        return True

    def invite(self, subject=None, body_html=None, from_name="Department of Sociology",
               from_email="noreply@qemailserver.com", confirmed_by=None):
        self.s.require("invite")
        n = self.s.meta.get("voters_loaded", 0)
        if confirmed_by is not None:
            self.s.log.confirm(f"Send the ballot to {n} voters now?", confirmed_by)
        subject = subject or f"Faculty vote: {self.s.meta['title']}"
        did = self.q.send_invitations(self.s.meta["survey_id"],
                                      self.s.meta["mailing_list_id"], subject,
                                      body_html=body_html, from_name=from_name,
                                      from_email=from_email)
        self.s.complete("invite", distribution_id=did, invited=n, subject=subject)
        return did

    def progress(self):
        """How the vote is going. Logged, so the record shows what was seen and when."""
        c = self.q.counts(self.s.meta["survey_id"])
        eligible = self.s.meta["eligible"]
        c["eligible"] = eligible
        c["quorum"] = self.s.meta["quorum"]
        c["quorum_met"] = c["finished"] >= self.s.meta["quorum"]
        self.s.log.note(f"{c['finished']} of {eligible} have voted"
                        f" ({c['in_progress']} part-way through)", **c)
        return c

    def close_ballot(self):
        self.s.require("close")
        before = self.q.counts(self.s.meta["survey_id"])
        self.q.deactivate(self.s.meta["survey_id"])
        after = self.q.counts(self.s.meta["survey_id"])
        if before.get("in_progress"):
            self.s.log.note(
                f"{before['in_progress']} ballot(s) were part-way through when the vote was "
                f"closed; those voters can still submit unless they are closed in Qualtrics",
                in_progress=before["in_progress"])
        self.s.complete("close", closed_with=after.get("finished"))
        return after

    def download(self):
        self.s.require("download")
        tmp = self.s.path("_download.csv")
        path, n = self.q.export_responses(self.s.meta["survey_id"], tmp)
        self.s.record_responses(path)
        try:
            os.remove(tmp)
        except OSError:
            pass
        self.s.complete("download", bytes=n)
        return self.s.path("responses.csv"), n

    def check_data(self):
        """Look at the downloaded ballots before counting them."""
        path = self.s.path("responses.csv")
        checks = report.check_export(path, self.s.meta["eligible"])
        self.s.log.note("checked the downloaded ballots", checks=checks)
        return checks

    def count(self):
        self.s.require("count")
        path = self.s.path("responses.csv")
        names, rows = tally.read_qualtrics(open(path, encoding="utf-8-sig"), quiet=True)
        a = tally.analyze(names, rows)
        txt, html = report.build_report(path, eligible=self.s.meta["eligible"],
                                        title=self.s.meta["title"],
                                        survey_id=self.s.meta.get("survey_id"))
        for name, data in (("result.txt", txt), ("result.html", html)):
            with open(self.s.path(name), "w", encoding="utf-8") as fh:
                fh.write(data)
        self.s.record_result(a, report.status_line(a),
                             [self.s.path("result.txt"), self.s.path("result.html")])
        return a, report.status_line(a)

    def needs_revote(self):
        res = self.s.meta.get("result") or {}
        return bool(res.get("tied"))

    def start_revote(self):
        """Begin a revote between the tied candidates. Returns a VoteRun for it."""
        child = self.s.start_revote()
        run = VoteRun(child, self.q.client_id, self.q.client_secret, self.q.datacenter,
                      base_url=self.q._base_url or None)
        return run

    def share_back(self, user_id):
        """Give the operator's own Qualtrics account access to the ballot."""
        if not user_id:
            return None
        self.q.share_with(self.s.meta["survey_id"], user_id)
        self.s.log.action("shared the ballot back to the operator's Qualtrics account",
                          recipient=user_id)
        return user_id

    def archive(self):
        """Seal the record, write the readable report, and verify the whole thing."""
        manifest = self.s.archive()
        out, ok = audit_report.render(self.s.folder)
        collected = verify_audit.verify_session(self.s.folder)
        rows = [r for _, rep in collected for r in rep.rows]
        failures = [r for r in rows if r[0] == verify_audit.FAIL]
        return {"manifest": manifest, "report": out, "verified": not failures,
                "failures": failures, "sessions": len(collected)}


def list_sessions(root):
    """Every vote recorded under this folder, newest first."""
    out = []
    for s in Session.list_sessions(root):
        res = s.meta.get("result") or {}
        out.append({"folder": s.folder, "id": s.meta["session_id"],
                    "title": s.meta["title"], "state": s.meta["state"],
                    "created": s.meta.get("created_at", "")[:19],
                    "operator": s.meta.get("operator_name", ""),
                    "result": res.get("status", "")})
    return sorted(out, key=lambda r: r["created"], reverse=True)


def default_sessions_root():
    """Where to start looking when the operator chooses a folder for a vote.

    Only a starting point for the file chooser — each vote gets its own folder, nominated
    at the time. This remembers where the last one was put.
    """
    saved = config.get("sessions_root")
    if saved and os.path.isdir(saved):
        return saved
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    return docs if os.path.isdir(docs) else os.path.expanduser("~")
