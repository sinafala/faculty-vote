#!/usr/bin/env python3
"""
audit.py — the tamper-evident record of a vote.

Every action taken during a ballot is appended to audit.jsonl as one JSON line. Each line
carries the SHA-256 of the line before it, so the file is a chain: changing, removing or
reordering any line breaks every hash after it, and the verifier says exactly where.

This proves the record has not been edited since it was written. It does not prove the record
is true — nothing can, from inside — which is why the chain is paired with independent
re-counting in verify_audit.py: the stored responses are counted again from scratch and the
answer compared with what was logged at the time.

Nothing here talks to Qualtrics or needs any package.
"""
import datetime
import getpass
import hashlib
import json
import os
import platform
import socket
import threading
import time

GENESIS = "0" * 64
SCHEMA = 1

#: Opening the log to add an entry is tried again after these pauses (seconds).
OPEN_PAUSES = (0.2, 0.5, 1.0)

# Fields never written to the log, wherever they appear in a nested structure.
SECRET_KEYS = {"client_secret", "access_token", "authorization", "x-api-token", "token",
               "password", "secret", "api_token", "bearer"}


def _utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def canonical(obj):
    """The exact bytes a hash is taken over. Stable across machines and Python versions."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def redact(value):
    """Strip anything secret before it reaches the log. A number is never a credential
    here (the keys and tokens are text), so a count filed under such a name is kept: a
    candidate called Bearer or Token must not have their votes blanked from the record."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).lower() in SECRET_KEYS and not isinstance(v, (int, float)):
                out[k] = "[redacted]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and len(value) > 4000:
        return value[:4000] + f"… [{len(value) - 4000} more characters]"
    return value


def operator():
    """Who is running this, recorded once per session and on every entry.

    Qualtrics will record the service account as the actor for every API call, so the human
    identity has to come from here. That is the whole point of recording it.
    """
    return {
        "os_user": getpass.getuser(),
        "host": socket.gethostname(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pid": os.getpid(),
    }


#: One lock for each log file, shared by every AuditLog in this program that writes to it.
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path):
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(os.path.abspath(path), threading.Lock())


#: Where in the file the lock between programs is taken on Windows: far past its end, so
#: that nothing reading the log ever meets the locked byte.
_FAR = 2 ** 40


def _hold(fh):
    """Hold the open log against other copies of the program until _release. Returns how
    it is held ("posix", "windows"), or None where it could not be (a file system without
    locks, say): the entry is then written as before, held only within this program."""
    try:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        return "posix"
    except ImportError:
        pass
    except OSError:
        return None
    try:
        import msvcrt
        os.lseek(fh.fileno(), _FAR, os.SEEK_SET)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)   # waits up to ten seconds
        return "windows"
    except (ImportError, OSError):
        return None


def _release(fh, held):
    try:
        if held == "posix":
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        elif held == "windows":
            import msvcrt
            os.lseek(fh.fileno(), _FAR, os.SEEK_SET)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass                          # closing the file releases it in any case


