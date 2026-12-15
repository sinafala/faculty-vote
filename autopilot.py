"""
autopilot.py — the simple window's driver: the whole vote, done for the operator.

The simple window (simple_app.py) asks a person only for what a person must give: their
name, the Qualtrics keys if none are kept, the vote's title, its candidates and its voters.
It asks a person to act only where the procedure needs one: to send the ballot, to close
it, to send a revote for each group of candidates the count leaves level, to record the
chair's decision where a revote leaves them level again, and to seal the record when the
checks on the ballots found a problem. Everything between is done here, step by step,
through votecontrol.VoteRun, exactly as the full window takes each step. So the vote's
record is the same as the full window's: every step in its order, every call to Qualtrics
in the audit log, and every rule enforced by the procedure itself (session.py).

The steps are not shown. When one goes wrong, NeedsAttention says what happened in plain
words, and what may be done now: try again, or abandon the vote (only before its ballot
closes, as the procedure allows).

Each function here starts from wherever the vote's record says it has got to, so a vote can
be carried on after the program was closed, and "try again" simply calls the same function.

The number of faculty who may vote is the number of voters listed: the window does not ask
for it separately (the full window asks, and warns when the two differ). A vote begun in
the full window, where the two may differ, is carried on here as it stands.
"""
import contextlib
import datetime
import glob
import io
import os
import re
import time

import audit_report
import config
import session as session_mod
import tally
import verify_audit
import votecontrol
from qualtrics import NO_ONE, Qualtrics, QualtricsError
from session import StepError
from votecontrol import VoteRun

RETRY, ABANDON = "retry", "abandon"

#: Where a vote stands, as the simple window sees it.
UNSENT = "unsent"        # begun, but its voters are not yet loaded
READY = "ready"          # its voters are loaded: the ballot may be sent
SENDING = "sending"      # sent; Qualtrics has not yet reported every invitation sent
VOTING = "voting"        # every invitation sent: voting is open
COUNTING = "counting"    # closed, not yet counted
REVOTE = "revote"        # counted, and a group of candidates left level needs its revote
CHAIR = "chair"          # every revote is sealed, and one left candidates level: the chair
REVIEW = "review"        # counted, and the checks found a problem: shown before going on
SEALING = "sealing"      # counted, and nothing more is needed: it is sealed next
DONE = "done"            # sealed
ABANDONED = "abandoned"
ABANDONING = "abandoning"  # an abandonment deleted the ballot and stopped: it is finished

#: How the record words the operator's choice to go on, having seen what the checks found.
SEEN = "The checks on the ballots found: "

#: Seconds to wait before each look at a step Qualtrics finishes in its own time. Its check
#: of a new ballot can fail for a minute while the survey is indexed; invitations take a
#: minute or two to be sent.
CHECK_WAITS = (0, 20, 40)
SENT_WAITS = (15, 30, 45, 60, 90, 120, 180)


class NeedsAttention(Exception):
    """A step went wrong. message: what to tell the operator. options: what may be done now
    (RETRY, ABANDON). run: the vote it happened to (a revote, perhaps), or None."""

    def __init__(self, message, options=(RETRY,), run=None):
        super().__init__(message)
        self.message = message
        self.options = tuple(options)
        self.run = run


def _step(run, what, fn, options=(RETRY, ABANDON)):
    """Take one step, turning a refusal or a failure into NeedsAttention."""
    try:
        return fn()
    except (StepError, QualtricsError, tally.CountError, OSError, ValueError, KeyError) as e:
        raise NeedsAttention(f"Could not {what}.\n\n{e}", options, run) from e


# ------------------------------------------------------------------- the inputs
class Voters:
    """The voter list as the operator gave it: people, and the file they came from (None if
    typed). edited: the addresses were changed after the file was read, so the corrected
    list is what is loaded, with the file kept beside it, as in the full window."""

    def __init__(self, people, path=None, edited=False):
        self.people, self.path, self.edited = list(people), path, edited

    def __len__(self):
        return len(self.people)


