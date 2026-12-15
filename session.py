#!/usr/bin/env python3
"""
session.py — one vote, as a folder on disk.

A session is the unit of record. Everything about one ballot lives in one directory:

    sessions/2027-02-11_soc-search/
        session.json        what this vote is, and which step it has reached
        audit.jsonl         the hash-chained log of everything that happened
        responses.csv       the ballots as downloaded, without their times; read-only
        result.txt
        result.html         the written result of this ballot, the result first
        final_result.txt
        final_result.html   the whole vote's result, if there was a revote (written at
                            sealing): the final result first, then every step in full
        audit_report.html   the log, rendered for a human
        revote-1/           a nested session, same shape, for each revote that was needed

The steps run in a fixed order and the session refuses to skip one. That is deliberate: it
means the record cannot show invitations going out before the ballot was checked, or a result
counted before voting closed, because those sequences cannot happen.

Nothing here talks to Qualtrics. It holds the state; the app does the work.
"""
import copy
import datetime
import json
import os
import re
import shutil
import time

import audit
import report

SCHEMA = 1

#: What a ballot asks. A first vote asks both parts; a vote on one candidate has nothing to
#: rank; a revote asks for the ranking only (who qualifies was settled by the first vote).
OFFER, RANKING = "offer", "ranking"


def ballot_parts(meta):
    """The parts this vote's ballot asks (a record from before 3.2.0 does not say: both)."""
    return tuple(meta.get("ballot_parts") or (OFFER, RANKING))


def ranking_only(meta):
    """Whether this vote is a revote that asks for the ranking only."""
    return ballot_parts(meta) == (RANKING,)


#: Files in a vote's folder that are not part of its sealed record: the log and session.json
#: (the audit chain verifies those), the rendered report (made from the log, after sealing),
#: working files, and anything the system leaves behind (.DS_Store, Thumbs.db).
NOT_SEALED = {"manifest.json", "manifest.json.tmp", "audit.jsonl", "session.json",
              "session.json.tmp",
              "audit_report.html", "_download.csv", "_ballots.csv", "Thumbs.db",
              "desktop.ini"}


def sealed_file(name):
    """Whether a file of this name belongs in the manifest when a record is sealed."""
    return name not in NOT_SEALED and not name.startswith((".", "~$"))

# step -> (states it may be taken from, state it leaves behind, what it means)
STEPS = {
    "create":      ((None,),                          "created",
                    "name the vote, its candidates and its electorate"),
    "build":       (("created",),                      "built",
                    "create the ballot survey in Qualtrics"),
    "preflight":   (("built", "preflighted", "voters_loaded"), "preflighted",
                    "check the survey against every requirement"),
    "load_voters": (("preflighted", "voters_loaded"),  "voters_loaded",
                    "load the eligible faculty into a contact list"),
    "open":        (("voters_loaded",),                "open",
                    "open the ballot for responses"),
    "invite":      (("open", "invited"),               "invited",
                    "email the ballot to the eligible faculty"),
    # Taken only when Qualtrics reports every invitation sent and none failed, bounced,
    # blocked or skipped; the ballot cannot be closed before then (see can()).
    "confirm_sent": (("invited",),                     "invited",
                     "check that every invitation was sent"),
    "close":       (("open", "invited"),               "closed",
                    "close the ballot to new responses"),
    "download":    (("closed", "downloaded"),          "downloaded",
                    "download the responses"),
    "count":       (("downloaded", "counted"),         "counted",
                    "count the ballots and write the result"),
    "revote":      (("counted",),                      "counted",
                    "start a revote between candidates still level"),
    "archive":     (("counted",),                      "archived",
                    "seal the record"),
    # The way out of a vote that cannot go on (its invitations did not all go out, its
    # ballot failed its check): delete it from Qualtrics, record why, and begin again. Not
    # once the ballot is closed: from there the ballots are downloaded, counted and sealed.
    "abandon":     (("created", "built", "preflighted", "voters_loaded", "open", "invited"),
                    "abandoned",
                    "abandon this vote: delete it from Qualtrics and keep its record"),
}

#: A failed write of session.json is tried again after these pauses (seconds).
SAVE_PAUSES = (0.2, 0.5, 1.0)

#: Given as a step's data, removes that item from session.json as the step is saved.
DROP = object()

#: What a window is told when another copy of the program has moved the vote on.
MOVED = ("Another copy of the program has changed this vote since this window read it, so "
         "this window has changed nothing. Open the vote again to carry on from where it "
         "now stands.")

#: What a window is told when session.json cannot be read for the moment (on Windows a
#: virus scanner or a file-syncing service can hold it). It may be said before a step is
#: begun or after its work is done, so it claims only what is true of both.
UNREADABLE = ("This vote's session.json could not be read just now, so the program stopped "
              "before recording anything more. Try again.")


def _last_step(entries):
    """(from, to) of the last step the log records, or None if it records none."""
    for e in reversed(entries):
        if e.get("kind") == "state":
            d = e.get("data") or {}
            return d.get("from"), d.get("to")
    return None


