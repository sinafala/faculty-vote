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
import contextlib
import csv
import datetime
import io
import json
import os
import random
import re
import shutil
import time
import zipfile
from xml.etree import ElementTree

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


#: Columns taken out of the ballots before they are stored. The times (when each ballot was
#: started and submitted) could be matched against Qualtrics' invitation records, so no copy
#: of them is kept. Identifying columns appear only if anonymising failed; they are removed
#: too, and their presence is recorded as a problem.
TIME_COLUMNS = ("StartDate", "EndDate", "RecordedDate", "Duration (in seconds)")


def shuffled(names):
    """The candidates in a random order. The procedure lists them in a random order, set
    afresh for each vote and each revote; the order used is written to the vote's record."""
    out = list(names)
    random.SystemRandom().shuffle(out)
    return out


#: Seconds to wait before each further download when Qualtrics' export holds fewer ballots
#: than Qualtrics says it has (an export can run behind for a moment after a vote closes).
EXPORT_WAITS = (5, 10, 20)

#: How long after an attempt to send the invitations ended without an answer before they may
#: be sent again, if Qualtrics shows no mailing for the ballot. A mailing it took may not be
#: listed at once.
RESEND_AFTER = 90


def strip_columns(src, dst, drop):
    """Copy a Qualtrics export (three header rows, then ballots) without the named columns.
    Returns the names of those that were there."""
    with open(src, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    header = rows[0] if rows else []
    keep = [i for i, c in enumerate(header) if c not in drop]
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        for r in rows:
            w.writerow([r[i] if i < len(r) else "" for i in keep])
    return [c for c in header if c in drop]


#: Spreadsheet formats this program cannot read, and what to do instead.
UNREADABLE = {".xls": "an old-style Excel workbook", ".numbers": "a Numbers spreadsheet",
              ".ods": "an OpenDocument spreadsheet"}
EXCEL = (".xlsx", ".xlsm")
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_P = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _norm(text):
    return "".join(c for c in str(text or "").lower() if c.isalnum())


def _csv_rows(path):
    """A CSV file's rows as (line number, dict keyed by the first row).

    UTF-8 first, with or without Excel's byte-order mark. Excel on Windows saves plain "CSV"
    in cp1252, so that is the fallback; latin-1 reads anything that is left.
    """
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            with open(path, newline="", encoding=encoding) as fh:
                text = fh.read()
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text, newline=""), dialect=dialect)
    return [(reader.line_num, row) for row in reader]


def _column(ref):
    """The 0-based column of a cell reference: 'A7' -> 0, 'AB12' -> 27."""
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _xlsx_rows(path):
    """The first worksheet of an Excel workbook as (row number, dict keyed by its first row).

    Standard library only: an .xlsx file is a zip of XML parts. Cells are read as text, and
    blank rows are skipped.
    """
    with zipfile.ZipFile(path) as z:
        def part(name):
            return ElementTree.fromstring(z.read(name))
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in si.iter(_X + "t"))
                      for si in part("xl/sharedStrings.xml").iter(_X + "si")]
        first = part("xl/workbook.xml").find(f"{_X}sheets/{_X}sheet")
        rid = first.get(_R + "id")
        target = next(r.get("Target") for r in
                      part("xl/_rels/workbook.xml.rels").iter(_P + "Relationship")
                      if r.get("Id") == rid).lstrip("/")
        sheet = part(target if target.startswith("xl/") else "xl/" + target)
    table = []
    for row in sheet.iter(_X + "row"):
        cells, col = {}, 0
        for c in row.iter(_X + "c"):
            col = _column(c.get("r")) if c.get("r") else col
            kind = c.get("t")
            if kind == "s":
                value = shared[int(c.findtext(_X + "v") or 0)]
            elif kind == "inlineStr":
                value = "".join(t.text or "" for t in c.iter(_X + "t"))
            else:
                value = c.findtext(_X + "v") or ""
            cells[col] = value.strip()
            col += 1
        if any(cells.values()):
            number = int(row.get("r") or len(table) + 1)
            table.append((number, [cells.get(i, "") for i in range(max(cells) + 1)]))
    if not table:
        return []
    head = table[0][1]
    return [(n, dict(zip(head, values + [""] * (len(head) - len(values)))))
            for n, values in table[1:]]


def read_voters(path):
    """Read the eligible-voter list: a CSV file, or an Excel workbook (.xlsx, its first
    sheet). Accepts any sensible column headings.

    Returns (people, problems). A row without a usable email address is a problem, named,
    rather than something quietly dropped — a missing voter is a missing vote.
    """
    people, problems = [], []
    ext = os.path.splitext(path)[1].lower()
    if ext in UNREADABLE:
        return [], [(f"This is {UNREADABLE[ext]} ({ext}), which this program cannot read. "
                     f"Save it as an Excel workbook (.xlsx) or as CSV, then choose that file.")]
    try:
        rows = _xlsx_rows(path) if ext in EXCEL else _csv_rows(path)
    except (zipfile.BadZipFile, KeyError, StopIteration, AttributeError,
            ElementTree.ParseError) as e:
        kind = "an Excel workbook" if ext in EXCEL else "a CSV file"
        return [], [(f"{os.path.basename(path)} could not be read as {kind} "
                     f"({type(e).__name__}). Open it in Excel and save it again as .xlsx "
                     f"or CSV.")]
    if not rows:
        return [], ["The file has no rows in it."]
    headers = {}
    for k in rows[0][1]:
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
                    f"{', '.join(str(h) for h in rows[0][1])}. One of them needs to be 'email'."]
    seen = set()
    for i, row in rows:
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


#: The file a typed-in voter list is saved as, in the vote's folder.
TYPED_LIST = "typed voter list.csv"
#: The file a voter list corrected by the operator is saved as, and the copy of the list as
#: it was supplied (its own extension), both in the vote's folder.
CORRECTED_LIST = "corrected voter list.csv"
SUPPLIED_LIST = "voter list as supplied"

#: OSU's own addresses, "name.#": a name (letters; a hyphen or apostrophe may join parts), a
#: dot and a number, at osu.edu. The number has any length: OSU's own example is
#: brutus.1@osu.edu, and many long-standing accounts have one to three digits. Every voter
#: must have one (Sam's rule, 8 December 2026): Qualtrics appears to send ballots only to
#: OSU addresses.
OSU_ADDRESS = re.compile(r"[a-z]+(?:['-][a-z]+)*\.[0-9]+@osu\.edu", re.IGNORECASE)
OSU_RULE = ("Every voter's address must be an OSU name.# address: a name, a dot and a "
            "number, at osu.edu, such as rivera.1234@osu.edu or smith-jones.1@osu.edu. "
            "Qualtrics appears to send the ballot only to OSU addresses.")


