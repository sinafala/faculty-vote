#!/usr/bin/env python3
"""Build the Faculty Vote program and its installer for this system (PyInstaller).

Steps:

1. the icon, drawn here in pure Python, so no image file lives in git;
2. PyInstaller into ``dist/Faculty Vote.app`` (macOS) or ``dist/FacultyVote/`` (Windows);
3. the frozen program's own self-test, run from the built program — the check that catches a
   module PyInstaller failed to collect;
4. the installer: a ``.dmg`` on macOS (``hdiutil``); on Windows a portable ``.zip`` and, when
   Inno Setup's ``ISCC`` is found, a ``-setup.exe``;
5. ``dist/build-report.json`` (``build-report-simple.json`` for the simple window): what was
   made, its size and SHA-256.

On macOS ``--sign`` also signs the program with a Developer ID, inside out, with the hardened
runtime and a secure timestamp, before the image is made; then signs the image, has Apple
notarise it and staples the ticket. The identity and the notary credentials come from the
environment where it holds them (GitHub Actions, from the repository's secrets), else from a
keychain profile on this Mac. No credential is printed, logged or written: the report records
which form was used, never a value.

    python3 tools/build_installer.py                 # unsigned, for testing
    python3 tools/build_installer.py --sign          # signed and notarised (macOS)
    python3 tools/build_installer.py --app simple    # the simple window (simple_app.py)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import version as V                                                      # noqa: E402
import guide                                                             # noqa: E402

#: The programs built here: the full window, and the simple one, which runs the same vote
#: asking only what a person must give. --app chooses; each has its own name, icon colour,
#: installer and report, so the two can be installed side by side.
PROGRAMS = {
    "full": {"name": V.APP_NAME, "slug": V.SLUG, "script": "ballot_app.py",
             "bundle_id": "edu.osu.sociology.facultyvote", "iss": "facultyvote.iss",
             "colour": (31, 56, 100), "guide": True, "suffix": "",
             "forget": "Forget them… on the Start tab"},
    "simple": {"name": "Faculty Vote Simple", "slug": "FacultyVoteSimple",
               "script": "simple_app.py", "bundle_id": "edu.osu.sociology.facultyvote.simple",
               "iss": "facultyvote-simple.iss", "colour": (22, 96, 72), "guide": False,
               "suffix": "-simple",
               "forget": "Forget the kept Qualtrics keys… on the first screen"},
}
PROGRAM = PROGRAMS["full"]
NAME, SLUG = PROGRAM["name"], PROGRAM["slug"]


def choose(app: str) -> None:
    """Build this program (a key of PROGRAMS) from here on."""
    global PROGRAM, NAME, SLUG
    PROGRAM = PROGRAMS[app]
    NAME, SLUG = PROGRAM["name"], PROGRAM["slug"]

BUILD = ROOT / "build"
DIST = ROOT / "dist"
#: The one-page guide shipped beside the program (made from guide.py).
QUICK_GUIDE = "Faculty Vote Quick Guide.html"
#: The first four bytes of a Mach-O file: 32- and 64-bit, either byte order, and universal.
MACHO_MAGIC = {bytes.fromhex(m) for m in
               ("feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe", "bebafeca")}
#: The modules the window imports indirectly; PyInstaller is told about each by name.
HIDDEN = ["audit", "audit_report", "chairbox", "config", "qualtrics", "report", "session",
          "tally", "verify_audit", "votecontrol", "version", "guide", "textout"]
#: The notary credentials in the environment, by form, in the order preferred. A form is used
#: only when every one of its variables is set; with none set, a keychain profile is used.
NOTARY_ENV = {"api-key": ("APPLE_API_KEY_PATH", "APPLE_API_KEY_ID", "APPLE_API_ISSUER"),
              "apple-id": ("APPLE_ID", "APPLE_APP_PASSWORD", "APPLE_TEAM_ID")}
_NOTARY_FLAGS = {"api-key": ("--key", "--key-id", "--issuer"),
                 "apple-id": ("--apple-id", "--password", "--team-id")}
DEFAULT_PROFILE = os.environ.get("APPLE_NOTARY_PROFILE", "faculty-vote-notary")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _arch() -> str:
    m = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(m, m)


# ----------------------------------------------------------------------- the icon
def _png(path: Path, size: int) -> Path:
    """Draw the icon and write it as a PNG, with no imaging library.

    A navy square, a paler ballot box, and a tick. Deliberately plain: it has to read at
    16 pixels in a Windows task bar. The simple window's is green, to tell the two apart.
    """
    navy = PROGRAM["colour"]
    paper, ink, clear = (245, 247, 250), (255, 255, 255), navy
    px = [[clear for _ in range(size)] for _ in range(size)]
    u = size / 32.0

    def box(x0, y0, x1, y1, colour):
        for y in range(max(0, int(y0)), min(size, int(y1))):
            for x in range(max(0, int(x0)), min(size, int(x1))):
                px[y][x] = colour

    def stroke(x0, y0, x1, y1, width, colour):
        """A thick line from one point to another, in 32-unit coordinates."""
        ax, ay, bx, by = x0 * u, y0 * u, x1 * u, y1 * u
        steps = int(max(abs(bx - ax), abs(by - ay)) * 2) + 1
        r = max(1.0, width * u / 2.0)
        for s in range(steps + 1):
            cx, cy = ax + (bx - ax) * s / steps, ay + (by - ay) * s / steps
            for dy in range(int(-r) - 1, int(r) + 2):
                for dx in range(int(-r) - 1, int(r) + 2):
                    if dx * dx + dy * dy <= r * r:
                        x, y = int(cx) + dx, int(cy) + dy
                        if 0 <= x < size and 0 <= y < size:
                            px[y][x] = colour

    box(0, 0, size, size, navy)                                  # background
    box(5 * u, 11 * u, 27 * u, 27 * u, paper)                    # the ballot box
    box(5 * u, 11 * u, 27 * u, 14 * u, (210, 218, 232))          # its lid
    box(13 * u, 12 * u, 19 * u, 13 * u, navy)                    # the slot
    box(5 * u, 11 * u, 27 * u, 11.6 * u, ink)                    # a highlight on the lid
    stroke(10, 20, 14.5, 24, 2.6, navy)                          # the tick: down-right…
    stroke(14.5, 24, 22.5, 16.5, 2.6, navy)                      # …then up-right

    raw = b"".join(b"\x00" + bytes(v for p in row for v in p) for row in px)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b""))
    return path


def _ico(png: Path, out: Path) -> Path:
    """Wrap the PNG in an .ico. Windows has accepted PNG-in-ICO since Vista."""
    data = png.read_bytes()
    out.write_bytes(struct.pack("<HHH", 0, 1, 1)
                    + struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(data), 22) + data)
    return out


def _icns(out: Path) -> Path:
    """A Mac icon set, built with the system's own iconutil."""
    iconset = BUILD / f"{SLUG}.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)
    for size in (16, 32, 128, 256, 512):
        _png(iconset / f"icon_{size}x{size}.png", size)
        _png(iconset / f"icon_{size}x{size}@2x.png", size * 2)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
    return out


