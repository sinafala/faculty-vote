"""
autopilot.py — the simple window's driver: the whole vote, done for the operator.

The simple window (simple_app.py) asks a person only for what a person must give: their
name, the Qualtrics keys if none are kept, the vote's title, its candidates and its voters.
It asks a person to act only where the procedure needs one: to send the ballot, to close
it, and to send a revote when the count calls for one. Everything between is done here,
step by step, through votecontrol.VoteRun, exactly as the full window takes each step. So
the vote's record is the same as the full window's: every step in its order, every call to
Qualtrics in the audit log, and every rule enforced by the procedure itself (session.py).

The steps are not shown. When one goes wrong, NeedsAttention says what happened in plain
words, and what may be done now: try again, or abandon the vote (only before its ballot
closes, as the procedure allows).

Each function here starts from wherever the vote's record says it has got to, so a vote can
be carried on after the program was closed, and "try again" simply calls the same function.

The number of faculty who may vote is the number of voters listed: the window does not ask
for it separately (the full window asks, and warns when the two differ).
"""
import datetime
import glob
import os
import re
import time

import config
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
REVOTE = "revote"        # counted, and a revote is needed
SEALING = "sealing"      # counted, and nothing more is needed: it is sealed next
DONE = "done"            # sealed
ABANDONED = "abandoned"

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
    except (StepError, QualtricsError, OSError, ValueError, KeyError) as e:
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
    if len(names) < 2:
        problems.append("List at least two candidates, one per line.")
    if len({n.lower() for n in names}) != len(names):
        problems.append("A candidate is listed twice.")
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
    """Votes under this folder that are neither sealed nor abandoned, newest first."""
    return [v for v in votecontrol.list_sessions(root)
            if v["state"] not in ("archived", "abandoned")]


def resume(folder, operator, client_id, client_secret, base_url=None):
    return _step(None, "open the vote's record",
                 lambda: VoteRun.resume(folder, operator, client_id, client_secret,
                                        base_url=base_url), ())


def where(run, operator):
    """(the vote to act on, its stage): this vote, or the revote under way inside it."""
    m, st = run.s.meta, run.state
    if st == "abandoned":
        return run, ABANDONED
    if st == "archived":
        return run, DONE
    if st in ("created", "built", "preflighted"):
        return run, UNSENT
    if st in ("voters_loaded", "open"):
        return run, READY
    if st == "invited":
        return run, (VOTING if m.get("invitations_sent") else SENDING)
    if st in ("closed", "downloaded"):
        return run, COUNTING
    if (m.get("result") or {}).get("tied") and not m.get("parent"):  # tied (a revote's
        # tie goes to the chair: the procedure allows one revote)
        live = run.s.live_revotes()
        if not live:
            return run, REVOTE
        child = _child(run, live[-1], operator)
        if child.state != "archived":
            return where(child, operator)
    return run, SEALING


def _child(run, name, operator):
    return VoteRun.resume(os.path.join(run.folder, name), operator or run.s.operator_name,
                          run.q.client_id, run.q.client_secret,
                          base_url=run.q._base_url or None)


def _parent(run, operator):
    return VoteRun.resume(os.path.dirname(run.folder), operator or run.s.operator_name,
                          run.q.client_id, run.q.client_secret,
                          base_url=run.q._base_url or None)


def voters_file(folder):
    """The voter list a vote loaded, as kept in its folder (a revote's voters are these)."""
    found = sorted(glob.glob(os.path.join(folder, "voters.*")))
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
    if run.state == "preflighted" or (
            run.state == "voters_loaded"
            and run.s.meta.get("voters_loaded") != run.s.meta["eligible"]):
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
    if added != run.s.meta["eligible"]:
        raise NeedsAttention(f"Only {added} of the {run.s.meta['eligible']} voters were loaded "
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
    """Begin the revote the count calls for, between the tied candidates, and send it to the
    same voters (the list this vote loaded). Returns the revote."""
    child = _step(run, "begin the revote", run.start_revote)
    voters = voters_file(run.folder)
    if not voters:
        raise NeedsAttention("This vote's voter list is not in its folder, so the revote "
                             "cannot be sent.", (ABANDON,), child)
    people, _ = votecontrol.read_voters(voters)
    return send(child, Voters(people, voters), confirmed_by, wait)


def seal(run, operator):
    """Seal this vote, then each vote above it that was waiting on it (a revote's first
    vote). Sealing verifies the record first, and only then deletes the vote from
    Qualtrics. Returns the top vote."""
    while True:
        out = _step(run, "seal the record", run.archive, (RETRY,))
        if not out["verified"]:
            raise NeedsAttention(
                "The record was sealed, but it did not verify:\n\n"
                + "".join(f"  {c}: {d}\n" for _, c, d in out["failures"])
                + "\nDo not rely on it until each failure is explained. Open its folder in "
                  "the full program, and tell whoever looks after the program.", (), run)
        if not run.s.meta.get("parent"):
            return run
        up = _parent(run, operator)
        if up.state != "counted":
            return up
        run = up


def abandon(run, reason, confirmed_by):
    """Abandon the vote: delete it from Qualtrics and record why. Returns what was deleted."""
    return _step(run, "abandon the vote", lambda: run.abandon(reason, confirmed_by=confirmed_by),
                 (RETRY,))


def outcome(run, operator):
    """What a sealed vote decided, as lines to show: its result, then each revote's, and any
    problem found in the ballots."""
    lines, problems = [], []
    while run is not None:
        m = run.s.meta
        res = m.get("result") or {}
        label = "The vote" if not m.get("parent") else "The revote"
        lines.append(f"{label} ({', '.join(m['candidates'])}): {res.get('status', '')}")
        if res.get("order"):
            lines.append("    Order: " + " > ".join(res["order"]))
        if res.get("ballots") is not None:
            lines.append(f"    {res['ballots']} ballots; quorum {m['quorum']} of "
                         f"{m['eligible']}.")
        try:
            problems += [t for lvl, t in run.export_checks() if lvl == "PROBLEM"]
        except (OSError, ValueError):
            pass
        live = run.s.live_revotes()
        run = _child(run, live[-1], operator) if live else None
    return lines, problems