def osu_problem(email):
    """None if the address is an OSU name.# address; otherwise why not, in a few words."""
    email = (email or "").strip()
    if OSU_ADDRESS.fullmatch(email):
        return None
    domain = email.rpartition("@")[2].lower()
    if domain == "buckeyemail.osu.edu":
        return "is OSU's mailbox address; use the same name.# at osu.edu instead"
    if domain != "osu.edu":
        return "is not an OSU address"
    return "is at osu.edu but is not a name.# address (a name, a dot and a number)"


def osu_problems(people):
    """One line for each voter whose address is not an OSU name.# address."""
    return [f"{p['email']} {why}" for p in people
            for why in [osu_problem(p["email"])] if why]


def as_lines(people):
    """Voters as the lines the address box reads back: 'Ana Rivera <rivera.1234@osu.edu>'."""
    out = []
    for p in people:
        name = " ".join(x for x in (p.get("firstName", ""), p.get("lastName", "")) if x)
        out.append(f"{name} <{p['email']}>" if name else p["email"])
    return "\n".join(out)
_ADDRESS = re.compile(r"[A-Za-z0-9._%+'\-]+@[A-Za-z0-9.\-]+[A-Za-z0-9]")


def voters_from_text(text):
    """The voters in addresses typed or pasted by the operator. Returns (people, problems).

    One address per line is the plain way. Also read: a name with the address, as an email
    program writes it ('Ana Rivera <rivera.1234@osu.edu>', 'Rivera, Ana <rivera.1234@osu.edu>'), and
    several addresses on a line or separated by semicolons or commas, as pasted from a To
    line. A line with no address in it is a problem, named by its line number, never
    quietly dropped; an address given twice is kept once.
    """
    people, problems, seen = [], [], set()
    parts = [(n, part) for n, raw in enumerate(text.splitlines(), start=1)
             for part in raw.split(";")]              # numbered as the operator typed them
    for n, line in parts:
        line = line.strip()
        if not line.strip(" ,"):
            continue
        found = list(_ADDRESS.finditer(line))
        if not found:
            problems.append(f"Line {n}: no email address in {line[:60]!r} — skipped.")
            continue
        start = 0
        for m in found:                               # each address, with the name before it
            name = line[start:m.start()]
            start = m.end()
            if m is found[-1]:
                name += " " + line[m.end():]          # or after it, on a line of its own
            email = m.group(0)
            if email.lower() in seen:
                problems.append(f"Line {n}: {email} appears more than once — kept only once.")
                continue
            seen.add(email.lower())
            name = " ".join(name.replace("<", " ").replace(">", " ").replace('"', " ")
                            .strip(" ,\t").split())
            if "," in name:                           # "Rivera, Ana"
                last, first = (x.strip() for x in name.split(",", 1))
            else:                                     # "Ana Rivera"
                first, _, last = name.partition(" ")
            people.append({"email": email, "firstName": first.strip(" ,"),
                           "lastName": last.strip(" ,")})
    return people, problems


def write_voter_list(path, people):
    """Write voters as the CSV this program reads (Email, First name, Last name)."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Email", "First name", "Last name"])
        for p in people:
            w.writerow([p["email"], p.get("firstName", ""), p.get("lastName", "")])
    return path


def invitation_html(title, survey_id, when=None):
    """The invitation's text, made different for every mailing.

    Qualtrics blocks an email identical to one it sent the same address in the last 12
    hours, even from another mailing ("Any identical emails sent to the same destination
    within 12 hours – even through different distributions – will be marked as duplicates
    and blocked": Qualtrics' Email Distribution Management page). With one fixed text, a
    second vote to the same faculty the same day, or a revote, was blocked whole (Sam's test,
    14 December 2026: "0 of 3 invitations sent; 3 blocked"). So the text names the vote and
    carries the ballot's reference and the time it was sent. Every voter gets the same text:
    nothing in it tells one voter from another."""
    import html
    when = when or datetime.datetime.now().astimezone()
    stamp = when.strftime("%d %B %Y, %H:%M").lstrip("0")
    return (f"<p>The ballot for <b>{html.escape(title)}</b> is open. Please vote now, "
            f"before the meeting ends.</p>"
            f"<p>${{l://SurveyLink?d=Open the ballot}}</p>"
            f"<p>The link is yours alone and works once. Your vote is anonymous.</p>"
            f"<p>Your ballot is cast only when you reach its last page and submit it. A "
            f"ballot left part way through is not counted, and neither is one still open "
            f"when the vote closes.</p>"
            f'<p style="color:#666666;font-size:smaller">Ballot {html.escape(survey_id)}, '
            f"sent {stamp}.</p>")


#: What each kind of unsent invitation means, for the operator.
UNSENT_WHY = {
    "failed": "Qualtrics could not send them",
    "bounced": "the address did not accept them",
    "blocked": "Qualtrics blocks an email identical to one it sent the same address in the "
               "last 12 hours",
    "skipped": "the university's limit on how often Qualtrics may email a person stopped them",
}


def contact_lists_of(s):
    """Every contact list a vote has made in Qualtrics, oldest first: those it remembers,
    and those its record names (a vote from before 3.1.0 remembered only the last)."""
    out = list(s.meta.get("contact_lists") or [])
    for e in s.log.entries():
        lid = (e.get("data") or {}).get("contact_list")
        if e.get("kind") == "action" and lid and e["summary"].startswith("loaded "):
            out.append(lid)
    if s.meta.get("mailing_list_id"):
        out.append(s.meta["mailing_list_id"])
    return list(dict.fromkeys(out))


def sent_failed(t):
    """Whether a mailing's totals show invitations that will never arrive (failed, bounced,
    blocked or skipped), as against ones not sent yet."""
    return any(t.get(k) for k in UNSENT_WHY)


def sent_verdict(t, invited):
    """(passed, what to say) for a mailing's totals against the number of voters invited."""
    bad = {k: t.get(k, 0) for k in UNSENT_WHY if t.get(k)}
    sent = t.get("sent", 0)
    if bad:
        what = "; ".join(f"{v} {k} ({UNSENT_WHY[k]})" for k, v in bad.items())
        return False, (f"{sent} of {invited} invitations sent; {what}. Not every voter has "
                       "their ballot, and sending again is not allowed (it would give the "
                       "others a second link), so this vote cannot go on. Abandon it, which "
                       "deletes it from Qualtrics, then begin the vote again.")
    if sent < invited:
        return False, (f"{sent} of {invited} invitations sent so far, none failed. Qualtrics "
                       "may still be sending: check again in a minute. The ballot can be "
                       "closed once every invitation has gone out.")
    return True, (f"All {invited} invitations were sent; none failed, bounced, was blocked "
                  "or skipped." + (f" ({t['complaints']} marked as junk by the recipient.)"
                                   if t.get("complaints") else ""))