def make_icon() -> Path:
    BUILD.mkdir(parents=True, exist_ok=True)
    png = _png(BUILD / f"{SLUG}.png", 512)
    if sys.platform == "darwin":
        return _icns(BUILD / f"{SLUG}.icns")
    if os.name == "nt":
        return _ico(_png(BUILD / f"{SLUG}-256.png", 256), BUILD / f"{SLUG}.ico")
    return png


# -------------------------------------------------------------------- the checks
def check_version() -> list[str]:
    """pyproject.toml must agree with version.py: one version, in one place, everywhere."""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    stated = data.get("project", {}).get("version")
    if stated != V.__version__:
        return [f"pyproject.toml says version {stated!r}, version.py says {V.__version__!r}"]
    print(f"version: {V.__version__}, and pyproject.toml agrees.")
    return []


def stamp_bundle_version(app: Path, version: str = V.__version__) -> dict:
    """Write the program's version into the Mac bundle's Info.plist, where Finder's Get Info
    and macOS read it. PyInstaller writes "0.0.0" unless told (3.0.0 to 3.0.2 shipped so).
    Must run before signing: the signature covers Info.plist."""
    import plistlib
    plist = app / "Contents" / "Info.plist"
    with open(plist, "rb") as fh:
        info = plistlib.load(fh)
    info["CFBundleShortVersionString"] = version
    info["CFBundleVersion"] = version          # three numbers only, which is all macOS takes
    with open(plist, "wb") as fh:
        plistlib.dump(info, fh)
    return info


