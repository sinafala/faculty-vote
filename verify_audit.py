#!/usr/bin/env python3
"""
verify_audit.py — check a finished vote record, without trusting it.

    python3 verify_audit.py sessions/2027-02-11_soc-search

Seven independent checks:

  1  the audit chain is unbroken — nothing edited, removed or reordered since it was written
  2  the steps were taken in a legal order, and none was skipped
  3  session.json agrees with the log: the step reached, the candidates, the electorate,
     the result and the chair's decisions
  4  responses.csv is byte-for-byte what was logged when it was downloaded
  5  counting the stored ballots again, from scratch, gives the answer that was reported
     (and, after a revote, the final ranking follows from the counts and the chair's decision)
  6  if the record was sealed, its manifest is the one the log recorded, and every file
     still matches its checksum
  7  every entry names the person who took it, and the names follow the recorded handovers

Check 5 is the one that matters most. The chain proves the record has not been altered;
re-counting proves the reported result actually follows from the ballots. Together they mean
someone who was not in the room can confirm the outcome from the folder alone.

Exit status is 0 if every check passes, 1 otherwise.
"""
import json
import os
import sys

import audit
import session as session_mod
import tally
import report

PASS, FAIL, WARN = "PASS", "FAIL", "warn"


class Report:
    def __init__(self):
        self.rows = []

    def add(self, level, check, detail=""):
        self.rows.append((level, check, detail))
        return level != FAIL

    @property
    def failed(self):
        return any(l == FAIL for l, _, _ in self.rows)

    def print(self, indent=""):
        width = max((len(c) for _, c, _ in self.rows), default=0) + 2
        for level, check, detail in self.rows:
            tag = {PASS: "  PASS ", FAIL: "  FAIL ", WARN: "  warn "}[level]
            line = indent + tag + check.ljust(width)
            if detail:
                line += "  " + detail
            print(line.rstrip())