def read_voter_text(text):
    """(people, problems) from the addresses in the window's box. Every problem blocks: a
    line with no address, an address given twice, an address that is not an OSU name.#
    address."""
    people, problems = votecontrol.voters_from_text(text)
    problems = [p.replace(" — skipped.", ".").replace(" — kept only once.", ".")
                for p in problems]
    bad = votecontrol.osu_problems(people)
    if bad:
        problems.append(votecontrol.OSU_RULE)
        problems += bad
    return people, problems


def check_inputs(operator, title, names_text, voters_text):
    """The inputs, checked as the procedure will check them. Returns (names, people,
    problems): problems are plain sentences, and the vote may begin only when there are
    none."""
    problems = []
    if len(operator.strip()) < 2:
        problems.append("Type your name: the record names whoever runs the vote.")
    if not title.strip():
        problems.append("Give the vote a title.")
    names = [n.strip() for n in names_text.splitlines() if n.strip()]
    if not names:
        problems.append("List the candidates, one per line (a vote on one candidate has "
                        "the Yes/No question only).")
    if len({n.lower() for n in names}) != len(names):
        problems.append("A candidate is listed twice.")
    if any("|" in n for n in names):
        problems.append("A candidate's name cannot contain the character | .")
    if any(n.lower() == NO_ONE.lower() for n in names):
        problems.append(f"A candidate cannot be called {NO_ONE!r}: it is the ranking's "
                        f"choice for an empty place.")
    people, voter_problems = read_voter_text(voters_text)
    if not people and not voter_problems:
        problems.append("List the voters: their OSU addresses, one per line, or choose a "
                        "file.")
    problems += voter_problems
    return names, people, problems


def check_keys(client_id, client_secret, datacenter, base_url=None):
    """Whether Qualtrics accepts these keys. Raises NeedsAttention if not."""
    try:
        return Qualtrics(client_id, client_secret, datacenter,
                         base_url=base_url).check_access()
    except QualtricsError as e:
        err = NeedsAttention(f"Qualtrics did not accept the keys.\n\n{e}", ())
        err.keys = True                     # the window shows the boxes, to type them again
        raise err from e


def records_root():
    """Where votes are kept: the folder the last vote went in, or Documents/Faculty votes."""
    saved = config.get("sessions_root")
    if saved and os.path.isdir(saved):
        return saved
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    return os.path.join(docs if os.path.isdir(docs) else os.path.expanduser("~"),
                        "Faculty votes")


def new_folder(root, title, today=None):
    """A new folder for a vote: its date and title, made unique."""
    day = (today or datetime.date.today()).isoformat()
    base = " ".join(re.sub(r'[\\/:*?"<>|]+', " ", title).split())[:60] or "vote"
    path, n = os.path.join(root, f"{day} {base}"), 2
    while os.path.exists(path):
        path, n = os.path.join(root, f"{day} {base} ({n})"), n + 1
    return path