def _revote_logged(child):
    """A test of the log's entries: is this revote's start entered?"""
    def there(entries):
        return any(e.get("kind") == "action" and (e.get("data") or {}).get("child") == child
                   and str(e.get("summary", "")).startswith("revote started")
                   for e in entries)
    return there


def _chair_logged(decision):
    """A test of the log's entries: is this decision of the chair entered?"""
    def there(entries):
        return any(e.get("kind") == "chair"
                   and (e.get("data") or {}).get("at") == decision.get("at")
                   and (e.get("data") or {}).get("candidates") == decision.get("candidates")
                   for e in entries)
    return there


ORDER = ["create", "build", "preflight", "load_voters", "open", "invite", "confirm_sent",
         "close", "download", "count", "archive"]

#: Where a vote ends: sealed, or abandoned. Nothing more can be done to it.
FINAL = ("archived", "abandoned")


class StepError(Exception):
    """A step was attempted out of order, or its precondition was not met."""


def slug(text):
    s = re.sub(r"[^A-Za-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return s or "vote"


def clean_operator(name):
    """The operator's name, or a refusal. Every entry in the log carries it."""
    name = (name or "").strip()
    if len(name) < 2:
        raise StepError(
            "The name of the person running this vote is required. Qualtrics records every "
            "action as the service account, so the audit record can only say who actually ran "
            "the ballot if that name is entered here.")
    return name


class Session:
    def __init__(self, folder, operator_name=None):
        """Open an existing session. Give operator_name whenever a person is about to take a
        step: if it differs from the name on record, the change of hands is logged first."""
        self.folder = os.path.abspath(folder)
        self._disk = None
        self.meta = self._read()
        self.log = audit.AuditLog(self.path("audit.jsonl"),
                                  operator_name=self.meta.get("operator_name"))
        if operator_name is not None:
            # Whatever a sudden stop left saved and not logged is entered first, for a vote
            # that is over as well: its last step may be the one that was cut short.
            self.reconcile()
            # A vote that is over is only read: nobody takes it over.
            if self.state not in FINAL:
                self.set_operator(operator_name)

    # ------------------------------------------------------------- lifecycle
    @classmethod
    def create(cls, root, title, candidates, eligible, operator_name,
               datacenter=None, session_id=None, parent=None, folder=None):
        """Begin a vote.

        Normally the operator nominates the folder outright (folder=...), and everything to
        do with this vote — the voter list going in, the ballots and the result coming out —
        lives in it. Giving root instead makes a dated folder inside it, which is how a
        revote gets its place beneath its parent.
        """
        candidates = [c.strip() for c in candidates if c and c.strip()]
        if not candidates:
            raise StepError("A ballot needs at least one candidate.")
        if parent and len(candidates) < 2:
            raise StepError("A revote needs at least two candidates.")
        if len({c.lower() for c in candidates}) != len(candidates):
            raise StepError("A candidate is listed twice.")
        if any(c.lower() == "no one" for c in candidates):
            raise StepError("A candidate cannot be called 'No one': it is the ranking's "
                            "choice for an empty place.")
        if any("|" in c for c in candidates):
            raise StepError("A candidate's name cannot contain the character | .")
        # A revote ranks only; a vote on one candidate has nothing to rank.
        parts = [RANKING] if parent else ([OFFER, RANKING] if len(candidates) > 1 else [OFFER])
        operator_name = clean_operator(operator_name)
        try:
            eligible = int(eligible)
        except (TypeError, ValueError):
            raise StepError("The number of eligible faculty must be a whole number.")
        if eligible < 1:              # one is unusual, but a valid vote (Sam, 14 Dec 2026)
            raise StepError("The number of eligible faculty must be at least 1.")

        if folder:
            folder = os.path.abspath(os.path.expanduser(folder))
            sid = session_id or os.path.basename(folder.rstrip(os.sep)) or slug(title)
        else:
            sid = session_id or f"{datetime.date.today().isoformat()}_{slug(title)}"
            folder = os.path.join(root, sid)
        # A folder that already holds a vote is never reopened as a new one. Other contents
        # are fine and expected: the operator usually puts the voter list there first.
        if os.path.exists(os.path.join(folder, "session.json")):
            raise StepError(
                f"There is already a vote recorded in {folder}.\n\nA vote's folder is never "
                f"reused or overwritten. Choose an empty folder, or make a new one.")
        os.makedirs(folder, exist_ok=True)

        meta = {
            "schema": SCHEMA,
            "session_id": sid,
            "title": title,
            "created_at": audit._utc(),
            "operator_name": operator_name,
            "created_by": operator_name,
            "operators": [{"at": audit._utc(), "name": operator_name,
                           "note": "started the session"}],
            "candidates": candidates,
            "ballot_parts": parts,
            "eligible": eligible,
            "quorum": -(-eligible // 2),
            "datacenter": datacenter,
            "survey_id": None,
            "directory_id": None,
            "mailing_list_id": None,
            "distribution_id": None,
            "state": None,
            "preflight_passed": False,
            "history": [],
            "parent": parent,
            "revotes": [],
            "result": None,
        }
        s = cls.__new__(cls)
        s.folder = os.path.abspath(folder)
        s._disk = None
        s.meta = meta
        s.log = audit.AuditLog(s.path("audit.jsonl"), operator_name=meta["operator_name"])
        s.log.append("session", f"session created: {title}",
                     session_id=sid, candidates=candidates, ballot_parts=parts,
                     eligible=eligible, quorum=meta["quorum"], datacenter=datacenter,
                     parent=parent,
                     operator_name=meta["operator_name"])
        s._advance("create")
        return s

    @classmethod
    def load(cls, folder, operator_name=None):
        """Reopen a session. Pass the name of whoever is now at the keyboard."""
        if not os.path.exists(os.path.join(folder, "session.json")):
            raise StepError(f"No session at {folder} (no session.json).")
        return cls(folder, operator_name=operator_name)

    # ------------------------------------------------------------- the operator
    @property
    def operator_name(self):
        return self.meta.get("operator_name")

    def set_operator(self, name, note=""):
        """Record who is running the vote from here on.

        A session often changes hands: the administrative assistant builds the ballot and
        sends the invitations, and days later someone closes it and counts. Each entry in the
        log carries the name that was current when it was written, and every change of hands
        is itself an entry, so the record shows who did which step rather than attributing the
        whole vote to whoever started it.
        """
        name = clean_operator(name)
        if name == self.meta.get("operator_name"):
            return name
        was = self.meta.get("operator_name")
        # The log leads and session.json follows: the entry is written under the new name,
        # because it is the new operator who identifies themselves.
        self.log.operator_name = name
        self.log.append("operator",
                        f"the vote is now being run by {name}"
                        + (f" (was {was})" if was else ""),
                        operator_now=name, operator_before=was, note=note,
                        at_step=self.state)
        self.meta["operator_name"] = name
        self.meta.setdefault("operators", []).append(
            {"at": audit._utc(), "name": name, "note": note or "took over the session"})
        self.save()
        return name

    def operator_history(self):
        """Everyone who has taken a step in this session, in order."""
        return list(self.meta.get("operators") or [])

    @classmethod
    def list_sessions(cls, root):
        if not os.path.isdir(root):
            return []
        out = []
        for name in sorted(os.listdir(root)):
            p = os.path.join(root, name)
            if os.path.exists(os.path.join(p, "session.json")):
                try:
                    out.append(cls.load(p))
                except (StepError, OSError, ValueError, KeyError):
                    pass                    # a record that cannot be read is not listed
        return out

    # ------------------------------------------------------------------ disk
    def path(self, *parts):
        return os.path.join(self.folder, *parts)

    def _text(self):
        """session.json, as text. A read that fails is tried again for a moment, as a write
        is (see save). A file that is not there is not waited for."""
        for pause in SAVE_PAUSES + (None,):
            try:
                with open(self.path("session.json"), encoding="utf-8") as fh:
                    return fh.read()
            except FileNotFoundError:
                raise
            except OSError:
                if pause is None:
                    raise
                time.sleep(pause)
        return None                         # not reached: the last try returns or raises

    def _read(self):
        """session.json as it stands. What was read is remembered, so that a change made
        by another copy of the program is noticed (see save and refresh)."""
        text = self._text()
        meta = json.loads(text)
        if not isinstance(meta, dict):      # ValueError: unreadable, like text not JSON
            raise ValueError("session.json does not hold the record of a vote")  # noqa: TRY004
        self._disk = text
        return meta

    def save(self):
        """Write session.json, whole, by replacing it.

        Refused if the file is no longer what this copy of the program last read or wrote:
        another copy (a second window, or a second computer on the same folder) has changed
        the vote since, and writing would put it back where it was. A write that fails is
        tried again for a moment, because on Windows a virus scanner or a file-syncing
        service can hold the file for an instant."""
        target = self.path("session.json")
        if self._disk is not None:
            try:
                now = self._text()
            except (FileNotFoundError, ValueError):
                now = None                  # gone, or no longer text: not what was read
            except OSError as e:            # held by something else for longer than a moment
                raise StepError(f"{UNREADABLE}\n\n{e}") from e
            if now != self._disk:
                raise StepError(MOVED)
        text = json.dumps(self.meta, indent=2, ensure_ascii=False)
        tmp = self.path("session.json.tmp")
        for pause in SAVE_PAUSES + (None,):
            try:
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, target)
                break
            except OSError:
                if pause is None:
                    raise
                time.sleep(pause)
        self._disk = text

    def refresh(self):
        """Take up session.json as it stands, if another copy of the program has changed it
        since this one read or wrote it. Every step begins here (see require), so a window
        left open while the vote moved on elsewhere acts on the vote as it is, not as the
        window last saw it. Returns whether anything had changed."""
        try:
            text = self._text()
        except OSError as e:
            raise StepError(f"{UNREADABLE}\n\n{e}") from e
        except ValueError:
            text = None                     # no longer text at all
        if text is not None and text == self._disk:
            return False
        try:
            meta = json.loads(text) if text is not None else None
        except ValueError:
            meta = None
        if not isinstance(meta, dict):
            raise StepError("This vote's session.json cannot be read as the record of a "
                            "vote, so the program stopped before recording anything more. "
                            "Change nothing in the folder, and tell whoever looks after the "
                            "program.")
        mine = self.log.operator_name
        self.meta.clear()                  # in place: callers may hold this dictionary
        self.meta.update(meta)
        self._disk = text
        self.log.operator_name = meta.get("operator_name")
        self.reconcile()
        if mine and self.state not in FINAL and mine != meta.get("operator_name"):
            self.set_operator(mine, note="carried on in a window opened before the vote "
                                         "last changed hands")
        return True

    def reconcile(self):
        """Mend the gap a sudden stop, or a write that failed, can leave: something saved
        in session.json whose entry never reached the log (each is saved first, then
        logged). That is a step taken, a revote begun, or a decision of the chair. The
        missing entry is written now, saying so. Returns whether any was written.

        Another copy of the program may be between saving and logging at this very moment,
        or mending the same gap: each entry is written only if the log, held, still lacks
        it (audit.AuditLog.append), so it is written once whichever copy gets there."""
        try:
            entries = self.log.entries()
        except ValueError:
            return False                    # a damaged log is for the verifier to report
        wrote = False
        late = "entered late: it was saved at {at}, and the program stopped, or could " \
               "not write, before logging it"
        states = [e for e in entries if e.get("kind") == "state"]
        last = states[-1]["data"].get("to") if states else None
        hist = self.meta.get("history") or []
        if last != self.state and hist:
            h = hist[-1]
            if h.get("to") == self.state and h.get("from") == last \
                    and h.get("step") in STEPS:
                # Only if the log still ends where it was read to end: the copy that took
                # the step may have logged it, and gone on, in the meantime.
                wrote = bool(self.log.state(
                    last, self.state,
                    summary=f"step '{h['step']}' completed: {STEPS[h['step']][2]} ("
                            + late.format(at=h.get("at")) + ")",
                    unless=lambda es: (_last_step(es) or (None, None))[1] != last))
        begun = [(e.get("data") or {}).get("child") for e in entries
                 if e.get("kind") == "action"
                 and str(e.get("summary", "")).startswith("revote started")]
        for child, m in self._children():
            if child in begun or m is None:
                continue
            names = list(m.get("candidates") or [])
            if self.log.action(f"revote started between {' and '.join(names)} ("
                               + late.format(at=m.get("created_at")) + ")",
                               _unless=_revote_logged(child), child=child, candidates=names):
                wrote = True
        for d in self.meta.get("chair_decisions") or []:
            if _chair_logged(d)(entries):
                continue
            if self.log.append("chair",
                               f"the chair ({d.get('chair')}) decided the order of "
                               f"{' and '.join(d.get('candidates') or [])}: "
                               f"{', then '.join(d.get('order') or [])} ("
                               + late.format(at=d.get("at")) + ")",
                               _unless=_chair_logged(d),
                               **{k: d.get(k) for k in ("at", "candidates", "order",
                                                        "reasons", "chair")}):
                wrote = True
        return wrote

    def reconcile_revotes(self):
        """The same for each revote of this vote: a revote's last step (its sealing) may be
        the one that was saved and not logged, and this vote cannot be sealed over that."""
        for child in self.meta.get("revotes", []):
            try:
                Session.load(self.path(child), operator_name=self.meta.get("operator_name"))
            except (StepError, OSError, ValueError):
                pass                        # an unreadable record is for the verifier

    # ----------------------------------------------------------- state machine
    @property
    def state(self):
        return self.meta.get("state")

    def can(self, step):
        """(allowed, reason). reason explains the refusal in plain words."""
        if step not in STEPS:
            return False, f"'{step}' is not a step of this procedure."
        if self.state == "abandoned":
            return False, ("This vote was abandoned, so nothing more can be done to it. Begin a "
                           "new vote, in a new folder.")
        if step != "abandon" and self.meta.get("survey_id_deleted") \
                and self.state in STEPS["abandon"][0]:
            return False, ("An attempt to abandon this vote deleted its ballot from Qualtrics "
                           "and then stopped, so the vote cannot go on. Abandon it again, "
                           "which finishes the job, then begin the vote again.")
        # Steps that are done once. Taking one again would not correct anything: it would
        # put a second mailing or a second download into the record (Sam, 14 December 2026:
        # "cannot go back and rerun things that cannot be rerun").
        once = {
            "invite": (self.state == "invited",
                       ("The invitations have already been sent. Sending them again would "
                        "give every voter a second link, so it is not allowed. If they did "
                        "not all go out, abandon this vote and begin again.")),
            "confirm_sent": (bool(self.meta.get("invitations_sent")),
                             "Every invitation is already confirmed sent."),
            "preflight": (bool(self.meta.get("preflight_passed"))
                          and self.state in ("preflighted", "voters_loaded"),
                          "The ballot has already passed its check."),
            "download": (self.state == "downloaded",
                         "The ballots are already downloaded, and kept read-only as evidence."),
            "count": (self.state == "counted",
                      ("The ballots are already counted and the result written. Sealing "
                       "counts them again from scratch, as a check.")),
        }
        if step in once and once[step][0]:
            return False, once[step][1]
        if step == "revote" and self.meta.get("parent"):
            if (self.meta.get("result") or {}).get("quorum_met") is False:
                return False, ("This revote did not reach quorum, so it decides nothing. "
                               "Seal this record; the revote is then held again, from the "
                               "first vote.")
            return False, ("This is a revote, and a revote is not itself revoted: candidates "
                           "it leaves level are placed by the chair. Seal this record.")
        allowed_from, _, _ = STEPS[step]
        if self.state not in allowed_from:
            need = [a for a in allowed_from if a]
            done = self.state or "nothing yet"
            if step == "count" and self.state in ("open", "invited"):
                return False, ("The ballot is still open. It has to be closed before the votes "
                               "are counted — that order is part of the record.")
            if step == "invite" and self.state in ("built", "preflighted"):
                return False, ("Nobody can be invited until the voter list is loaded and the "
                               "survey has passed its preflight check.")
            if step in ("open", "load_voters") and self.state == "built":
                return False, ("The survey has not passed its preflight check yet. Nothing is "
                               "sent to any voter before that check passes.")
            return False, (f"'{step}' can only be taken from: {', '.join(need)}. "
                           f"This session is at: {done}.")
        if step == "close" and self.state == "open" \
                and not self.meta.get("placeholder_voters"):
            return False, ("Nobody has been invited yet. Send the invitations, and check they "
                           "were sent (both on the Run tab), before closing the ballot. A vote "
                           "that cannot go on is abandoned instead (Start tab).")
        if step == "close" and self.state == "invited" \
                and not self.meta.get("invitations_sent"):
            return False, ("The ballot cannot be closed yet. First check that every invitation "
                           "was sent (Check they were sent, on the Run tab): the vote goes on "
                           "only once Qualtrics reports every voter's invitation sent, and "
                           "none failed, bounced, was blocked or skipped.")
        if step in ("load_voters", "open") and not self.meta.get("preflight_passed"):
            return False, ("The ballot's check (Check the ballot, on the Build tab) has not "
                           "passed. Check it again in a minute; if it still fails, abandon "
                           "the vote and begin it again.")
        if step == "revote":
            res = self.meta.get("result") or {}
            if res.get("quorum_met") is False:
                return False, ("This vote did not reach quorum, so it decides nothing and "
                               "there is nothing to revote. Seal this record; the vote is "
                               "held again, as a new vote.")
            if not res.get("tied"):
                return False, ("Nothing is tied in this vote, so there is nothing to revote. "
                               "A revote is only for candidates level on all three tests.")
            stages = [stage for _, stage, _ in self.revote_groups()]
            if "under_way" in stages:
                return False, ("A revote is already under way. Finish it and seal it, or "
                               "abandon it, before starting another.")
            if "open" not in stages:
                return False, ("Every tie in this vote has had its revote. Candidates a "
                               "revote leaves level are placed by the chair.")
        if step == "archive":
            waiting = self.open_revotes()
            if waiting:
                return False, (f"This vote's revote ({', '.join(waiting)}) is not finished. "
                               "Finish the revote and seal it, or abandon it, before sealing "
                               "this record: the revote is part of this vote.")
            final = self.final()
            if final and final["needs_revote"]:
                who = "; and ".join(" and ".join(g) for g in final["needs_revote"])
                return False, (f"{who} are still level, and every tie is broken by a revote, "
                               "wherever it sits. Start the revote before sealing this "
                               "record.")
            if final and final["needs_chair"]:
                who = "; and ".join(" and ".join(g) for g in final["needs_chair"])
                return False, (f"{who} are still level after the revote, so the chair decides "
                               "their order and explains the reasons in writing. Record the "
                               "chair's decision before sealing this record.")
        return True, ""

    def require(self, step):
        """Refuse a step that is out of order. The vote is first taken up as it stands in
        its folder (another copy of the program may have moved it on), and anything saved
        there and not yet logged is logged. A refusal changes nothing in session.json."""
        if self._disk is not None and not self.refresh():
            self.reconcile()
        ok, why = self.can(step)
        if not ok:
            if self.state not in FINAL:   # nothing is added to the log of a vote that is over
                self.log.problem(f"refused out-of-order step '{step}'", step=step,
                                 state=self.state, reason=why)
            raise StepError(why)

    def _advance(self, step, **data):
        """Take the step: save it, then log it. If it cannot be saved it has not been
        taken, and this copy is put back exactly as it was, so that trying again starts
        from what the folder holds. If it is saved and cannot be logged, reconcile() enters
        it in the log before the next step."""
        _, to, _ = STEPS[step]
        frm = self.meta.get("state")
        before = copy.deepcopy(self.meta)
        self.meta["state"] = to
        self.meta.setdefault("history", []).append(
            {"at": audit._utc(), "step": step, "from": frm, "to": to})
        for k, v in data.items():
            if v is DROP:
                self.meta.pop(k, None)
            else:
                self.meta[k] = v
        try:
            self.save()
        except BaseException:
            self.meta.clear()             # in place: callers may hold this dictionary
            self.meta.update(before)
            raise
        # Not if another copy of the program, finding the step saved and not yet logged,
        # has entered it this instant (reconcile): the log holds each step once.
        self.log.state(frm, to, summary=f"step '{step}' completed: {STEPS[step][2]}",
                       unless=None if frm == to else
                       lambda es: _last_step(es) == (frm, to))
        return self

    def complete(self, step, **data):
        """Mark a step done. Call only after the work actually succeeded."""
        self.require(step)
        return self._advance(step, **data)

    def next_steps(self):
        return [s for s in ORDER if self.can(s)[0]]

    # --------------------------------------------------------------- preflight
    def record_preflight(self, passed, checks):
        """Preflight may run many times; only a pass moves the session on."""
        self.require("preflight")
        self.log.append("preflight", f"preflight check: {'PASSED' if passed else 'FAILED'}",
                        passed=passed, checks=checks)
        if passed:
            self._advance("preflight", preflight_passed=True)
        else:
            self.meta["preflight_passed"] = False
            self.save()
        return passed

    # ------------------------------------------------------------- evidence
    def record_responses(self, src_path):
        """Put the downloaded responses into the session, log their checksum, and make the
        file read-only. It is evidence from this point on: nothing should ever edit it."""
        dest = self.path("responses.csv")
        if os.path.exists(dest):
            if self.responses_logged() is not None:
                raise StepError("This session already holds a responses.csv. A vote's ballots "
                                "are downloaded once, and kept as stored.")
            # Left by an attempt that stopped before recording it: the log does not vouch
            # for it, and the ballots are still in Qualtrics, so it is replaced.
            try:
                os.chmod(dest, 0o644)
            except OSError:
                pass
            os.remove(dest)
            self.log.note("removed a responses.csv left by an earlier attempt that stopped "
                          "before recording it; the ballots are stored afresh")
        shutil.copyfile(src_path, dest)
        entry = self.log.file(dest, note="responses as downloaded from Qualtrics, without "
                                         "their times")
        try:
            os.chmod(dest, 0o444)
        except OSError:
            pass
        self.log.note("responses.csv set read-only; it is evidence from here on",
                      sha256=entry["data"]["sha256"])
        return dest

    def responses_logged(self):
        """The checksum the log holds for responses.csv, or None if it records none."""
        for e in reversed(self.log.entries()):
            d = e.get("data") or {}
            if e.get("kind") == "file" and os.path.basename(d.get("path", "")) == \
                    "responses.csv":
                return d.get("sha256")
        return None

    def responses_stored(self):
        """Whether the ballots are in this folder exactly as the log recorded them."""
        dest = self.path("responses.csv")
        return os.path.exists(dest) and self.responses_logged() == audit.file_digest(dest)

    # ------------------------------------------------------------------ result
    def record_result(self, analysis, status, report_paths=None):
        """Store the counted outcome, in a form verify_audit.py can re-check."""
        summary = {
            "order": list(analysis["order"]),
            "qualified": list(analysis["qualified"]),
            "yes": {k: int(v) for k, v in analysis["yes"].items()},
            "no": {k: int(v) for k, v in analysis["no"].items()},
            "pairwise": {f"{a}|{b}": int(v) for (a, b), v in analysis["pairwise"].items()},
            "ballots": int(analysis["ballots"]),
            "spoiled": int(analysis["spoiled"]),
            "tied": [list(g) for g in analysis["tied"]],
            "condorcet": list(analysis["condorcet"]),
            "status": status,
            # Below quorum the ballot decides nothing, whatever the counts above show.
            "quorum_met": int(analysis["ballots"]) >= int(self.meta["quorum"]),
            "ranking_only": bool(analysis.get("rank_only")),
        }
        self.require("count")
        self.log.append("count", "ballots counted", result=summary,
                        reports=[os.path.basename(p) for p in (report_paths or [])])
        self._advance("count", result=summary)
        return summary

    # ------------------------------------------------------------------ revote
    def live_revotes(self):
        """This vote's revotes that were not abandoned (an abandoned one leaves the tie still
        to be decided, by another revote)."""
        out = []
        for child in self.meta.get("revotes", []):
            path = os.path.join(self.folder, child, "session.json")
            try:
                with open(path, encoding="utf-8") as fh:
                    state = json.load(fh).get("state")
            except (OSError, ValueError, AttributeError):
                state = None
            if state != "abandoned":
                out.append(child)
        return out

    def _children(self):
        """(folder name, its session.json or None if unreadable) for each revote begun."""
        out = []
        for child in self.meta.get("revotes", []):
            try:
                with open(os.path.join(self.folder, child, "session.json"),
                          encoding="utf-8") as fh:
                    m = json.load(fh)
                out.append((child, m if isinstance(m, dict) else None))
            except (OSError, ValueError):
                out.append((child, None))
        return out

    def open_revotes(self):
        """This vote's revotes that are neither sealed nor abandoned (one whose record
        cannot be read counts as open: nothing is sealed over it)."""
        return [name for name, m in self._children()
                if m is None or m.get("state") not in FINAL]

    def revote_groups(self):
        """Where each group of candidates this vote left level stands, as (group, stage,
        revote's folder name or None). Stage: "open", a revote is needed (none begun, or
        each one begun was abandoned, or fell below quorum and is sealed: below quorum a
        ballot decides nothing and is held again); "under_way", its revote is neither sealed
        nor abandoned; "settled", its revote reached quorum and is sealed. Empty for a
        revote, for a vote below quorum, and where nothing is level."""
        res = self.meta.get("result") or {}
        if self.meta.get("parent") or res.get("quorum_met") is False:
            return []
        out = []
        for g in res.get("tied") or []:
            stage, name = "open", None
            for child, m in self._children():
                if m is not None and set(m.get("candidates") or []) != set(g):
                    continue
                if m is None or m.get("state") not in FINAL:
                    stage, name = "under_way", child
                    break
                if m.get("state") == "archived" \
                        and (m.get("result") or {}).get("quorum_met") is not False:
                    stage, name = "settled", child
            out.append((list(g), stage, name))
        return out

    def settled_revotes(self):
        """The stored result of each revote that decided, keyed by its candidates."""
        kids = dict(self._children())
        return {frozenset(g): (kids[name] or {}).get("result") or {}
                for g, stage, name in self.revote_groups() if stage == "settled"}

    def final(self):
        """The complete ranking so far (report.final_ranking), or None where there is none
        to make: a revote, a vote not counted, or one below quorum."""
        res = self.meta.get("result") or {}
        if self.meta.get("parent") or not res or res.get("quorum_met") is False:
            return None
        return report.final_ranking(res, self.settled_revotes(),
                                    self.meta.get("chair_decisions"))

    def start_revote(self, root=None):
        """Create a nested session for the next group of candidates still level. It asks for
        the ranking only: who qualifies was settled by this vote."""
        self.require("revote")
        names = next(g for g, stage, _ in self.revote_groups() if stage == "open")
        n = len(self.meta.get("revotes", [])) + 1
        child_id = f"revote-{n}"
        if os.path.exists(self.path(child_id, "session.json")):
            # Left by an attempt to start this revote that stopped before this vote had
            # recorded it. Nothing can have been done with it, so it is taken up.
            try:
                child = Session.load(self.path(child_id),
                                     operator_name=self.meta["operator_name"])
            except (StepError, OSError, ValueError):
                child = None
            if child is None or child.state != "created" \
                    or child.meta.get("parent") != os.path.basename(self.folder) \
                    or sorted(child.meta.get("candidates") or []) != sorted(names):
                raise StepError(
                    f"The folder {self.path(child_id)} already holds a record, and it is "
                    "not the start of this revote. Change nothing in it, and tell whoever "
                    "looks after the program.")
            self.log.note("took up the revote's folder made by an earlier attempt to start "
                          "it, which stopped before this vote recorded it", child=child_id)
        else:
            child = Session.create(
                root=self.folder, title=f"{self.meta['title']} — revote {n}",
                candidates=names, eligible=self.meta["eligible"],
                operator_name=self.meta["operator_name"],
                datacenter=self.meta.get("datacenter"), session_id=child_id,
                parent=os.path.basename(self.folder))
        if not any(e.get("summary") == "this is a revote" for e in child.log.entries()):
            child.log.append("session", "this is a revote",
                             parent_session=self.meta["session_id"], tied_candidates=names,
                             parent_result=(self.meta.get("result") or {}).get("status"))
        self.meta.setdefault("revotes", []).append(child_id)
        try:
            self.save()
        except BaseException:
            self.meta["revotes"].remove(child_id)      # not recorded: as the folder says
            raise
        self.log.action(f"revote started between {' and '.join(names)}",
                        _unless=_revote_logged(child_id), child=child_id, candidates=names)
        return child

    # ------------------------------------------------------------------ the chair
    def record_chair_decision(self, order, reasons, chair):
        """Record the chair's decision between candidates a revote left level: their order,
        the chair's reasons in writing, and the chair's name. It goes in this vote's log,
        and into the final ranking when the record is sealed."""
        if self._disk is not None and not self.refresh():
            self.reconcile()
        final = self.final()
        if self.state != "counted" or final is None:
            raise StepError("The chair's decision is recorded in the first vote's record, "
                            "once it is counted and its revote is sealed.")
        order = [str(c).strip() for c in order if str(c).strip()]
        group = next((g for g in final["needs_chair"] if sorted(g) == sorted(order)), None)
        if group is None:
            waiting = "; ".join(" and ".join(g) for g in final["needs_chair"])
            raise StepError("The chair's decision must put in order exactly the candidates a "
                            "revote left level" + (f": {waiting}." if waiting
                                                   else ", and none are waiting for one."))
        reasons, chair = (reasons or "").strip(), (chair or "").strip()
        if len(chair) < 2:
            raise StepError("Name the chair who decided.")
        if not reasons:
            raise StepError("The chair explains the reasons in writing. Enter them: they go "
                            "in the record.")
        entry = {"at": audit._utc(), "candidates": list(group), "order": order,
                 "reasons": reasons, "chair": chair}
        self.meta.setdefault("chair_decisions", []).append(entry)
        try:
            self.save()
        except BaseException:
            self.meta["chair_decisions"].remove(entry)   # not recorded: as the folder says
            raise
        self.log.append("chair", f"the chair ({chair}) decided the order of "
                                 f"{' and '.join(group)}: {', then '.join(order)}",
                        _unless=_chair_logged(entry), **entry)
        return entry

    def write_final(self):
        """Write the whole vote's result (final_result.txt and .html) into this folder and
        log it: the final ranking first, then every step in full, as each was recorded (the
        first vote's result, each revote's, the chair's decisions). Only for a first vote
        whose result left candidates level; any other vote's own result is already its
        final one, and says so at its top. Returns the final ranking, or None."""
        final = self.final()
        if not final or not (self.meta.get("result") or {}).get("tied"):
            return None
        chair = self.meta.get("chair_decisions") or []
        parts, steps = [], []

        def take(folder, heading, rel):
            try:
                with open(os.path.join(folder, "result.txt"), encoding="utf-8") as fh:
                    parts.append((heading, fh.read()))
            except OSError:
                return
            body = None
            try:
                with open(os.path.join(folder, "result.html"), encoding="utf-8") as fh:
                    body = report.page_body(fh.read())
            except OSError:
                pass                              # the page then says where the result is
            steps.append((heading, body, rel))
        take(self.folder, "The first vote", "result.html")
        for child, m in self._children():
            if m and m.get("state") == "archived":
                take(os.path.join(self.folder, child),
                     f"{m.get('title', child)} ({', '.join(m.get('candidates') or [])})",
                     f"{child}/result.html")
        title = self.meta["title"]
        qualified = (self.meta.get("result") or {}).get("qualified") or []
        out = [c for c in self.meta.get("candidates") or [] if c not in qualified]
        for name, data in (
                ("final_result.txt", report.final_text(title, final, chair, parts, out)),
                ("final_result.html", report.final_html(title, final, chair, steps, out))):
            with open(self.path(name), "w", encoding="utf-8") as fh:
                fh.write(data)
        was = copy.deepcopy(self.meta.get("final"))
        self.log.append("final", "final ranking: " + ", then ".join(final["order"]),
                        final=final, reports=["final_result.txt", "final_result.html"])
        self.meta["final"] = final
        try:
            self.save()
        except BaseException:
            if was is None:
                self.meta.pop("final", None)
            else:
                self.meta["final"] = was
            raise
        return final

    # ----------------------------------------------------------------- archive
    def archive(self):
        """Seal the record: write a manifest of every file with its checksum."""
        self.require("archive")
        self.reconcile_revotes()
        final = self.write_final()
        # audit.jsonl and session.json are deliberately not listed: sealing the record
        # appends to both, so any checksum taken here would be stale a moment later. The log
        # is self-verifying through its own hash chain, and session.json is checked against
        # the log. The manifest covers the content files, which must never change again
        # (sealed_file says which those are).
        files = []
        for name in sorted(os.listdir(self.folder)):
            p = self.path(name)
            if os.path.isfile(p) and sealed_file(name):
                files.append({"file": name, "bytes": os.path.getsize(p),
                              "sha256": audit.file_digest(p)})
        manifest = {
            "schema": SCHEMA,
            "session_id": self.meta["session_id"],
            "title": self.meta["title"],
            "operator_name": self.meta["operator_name"],
            "created_by": self.meta.get("created_by"),
            "operators": self.meta.get("operators", []),
            "sealed_at": audit._utc(),
            "candidates": self.meta["candidates"],
            "eligible": self.meta["eligible"],
            "quorum": self.meta["quorum"],
            "survey_id": self.meta.get("survey_id"),
            "result": self.meta.get("result"),
            "final": final,
            "chair_decisions": self.meta.get("chair_decisions", []),
            "revotes": self.meta.get("revotes", []),
            "not_listed": "audit.jsonl and session.json are verified by the audit chain "
                          "itself, not by this manifest",
            "files": files,
        }
        self.log.append("archive", "record sealed", manifest=manifest)
        # The manifest is written after the log entry, so the log's own hash covers it. It
        # is written whole or not at all. If the program stops anywhere from here to the
        # end, the record is not marked sealed, and sealing it again does all of this again
        # (the verifier takes the last sealing the log records).
        tmp = self.path("manifest.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest, indent=2, ensure_ascii=False))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path("manifest.json"))
        self._advance("archive")
        return manifest

    # -------------------------------------------------------------- describing
    def describe(self):
        m = self.meta
        hands = m.get("operators") or []
        lines = [f"{m['title']}  ({m['session_id']})",
                 f"  operator   {m['operator_name']}"
                 + (f"  (changed hands {len(hands) - 1}×)" if len(hands) > 1 else ""),
                 f"  candidates {', '.join(m['candidates'])}",
                 f"  electorate {m['eligible']} eligible, quorum {m['quorum']}",
                 f"  state      {m['state']}"]
        if m.get("survey_id"):
            lines.append(f"  survey     {m['survey_id']}")
        if m.get("result"):
            lines.append(f"  result     {m['result'].get('status')}")
        final = self.final()
        if final and (m["result"].get("tied")):
            lines.append("  final      " + ", then ".join(final["order"])
                         + ("" if final["complete"] else "  (not yet complete)"))
        nxt = self.next_steps()
        lines.append("  next       " + (", ".join(nxt) if nxt else "nothing left to do"))
        return "\n".join(lines)