def check_shipped(folder: Path) -> list[str]:
    """Nothing private may be inside a program that is handed out."""
    problems = []
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        name = p.name.lower()
        if name in ("responses.csv", "voters.csv", "voters.xlsx", "audit.jsonl",
                    "session.json"):
            problems.append(f"a vote's own file is in the build: {p.relative_to(folder)}")
        if name.endswith((".p12", ".p8", ".cer")) or name == "config.json":
            problems.append(f"credential-shaped file in the build: {p.relative_to(folder)}")
    sessions = [p for p in folder.rglob("sessions") if p.is_dir()]
    problems += [f"a sessions folder is in the build: {p.relative_to(folder)}" for p in sessions]
    if not problems:
        print("contents: no vote data and no credentials are in the build.")
    return problems


def run_self_test(program: Path, out: Path) -> dict:
    """Run the built program's own self-test and keep its report."""
    report = out / f"self-test{PROGRAM['suffix']}.json"
    done = subprocess.run([str(program), "--self-test", "--report", str(report)],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"the built program's self-test failed:\n"
                           f"{(done.stdout + done.stderr).strip()[:2000]}")
    data = json.loads(report.read_text(encoding="utf-8"))
    passed = sum(1 for c in data["checks"] if c["ok"])
    print(f"self-test: {passed} of {len(data['checks'])} checks passed inside the built program.")
    return data


# ------------------------------------------------------------------ mac signing
@dataclass(frozen=True)
class MacSigning:
    identity: str
    identity_from: str
    notary_form: str
    notary_args: tuple[str, ...] = field(repr=False)

    def record(self) -> dict:
        return {"identity": self.identity, "identity_from": self.identity_from,
                "notary_auth": self.notary_form}


def mac_signing(environ: Mapping[str, str] | None = None) -> MacSigning:
    """Where the identity and the notary credentials come from. Names only, never values."""
    env = os.environ if environ is None else environ
    identity = env.get("APPLE_SIGN_IDENTITY", "").strip()
    if identity:
        identity_from = "the environment (APPLE_SIGN_IDENTITY)"
    else:
        found = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"],
                               capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
        for line in found.stdout.splitlines():
            if "Developer ID Application" in line:
                identity = line.split('"')[1]
                break
        identity_from = "this Mac's keychain"
    if not identity.startswith("Developer ID Application: "):
        raise ValueError(
            "No 'Developer ID Application' signing identity was found.\n"
            "In CI the workflow sets APPLE_SIGN_IDENTITY from the repository's secrets; on a "
            "Mac the certificate must be in the login keychain. Build without --sign to make "
            "an unsigned program.")
    for form, names in NOTARY_ENV.items():
        if all(env.get(n) for n in names):
            args = tuple(a for flag, n in zip(_NOTARY_FLAGS[form], names)
                         for a in (flag, env[n]))
            return MacSigning(identity, identity_from,
                              f"{form}, from the environment ({', '.join(names)})", args)
    partial = [n for names in NOTARY_ENV.values() if any(env.get(m) for m in names)
               for n in names if not env.get(n)]
    if partial:
        raise ValueError("the notary credentials in the environment are incomplete: "
                         f"{', '.join(partial)} not set")
    return MacSigning(identity, identity_from,
                      f"keychain-profile {DEFAULT_PROFILE}",
                      ("--keychain-profile", DEFAULT_PROFILE))


