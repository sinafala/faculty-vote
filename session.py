#!/usr/bin/env python3
"""
session.py — one vote, as a folder on disk.

A session is the unit of record. Everything about one ballot lives in one directory:

    sessions/2027-02-11_soc-search/
        session.json        what this vote is, and which step it has reached
        audit.jsonl         the hash-chained log of everything that happened
        responses.csv       the ballots as downloaded, without their times; read-only
        result.txt
        result.html         the written result
        audit_report.html   the log, rendered for a human
        revote-1/           a nested session, same shape, if a revote was needed

The steps run in a fixed order and the session refuses to skip one. That is deliberate: it
means the record cannot show invitations going out before the ballot was checked, or a result
counted before voting closed, because those sequences cannot happen.

Nothing here talks to Qualtrics. It holds the state; the app does the work.
"""
import datetime
import json
import os
import re
import shutil

import audit

SCHEMA = 1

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
                    "start a revote between the tied candidates"),
    "archive":     (("counted",),                      "archived",
                    "seal the record"),
    # The way out of a vote that cannot go on (its invitations did not all go out, its
    # ballot failed its check): delete it from Qualtrics, record why, and begin again. Not
    # once the ballot is closed: from there the ballots are downloaded, counted and sealed.
    "abandon":     (("created", "built", "preflighted", "voters_loaded", "open", "invited"),
                    "abandoned",
                    "abandon this vote: delete it from Qualtrics and keep its record"),
}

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
        self.meta = self._read()
        self.log = audit.AuditLog(self.path("audit.jsonl"),
                                  operator_name=self.meta.get("operator_name"))
        if operator_name is not None:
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
        if len(candidates) < 2:
            raise StepError("A ballot needs at least two candidates.")
        if any(c.lower() == "no one" for c in candidates):
            raise StepError("A candidate cannot be called 'No one': it is the ranking's "
                            "choice for an empty place.")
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
        s.meta = meta
        s.log = audit.AuditLog(s.path("audit.jsonl"), operator_name=meta["operator_name"])
        s.log.append("session", f"session created: {title}",
                     session_id=sid, candidates=candidates, eligible=eligible,
                     quorum=meta["quorum"], datacenter=datacenter, parent=parent,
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
                except StepError:
                    pass
        return out

    # ------------------------------------------------------------------ disk
    def path(self, *parts):
        return os.path.join(self.folder, *parts)

    def _read(self):
        with open(self.path("session.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def save(self):
        tmp = self.path("session.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.meta, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path("session.json"))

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
            return False, ("This is the revote. The procedure allows one revote: anything "
                           "still tied after it goes to the chair, so seal this record.")
        if step == "revote" and self.live_revotes():
            return False, ("A revote is already under way. To run another, abandon that one "
                           "first.")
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
            if not res.get("tied"):
                return False, ("Nothing is tied in this vote, so there is nothing to revote. "
                               "A revote is only for candidates level on all three tests.")
        return True, ""

    def require(self, step):
        ok, why = self.can(step)
        if not ok:
            self.log.problem(f"refused out-of-order step '{step}'", step=step,
                             state=self.state, reason=why)
            self.save()
            raise StepError(why)

    def _advance(self, step, **data):
        _, to, _ = STEPS[step]
        frm = self.meta.get("state")
        self.meta["state"] = to
        self.meta.setdefault("history", []).append(
            {"at": audit._utc(), "step": step, "from": frm, "to": to})
        self.meta.update(data)
        self.save()
        self.log.state(frm, to, summary=f"step '{step}' completed: {STEPS[step][2]}")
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
        self.log.append("preflight", f"preflight check: {'PASSED' if passed else 'FAILED'}",
                        passed=passed, checks=checks)
        self.meta["preflight_passed"] = bool(passed)
        if passed:
            self.require("preflight")
            self._advance("preflight")
        else:
            self.save()
        return passed

    # ------------------------------------------------------------- evidence
    def record_responses(self, src_path):
        """Put the downloaded responses into the session, log their checksum, and make the
        file read-only. It is evidence from this point on: nothing should ever edit it."""
        dest = self.path("responses.csv")
        if os.path.exists(dest):
            raise StepError("This session already holds a responses.csv. A vote's ballots are "
                            "downloaded once, and kept as stored.")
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
        }
        self.log.append("count", "ballots counted", result=summary,
                        reports=[os.path.basename(p) for p in (report_paths or [])])
        self.require("count")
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
            except (OSError, ValueError):
                state = None
            if state != "abandoned":
                out.append(child)
        return out

    def start_revote(self, root=None):
        """Create a nested session for the tied candidates."""
        self.require("revote")
        tied = (self.meta.get("result") or {}).get("tied") or []
        names = tied[0]
        n = len(self.meta.get("revotes", [])) + 1
        child_id = f"revote-{n}"
        child = Session.create(
            root=self.folder, title=f"{self.meta['title']} — revote {n}",
            candidates=names, eligible=self.meta["eligible"],
            operator_name=self.meta["operator_name"],
            datacenter=self.meta.get("datacenter"), session_id=child_id,
            parent=os.path.basename(self.folder))
        child.log.append("session", "this is a revote", parent_session=self.meta["session_id"],
                         tied_candidates=names,
                         parent_result=(self.meta.get("result") or {}).get("status"))
        self.meta.setdefault("revotes", []).append(child_id)
        self.save()
        self.log.action(f"revote started between {' and '.join(names)}",
                        child=child_id, candidates=names)
        return child

    # ----------------------------------------------------------------- archive
    def archive(self):
        """Seal the record: write a manifest of every file with its checksum."""
        self.require("archive")
        # audit.jsonl and session.json are deliberately not listed: sealing the record
        # appends to both, so any checksum taken here would be stale a moment later. The log
        # is self-verifying through its own hash chain, and session.json is checked against
        # the log. The manifest covers the content files, which must never change again.
        skip = {"manifest.json", "audit.jsonl", "session.json", "session.json.tmp"}
        files = []
        for name in sorted(os.listdir(self.folder)):
            p = self.path(name)
            if os.path.isfile(p) and name not in skip:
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
            "revotes": self.meta.get("revotes", []),
            "not_listed": "audit.jsonl and session.json are verified by the audit chain "
                          "itself, not by this manifest",
            "files": files,
        }
        self.log.append("archive", "record sealed", manifest=manifest)
        # The manifest is written after the log entry, so the log's own hash covers it.
        with open(self.path("manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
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
        nxt = self.next_steps()
        lines.append("  next       " + (", ".join(nxt) if nxt else "nothing left to do"))
        return "\n".join(lines)
