#!/usr/bin/env python3
"""
test_build.py — the parts of the build that only a real release would otherwise exercise.

Notarisation retries: Apple's notary service sometimes holds a submission for most of an
hour while a fresh one goes through in minutes (3.0.1's Apple-silicon build did, and its job
ran out of time). tools/build_installer.py submits again after five minutes; these checks
drive that logic against a stand-in for Apple.

    python3 test_build.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))

import build_installer as B

PASSED = FAILED = 0


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


class Apple:
    """A stand-in notary service. answers maps a submission (1, 2, …) to the status it shows
    at each time it is asked about; a missing answer means "In Progress"."""

    def __init__(self, answers=None, wait_fails=False, submit_fails=0, info_fails=()):
        self.answers = answers or {}
        self.asked = {}
        self.submitted = []
        self.wait_fails = wait_fails
        self.submit_fails = submit_fails            # how many submissions fail first
        self.info_fails = set(info_fails)           # which questions fail (1 = the first)
        self.questions = 0
        self.paused = []

    def submit(self):
        if self.submit_fails:
            self.submit_fails -= 1
            raise RuntimeError("notarytool submit failed (exit status 1): no connection")
        sid = f"s{len(self.submitted) + 1}"
        self.submitted.append(sid)
        return sid

    def wait(self, sid):
        if self.wait_fails:
            raise RuntimeError("notarytool wait failed (exit status 1): timed out")

    def info(self, sid):
        self.questions += 1
        if self.questions in self.info_fails:
            raise RuntimeError("notarytool info failed (exit status 1): no connection")
        n = self.asked[sid] = self.asked.get(sid, 0) + 1
        seq = self.answers.get(sid, [])
        status = seq[min(n, len(seq)) - 1] if seq else "In Progress"
        return {"id": sid, "status": status, "message": f"{status} by the stand-in"}

    def run(self, tries=B.NOTARY_TRIES):
        said = []
        return B.notarise_with_retries(self.submit, self.wait, self.info, tries=tries,
                                       say=said.append, pause=self.paused.append), said


def main():
    import textout
    textout.utf8()

    print("\nNotarisation, submitting again when Apple is slow")
    a = Apple({"s1": ["Accepted"]})
    r, _ = a.run()
    check("accepted at once: one submission", r["status"] == "Accepted" and r["tries"] == 1
          and a.submitted == ["s1"], f"{a.submitted}")

    a = Apple({"s2": ["Accepted"]})
    r, said = a.run()
    check("the first held up, a second submission is accepted",
          r["id"] == "s2" and r["tries"] == 2 and a.submitted == ["s1", "s2"],
          f"{r['id']}, {a.submitted}")
    check("it says it is trying again", any("trying again" in s for s in said))

    a = Apple({"s1": ["In Progress", "Accepted"]})
    r, _ = a.run()
    check("an earlier submission that finishes meanwhile is used",
          r["id"] == "s1" and r["status"] == "Accepted" and r["tries"] == 2, f"{r}")

    a = Apple({"s1": ["Invalid"]})
    r, _ = a.run()
    check("a rejection is returned at once, not retried",
          r["status"] == "Invalid" and a.submitted == ["s1"], f"{a.submitted}")

    a = Apple({"s3": ["Accepted"]}, wait_fails=True)
    r, _ = a.run()
    check("a wait that times out with an error is not taken as the answer",
          r["id"] == "s3" and r["tries"] == 3, f"{r['id']}")

    a = Apple()
    try:
        a.run(tries=3)
        check("when Apple never answers, it gives up with a clear message", False, "it did not")
    except RuntimeError as e:
        check("when Apple never answers, it gives up with a clear message",
              "had not finished any of 3 submissions" in str(e) and "s1, s2, s3" in str(e),
              str(e)[:70])

    print("\nA call to Apple that fails outright is not an answer")
    a = Apple({"s1": ["Accepted"]}, info_fails=[1])
    r, said = a.run()
    check("a question that fails is asked again, and the same submission serves",
          r["id"] == "s1" and r["status"] == "Accepted" and r["tries"] == 2
          and any("info failed" in s for s in said), f"{r}, {a.submitted}")

    a = Apple({"s1": ["Accepted"]}, submit_fails=1)
    r, said = a.run()
    check("a submission that fails is made again after a pause",
          r["id"] == "s1" and r["tries"] == 2 and a.paused == [B.NOTARY_PAUSE]
          and any("submit failed" in s for s in said), f"{r}, {a.paused}")

    a = Apple(submit_fails=B.NOTARY_REFUSALS)
    try:
        a.run()
        check("submissions that keep failing, none ever taken, stop it soon", False, "went on")
    except RuntimeError as e:
        check("submissions that keep failing, none ever taken, stop it soon",
              f"took none of {B.NOTARY_REFUSALS} submissions" in str(e)
              and len(a.paused) == B.NOTARY_REFUSALS - 1, f"{str(e)[:60]}, {a.paused}")

    a = Apple({"s1": ["In Progress", "In Progress", "Accepted"]}, info_fails=[2])
    r, _ = a.run()
    check("a failed question about one submission does not stop the others being asked",
          r["status"] == "Accepted", f"{r}")

    print("\nThe retries fit in the job's time")
    with open(os.path.join(HERE, ".github", "workflows", "release.yml"), encoding="utf-8") as fh:
        flow = fh.read()
    build = re.search(r"\n  build:\n(.*?)\n  [a-z]+:\n", flow, re.DOTALL)
    limit = int(re.search(r"timeout-minutes:\s*(\d+)", build.group(1)).group(1)) if build else 0
    minutes = int(B.NOTARY_WAIT.rstrip("m")) * B.NOTARY_TRIES
    programs = 1 + flow.count("--app simple --out dist --sign")
    check("every try's wait, for each program notarised, with 15 minutes for the rest of the "
          "build, fits in the job", minutes * programs + 15 <= limit,
          f"{programs} × {B.NOTARY_TRIES} × {B.NOTARY_WAIT} = {minutes * programs} min; "
          f"job limit {limit} min")

    print("\nBoth programs: the full window, and the simple one")
    import simple_app
    simple = B.PROGRAMS["simple"]
    check("the simple window is named as the build names it",
          simple_app.APP == simple["name"], simple_app.APP)
    for key, prog in B.PROGRAMS.items():
        iss = open(os.path.join(HERE, "packaging", "windows", prog["iss"]),
                   encoding="utf-8").read()
        exe = prog["slug"] + ".exe"
        check(f"{key}: its program and its Windows installer agree on the names",
              os.path.isfile(os.path.join(HERE, prog["script"]))
              and f"OutputBaseFilename={prog['slug']}-{{#AppVersion}}-windows-" in iss
              and f"{{app}}\\{exe}" in iss and f"AppName={prog['name']}" in iss, key)
        check(f"{key}: the workflow builds it and keeps its installers",
              f"dist/{prog['slug']}-*.dmg" in flow and f"dist/{prog['slug']}-*-setup.exe" in flow
              and (key == "full" or f"--app {key}" in flow), key)
    ids = [re.search(r"AppId=\{\{([0-9A-F-]+)\}",
                     open(os.path.join(HERE, "packaging", "windows", p["iss"]),
                          encoding="utf-8").read()).group(1) for p in B.PROGRAMS.values()]
    check("each has its own Windows identifier, so one never replaces the other",
          len(set(ids)) == len(ids), ids)

    print("\nThe Mac bundle carries the program's version")
    import plistlib
    import tempfile
    import version as V
    with tempfile.TemporaryDirectory() as tmp:
        app = os.path.join(tmp, "Faculty Vote.app")
        os.makedirs(os.path.join(app, "Contents"))
        plist = os.path.join(app, "Contents", "Info.plist")
        with open(plist, "wb") as fh:            # as PyInstaller leaves it
            plistlib.dump({"CFBundleName": "Faculty Vote",
                           "CFBundleShortVersionString": "0.0.0"}, fh)
        B.stamp_bundle_version(B.Path(app))
        with open(plist, "rb") as fh:
            info = plistlib.load(fh)
    check("Info.plist's version is version.py's, not PyInstaller's 0.0.0",
          info.get("CFBundleShortVersionString") == V.__version__
          and info.get("CFBundleVersion") == V.__version__,
          f"{info.get('CFBundleShortVersionString')} / {info.get('CFBundleVersion')}")
    check("the rest of Info.plist is kept", info.get("CFBundleName") == "Faculty Vote")
    import inspect
    src = inspect.getsource(B.main)
    check("an unsigned Mac build is signed ad hoc again after the stamp (or macOS refuses it "
          "the Keychain)", "sign_ad_hoc(folder)" in src
          and src.index("stamp_bundle_version(app)") < src.index("sign_ad_hoc(folder)")
          and src.index("sign_ad_hoc(folder)") < src.index("run_self_test("))

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