def is_macho(path: Path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(4) in MACHO_MAGIC


def signing_order(app: Path) -> list[Path]:
    """Every Mach-O inside the bundle, deepest first; not the main executable, which the
    bundle's own signature covers, and not symbolic links, whose targets are signed."""
    main = app / "Contents" / "MacOS" / app.stem
    files = [p for p in app.rglob("*")
             if p.is_file() and not p.is_symlink() and p != main and is_macho(p)]
    return sorted(files, key=lambda p: (-len(p.parts), p.as_posix()))


def _codesign(identity: str) -> list[str]:
    return ["codesign", "--force", "--options", "runtime", "--timestamp", "--sign", identity]


def sign_ad_hoc(app: Path) -> None:
    """Sign an unsigned build ad hoc, again, and verify it strictly.

    PyInstaller signs the bundle ad hoc, but stamping the version into Info.plist afterwards
    breaks that signature, and macOS then refuses the program the Keychain ("Security Auth
    Failure: make sure executable is signed with codesign util"), so the Qualtrics keys
    could not be kept (Sam's test of the local build, 14 December 2026). A Developer ID
    build is signed after the stamp, so it never had this fault."""
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True,
                   capture_output=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)],
                   check=True)


def sign_app(app: Path, identity: str) -> int:
    """Sign inside out, then verify the whole bundle strictly. No --deep: it is unreliable."""
    files = signing_order(app)
    for i in range(0, len(files), 40):
        done = subprocess.run(_codesign(identity) + [str(p) for p in files[i:i + 40]],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if done.returncode != 0:
            raise RuntimeError(f"codesign failed ({done.returncode}):\n{done.stderr.strip()}")
    subprocess.run(_codesign(identity) + [str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app)],
                   check=True)
    return len(files)


def _notarytool(command: list[str], auth: tuple[str, ...], *, json_out: bool = False):
    """The command line can hold credentials, so it is never shown — not here, and not by
    subprocess, whose check=True would repeat it in the error."""
    done = subprocess.run(["xcrun", "notarytool", *command, *auth],
                          stdout=subprocess.PIPE if json_out else None, text=True,
                          encoding="utf-8", errors="replace")
    said = (done.stdout or "").strip()
    result = None
    if json_out:
        try:
            result = json.loads(said)
        except json.JSONDecodeError:
            result = None
    if done.returncode != 0 and not (isinstance(result, dict) and result.get("id")):
        raise RuntimeError(
            f"notarytool {command[0]} failed (exit status {done.returncode}; its command line "
            f"is not shown, as it holds the credentials)"
            f"{': ' + said if said else ''}")
    return result


#: How long to wait for Apple's notary service before submitting again, and how many tries.
#: Apple sometimes holds a submission for most of an hour while a fresh one goes through in
#: minutes (3.0.1's Apple-silicon build did). Eight tries of five minutes fit in the job's 60.
NOTARY_WAIT = "5m"
NOTARY_TRIES = 8
FINISHED = ("Accepted", "Invalid", "Rejected")
#: A call to the service that fails outright (the network, or Apple's own error) is no
#: verdict either. Seconds to pause before the next try, and how many submissions may fail
#: in a row, with none ever taken, before it is the fault to report (wrong credentials).
NOTARY_PAUSE = 30
NOTARY_REFUSALS = 3