#: Not a step of the session, but what next_step names when the chair's decision is what the
#: record is waiting for.
CHAIR = "chair"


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
        """The step the operator should take next, and what it will do.

        Some steps may be repeated (load the voters again, before the ballot opens), so the
        next step is the first allowed one not yet taken; a tied result calls for its revote before the
        record is sealed. Only when every allowed step has been taken is a repeat offered.
        """
        if self.s.state == "abandoned":
            return None, ("This vote was abandoned. Begin a new vote, in a new folder, on the "
                          "Start tab.")
        if self.s.meta.get("survey_id_deleted") and self.s.can("abandon")[0]:
            return "abandon", ("abandon this vote again, which finishes deleting it from "
                               "Qualtrics (an earlier attempt deleted its ballot and then "
                               "stopped), then begin it again")
        if self.s.meta.get("invitations_failed") and self.s.can("abandon")[0]:
            return "abandon", ("abandon this vote, because not every invitation was sent, "
                               "then begin it again")
        done = {h["step"] for h in self.s.meta.get("history", [])}
        tied = (self.s.meta.get("result") or {}).get("tied")
        if tied and self.s.can("revote")[0]:       # a group still level has no revote yet
            return "revote", session_mod.STEPS["revote"][2]
        if self.s.state == "counted":
            waiting = self.s.open_revotes()
            if waiting:
                return None, (f"The revote ({', '.join(waiting)}) is under way. Finish it and "
                              "seal it; then this record can be sealed.")
            final = self.s.final()
            if final and final["needs_chair"]:
                return CHAIR, ("record the chair's decision between "
                               + "; and ".join(" and ".join(g) for g in final["needs_chair"]))
        for step in session_mod.ORDER:
            if step not in done and self.s.can(step)[0]:
                return step, session_mod.STEPS[step][2]
        for step in session_mod.ORDER:
            if self.s.can(step)[0]:
                return step, session_mod.STEPS[step][2]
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
        m = self.s.meta
        title = f"{m['title']} — {', '.join(m['candidates'])}"
        order = shuffled(m["candidates"])     # a random order, set afresh for each ballot
        # Which Qualtrics account makes the ballot: asked before anything is made, so that
        # a failure here leaves nothing behind. _gone compares it when a deletion is refused.
        account = self.q.whoami().get("userId")
        sid = self.q.create_ballot(title, order,
                                   offer=session_mod.OFFER in session_mod.ballot_parts(m))
        try:
            self.s.complete("build", survey_id=sid, ballot_order=order,
                            qualtrics_user=account)
        except Exception as e:
            if self._not_recorded("survey_id", sid):   # made in Qualtrics, and not recorded
                self._discard_ballot(sid, e)
            raise
        self.s.log.note("the candidates are listed on the ballot in a random order, set for "
                        "this ballot: " + ", ".join(order), ballot_order=order)
        return sid

    def _not_recorded(self, key, made):
        """Whether session.json, as the folder holds it now, lacks something just made in
        Qualtrics (key: where its id is kept, alone or in a list). The folder decides, not
        this copy's memory of it; if the folder cannot be read, the answer is no, and what
        was made is left alone (tools/qualtrics_leftovers.py finds anything left over)."""
        try:
            with open(self.s.path("session.json"), encoding="utf-8") as fh:
                held = json.load(fh).get(key)
        except (OSError, ValueError, AttributeError):
            return False
        return made not in held if isinstance(held, list) else made != held

    def _discard_ballot(self, sid, why):
        """Delete a ballot just made in Qualtrics which this vote's folder could not record
        (session.json could not be written). Left there, nothing would know of it: building
        again makes another, and abandoning the vote would not delete this one. If Qualtrics
        will not delete it either, say so, with what removes it."""
        try:
            self.q.delete_survey(sid)
        except QualtricsError as e:
            if e.status != 404:
                with contextlib.suppress(Exception):
                    self.s.log.problem("a ballot made in Qualtrics could not be recorded in "
                                       "this folder, and could not be deleted from Qualtrics "
                                       "again", survey_id=sid, error=str(e))
                raise StepError(
                    "The ballot was made in Qualtrics, but this vote's folder could not "
                    f"record it ({why}), and Qualtrics then refused to delete it. It holds "
                    f"no votes. Its survey is {sid}: tell whoever looks after the program, "
                    "who can remove it (tools/qualtrics_leftovers.py).") from e
        with contextlib.suppress(Exception):
            self.s.log.note("a ballot made in Qualtrics could not be recorded in this folder, "
                            "so it was deleted from Qualtrics again; nothing was built",
                            survey_id=sid)

    def readable_report(self):
        """The path of the sealed record's readable copy (audit_report.html). If a stop or
        a failed write left it unwritten, it is written now. None if the record is not
        sealed, or the copy cannot be written: the record stands without it."""
        path = os.path.join(self.folder, "audit_report.html")
        if os.path.exists(path):
            return path
        if self.s.state != "archived":
            return None
        with contextlib.suppress(Exception), contextlib.redirect_stdout(io.StringIO()):
            audit_report.render(self.folder)
        return path if os.path.exists(path) else None

    def preflight(self):
        """Check the built ballot against every requirement. Only a pass moves things on."""
        self.s.require("preflight")
        passed, checks = self.q.preflight(
            self.s.meta["survey_id"], expected_names=self.s.meta["candidates"],
            offer=session_mod.OFFER in session_mod.ballot_parts(self.s.meta))
        self.s.record_preflight(passed, checks)
        return passed, checks

    def save_typed_voters(self, people):
        """Keep a voter list the operator typed in as a file in the vote's folder, so it is
        loaded, checked and sealed exactly as a list that came as a file. Returns its path.
        Only while the voter list may be loaded: never into a vote that is open or over."""
        self.s.require("load_voters")
        path = write_voter_list(self.s.path(TYPED_LIST), people)
        self.s.log.note(f"the operator typed in a voter list of {len(people)}",
                        file=TYPED_LIST, voters=len(people))
        return path

    def save_corrected_voters(self, people, supplied):
        """Keep a voter list the operator corrected as a file in the vote's folder, with a
        copy of the list as it was supplied, so the record shows both. Returns its path.
        Only while the voter list may be loaded: never into a vote that is open or over."""
        self.s.require("load_voters")
        kept = None
        if supplied and os.path.exists(supplied) \
                and os.path.dirname(os.path.abspath(supplied)) != os.path.abspath(self.folder):
            ext = os.path.splitext(supplied)[1].lower()
            kept = self.s.path(SUPPLIED_LIST + (ext if ext in EXCEL else ".csv"))
            shutil.copyfile(supplied, kept)
        path = write_voter_list(self.s.path(CORRECTED_LIST), people)
        self.s.log.note(f"the operator corrected the voter list ({len(people)} voters) so that "
                        f"every address is an OSU name.# address", file=CORRECTED_LIST,
                        supplied=os.path.basename(supplied or ""),
                        supplied_kept_as=os.path.basename(kept) if kept else None,
                        voters=len(people))
        return path

    def load_voters(self, csv_path, require_osu=True):
        """Load the voters into a contact list of their own. Every address must be an OSU
        name.# address (OSU_RULE); a list with any other is refused, whole, saying which.
        require_osu=False is for tools/live_dry_run.py's placeholder addresses only, and the
        record says it was skipped."""
        self.s.require("load_voters")
        people, problems = read_voters(csv_path)
        if not people:
            self.s.log.problem("the voter list could not be used", path=csv_path,
                               problems=problems)
            raise StepError("No usable voters in that file.\n\n" + "\n".join(problems))
        if require_osu:
            bad = osu_problems(people)
            if bad:
                self.s.log.problem(f"{len(bad)} address(es) in the voter list are not OSU "
                                   f"name.# addresses; nothing was loaded", path=csv_path,
                                   problems=bad)
                raise StepError(OSU_RULE + f"\n\n{len(bad)} address(es) to correct:\n"
                                + "\n".join(bad[:12]) + ("\n…" if len(bad) > 12 else ""))
        else:
            self.s.log.note("the check that every address is an OSU name.# address was "
                            "skipped (placeholder addresses, for a dry run)")
            self.s.meta["placeholder_voters"] = True   # a dry run: nobody is invited
        # The vote's folder holds what went in as well as what came out, so the list is
        # copied in beside the ballots rather than merely pointed at. A year later the
        # original may be anywhere, or gone.
        ext = os.path.splitext(csv_path)[1].lower()
        kept = self.s.path("voters" + (ext if ext in EXCEL else ".csv"))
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
        made = self.s.meta.setdefault("contact_lists", [])
        made.append(lid)
        try:
            self.s.save()
        except Exception:
            # Made in Qualtrics and not recorded here: delete it again (it is still empty),
            # so nothing is left there that this folder does not know of. If it cannot be
            # deleted, this copy remembers it, and deletes it with the vote's other lists.
            if self._not_recorded("contact_lists", lid):
                with contextlib.suppress(Exception):
                    self.q.delete_contact_list(dirid, lid)
                    made.remove(lid)
            raise
        added, bad = self.q.add_contacts(dirid, lid, people)
        self.s.log.action(f"loaded {added} voters into the contact list",
                          directory=dirname, contact_list=lid, loaded=added,
                          rejected=len(bad))
        self.s.complete("load_voters", directory_id=dirid, mailing_list_id=lid,
                        voters_loaded=added)
        # A list loaded again, to correct it, replaces the one before: that one is deleted
        # from Qualtrics now, not left behind (Sam's test, 14 December 2026, left one). One
        # that cannot be deleted now is deleted when the vote is sealed or abandoned.
        for old in contact_lists_of(self.s):
            if old != lid:
                self._delete_list(self.s, old, "the earlier voter list (the contact list), "
                                               "replaced by this one,", strict=False)
        return added, problems

    def _remove(self, s, kind, ident):
        """Delete a vote's survey ("survey") or one of its contact lists ("contact list")
        from Qualtrics. Returns "deleted", or "already gone" when Qualtrics no longer has
        it. Raises QualtricsError when Qualtrics refuses and still has it, or when it cannot
        be told which.

        A second try at deleting is how a vote goes on after a deletion that Qualtrics made
        and this folder could not record, so "already gone" must be recognised. Qualtrics
        answers 404 to a second DELETE, of a survey or of a contact list (the live dry run,
        15 December 2026), and a 404 is taken as gone. No other refusal is, by itself: 403
        "forbidden" is what Qualtrics tells an account without the right, and also what it
        says when asked to show a survey that is deleted. Such a refusal is settled by
        _gone. Neither is believed from another account's keys, which cannot see this
        vote."""
        directory = None
        try:
            if kind == "survey":
                self.q.delete_survey(ident)
            else:
                directory = s.meta.get("directory_id") or self.q.default_directory()[0]
                self.q.delete_contact_list(directory, ident)
            return "deleted"
        except QualtricsError as e:
            if e.status is None or not 400 <= e.status < 500:
                raise                             # no answer, or Qualtrics failing: try again
            if self._other_account(s):
                raise QualtricsError(
                    f"{e}\n\nThe Qualtrics keys in use are not those of the account that "
                    "made this vote, so the program cannot tell whether this is still in "
                    "Qualtrics. Use the keys of the account that made the vote, then try "
                    "again.", status=e.status, code=e.code, request_id=e.request_id) from e
            if e.status == 404 or self._gone(s, kind, ident, directory, refusal=e):
                return "already gone"
            raise

    def _other_account(self, s):
        """Are the keys in use another Qualtrics account's than the one that made this
        vote's ballot? False when the vote does not say which made it (one built before
        3.2.0). Raises QualtricsError if Qualtrics cannot be asked who the keys belong to."""
        made_by = s.meta.get("qualtrics_user")
        return bool(made_by) and self.q.whoami().get("userId") != made_by

    def _gone(self, s, kind, ident, directory=None, refusal=None):
        """Qualtrics refused to delete this, or to say how many ballots it holds: is it in
        fact gone? True only when Qualtrics will not show it and does not list it among what
        the account holds, and the keys are those of the account that made the vote. Any
        doubt is a no, and the refusal stands. A yes is written to the vote's record."""
        try:
            if self._other_account(s):
                return False
            if kind == "survey":
                gone = self.q.survey_gone(ident)
            else:
                gone = self.q.contact_list_gone(
                    directory or s.meta.get("directory_id") or self.q.default_directory()[0],
                    ident)
        except QualtricsError:
            return False
        if gone:
            s.log.note(f"Qualtrics refused a request about the {kind} {ident}, will not show "
                       f"it, and does not list it among those the account holds: it is "
                       f"already gone from Qualtrics",
                       refused=str(refusal) if refusal else None,
                       **{kind.replace(" ", "_"): ident})
        return gone

    def _delete_list(self, s, lid, what, strict=True):
        """Delete one of a vote's contact lists from Qualtrics and record it (something
        already gone counts as deleted). strict: raise if Qualtrics refuses; otherwise record
        the problem and carry on. Returns how it went, or None if it was already done."""
        gone = s.meta.setdefault("contact_lists_deleted", [])
        if lid in gone:
            return None
        try:
            how = self._remove(s, "contact list", lid)
        except QualtricsError as e:
            s.log.problem(f"could not delete {what} from Qualtrics", error=str(e),
                          contact_list=lid)
            s.save()
            if strict:
                raise
            return "not deleted"
        gone.append(lid)
        if lid == s.meta.get("mailing_list_id"):
            s.meta["mailing_list_id_deleted"] = audit._utc()
        s.log.action(f"{what} {how} from Qualtrics", contact_list=lid)
        s.save()
        return how

    def open_ballot(self):
        self.s.require("open")
        self.q.activate(self.s.meta["survey_id"])
        self.s.complete("open")
        return True

    def invite(self, subject=None, body_html=None, from_name="Department of Sociology",
               from_email="noreply@qemailserver.com", confirmed_by=None):
        """Send every voter their invitation, once.

        The attempt is written to the record before Qualtrics is asked, so that an attempt
        which ends without an answer (the connection lost, the program closed) is not simply
        made again: that would give every voter a second link. On the next try the program
        asks Qualtrics which mailings it holds for this ballot, takes up the one it finds,
        and sends only if there is none."""
        self.s.require("invite")
        m = self.s.meta
        n = m.get("voters_loaded", 0)
        if m.get("invite_attempt"):
            did = self._earlier_mailing()
            if did:
                return did
        if confirmed_by is not None:
            self.s.log.confirm(f"Send the ballot to {n} voters now?", confirmed_by)
        subject = subject or f"Faculty vote: {m['title']}"
        # Made different for every mailing, or Qualtrics blocks a second vote to the same
        # faculty within 12 hours as a duplicate (invitation_html says more).
        body_html = body_html or invitation_html(m["title"], m["survey_id"])
        if "${l://SurveyLink" not in body_html:
            raise StepError("The invitation text has no ballot link in it. It must contain\n"
                            "    ${l://SurveyLink?d=Open the ballot}\n"
                            "or the voters will receive an email with no way to vote.")
        m["invite_attempt"] = {"at": audit._utc(), "epoch": time.time(), "subject": subject,
                               "text": body_html}
        try:
            self.s.save()
            self.s.log.action(f"about to send the invitations to {n} voters", subject=subject)
        except Exception:
            # The record could not be written, and Qualtrics has not been asked for
            # anything yet: there is no mailing to look for, so the note of an attempt goes.
            m.pop("invite_attempt", None)
            try:
                self.s.save()
            except (OSError, StepError):
                pass                       # the next try asks Qualtrics first, which is safe
            raise
        try:
            did = self.q.send_invitations(m["survey_id"], m["mailing_list_id"], subject,
                                          body_html=body_html, from_name=from_name,
                                          from_email=from_email)
        except QualtricsError as e:
            if e.status is not None and 400 <= e.status < 500:
                # Qualtrics answered, and refused: nothing was sent, so it may be tried again.
                m.pop("invite_attempt", None)
                self.s.log.note("Qualtrics refused the request to send the invitations, so "
                                "none was sent")
                self.s.save()
                raise
            self.s.log.problem("the request to send the invitations ended without an answer "
                               "from Qualtrics, so it is not known whether they went out",
                               error=str(e))
            raise QualtricsError(
                "The request to send the invitations ended without an answer from Qualtrics, "
                "so it is not known whether they went out. Nothing has been sent twice. Wait "
                "a minute, then send again: the program first asks Qualtrics whether it took "
                f"the first request, and sends only if it did not.\n\n{e}") from e
        # The note of the attempt goes only as the step is saved: if the step cannot be
        # saved, the next try still knows to ask Qualtrics before sending anything.
        self.s.complete("invite", distribution_id=did, invited=n, subject=subject,
                        invitations_sent=False, invitation_text=body_html,
                        invite_attempt=session_mod.DROP)
        return did

    def _earlier_mailing(self):
        """After an attempt to send that ended without an answer: ask Qualtrics which
        mailings it holds for this ballot. One: it went out, so it is taken up as this
        vote's mailing and nothing is sent again (returns its id). None, and long enough
        ago: nothing was sent, so sending may go ahead (returns None). Otherwise refuses."""
        m = self.s.meta
        was = m["invite_attempt"]
        found = [d for d in self.q.invitations_for(m["survey_id"])
                 if d.get("mailing_list") in (None, m.get("mailing_list_id"))]
        if len(found) > 1:
            m["invitations_failed"] = True
            self.s.log.problem(f"Qualtrics holds {len(found)} mailings for this ballot, so "
                               "voters may hold more than one link",
                               mailings=[d["id"] for d in found])
            self.s.save()
            raise StepError(f"Qualtrics holds {len(found)} mailings for this ballot, so voters "
                            "may hold more than one link each. This vote cannot go on. Abandon "
                            "it, which deletes it from Qualtrics, then begin the vote again.")
        if found:
            did = found[0]["id"]
            self.s.log.note("the earlier request to send the invitations did reach Qualtrics "
                            "(it holds the mailing), so nothing is sent again",
                            distribution_id=did, first_tried=was.get("at"))
            self.s.complete("invite", distribution_id=did, invited=m.get("voters_loaded", 0),
                            subject=was.get("subject"), invitations_sent=False,
                            invitation_text=was.get("text"),
                            invite_attempt=session_mod.DROP)
            return did
        waited = time.time() - float(was.get("epoch") or 0)
        if waited < RESEND_AFTER:
            raise StepError(
                "The first request to send the invitations ended without an answer, and "
                "Qualtrics does not show a mailing for this ballot yet. It may still appear. "
                f"Wait {int(RESEND_AFTER - waited) + 1} seconds and send again: nothing is "
                "sent twice.")
        self.s.log.note("Qualtrics holds no mailing for this ballot, so the earlier request "
                        "to send the invitations did not reach it; sending now",
                        first_tried=was.get("at"))
        return None

    def check_sent(self):
        """Ask Qualtrics whether every invitation went out. The ballot cannot be closed until
        a check finds every one sent and none failed, bounced, blocked or skipped (Sam's
        rule, 8 December 2026). Only the mailing's totals are read, never who was sent
        what. Returns (passed, what to tell the operator, the totals)."""
        self.s.require("confirm_sent")
        n = self.s.meta.get("invited", 0)
        t = self.q.invitation_totals(self.s.meta["distribution_id"], self.s.meta["survey_id"])
        passed, text = sent_verdict(t, n)
        self.s.log.append("invitations", text, passed=passed, invited=n, **t)
        if passed:
            self.s.complete("confirm_sent", invitations_sent=True, sent_totals=t)
        else:
            self.s.meta["invitations_sent"] = False
            # Some will never arrive: the way on is to abandon the vote and begin again.
            self.s.meta["invitations_failed"] = sent_failed(t)
            self.s.save()
        return passed, text, t

    def abandon(self, reason, confirmed_by=None):
        """Abandon a vote that cannot go on: delete its ballot (the survey) and every contact
        list it made from Qualtrics, and record why. Its folder stays, as the record of what
        happened; the vote is begun again in a new folder. Not once the ballot is closed:
        from there its ballots are downloaded, counted and sealed.

        If Qualtrics refuses a deletion, the vote is not abandoned and nothing is lost: try
        again. Returns what was deleted, as lines to show."""
        self.s.require("abandon")
        reason = (reason or "").strip()
        if not reason:
            raise StepError("Say why the vote is being abandoned: it goes in the record.")
        if confirmed_by is not None:
            self.s.log.confirm("Abandon this vote, deleting it from Qualtrics?", confirmed_by)
        m, done = self.s.meta, []
        if m.get("survey_id") and not m.get("survey_id_deleted"):
            try:
                how = self._remove(self.s, "survey", m["survey_id"])
            except QualtricsError as e:
                self.s.log.problem("could not delete the ballot (the survey) from "
                                   "Qualtrics, so the vote is not abandoned", error=str(e),
                                   survey_id=m["survey_id"])
                self.s.save()
                raise QualtricsError(f"Could not delete the ballot from Qualtrics, so the "
                                     f"vote is not abandoned. Try again; nothing is "
                                     f"lost.\n\n{e}") from e
            m["survey_id_deleted"] = audit._utc()
            self.s.log.action(f"the ballot (the survey) {how} from Qualtrics",
                              survey_id=m["survey_id"])
            self.s.save()
            done.append(f"the ballot (the survey): {how}")
        for lid in contact_lists_of(self.s):
            how = self._delete_list(self.s, lid, "a voter list (contact list) of this vote")
            if how:
                done.append(f"the voter list {lid}: {how}")
        self.s.log.note(f"the vote is abandoned: {reason}", reason=reason)
        self.s.complete("abandon", abandoned_at=audit._utc(), abandon_reason=reason)
        return done

    def progress(self):
        """How the vote is going. Logged, so the record shows what was seen and when."""
        c = self.q.counts(self.s.meta["survey_id"])
        eligible = self.s.meta["eligible"]
        c["eligible"] = eligible
        c["quorum"] = self.s.meta["quorum"]
        c["quorum_met"] = c["finished"] >= self.s.meta["quorum"]
        self.s.log.note(f"{c['finished']} of {eligible} have voted"
                        + (f"; {c['test']} test response(s), not counted" if c["test"] else ""),
                        **c)
        return c

    def close_ballot(self):
        self.s.require("close")
        before = self.q.counts(self.s.meta["survey_id"])
        self.q.deactivate(self.s.meta["survey_id"])
        after = self.q.counts(self.s.meta["survey_id"])
        if before.get("test"):
            self.s.log.note(
                f"{before['test']} test response(s) were in Qualtrics when the vote was closed "
                f"(previews, test or API responses); they are not ballots and are not counted",
                test=before["test"])
        self.s.complete("close", closed_with=after.get("finished"))
        return after

    def download(self, wait=time.sleep):
        """Download the ballots, take out their times (and any identifying column), and store
        them, read-only. The download itself is a temporary file, deleted at once.

        Before anything is stored, the ballots in the download are counted against the
        number Qualtrics says it holds. If the download has fewer, it is asked for again (an
        export can run behind for a moment); if it still has fewer, nothing is stored and
        the step may be taken again. If an earlier attempt stored the ballots and stopped
        before recording the step, they are not downloaded again."""
        self.s.require("download")
        if self.s.responses_stored():
            self.s.log.note("the ballots were already stored by an earlier attempt, which "
                            "stopped before recording the step; they were not downloaded "
                            "again")
        else:
            self._fetch_ballots(wait)
        n = os.path.getsize(self.s.path("responses.csv"))
        stored = self._ballots_in(self.s.path("responses.csv"))
        self.s.complete("download", bytes=n, ballots_stored=stored)
        return self.s.path("responses.csv"), n

    def _ballots_in(self, path):
        """How many voters' responses a stored or downloaded export holds, or None if it
        cannot be read (the count will say why). This is the number to set against what
        Qualtrics says it holds, so it includes any response never submitted: those are
        left out of the count, but they are in the file, and Qualtrics may count them."""
        names = (self.s.meta["candidates"] if session_mod.ranking_only(self.s.meta) else None)
        try:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                _, ballots, left_out = tally.read_qualtrics_full(fh, quiet=True, names=names)
            return len(ballots) + sum(1 for _, why in left_out if why == tally.UNFINISHED)
        except (tally.CountError, OSError, ValueError):
            return None

    def _fetch_ballots(self, wait):
        tmp = self.s.path("_download.csv")
        kept = self.s.path("_ballots.csv")
        sid = self.s.meta["survey_id"]
        try:
            for i, pause in enumerate((0,) + tuple(EXPORT_WAITS)):
                if pause:
                    wait(pause)
                self.q.export_responses(sid, tmp)
                removed = strip_columns(tmp, kept,
                                        TIME_COLUMNS + tuple(report.IDENTIFIER_COLUMNS))
                held, got = self.q.counts(sid).get("finished") or 0, self._ballots_in(kept)
                if got is None or got >= held:
                    break
                self.s.log.note(f"the download holds {got} ballots, but Qualtrics says it has "
                                f"{held}; " + ("asking for it again"
                                               if i < len(EXPORT_WAITS) else "giving up"),
                                downloaded=got, qualtrics=held)
            else:
                self.s.log.problem(f"the download still holds fewer ballots ({got}) than "
                                   f"Qualtrics says it has ({held}); nothing was stored",
                                   downloaded=got, qualtrics=held)
                raise QualtricsError(
                    f"Qualtrics says it holds {held} ballots, but its download has only "
                    f"{got}. Nothing has been stored, and nothing is lost: the ballots are "
                    f"still in Qualtrics. Wait a minute, then download again.")
            closed_with = self.s.meta.get("closed_with")
            if closed_with is not None and held > closed_with:
                self.s.log.problem(f"Qualtrics held {closed_with} ballots when the vote was "
                                   f"closed, and {held} when they were downloaded: "
                                   f"{held - closed_with} arrived after closing",
                                   at_closing=closed_with, at_download=held)
                self.s.meta["arrived_after_closing"] = held - closed_with
            self.s.meta["ballots_in_qualtrics"] = held
            identifiers = [c for c in removed if c in report.IDENTIFIER_COLUMNS]
            if identifiers:
                self.s.meta["identifiers_removed"] = identifiers
                self.s.log.problem(
                    "the download carried voter identifiers, so anonymising was not on; they "
                    "were removed before the ballots were stored", columns=identifiers)
            self.s.log.note("before storing the ballots, removed their times (when each was "
                            "started and submitted)" + (" and voter identifiers"
                                                         if identifiers else ""),
                            removed=removed)
            # What was found is saved before the ballots are stored: a later try that finds
            # them stored does not download again, and must still know it.
            self.s.save()
            self.s.record_responses(kept)
        finally:
            for p in (tmp, kept):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def export_checks(self):
        """The checks on the stored ballots, with the one the stored file cannot show: voter
        identifiers found in the download (they were removed before storing)."""
        m = self.s.meta
        try:
            checks = report.check_export(
                self.s.path("responses.csv"), m["eligible"],
                names=m["candidates"] if session_mod.ranking_only(m) else None)
        except tally.CountError as e:
            checks = [("PROBLEM", f"The stored ballots cannot be read: {e}")]
        late = m.get("arrived_after_closing")
        if late:
            checks.append(("PROBLEM", (f"{late} ballot(s) reached Qualtrics after the vote was "
                                       f"closed. They are in the stored file and are counted; "
                                       f"the chair should know.")))
        found = m.get("identifiers_removed")
        if found:
            # The stored file has had them removed, so its own check finds none: that line
            # would contradict this one.
            checks = [c for c in checks if not c[1].startswith("No voter identifiers")]
            checks.insert(0, ("PROBLEM", "The download carried voter identifiers ("
                              + ", ".join(found) + "), so Anonymize responses was not on when "
                              "these ballots were cast and the ballot was not secret. They were "
                              "removed before the ballots were stored."))
        return checks

    def check_data(self):
        """Look at the downloaded ballots before counting them."""
        checks = self.export_checks()
        self.s.log.note("checked the downloaded ballots", checks=checks)
        return checks

    def count(self):
        self.s.require("count")
        m = self.s.meta
        path = self.s.path("responses.csv")
        revote = bool(m.get("parent"))            # candidates it leaves level: the chair
        names = m["candidates"] if session_mod.ranking_only(m) else None
        try:
            with open(path, encoding="utf-8-sig", newline="") as fh:
                got, rows = tally.read_qualtrics(fh, quiet=True, names=names)
            a = tally.analyze(got, rows, rank_only=names is not None)
            txt, html = report.build_report(path, eligible=m["eligible"], title=m["title"],
                                            survey_id=m.get("survey_id"),
                                            checks=self.export_checks(), revote=revote,
                                            names=names)
        except tally.CountError as e:
            self.s.log.problem("the stored ballots could not be counted", reason=str(e))
            raise StepError(
                f"The ballots could not be counted: {e}\n\nNothing has been deleted from "
                "Qualtrics, and the ballots are in this vote's folder as they were "
                "downloaded. Change nothing in the folder, and tell whoever looks after the "
                "program.") from e
        if names is None and sorted(got) != sorted(m["candidates"]):
            self.s.log.problem("the ballots name other candidates than this vote's",
                               in_the_ballots=got, in_the_vote=m["candidates"])
            raise StepError(
                "The ballots downloaded are about " + ", ".join(got) + ", not this vote's "
                "candidates (" + ", ".join(m["candidates"]) + "). Nothing has been deleted "
                "from Qualtrics. Change nothing in the folder, and tell whoever looks after "
                "the program.")
        status = report.status_line(a, revote, m["eligible"])
        for name, data in (("result.txt", txt), ("result.html", html)):
            with open(self.s.path(name), "w", encoding="utf-8") as fh:
                fh.write(data)
        self.s.record_result(a, status, [self.s.path("result.txt"),
                                         self.s.path("result.html")])
        return a, status

    def needs_revote(self):
        """Whether a revote is to be started now: the count left a group of candidates
        level, quorum was met, and that group has had no revote that decided (every tie is
        broken, wherever it sits). Not for a revote's own result: the chair places those."""
        return any(stage == "open" for _, stage, _ in self.s.revote_groups())

    def needs_chair(self):
        """The groups a revote left level, whose order the chair has yet to decide."""
        final = self.s.final() if self.s.state == "counted" else None
        return [list(g) for g in final["needs_chair"]] if final else []

    def record_chair_decision(self, order, reasons, chair):
        """Record the chair's decision between candidates a revote left level."""
        return self.s.record_chair_decision(order, reasons, chair)

    def tie_stage(self):
        """Where this vote stands with candidates left level, for the windows (one of
        guide.TIE_STAGES): None, not counted; "none", nothing to revote (no tie, or below
        quorum, or a revote that decided); "level", this is a revote and it left them level;
        "start", a level group needs its revote started; "under_way", a revote is running;
        "chair", the chair's decision is awaited; "done", every tie is decided."""
        m = self.s.meta
        res = m.get("result")
        if not res:
            return None
        if res.get("quorum_met") is False or not res.get("tied"):
            return "none"
        if m.get("parent"):
            return "level"
        stages = [stage for _, stage, _ in self.s.revote_groups()]
        if "under_way" in stages:
            return "under_way"
        if "open" in stages:
            return "start"
        return "chair" if self.needs_chair() else "done"

    def start_revote(self):
        """Begin the revote for the next group still level. Returns a VoteRun for it."""
        child = self.s.start_revote()
        run = VoteRun(child, self.q.client_id, self.q.client_secret, self.q.datacenter,
                      base_url=self.q._base_url or None)
        return run

    def remove_from_qualtrics(self):
        """Delete this vote's survey (its ballots and invitation records) and its contact list
        (the voter list) from Qualtrics, and those of any revote whose ballots are already
        downloaded. The ballots are kept, as downloaded, in each vote's own folder.

        A survey whose ballots have not been downloaded is never deleted. Something already
        gone from Qualtrics counts as deleted. Each deletion is written to its own vote's
        record. Raises QualtricsError if a deletion fails: the caller does not seal.
        """
        sessions = [self.s]
        for child in self.s.meta.get("revotes", []):
            folder = os.path.join(self.s.folder, child)
            if os.path.exists(os.path.join(folder, "session.json")):
                sessions.append(Session.load(folder, operator_name=self.s.operator_name))
        done = []
        for s in sessions:
            m = s.meta
            if m.get("state") not in ("downloaded", "counted", "archived"):
                continue                                  # its ballots are not safe yet
            for key, kind, what in (
                    ("survey_id", "survey", "the ballot (the survey)"),
                    ("mailing_list_id", "contact list", "the voter list (the contact list)")):
                if not m.get(key) or m.get(f"{key}_deleted"):
                    continue
                try:
                    how = self._remove(s, kind, m[key])
                except QualtricsError as e:
                    s.log.problem(f"could not delete {what} from Qualtrics", error=str(e),
                                  **{key: m[key]})
                    s.save()
                    raise QualtricsError(
                        f"Could not delete {what} of '{m['title']}' from Qualtrics, so the "
                        f"record is not sealed. Try sealing again; nothing is lost.\n\n"
                        f"{e}") from e
                m[f"{key}_deleted"] = audit._utc()
                s.log.action(f"{what} {how} from Qualtrics; the ballots are kept in this "
                             f"folder", **{key: m[key]})
                s.save()
                done.append(f"{what} of '{m['title']}': {how}")
            for lid in contact_lists_of(s):       # any list loaded before the last one
                if lid != m.get("mailing_list_id"):
                    how = self._delete_list(s, lid, "an earlier voter list (contact list)")
                    if how:
                        done.append(f"an earlier voter list of '{m['title']}': {how}")
        return done

    def verify_before_deleting(self):
        """Check the record in this folder, and every revote's, as verify_audit does. Returns
        (failures, sessions checked), each failure as (folder name, check, detail). The record
        is not sealed yet, so the manifest check is only a note here."""
        collected = verify_audit.verify_session(self.s.folder)
        return ([(os.path.basename(f), c, d) for f, rep in collected
                 for lvl, c, d in rep.rows if lvl == verify_audit.FAIL], len(collected))

    def _nothing_left_behind(self):
        """Before the vote is deleted from Qualtrics: ask how many ballots it holds, and
        refuse if that is more than are stored here (one that arrived after the download
        would be lost for good). A vote already gone from Qualtrics has nothing to lose."""
        m = self.s.meta
        if not m.get("survey_id") or m.get("survey_id_deleted"):
            return
        stored = self._ballots_in(self.s.path("responses.csv"))
        if stored is None:
            stored = (m.get("result") or {}).get("ballots")
        try:
            held = self.q.counts(m["survey_id"]).get("finished") or 0
        except QualtricsError as e:
            if e.status == 404 or (e.status is not None and 400 <= e.status < 500
                                   and self._gone(self.s, "survey", m["survey_id"],
                                                  refusal=e)):
                return                              # already gone
            raise QualtricsError(
                "Could not ask Qualtrics how many ballots it holds, so nothing has been "
                f"deleted and nothing has been sealed. Try sealing again.\n\n{e}") from e
        if stored is not None and held > stored:
            self.s.log.problem(f"Qualtrics holds {held} ballots and this folder holds "
                               f"{stored}, so nothing was deleted from Qualtrics and nothing "
                               f"was sealed", qualtrics=held, stored=stored)
            raise StepError(
                f"Qualtrics now holds {held} ballots, but this folder holds {stored}: a ballot "
                "reached Qualtrics after the download. Nothing has been deleted from "
                "Qualtrics and nothing has been sealed, so nothing is lost. Change nothing in "
                "the folder, and tell whoever looks after the program.")
        self.s.log.note(f"Qualtrics holds {held} ballots and this folder holds {stored}: "
                        f"nothing would be left behind", qualtrics=held, stored=stored)

    def archive(self):
        """Verify the record in this folder; only if it verifies, delete the vote from
        Qualtrics; then seal the record, write the readable report, and verify it again.

        Qualtrics holds the only other copy of the ballots, so it is deleted only once the
        copy here is proven whole: the log unbroken, the ballots byte for byte as stored,
        and the count reproduced from them. If any check fails, nothing is deleted and nothing
        sealed. Nothing is sealed unless the deletion succeeded."""
        self.s.require("archive")
        # A revote's last step may have been saved and not logged (the program stopped
        # there): opening its record enters it, so that it verifies.
        self.s.reconcile_revotes()
        # An earlier attempt to seal may have deleted the vote from Qualtrics and then
        # stopped: what is said below is then about that, not about ballots still there.
        gone = bool(self.s.meta.get("survey_id_deleted"))
        failures, checked = self.verify_before_deleting()
        if failures:
            self.s.log.problem("the record in this folder did not verify, so nothing was "
                               + ("sealed" if gone else
                                  "deleted from Qualtrics and nothing was sealed"),
                               failures=[f"{n}: {c}: {d}" for n, c, d in failures])
            raise StepError(
                "The record in this folder did not verify, so "
                + ("nothing has been sealed. An earlier attempt to seal already deleted the "
                   "vote from Qualtrics; the ballots are in this folder.\n\n" if gone else
                   "nothing has been deleted from Qualtrics and nothing has been sealed. The "
                   "ballots are still in Qualtrics.\n\n")
                + "".join(f"  {n}: {c}: {d}\n" for n, c, d in failures)
                + "\nChange nothing in the folder, and tell whoever looks after the program.")
        self.s.log.note("the record in this folder verified, so "
                        + ("it may be sealed (the vote was deleted from Qualtrics by an "
                           "earlier attempt to seal)" if gone else
                           "the vote may be deleted from Qualtrics"), sessions=checked)
        self._nothing_left_behind()
        deleted = self.remove_from_qualtrics()
        notes, manifest, whole = [], None, True
        try:
            manifest = self.s.archive()
        except OSError as e:
            if self.s.state != "archived":
                raise StepError(
                    "The record could not be sealed, because a file in the vote's folder "
                    "could not be written. The vote is already deleted from Qualtrics; its "
                    f"ballots are safe in this folder. Seal the record again.\n\n{e}") from e
            # Sealed: session.json says so and the manifest is written. What failed is the
            # log's last entry, which is entered now, or when the vote is next opened.
            try:
                self.s.reconcile()
            except OSError as e2:
                whole = False
                notes.append("The record is sealed, but the last entry of its log could not "
                             "be written. It is written when the vote is next opened, and "
                             "the readable copy of the record (audit_report.html) with it; "
                             f"check the record again then.\n\n{e2}")
            try:
                with open(self.s.path("manifest.json"), encoding="utf-8") as fh:
                    manifest = json.load(fh)
            except (OSError, ValueError):
                manifest = {"files": [], "final": self.s.meta.get("final")}
        # From here the record is sealed, and nothing below can unseal it: a failure is a
        # note about a sealed record, never a failure to seal.
        out = None
        try:
            if whole:           # not of a record whose log lacks its last entry: it would
                out, _ = audit_report.render(self.s.folder)   # say the record fails
        except Exception as e:  # noqa: BLE001  (a readable copy; the record stands without it)
            notes.append("The record is sealed, but its readable copy (audit_report.html) "
                         "could not be written. It is written when the record is next "
                         f"opened.\n\n{e}")
        # A revote sealed just as the program stopped may lack its readable copy.
        for child, m in self.s._children():
            if whole and m and m.get("state") == "archived" \
                    and not os.path.exists(self.s.path(child, "audit_report.html")):
                with contextlib.suppress(Exception), contextlib.redirect_stdout(io.StringIO()):
                    audit_report.render(self.s.path(child))
        collected = verify_audit.verify_session(self.s.folder)
        rows = [r for _, rep in collected for r in rep.rows]
        failures = [r for r in rows if r[0] == verify_audit.FAIL]
        return {"manifest": manifest, "report": out, "verified": not failures,
                "failures": failures, "sessions": len(collected), "deleted": deleted,
                "final": manifest.get("final"), "notes": notes}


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