class AuditLog:
    """Append-only, hash-chained log. One per session (and one per revote).

    A vote's folder may be open more than once in the program (a window going back to a
    first vote from its revote holds both), and a window does its steps on another thread.
    So each entry is added under the file's own lock, and chained to the entry that is last
    in the file at that moment, not to the last one this object wrote: two writers cannot
    break the chain between them. The file is also held against other copies of the program
    while an entry is added (_hold), for a vote open in two programs at once."""

    def __init__(self, path, operator_name=None):
        self.path = path
        self.operator_name = operator_name
        self._seq, self._last = self._tail()
        self._size = self._bytes()

    def _bytes(self):
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0

    # ---------------------------------------------------------------- reading
    def _tail(self):
        """Sequence number and hash of the last entry, or (0, GENESIS) if new."""
        if not os.path.exists(self.path):
            return 0, GENESIS
        seq, last = 0, GENESIS
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                seq, last = e.get("seq", seq), e.get("hash", last)
        return seq, last

    def entries(self):
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    # ---------------------------------------------------------------- writing
    def _there(self, unless):
        """Whether an entry about to be written is in the log already, by the caller's test
        of the entries as they stand. A log that cannot be read is for the verifier to
        report: the entry is written."""
        try:
            return bool(unless(self.entries()))
        except (ValueError, OSError):
            return False

    def append(self, kind, summary, _unless=None, **data):
        """Add one entry. Returns it. kind is a short machine label; summary is for a human.

        _unless: a test of the log's entries as they stand, made while the log is held. If
        it says the entry is there already, nothing is written and None is returned. Two
        copies of the program may each mean to write the same entry (one that took a step,
        and one that found the step saved and not yet logged): whichever comes first writes
        it, and the other finds it there."""
        with _lock_for(self.path):
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            # On Windows a virus scanner or a file-syncing service can hold the file for
            # an instant: opening it is tried again for a moment. Nothing has been written
            # when opening fails, so trying again cannot write an entry twice.
            for pause in OPEN_PAUSES + (None,):
                try:
                    fh = open(self.path, "a", encoding="utf-8")  # noqa: SIM115
                    break
                except OSError:
                    if pause is None:
                        raise
                    time.sleep(pause)
            with fh:
                # The file is held against other copies of the program while the entry is
                # chained to the last one in it and written: two programs open on one vote
                # cannot break the chain between them either.
                held = _hold(fh)
                try:
                    if self._bytes() != self._size:   # another writer has added to the file
                        self._seq, self._last = self._tail()
                        self._size = self._bytes()
                    if _unless is not None and self._there(_unless):
                        return None
                    entry = {
                        "schema": SCHEMA,
                        "seq": self._seq + 1,
                        "at": _utc(),
                        "prev": self._last,
                        "kind": kind,
                        "summary": summary,
                        "operator_name": self.operator_name,
                        "operator": operator(),
                        "data": redact(data),
                    }
                    entry["hash"] = digest(entry)
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                finally:
                    _release(fh, held)
            self._seq, self._last = entry["seq"], entry["hash"]
            self._size = self._bytes()
        return entry

    # convenience wrappers, so call sites read as what happened ---------------
    def api(self, method, path, status, request=None, response=None, error=None):
        return self.append("api", f"{method} {path} → {status}",
                           method=method, path=path, status=status,
                           request=request, response=response, error=error)

    def action(self, summary, **data):
        return self.append("action", summary, **data)

    def state(self, frm, to, summary=None, unless=None):
        return self.append("state", summary or f"state {frm} → {to}", _unless=unless,
                           **{"from": frm, "to": to})

    def confirm(self, question, answer):
        return self.append("confirm", f"operator was asked: {question} → {answer}",
                           question=question, answer=answer)

    def file(self, path, note=""):
        d = file_digest(path)
        return self.append("file", f"{note or 'file'}: {os.path.basename(path)} "
                                   f"({os.path.getsize(path)} bytes)",
                           path=os.path.abspath(path), sha256=d,
                           bytes=os.path.getsize(path), note=note)

    def note(self, summary, **data):
        return self.append("note", summary, **data)

    def problem(self, summary, **data):
        return self.append("problem", summary, **data)


# -------------------------------------------------------------------- verify
def verify_chain(path):
    """Re-walk the chain. Returns (ok, [messages], entry_count)."""
    msgs, ok = [], True
    if not os.path.exists(path):
        return False, [f"no log at {path}"], 0
    prev, n, seen = GENESIS, 0, 0
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            seen += 1
            try:
                e = json.loads(line)
            except json.JSONDecodeError as ex:
                return False, msgs + [f"line {lineno}: not valid JSON ({ex})"], seen
            stated = e.pop("hash", None)
            recomputed = digest(e)
            if stated != recomputed:
                ok = False
                msgs.append(f"line {lineno} (seq {e.get('seq')}): contents were changed after "
                            f"they were written — the stored hash does not match")
            if e.get("prev") != prev:
                ok = False
                msgs.append(f"line {lineno} (seq {e.get('seq')}): chain broken — expected to "
                            f"follow {prev[:12]}…, found {str(e.get('prev'))[:12]}… "
                            f"(a line was removed, inserted or reordered)")
            if e.get("seq") != n + 1:
                ok = False
                msgs.append(f"line {lineno}: sequence jumped from {n} to {e.get('seq')}")
            n = e.get("seq", n + 1)
            prev = stated
    if ok:
        msgs.append(f"chain intact: {seen} entries, unbroken from the first to the last")
    return ok, msgs, seen