def notarise_with_retries(submit, wait, info, tries=NOTARY_TRIES, say=print,
                          pause=time.sleep) -> dict:
    """Notarise, submitting again whenever Apple has not answered within NOTARY_WAIT.

    submit() makes a submission and returns its id; wait(id) waits up to NOTARY_WAIT for it;
    info(id) returns its {"id", "status", ...}. After each wait every submission so far is
    asked about, since an earlier one may have finished in the meantime, and any accepted one
    serves: the ticket is found by the file's hash, whichever submission earned it. A
    rejection is a fault, not a delay, so it is returned at once for the caller to report.

    A call that fails outright is not an answer either (3.1.0's Intel build stopped on one
    failed question, and passed when run again). A question that fails is asked again at the
    next try. A submission that fails is made again after NOTARY_PAUSE; only when
    NOTARY_REFUSALS fail in a row and none was ever taken is that raised, as the fault it
    then probably is. Raises too if every try is used up with nothing finished.
    """
    pending, refused, last = [], 0, None
    for n in range(1, tries + 1):
        try:
            sid = submit()
        except RuntimeError as e:
            sid, last, refused = None, e, refused + 1
            say(f"notarisation: {e}")
            if not pending and refused >= NOTARY_REFUSALS:
                raise RuntimeError(f"Apple's notary service took none of {refused} "
                                   f"submissions. The last answer: {e}") from e
            pause(NOTARY_PAUSE)
        if sid:
            refused = 0
            pending.append(sid)
            say(f"notarisation: submission {sid} (try {n} of {tries}); waiting up to "
                f"{NOTARY_WAIT}")
            try:
                wait(sid)
            except RuntimeError as e:                   # a timed-out wait is not the answer
                say(f"notarisation: {e}")
        for earlier in pending:
            try:
                result = info(earlier)
            except RuntimeError as e:                   # nor is a question that failed
                last = e
                say(f"notarisation: {e}")
                continue
            if result.get("status") in FINISHED:
                return dict(result, tries=n)
        say(f"notarisation: Apple has not finished with {len(pending)} submission(s) yet; "
            + ("trying again" if n < tries else "giving up"))
    raise RuntimeError(f"Apple's notary service had not finished any of {tries} submissions "
                       f"({', '.join(pending)}) after {NOTARY_WAIT} each. Run the job again "
                       f"later." + (f" The last failed call: {last}" if last else ""))


def notarise_dmg(dmg: Path, identity: str, auth: tuple[str, ...]) -> dict:
    subprocess.run(["codesign", "--force", "--timestamp", "--sign", identity, str(dmg)],
                   check=True)

    def submit():
        print(f"xcrun notarytool submit {dmg.name} --no-wait (credentials not shown)",
              flush=True)
        r = _notarytool(["submit", str(dmg), "--no-wait", "--output-format", "json"], auth,
                        json_out=True)
        if not isinstance(r, dict) or not r.get("id"):
            raise RuntimeError(f"notarytool submit gave no submission: {r!r}")
        return r["id"]

    def wait(sid):
        _notarytool(["wait", sid, "--timeout", NOTARY_WAIT, "--output-format", "json"], auth,
                    json_out=True)

    def info(sid):
        r = _notarytool(["info", sid, "--output-format", "json"], auth, json_out=True)
        return r if isinstance(r, dict) else {"id": sid, "status": None}

    def say(text):
        print(text, flush=True)

    result = notarise_with_retries(submit, wait, info, say=say)
    if result.get("status") != "Accepted":
        log = dmg.with_suffix(".notary-log.json")
        _notarytool(["log", result["id"], str(log)], auth)
        raise RuntimeError(f"notarisation {result.get('status')} ({result.get('message')}); "
                           f"the log is {log}")
    subprocess.run(["xcrun", "stapler", "staple", str(dmg)], check=True)
    subprocess.run(["xcrun", "stapler", "validate", str(dmg)], check=True)
    subprocess.run(["spctl", "-a", "-t", "open", "--context", "context:primary-signature",
                    "-vv", str(dmg)], check=True)
    return {"id": result["id"], "status": result["status"], "tries": result["tries"]}