def quorum(eligible):
    """The quorum the procedure sets for this many eligible voters (session.py's rule)."""
    return -(-int(eligible) // 2)


# ------------------------------------------------------------- finding a vote
def unfinished(root):
    """Votes under this folder that are neither sealed nor abandoned, newest first. (A
    revote lives inside its first vote's folder, and is reached through it.)"""
    return [v for v in votecontrol.list_sessions(root)
            if v["state"] not in ("archived", "abandoned")]


def resume(folder, operator, client_id, client_secret, base_url=None):
    return _step(None, "open the vote's record",
                 lambda: VoteRun.resume(folder, operator, client_id, client_secret,
                                        base_url=base_url), ())


def top_of(run, operator):
    """The first vote: this one, or the one this revote belongs to."""
    while run.s.meta.get("parent"):
        run = _parent(run, operator)
    return run


def where(run, operator):
    """(the vote to act on, its stage). Worked out from the first vote down, from what its
    record says now: the first vote itself, or the revote under way inside it. So a revote
    that is sealed or abandoned leads back to its first vote, and to whatever that needs
    next (another group's revote, the chair's decision, or sealing)."""
    top = top_of(run, operator)
    # As it stands now: another copy may have moved it on; and anything saved and not yet
    # logged (a write failed, or the program stopped) is entered in its log.
    if not top.s.refresh():
        top.s.reconcile()
    return _where(top, operator)


def _where(run, operator):
    m, st = run.s.meta, run.state
    if st == "abandoned":
        return run, ABANDONED
    if st == "archived":
        return run, DONE
    if m.get("survey_id_deleted") and st in session_mod.STEPS["abandon"][0]:
        return run, ABANDONING
    if st in ("created", "built", "preflighted"):
        return run, UNSENT
    if st in ("voters_loaded", "open"):
        return run, READY
    if st == "invited":
        return run, (VOTING if m.get("invitations_sent") else SENDING)
    if st in ("closed", "downloaded"):
        return run, COUNTING
    # Counted. A problem the checks found is shown first, before anything more is sent or
    # sealed: a revote, the chair's decision and the sealing all rest on this count.
    if problems_found(run) and not problems_seen(run):
        return run, REVIEW
    tie = run.tie_stage()                     # are candidates left level?
    if tie == "under_way":
        name = next(n for _, stage, n in run.s.revote_groups() if stage == "under_way")
        return _where(_child(run, name, operator), operator)
    if tie == "start":
        return run, REVOTE
    if tie == "chair":
        return run, CHAIR
    return run, SEALING


def after_review(run):
    """What comes once the operator has seen the problems and goes on: REVOTE (one is to be
    sent, or is under way), CHAIR, or SEALING."""
    return {"under_way": REVOTE, "start": REVOTE, "chair": CHAIR}.get(run.tie_stage(),
                                                                      SEALING)


def problems_seen(run):
    """Whether the operator has been shown this vote's problems and chose to go on: the
    record says so (acknowledge)."""
    try:
        return any(e.get("kind") == "confirm"
                   and SEEN in str((e.get("data") or {}).get("question", ""))
                   for e in run.s.log.entries())
    except (OSError, ValueError):
        return False


def acknowledge(run, seen, then="Go on with the vote?"):
    """Record that the operator was shown the problems the checks found, and chose to go
    on. They are then not shown again before each later step."""
    if seen and run.state == "counted" and not problems_seen(run):
        _step(run, "record that the problems were seen",
              lambda: run.s.log.confirm(SEEN + " | ".join(seen) + " " + then, "yes"),
              (RETRY,))
    return run


def problems_found(run):
    """What the checks on the stored ballots report as a problem (below quorum, more
    ballots than voters, identifiers in the download, a ballot that arrived late). With
    any of these the record is not sealed until the operator has seen them: sealing
    deletes the vote from Qualtrics."""
    try:
        return [text for level, text in run.export_checks() if level == "PROBLEM"]
    except (OSError, ValueError, KeyError, tally.CountError) as e:
        return [f"The stored ballots could not be checked: {e}"]


def next_revote(run):
    """The group of candidates whose revote is sent next, and how many groups still need
    one. (None, 0) if none does."""
    waiting = [g for g, stage, _ in run.s.revote_groups() if stage == "open"]
    return (waiting[0] if waiting else None), len(waiting)


def held_again(run, group):
    """How many revotes between these candidates were sealed below quorum (each decided
    nothing, so the revote is held again)."""
    return sum(1 for _, m in run.s._children()
               if m and set(m.get("candidates") or []) == set(group)
               and m.get("state") == "archived"
               and (m.get("result") or {}).get("quorum_met") is False)


def _child(run, name, operator):
    return VoteRun.resume(os.path.join(run.folder, name), operator or run.s.operator_name,
                          run.q.client_id, run.q.client_secret,
                          base_url=run.q._base_url or None)


def _parent(run, operator):
    return VoteRun.resume(os.path.dirname(run.folder), operator or run.s.operator_name,
                          run.q.client_id, run.q.client_secret,
                          base_url=run.q._base_url or None)


def voters_file(folder):
    """The voter list a vote loaded, as kept in its folder (a revote's voters are these).
    If a list was loaded twice, once as a workbook and once as CSV, both are there: the one
    loaded last is the list the vote went to, and the record says which."""
    found = sorted(glob.glob(os.path.join(folder, "voters.*")))
    if len(found) > 1:
        try:
            import audit
            for e in reversed(audit.AuditLog(os.path.join(folder, "audit.jsonl")).entries()):
                kept = (e.get("data") or {}).get("path") or ""
                if e.get("kind") == "file" and os.path.basename(kept).startswith("voters."):
                    here = os.path.join(folder, os.path.basename(kept))
                    if here in found:
                        return here
                    break
        except (OSError, ValueError):
            pass
        found.sort(key=os.path.getmtime, reverse=True)
    return found[0] if found else None


# --------------------------------------------------------------- the steps
def begin(title, names, voters, operator, client_id, client_secret, datacenter,
          root=None, base_url=None):
    """Begin the vote in a new folder of its own. Nothing is sent to Qualtrics yet."""
    root = root or records_root()

    def go():
        os.makedirs(root, exist_ok=True)
        folder = new_folder(root, title)
        os.makedirs(folder)
        run = VoteRun.start(None, title, names, len(voters), operator, client_id,
                            client_secret, datacenter, base_url=base_url, folder=folder)
        config.save(sessions_root=root, datacenter=datacenter)
        return run
    return _step(None, "begin the vote", go, ())


def send(run, voters, confirmed_by, wait=time.sleep):
    """From a vote just begun (or wherever it stopped) to every invitation confirmed sent:
    check the keys, build the ballot, check it, load the voters, open the ballot, send the
    invitations, and wait for Qualtrics to report them all sent. voters: a Voters, needed
    only if they are not loaded yet. confirmed_by: the operator, who chose to send it."""
    _step(run, "check the Qualtrics keys", run.check_access)
    if run.state == "created":
        _step(run, "create the ballot in Qualtrics", run.build)
    if run.state == "built":
        _check_ballot(run, wait)
    # A list that did not all go in (Qualtrics refused an address) is loaded again. The
    # measure is the list itself, not the number of faculty who may vote: the full window
    # lets the two differ.
    if run.state == "preflighted" or (
            run.state == "voters_loaded" and voters is not None and len(voters)
            and run.s.meta.get("voters_loaded") != len(voters)):
        _load(run, voters)
    if run.state == "voters_loaded":
        _step(run, "open the ballot", run.open_ballot)
    if run.state == "open":
        _step(run, "send the invitations", lambda: run.invite(confirmed_by=confirmed_by))
    if run.state == "invited" and not run.s.meta.get("invitations_sent"):
        confirm_sent(run, wait)
    return run


def _check_ballot(run, wait):
    failed = []
    for w in CHECK_WAITS:
        wait(w)
        passed, checks = _step(run, "check the ballot", run.preflight)
        if passed:
            return
        failed = [f"{c['check']} ({c['detail']})" if c.get("detail") else c["check"]
                  for c in checks if not c["ok"]]
    raise NeedsAttention("The ballot did not pass its check, so nothing has been sent to "
                         "any voter. What failed:\n\n" + "\n".join(failed), (RETRY, ABANDON),
                         run)


def _load(run, voters):
    if voters is None or not len(voters):
        raise NeedsAttention("The voter list is not at hand, so the ballot cannot be sent. "
                             "Abandon this vote and begin it again.", (ABANDON,), run)

    def go():
        if voters.path and not voters.edited:
            path = voters.path
        elif voters.path:
            path = run.save_corrected_voters(voters.people, voters.path)
        else:
            path = run.save_typed_voters(voters.people)
        return run.load_voters(path)
    added, _ = _step(run, "load the voters into Qualtrics", go)
    if added != len(voters):
        raise NeedsAttention(f"Only {added} of the {len(voters)} voters were loaded "
                             f"into Qualtrics, so the ballot has not been sent. Try again; "
                             f"if it happens again, abandon this vote.", (RETRY, ABANDON), run)


def confirm_sent(run, wait=time.sleep, waits=SENT_WAITS):
    """Wait for Qualtrics to report every invitation sent. Invitations that failed,
    bounced or were blocked mean the vote cannot go on (no second mailing is allowed)."""
    text = ""
    for w in waits:
        wait(w)
        passed, text, totals = _step(run, "check that the invitations were sent",
                                     run.check_sent)
        if passed:
            return
        if votecontrol.sent_failed(totals):
            raise NeedsAttention(text, (ABANDON,), run)
    raise NeedsAttention("Qualtrics has not yet reported every invitation sent.\n\n" + text,
                         (RETRY, ABANDON), run)


def turnout(run):
    """How many have voted (recorded, as in the full window). Never who."""
    return _step(run, "ask Qualtrics how many have voted", run.progress, (RETRY,))


def close_and_count(run):
    """Close the ballot, download the ballots, check and count them. Returns the result.
    From here the vote cannot be abandoned: its ballots are counted and sealed."""
    if run.state in ("open", "invited"):
        _step(run, "close the ballot", run.close_ballot, (RETRY,))
    if run.state == "closed":
        _step(run, "download the ballots", run.download, (RETRY,))
    if run.state == "downloaded":
        _step(run, "check the downloaded ballots", run.check_data, (RETRY,))
        _step(run, "count the ballots", run.count, (RETRY,))
    return run.s.meta.get("result") or {}


def revote(run, confirmed_by, wait=time.sleep):
    """Send the revote for the next group of candidates still level, to the same voters
    (the list this vote loaded). If that revote was already begun and stopped part-way, it
    is carried on, not begun a second time. Returns the revote."""
    under_way = next((n for _, stage, n in run.s.revote_groups() if stage == "under_way"),
                     None)
    if under_way:
        child = _step(run, "open the revote's record",
                      lambda: _child(run, under_way, confirmed_by), (RETRY,))
    else:
        child = _step(run, "begin the revote", run.start_revote, (RETRY,))
    voters = voters_file(run.folder)
    if not voters:
        raise NeedsAttention("This vote's voter list is not in its folder, so the revote "
                             "cannot be sent.", (ABANDON,), child)
    people, _ = votecontrol.read_voters(voters)
    return send(child, Voters(people, voters), confirmed_by, wait)


def chair_decides(run, order, reasons, chair):
    """Record the chair's decision between candidates a revote left level."""
    return _step(run, "record the chair's decision",
                 lambda: run.record_chair_decision(order, reasons, chair), (RETRY,))


def seal(run, operator, seen=None):
    """Seal this vote. Sealing verifies the record first, and only then deletes the vote
    from Qualtrics. seen: the problems the checks found, which the operator was shown and
    chose to seal over (it goes in the record). Returns the vote to go on with: for a
    revote, the vote it belongs to, which may need another revote, the chair's decision,
    or sealing in its turn."""
    acknowledge(run, seen, "Seal the record, which deletes the vote from Qualtrics?")
    if run.state != "archived":
        out = _step(run, "seal the record", run.archive, (RETRY,))
        if not out["verified"]:
            raise NeedsAttention(
                "The record was sealed, but it did not verify:\n\n"
                + "".join(f"  {c}: {d}\n" for _, c, d in out["failures"])
                + "".join(f"\n{n}\n" for n in out.get("notes") or [])
                + "\nDo not rely on it until each failure is explained. Open its folder in "
                  "the full program, and tell whoever looks after the program.", (), run)
    return _parent(run, operator) if run.s.meta.get("parent") else run


def abandon(run, reason, confirmed_by):
    """Abandon the vote: delete it from Qualtrics and record why. Returns what was deleted."""
    return _step(run, "abandon the vote", lambda: run.abandon(reason, confirmed_by=confirmed_by),
                 (RETRY,))


def outcome(run, operator):
    """What a sealed vote decided, as (lines to show, the problems found in the ballots,
    what failed when the sealed record was verified just now). The lines give the final
    ranking first, with what decided each position, where there is one; then the vote's
    result, each revote's, and the chair's decision. Where there is no ranking, the vote's
    own result is the first line, and says why."""
    lines, problems = [], []

    def tell(r, label):
        m = r.s.meta
        res = m.get("result") or {}
        lines.append(f"{label} ({', '.join(m['candidates'])}): {res.get('status', '')}")
        if res.get("ballots") is not None:
            lines.append(f"    {res['ballots']} ballots; quorum {m['quorum']} of "
                         f"{m['eligible']}.")
        if not m.get("parent") and len(m["candidates"]) > 1 \
                and res.get("quorum_met") is not False and "qualified" in res:
            yes = list(res["qualified"])
            no = [c for c in m["candidates"] if c not in yes]
            lines.append("    Qualifies: " + (", ".join(yes) if yes else "nobody") + "."
                         + (f" Does not qualify: {', '.join(no)}." if no else ""))
        if r.state == "archived" and not os.path.exists(
                os.path.join(r.folder, "audit_report.html")):
            # A stop just after sealing left the readable copy unwritten. It is only a
            # copy: if it cannot be written now either, the record stands without it.
            with contextlib.suppress(Exception), contextlib.redirect_stdout(io.StringIO()):
                audit_report.render(r.folder)
        try:
            problems.extend(f"{label}: {t}" for lvl, t in r.export_checks()
                            if lvl == "PROBLEM")
        except (OSError, ValueError, KeyError, tally.CountError):
            pass
    m = run.s.meta
    tell(run, "The vote")
    for name, cm in run.s._children():
        if cm and cm.get("state") == "archived":
            try:
                tell(_child(run, name, operator), "The revote")
            except (StepError, OSError, ValueError, KeyError):
                lines.append(f"The revote in {name}: its record could not be read.")
        elif cm and cm.get("state") == "abandoned":
            lines.append(f"A revote ({', '.join(cm.get('candidates') or [])}) was abandoned.")
    for d in m.get("chair_decisions") or []:
        lines.append(f"The chair ({d['chair']}) decided between "
                     f"{' and '.join(d['candidates'])}: {', then '.join(d['order'])}.")
        lines.append(f"    The chair's reasons: {d['reasons']}")
    res = m.get("result") or {}
    final = m.get("final") or run.s.final()
    if final and final.get("order") and res.get("quorum_met") is not False:
        order, dec = final["order"], final["decided_by"]
        if len(order) > 1 and final.get("complete"):
            first = ["The final ranking:"]
            first += [f"    {i}. {n}" for i, n in enumerate(order, 1)]
            first += [f"    {x} above {y}: decided by {how}."
                      for x, y, how in zip(order, order[1:], dec)]
            lines[:0] = [*first, ""]             # the result first; how it was reached, below
    failures = []
    try:
        with contextlib.redirect_stdout(io.StringIO()):     # it prints as it goes
            checked = verify_audit.verify_session(run.folder)
        for _, rep in checked:
            failures += [f"{c}: {d}" for lvl, c, d in rep.rows if lvl == verify_audit.FAIL]
    except Exception as e:  # noqa: BLE001 -- a record that cannot be checked is not verified
        failures.append(f"The record could not be checked: {type(e).__name__}: {e}")
    return lines, problems, failures
