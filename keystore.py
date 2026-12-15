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

On a Mac the Keychain asks for the login password before a program may open, replace or
remove an item that another program kept, and to the Keychain every copy of this program
that is signed differently is another program (each local test build is; so is the other
of the two Faculty Vote programs). Its dialog is the system's, and carries none of our
words but the item's name. So will_ask() finds out, without that dialog appearing, whether
it is about to appear, and why_asked() is what the window says first. Both keys are one
item, read with one call: where the Keychain asks twice in a row, both are its own.
keyring replaces an item by finding it, deleting it and adding it anew, so replacing
another copy's keys can bring more requests than reading them does.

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


class WouldAsk(Exception):
    """The store was forbidden to ask the user anything, and would have had to."""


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


#: What the Keychain answers when it may not ask and would have to: -25293 (seen on this
#: Mac, 15 December 2026, for an item another program made) and -25308, its own name for it.
_MAC_WOULD_ASK = (-25293, -25308)


def _mac_quietly(read):
    """Call read() with the Mac's Keychain forbidden to put its dialog up, and return what
    it returns. Raises WouldAsk if the Keychain refused because it would have had to ask.

    Tried on 15 December 2026 (macOS 27.2): an item another program made is refused at once,
    with no dialog; an item this program made is read; an item not there is "not found".
    The setting is the whole program's, so it is always put back."""
    import ctypes
    from ctypes.util import find_library
    allow = ctypes.CDLL(find_library("Security")).SecKeychainSetUserInteractionAllowed
    allow.argtypes, allow.restype = [ctypes.c_ubyte], ctypes.c_int32
    if allow(0) != 0:
        raise OSError("the Keychain's dialog could not be forbidden")
    try:
        return read()
    except Exception as e:                # keyring wraps the Keychain's own error
        status = (getattr(e.__cause__, "args", None) or (None,))[0]
        if status in _MAC_WOULD_ASK:
            raise WouldAsk from None
        raise
    finally:
        allow(1)


def _quiet():
    """The way to use the store with the system forbidden to ask the user anything, or None
    where the system never asks (Windows) or cannot be told not to."""
    if _memory is not None:
        return getattr(_memory, "quietly", None)        # the tests' store may play one
    return _mac_quietly if sys.platform == "darwin" else None


def _kept_quietly():
    """Whether keys are kept: True, False, or WouldAsk raised if the system would have to
    ask the user before saying. None where that cannot be found out quietly."""
    quietly = _quiet()
    if quietly is None:
        return None
    try:
        return quietly(lambda: _store().get_password(SERVICE, ACCOUNT)) is not None
    except WouldAsk:
        raise
    except Exception:  # noqa: BLE001 -- not found out; the real attempt reports any failure
        return None


def will_ask():
    """Whether the system is about to ask the user's leave before this program may open,
    replace or remove the kept keys. A Mac's Keychain asks, for the login password, when
    another copy of the program kept them. Found out without the system's dialog appearing;
    False where the system never asks, or where it cannot be told."""
    if not available():
        return False
    try:
        _kept_quietly()
    except WouldAsk:
        return True
    return False


def can_look_quietly():
    """Whether this program can forbid the system to ask while it looks, which is what
    will_ask() rests on: True, or the error that stopped it. None where the system never
    asks. Nothing kept is touched. The built program's self-test runs this: a program that
    could not would say nothing before the system asked, and nobody would know."""
    quietly = _quiet()
    return None if quietly is None else bool(quietly(lambda: True))


def why_asked(program, doing="read"):
    """What to tell the operator just before the system asks for their login password (see
    will_ask). doing: "read" at the start; "again" when the window has been cleared after
    a vote; "replace" when keys are kept in place of others; "remove" when they are
    forgotten."""
    about, denied = {
        "read": (f"{program} is about to read the Qualtrics keys kept in {where()}",
                 "type the keys instead"),
        "again": ((f"The window has been cleared for the next vote, so {program} is about to "
                   f"read the Qualtrics keys kept in {where()} again"),
                  "type the keys instead"),
        "replace": ((f"{program} is about to put these Qualtrics keys in {where()}, in place "
                     f"of the ones kept there"), "the keys are held in this window only"),
        "remove": (f"{program} is about to remove the Qualtrics keys kept in {where()}",
                   "the keys stay where they are"),
    }[doing]
    return (f"{about}. macOS will ask for your Mac login password first.\n\n"
            f"It asks because another copy of the program kept those keys: an earlier "
            f"version, or the other of the two Faculty Vote programs. It may ask more than "
            f"once in a row. Every request is for this one step.\n\n"
            f"Always Allow tells macOS not to ask this copy of the program again. Allow lets "
            f"it through this once. Deny stops it, and nothing is lost: {denied}.")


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
        try:
            kept = _kept_quietly()      # on a Mac, without the Keychain asking just to look
        except WouldAsk:
            kept = True
        if kept is None:
            kept = _store().get_password(SERVICE, ACCOUNT) is not None
        if not kept:
            return False
        _store().delete_password(SERVICE, ACCOUNT)
    except Exception as e:  # noqa: BLE001 -- every store's own errors; none may carry a key
        raise KeystoreError(f"the store refused ({_why(e)})") from None
    return True