def check_notarised_app(dmg: Path) -> str:
    """Gatekeeper's verdict on the program inside the image, mounted read-only."""
    mount = Path(tempfile.mkdtemp(prefix="fv-dmg-"))
    subprocess.run(["hdiutil", "attach", str(dmg), "-readonly", "-nobrowse",
                    "-mountpoint", str(mount)], check=True, capture_output=True)
    try:
        done = subprocess.run(["spctl", "-a", "-t", "exec", "-vv", str(mount / f"{NAME}.app")],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    finally:
        subprocess.run(["hdiutil", "detach", str(mount)], check=True, capture_output=True)
        if mount.exists():
            mount.rmdir()
    report = (done.stdout + done.stderr).strip()
    if done.returncode != 0 or "source=Notarized Developer ID" not in report:
        raise RuntimeError(f"Gatekeeper does not accept the program in {dmg.name}:\n{report}")
    return report


# ------------------------------------------------------------------ the packages
MAC_README_SIGNED = """\
{name} {version} for macOS

1. Drag "{name}" into Applications.
2. Double-click it there. The program is signed with its author's Apple Developer ID and
   notarised by Apple, so macOS only asks once whether to open an application downloaded
   from the internet: click Open.

The program talks to Qualtrics and to nothing else. Each vote's folder is chosen by whoever
runs it; the program keeps nothing anywhere else except the few settings in
~/Library/Application Support/BallotApp, which hold no credentials, and, if you agree, the
Qualtrics keys in your Keychain ({forget} removes them).
"""

MAC_README_UNSIGNED = """\
{name} {version} for macOS  (not signed)

1. Drag "{name}" into Applications.
2. This copy is not signed with an Apple Developer ID, so the first time macOS refuses to
   open it. Once only:
   a. double-click it in Applications, and click Done in the message;
   b. open System Settings > Privacy & Security, scroll to Security, where it says
      "{name} was blocked to protect your Mac", and click Open Anyway;
   c. enter your password, and click Open Anyway again.
   Later starts are ordinary double-clicks. The same from a terminal:
       xattr -dr com.apple.quarantine "/Applications/{name}.app"
"""


def _dmg(app: Path, out: Path, readme: str) -> Path:
    stage = Path(tempfile.mkdtemp(dir=BUILD, prefix="dmg-"))
    try:
        subprocess.run(["ditto", str(app), str(stage / app.name)], check=True)
        (stage / "Applications").symlink_to("/Applications")
        (stage / "READ ME FIRST.txt").write_text(
            readme.format(name=NAME, version=V.__version__, forget=PROGRAM["forget"]),
            encoding="utf-8", newline="\n")
        if PROGRAM["guide"]:
            guide.write_quick_guide(stage / QUICK_GUIDE)  # beside the app, not inside it
        dmg = out / f"{SLUG}-{V.__version__}-macos-{_arch()}.dmg"
        dmg.unlink(missing_ok=True)
        subprocess.run(["hdiutil", "create", "-volname", NAME, "-srcfolder", str(stage),
                        "-ov", "-format", "UDZO", str(dmg)], check=True)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return dmg


def _windows(folder: Path, out: Path, icon: Path) -> list[Path]:
    made = []
    if PROGRAM["guide"]:
        guide.write_quick_guide(folder / QUICK_GUIDE)   # in the zip and the installer
    portable = out / f"{SLUG}-{V.__version__}-windows-{_arch()}-portable.zip"
    with zipfile.ZipFile(portable, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                zf.write(p, Path(SLUG) / p.relative_to(folder))
    made.append(portable)
    iscc = shutil.which("iscc") or shutil.which("ISCC")
    default = (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
               / "Inno Setup 6" / "ISCC.exe")
    if iscc is None and default.is_file():
        iscc = str(default)
    if iscc is None:
        print("Inno Setup (ISCC) was not found: only the portable zip was made.",
              file=sys.stderr)
        return made
    script = ROOT / "packaging" / "windows" / PROGRAM["iss"]
    subprocess.run([iscc, f"/DAppVersion={V.__version__}", f"/DSourceDir={folder}",
                    f"/DOutputDir={out}", f"/DIconFile={icon}", f"/DArch={_arch()}",
                    str(script)], check=True)
    made.append(out / f"{SLUG}-{V.__version__}-windows-{_arch()}-setup.exe")
    return made


# ------------------------------------------------------------------------- build
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", choices=sorted(PROGRAMS), default="full",
                    help="which program: the full window (default) or the simple one")
    ap.add_argument("--out", default=str(DIST), help="where the installers go")
    ap.add_argument("--sign", action="store_true",
                    help="macOS: sign with a Developer ID, notarise and staple")
    ap.add_argument("--unsigned-reason", default="",
                    help="recorded in the build report when --sign is not used")
    a = ap.parse_args(argv)
    choose(a.app)
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = {"program": NAME, "version": V.__version__, "platform": sys.platform,
               "arch": _arch(), "python": sys.version.split()[0]}

    problems = check_version()
    if problems:
        for p in problems:
            print("PROBLEM: " + p, file=sys.stderr)
        return 1

    signing = mac_signing() if (a.sign and sys.platform == "darwin") else None
    if a.sign and sys.platform != "darwin":
        print("--sign only applies on macOS; building unsigned.", file=sys.stderr)

    icon = make_icon()
    print(f"icon: {icon.name}")

    shutil.rmtree(BUILD / SLUG, ignore_errors=True)
    for p in (DIST / f"{NAME}.app", DIST / SLUG):
        shutil.rmtree(p, ignore_errors=True)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
           "--name", NAME if sys.platform == "darwin" else SLUG,
           "--distpath", str(DIST), "--workpath", str(BUILD),
           "--specpath", str(BUILD), "--icon", str(icon)]
    if sys.platform == "darwin":
        cmd += ["--osx-bundle-identifier", PROGRAM["bundle_id"]]
    for m in HIDDEN:
        cmd += ["--hidden-import", m]
    cmd += [str(ROOT / PROGRAM["script"])]
    subprocess.run(cmd, check=True, cwd=ROOT)

    if sys.platform == "darwin":
        app = DIST / f"{NAME}.app"
        program = app / "Contents" / "MacOS" / NAME
        folder = app
        stamp_bundle_version(app)                  # before signing, which covers Info.plist
        print(f"Info.plist: version {V.__version__}")
    else:
        folder = DIST / SLUG
        program = folder / (f"{SLUG}.exe" if os.name == "nt" else SLUG)

    problems = check_shipped(folder)
    if problems:
        for p in problems:
            print("PROBLEM: " + p, file=sys.stderr)
        return 1

    signed_files = 0
    if signing:
        # Signed before the self-test, so the test runs the program that will be shipped.
        print(f"signing with {signing.identity} (from {signing.identity_from})")
        signed_files = sign_app(folder, signing.identity)
        print(f"signed {signed_files} file(s) inside the bundle, then the bundle itself.")
    elif sys.platform == "darwin":
        sign_ad_hoc(folder)
        print("signed ad hoc (no Developer ID), after the version stamp; the signature verifies.")

    self_test = run_self_test(program, out)

    made, notarisation, gatekeeper = [], None, None
    if sys.platform == "darwin":
        readme = MAC_README_SIGNED if signing else MAC_README_UNSIGNED
        dmg = _dmg(folder, out, readme)
        if signing:
            notarisation = notarise_dmg(dmg, signing.identity, signing.notary_args)
            gatekeeper = check_notarised_app(dmg)
            print("Gatekeeper accepts the notarised program.")
        made.append(dmg)
    elif os.name == "nt":
        made = _windows(folder, out, icon)
    else:
        tar = out / f"{SLUG}-{V.__version__}-linux-{_arch()}.tar.gz"
        import tarfile
        with tarfile.open(tar, "w:gz") as tf:
            tf.add(folder, arcname=SLUG)
        made.append(tar)

    report = {**started,
              "signed": bool(signing),
              "signing": signing.record() if signing else None,
              "signed_files": signed_files,
              "unsigned_reason": None if signing else (a.unsigned_reason or None),
              "notarisation": notarisation,
              "gatekeeper": gatekeeper,
              "self_test": self_test,
              "files": [{"file": p.name, "bytes": p.stat().st_size, "sha256": _sha256(p)}
                        for p in made if p.exists()]}
    report_file = out / f"build-report{PROGRAM['suffix']}.json"
    report_file.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\nBuilt:")
    for f in report["files"]:
        print(f"  {f['file']}  ({f['bytes']:,} bytes)\n    sha256 {f['sha256']}")
    if not signing and sys.platform == "darwin":
        print("\nThis build is NOT signed. Users will have to allow it in Privacy & Security.")
    print(f"\nThe build report is {report_file}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
