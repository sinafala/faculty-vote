"""
keystore.py — the Qualtrics keys, kept in this computer's own secure store.

The client id and secret are kept by the system, never in a file of the program's own: in
the Keychain on a Mac, in the Credential Manager on Windows (through the keyring package).
The system encrypts them and opens them only to this user's login, so they are filled in
each time the program starts here and typed only once per computer. Nothing is kept unless
the operator agrees, after the keys have passed the connection check, and Forget them…
removes them.

No key is ever built into the program: its installers are public, and anything inside them
can be read out. No key is ever printed, logged, or written to a vote's folder, and no
error message here carries one.

The tests call use_memory(), so they never touch the computer's real store.
"""
import json
import os
import sys

SERVICE = "Faculty Vote: Qualtrics keys"
ACCOUNT = "service account"

_memory = None              # a stand-in store for the tests, when use_memory() has been called


class KeystoreError(Exception):
    """The system's store could not be read, written or cleared."""


class _Memory:
    """A store that lives only as long as the program, for the tests."""

    def __init__(self):
        self.items = {}

    def get_password(self, service, account):
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        self.items[(service, account)] = value

    def delete_password(self, service, account):
        if self.items.pop((service, account), None) is None:
            raise LookupError("nothing kept")


def use_memory():
    """Keep the keys in memory instead of the system's store (for the tests). Returns it."""
    global _memory
    _memory = _Memory()
    return _memory


def _store():
    if _memory is not None:
        return _memory
    import keyring
    return keyring.get_keyring()


def backend_name():
    """The store in use, by its class (for the self-test and the Keychain probe)."""
    try:
        kr = _store()
    except Exception as e:  # noqa: BLE001 -- keyring missing or broken: no store
        return f"none ({type(e).__name__})"
    return f"{type(kr).__module__}.{type(kr).__name__}"


def available():
    """Whether this computer has a store that can keep the keys."""
    if _memory is not None:
        return True
    name = backend_name()
    return not name.startswith(("none", "keyring.backends.fail", "keyring.backends.null"))


def where():
    """The store, in the operator's words."""
    if sys.platform == "darwin":
        return "this Mac's Keychain"
    if os.name == "nt":
        return "this computer's Credential Manager"
    return "this computer's keyring"


def _why(e):
    """An error from the store, without anything that could be a key."""
    return f"{type(e).__name__}"


def load():
    """The kept keys as (client_id, client_secret), or None if none are kept or this computer
    has no store. Raises KeystoreError if they are there but cannot be read (for example,
    when the operator refuses the Mac's request to open them)."""
    if not available():
        return None
    try:
        raw = _store().get_password(SERVICE, ACCOUNT)
    except Exception as e:  # noqa: BLE001 -- every store's own errors; none may carry a key
        raise KeystoreError(f"the store refused ({_why(e)})") from None
    if not raw:
        return None
    try:
        data = json.loads(raw)
        keys = (str(data["client_id"]).strip(), str(data["client_secret"]).strip())
    except (ValueError, KeyError, TypeError):
        raise KeystoreError("what is kept there is not a pair of keys") from None
    return keys if all(keys) else None


def save(client_id, client_secret):
    """Keep these keys, replacing any kept before. Raises KeystoreError on failure."""
    keys = {"client_id": (client_id or "").strip(),
            "client_secret": (client_secret or "").strip()}
    if not all(keys.values()):
        raise KeystoreError("both the client id and the client secret are needed")
    if not available():
        raise KeystoreError(f"{where()} is not available")
    try:
        _store().set_password(SERVICE, ACCOUNT, json.dumps(keys))
    except Exception as e:  # noqa: BLE001 -- every store's own errors; none may carry a key
        raise KeystoreError(f"the store refused ({_why(e)})") from None


def forget():
    """Remove the kept keys. Returns True if some were removed, False if none were kept.
    Raises KeystoreError if the store refuses."""
    if not available():
        return False
    try:
        if _store().get_password(SERVICE, ACCOUNT) is None:
            return False
        _store().delete_password(SERVICE, ACCOUNT)
    except Exception as e:  # noqa: BLE001 -- every store's own errors; none may carry a key
        raise KeystoreError(f"the store refused ({_why(e)})") from None
    return True
