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

GENESIS = "0" * 64
SCHEMA = 1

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
    """Strip anything secret before it reaches the log."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).lower() in SECRET_KEYS:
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


class AuditLog:
    """Append-only, hash-chained log. One per session (and one per revote)."""

    def __init__(self, path, operator_name=None):
        self.path = path
        self.operator_name = operator_name
        self._seq, self._last = self._tail()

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
    def append(self, kind, summary, **data):
        """Add one entry. Returns it. kind is a short machine label; summary is for a human."""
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
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._seq, self._last = entry["seq"], entry["hash"]
        return entry

    # convenience wrappers, so call sites read as what happened ---------------
    def api(self, method, path, status, request=None, response=None, error=None):
        return self.append("api", f"{method} {path} → {status}",
                           method=method, path=path, status=status,
                           request=request, response=response, error=error)

    def action(self, summary, **data):
        return self.append("action", summary, **data)

    def state(self, frm, to, summary=None):
        return self.append("state", summary or f"state {frm} → {to}", **{"from": frm, "to": to})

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
