#!/usr/bin/env python3
"""
config.py — the few things the app remembers between sessions.

Only defaults live here: the name of the person who usually runs the ballots (the department
administrative assistant), where session folders are kept, and which Qualtrics datacenter the
account belongs to. Nothing secret is stored — credentials stay in the environment.

A remembered name is a convenience, never an assertion. The app offers it as the pre-filled
answer and the operator confirms or corrects it every time a session starts, because the
audit record has to name the person actually at the keyboard.

Stored per Windows/macOS user account, not in the session folders, so a shared drive full of
vote records carries no assumption about who ran them:

    Windows   %APPDATA%\\BallotApp\\config.json
    macOS     ~/Library/Application Support/BallotApp/config.json
    other     ~/.config/ballot-app/config.json
"""
import json
import os

FILENAME = "config.json"
#: guide is "on" or "off": whether the guide starts on each tab as it is reached.
KEYS = ("operator_name", "sessions_root", "datacenter", "my_user_id", "guide")


def app_dir():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "BallotApp")
    home = os.path.expanduser("~")
    mac = os.path.join(home, "Library", "Application Support")
    if os.path.isdir(mac):
        return os.path.join(mac, "BallotApp")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return os.path.join(base, "ballot-app")


def config_path():
    return os.path.join(app_dir(), FILENAME)


def load():
    """Everything remembered, as a dict. Missing or unreadable file means no defaults."""
    try:
        with open(config_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return {k: v for k, v in data.items() if k in KEYS and v}
    except (OSError, ValueError):
        return {}


def get(key, default=None):
    return load().get(key, default)


def save(**kw):
    """Remember these values, keeping anything already stored. Returns the new settings."""
    data = load()
    for k, v in kw.items():
        if k not in KEYS:
            raise KeyError(f"{k!r} is not something this app remembers: {', '.join(KEYS)}")
        if v is None or (isinstance(v, str) and not v.strip()):
            data.pop(k, None)
        else:
            data[k] = v.strip() if isinstance(v, str) else v
    os.makedirs(app_dir(), exist_ok=True)
    tmp = config_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, config_path())
    return data


def default_operator():
    """The name to pre-fill. The operator still has to confirm it."""
    return get("operator_name", "")


def remember_operator(name):
    """Called after the operator has confirmed their name for a session."""
    if name and name.strip():
        save(operator_name=name.strip())
    return name


def main():
    import textout
    textout.utf8()
    print(f"settings file: {config_path()}")
    data = load()
    if not data:
        print("nothing remembered yet")
        return 0
    for k in KEYS:
        if k in data:
            print(f"  {k:14} {data[k]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