def verify_session(folder, depth=0, collected=None):
    """Check one session folder, print its results, recurse into revotes.

    Returns the list of (folder, Report) for this session and every revote beneath it.
    Each session gets its own Report so one is not reprinted under the next.
    """
    collected = collected if collected is not None else []
    rep = Report()
    ind = "  " * depth
    folder = os.path.abspath(folder)
    name = os.path.basename(folder)
    print(f"\n{ind}── {name}")

    # ------------------------------------------------------------ 1. the chain
    log_path = os.path.join(folder, "audit.jsonl")
    ok, msgs, count = audit.verify_chain(log_path)
    rep.add(PASS if ok else FAIL, "1. audit chain intact",
            msgs[-1] if ok else msgs[0])
    if not ok:
        for m in msgs[1:4]:
            print(f"{ind}       {m}")

    entries = audit.AuditLog(log_path).entries() if os.path.exists(log_path) else []

    # ------------------------------------------------------- 2. step order
    states = [(e["data"].get("from"), e["data"].get("to"))
              for e in entries if e.get("kind") == "state"]
    legal, why = True, ""
    cur = None
    for frm, to in states:
        if frm != cur:
            legal, why = False, f"a state change claims to start from {frm!r}, but the " \
                                f"previous one ended at {cur!r}"
            break
        step = next((s for s, (f, t, _) in session_mod.STEPS.items()
                     if t == to and (cur in f)), None)
        if step is None:
            legal, why = False, f"no legal step leads from {cur!r} to {to!r}"
            break
        cur = to
    rep.add(PASS if legal else FAIL, "2. steps taken in a legal order",
            f"{len(states)} transitions, ending at {cur!r}" if legal else why)

    # --------------------------------------------- 3. session.json vs the log
    # The log is the record; session.json is the program's working copy of where it stands.
    # Everything a reader takes from session.json is checked against the log here.
    meta_path = os.path.join(folder, "session.json")
    meta = {}
    made = next((e["data"] for e in entries if e.get("kind") == "session"
                 and "candidates" in (e.get("data") or {})), {})
    counted = [e for e in entries if e.get("kind") == "count"]
    chair = [{k: e["data"].get(k) for k in ("at", "candidates", "order", "reasons", "chair")}
             for e in entries if e.get("kind") == "chair"]
    finals = [e for e in entries if e.get("kind") == "final"]
    # The revotes this vote began, by the log: each is a folder inside this one.
    begun = [e["data"]["child"] for e in entries
             if e.get("kind") == "action" and (e.get("data") or {}).get("child")
             and str(e.get("summary", "")).startswith("revote started")]
    if not os.path.exists(meta_path):
        rep.add(FAIL, "3. session.json agrees with the log", "session.json is missing")
    else:
        try:
            meta = json.load(open(meta_path, encoding="utf-8"))
        except ValueError:
            meta = {}
        differs = []
        if meta.get("state") != cur:
            differs.append(f"session.json says {meta.get('state')!r}, the log ends at {cur!r}")
        for k in ("candidates", "eligible", "quorum", "ballot_parts"):
            if k in made and meta.get(k) != made[k]:
                differs.append(f"{k} is {meta.get(k)!r} in session.json, {made[k]!r} in the "
                               f"log")
        if counted and audit.redact(meta.get("result")) != counted[-1]["data"].get("result"):
            differs.append("the result in session.json is not the one the log records")
        if not counted and meta.get("result"):
            differs.append("session.json holds a result, but the log records no count")
        if audit.redact(meta.get("chair_decisions") or []) != chair:
            differs.append("the chair's decisions in session.json are not those the log "
                           "records")
        # A sealing that was begun and stopped may have logged the ranking and not saved
        # it; sealing again writes both. A sealed record must hold the one the log records.
        if finals and (meta.get("final") is not None or cur == "archived") \
                and audit.redact(meta.get("final")) != finals[-1]["data"].get("final"):
            differs.append("the final ranking in session.json is not the one the log records")
        if not finals and meta.get("final"):
            differs.append("session.json holds a final ranking, but the log records none")
        if list(meta.get("revotes") or []) != begun:
            differs.append(f"session.json lists the revotes {list(meta.get('revotes') or [])}"
                           f", the log records {begun}")
        gone = [c for c in begun
                if not os.path.exists(os.path.join(folder, c, "session.json"))]
        if gone:
            differs.append("the record of " + ", ".join(gone) + " is missing from this "
                           "folder")
        rep.add(PASS if not differs else FAIL, "3. session.json agrees with the log",
                f"both at {cur!r}" if not differs else "; ".join(differs))
    # What kind of ballot this was, from the log (a record from before 3.2.0 does not say,
    # and its revote was counted like a first vote).
    rank_only = list(made.get("ballot_parts") or []) == [session_mod.RANKING]
    is_revote = bool(made["parent"] if "parent" in made else meta.get("parent"))
    eligible = made.get("eligible", meta.get("eligible"))

    # ------------------------------------------- 4. responses file unchanged
    resp = os.path.join(folder, "responses.csv")
    logged = [e for e in entries if e.get("kind") == "file"
              and os.path.basename(e["data"].get("path", "")) == "responses.csv"]
    if not os.path.exists(resp):
        rep.add(WARN if not logged else FAIL, "4. responses.csv unchanged since download",
                "no responses.csv in this session" if not logged else
                "the log records a responses.csv that is no longer here")
    elif not logged:
        rep.add(FAIL, "4. responses.csv unchanged since download",
                "responses.csv is present but was never recorded in the log")
    else:
        want = logged[-1]["data"]["sha256"]
        got = audit.file_digest(resp)
        rep.add(PASS if want == got else FAIL, "4. responses.csv unchanged since download",
                f"sha256 {got[:16]}…" if want == got else
                f"CHANGED — logged {want[:16]}…, file is now {got[:16]}…")

    # ------------------------------------- 5. recount the stored ballots
    recounted = None
    if not counted:
        rep.add(WARN, "5. recount matches the reported result", "this vote was never counted")
    elif not os.path.exists(resp):
        rep.add(FAIL, "5. recount matches the reported result",
                "cannot recount: responses.csv is missing")
    else:
        claimed = counted[-1]["data"]["result"]
        try:
            with open(resp, encoding="utf-8-sig", newline="") as fh:
                names, rows = tally.read_qualtrics(
                    fh, quiet=True, names=made.get("candidates") if rank_only else None)
            a = tally.analyze(names, rows, rank_only=rank_only)
        except tally.CountError as e:
            a = None
            rep.add(FAIL, "5. recount matches the reported result", f"cannot recount: {e}")
    if counted and os.path.exists(resp) and a is not None:
        fresh = {
            "order": list(a["order"]),
            "qualified": list(a["qualified"]),
            "yes": {k: int(v) for k, v in a["yes"].items()},
            "no": {k: int(v) for k, v in a["no"].items()},
            "pairwise": {f"{x}|{y}": int(v) for (x, y), v in a["pairwise"].items()},
            "ballots": int(a["ballots"]),
            "tied": [list(g) for g in a["tied"]],
            "status": report.status_line(a, revote=is_revote, eligible=eligible),
        }
        if "quorum_met" in claimed:
            fresh["quorum_met"] = report.quorum_met(a["ballots"], eligible)
        diffs = [k for k in fresh if claimed.get(k) != fresh[k]]
        old_wording = False
        if diffs == ["status"] and "quorum_met" not in claimed and claimed.get("status") in (
                report.status_line_3_1(a, is_revote), report.status_line_3_1(a)):
            diffs, old_wording = [], True      # counted before 3.2.0, which worded it so
        if diffs == ["status"] and len(fresh["qualified"]) == 1 \
                and claimed.get("status") == "Order decided; no revote needed.":
            diffs, old_wording = [], True      # a sole qualifier, as first worded in 3.2.0
        if not diffs:
            recounted = claimed
            short = not report.quorum_met(a["ballots"], eligible)
            rep.add(PASS, "5. recount matches the reported result",
                    ("below quorum: the ballot decided nothing" if short
                     else tally.order_text(fresh["order"], fresh["tied"])
                     or "no candidate qualified")
                    + (" (worded as an earlier version worded it)" if old_wording else ""))
        else:
            rep.add(FAIL, "5. recount matches the reported result",
                    "differs on: " + ", ".join(diffs))
            for k in diffs:
                print(f"{ind}       {k}: reported {claimed.get(k)!r}")
                print(f"{ind}       {' ' * len(k)}  recount  {fresh[k]!r}")

    # The final ranking, where a revote or the chair placed candidates the count left level:
    # worked out again from this vote's counted result, each revote's own log, and the
    # chair's decisions in this log.
    finals = [e for e in entries if e.get("kind") == "final"]
    if finals:
        settled = {}
        for child in [e["data"].get("child") for e in entries if e.get("kind") == "action"
                      and e.get("summary", "").startswith("revote started")]:
            clog = os.path.join(folder, child or "", "audit.jsonl")
            try:
                ce = audit.AuditLog(clog).entries() if os.path.exists(clog) else []
            except ValueError:
                ce = []
            cmade = next((e["data"] for e in ce if e.get("kind") == "session"
                          and "candidates" in (e.get("data") or {})), {})
            cstates = [e["data"].get("to") for e in ce if e.get("kind") == "state"]
            ccount = [e for e in ce if e.get("kind") == "count"]
            if cstates and cstates[-1] == "archived" and ccount:
                cres = ccount[-1]["data"].get("result") or {}
                if cres.get("quorum_met") is not False:
                    settled[frozenset(cmade.get("candidates") or [])] = cres
        want = report.final_ranking(recounted or {}, settled, chair) if recounted else None
        same = want is not None and want == finals[-1]["data"].get("final")
        rep.add(PASS if same else FAIL, "5. the final ranking follows from the counts",
                ", then ".join(want["order"]) if same else
                "the final ranking recorded is not the one the counts, the revotes and the "
                "chair's decisions give")

    # ------------------------------------------------- 6. manifest checksums
    man_path = os.path.join(folder, "manifest.json")
    sealed = [e for e in entries if e.get("kind") == "archive"]
    if sealed and cur != "archived":
        # The log records a sealing, and no step to "archived" after it: the program
        # stopped, or could not write a file, part-way. Sealing again does it all again.
        rep.add(WARN, "6. sealed record matches its manifest",
                "sealing was begun and did not finish: seal the record again")
    elif not os.path.exists(man_path):
        if sealed or cur == "archived":
            rep.add(FAIL, "6. sealed record matches its manifest",
                    "the record was sealed, but manifest.json is missing")
        else:
            rep.add(WARN, "6. sealed record matches its manifest", "this record was not sealed")
    elif not sealed:
        rep.add(FAIL, "6. sealed record matches its manifest",
                "manifest.json is here, but the log records no sealing")
    else:
        # The log's copy of the manifest is the one that counts: it is inside the chain.
        logged = sealed[-1]["data"].get("manifest") or {}
        bad, notes = [], []
        try:
            man = json.load(open(man_path, encoding="utf-8"))
        except ValueError:
            man = None
        if audit.redact(man) != logged:
            bad.append("manifest.json is not the manifest the log recorded at sealing")
        for f in logged.get("files", []):
            p = os.path.join(folder, f["file"])
            if not os.path.exists(p):
                what = f"{f['file']} is missing"
            elif audit.file_digest(p) != f["sha256"]:
                what = f"{f['file']} has changed"
            else:
                continue
            # Versions before 3.2.0 listed files that are not part of the record (the
            # system's .DS_Store, the rendered report); a change to one of those is no fault.
            (bad if session_mod.sealed_file(f["file"]) else notes).append(what)
        rep.add(PASS if not bad else FAIL, "6. sealed record matches its manifest",
                (f"{len(logged.get('files', []))} files verified"
                 + (f" ({'; '.join(notes)}: not part of the record)" if notes else ""))
                if not bad else "; ".join(bad))

    # --------------------------------------- 7. every action names its operator
    if not entries:
        rep.add(FAIL, "7. every action names who took it", "there are no entries")
    else:
        anon = [e.get("seq") for e in entries if not (e.get("operator_name") or "").strip()]
        expected, wrong = None, []
        for e in entries:
            who = (e.get("operator_name") or "").strip()
            if expected is None:
                expected = who
            if e.get("kind") == "operator":
                expected = (e["data"].get("operator_now") or "").strip() or expected
                continue
            if who and expected and who != expected:
                wrong.append((e.get("seq"), who, expected))
        roster = [h.get("name") for h in (meta.get("operators") or [])]
        seen = []
        for e in entries:
            who = (e.get("operator_name") or "").strip()
            if who and who not in seen:
                seen.append(who)
        unlisted = [w for w in seen if roster and w not in roster]
        if anon:
            rep.add(FAIL, "7. every action names who took it",
                    f"{len(anon)} entr{'y' if len(anon) == 1 else 'ies'} name nobody "
                    f"(seq {', '.join(str(s) for s in anon[:6])})")
        elif wrong:
            s, who, exp = wrong[0]
            rep.add(FAIL, "7. every action names who took it",
                    f"entry {s} is attributed to {who!r}, but the last recorded handover was "
                    f"to {exp!r} — {len(wrong)} entr{'y' if len(wrong) == 1 else 'ies'} affected")
        elif unlisted:
            rep.add(FAIL, "7. every action names who took it",
                    "the log names " + ", ".join(repr(u) for u in unlisted) +
                    ", who is not in session.json's list of operators")
        elif not roster:
            rep.add(WARN, "7. every action names who took it",
                    f"{', '.join(seen)} — this record predates the operator list")
        else:
            n_hand = sum(1 for en in entries if en.get("kind") == "operator")
            rep.add(PASS, "7. every action names who took it",
                    ", ".join(seen) + (f" — {n_hand} recorded handover"
                                       f"{'s' if n_hand != 1 else ''}" if n_hand else ""))

    rep.print(ind)
    collected.append((folder, rep))

    # ---------------------------------------------------------- revotes
    # Every revote the log records is checked, whatever session.json now lists (check 3
    # has already failed a list that differs, and a revote whose record is missing).
    for child in begun + [c for c in meta.get("revotes", []) or [] if c not in begun]:
        cp = os.path.join(folder, child)
        if os.path.isdir(cp):
            verify_session(cp, depth + 1, collected)
        else:
            print(f"{ind}  (revote {child} is recorded but its folder is missing)")

    return collected


def main():
    import textout
    textout.utf8()
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    folder = sys.argv[1]
    if not os.path.isdir(folder):
        print(f"No such folder: {folder}")
        return 2
    print("=" * 72)
    print("Verifying the record of a faculty-candidate vote")
    print("=" * 72)
    collected = verify_session(folder)
    print("\n" + "=" * 72)
    rows = [r for _, rep in collected for r in rep.rows]
    n_fail = sum(1 for l, _, _ in rows if l == FAIL)
    n_warn = sum(1 for l, _, _ in rows if l == WARN)
    print(f"{len(collected)} session(s) checked: " +
          ", ".join(os.path.basename(f) for f, _ in collected))
    if n_fail:
        print(f"VERIFICATION FAILED — {n_fail} check(s) did not pass.")
        print("Do not rely on this record until each failure above is explained.")
        return 1
    print(f"All checks passed{f' ({n_warn} note(s) above)' if n_warn else ''}.")
    print("The record has not been altered since it was written, and counting the stored")
    print("ballots again gives the result that was reported.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
