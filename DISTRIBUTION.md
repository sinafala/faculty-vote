# Building and releasing Faculty Vote

Follows the settled practice: GitHub Releases hold the downloads, GitHub Actions builds every
platform from one tagged commit, macOS is signed and notarised in CI from repository secrets,
Windows is unsigned for now.

**Claude never sees a credential.** Everything secret is set by Sam running a script in his own
Terminal. If a step here seems to need a password, an app-specific password, a `.p12` or an API
key typed into a conversation, that is a mistake — stop and use the script.

---

## What gets built

| Platform | File | Signed? |
|---|---|---|
| macOS, Apple silicon | `FacultyVote-<version>-macos-arm64.dmg` | Developer ID, notarised, stapled |
| macOS, Intel | `FacultyVote-<version>-macos-x86_64.dmg` | same |
| Windows x64 | `FacultyVote-<version>-windows-x86_64-setup.exe` | **no** |
| Windows x64 | `…-windows-x86_64-portable.zip` | **no** |
| Every release | `SHA256SUMS` | |

On the `simple-gui` branch each job also builds **Faculty Vote Simple** (`simple_app.py`,
`--app simple`): the same four files named `FacultyVoteSimple-<version>-…`, signed the same
way, with its own Windows installer identifier (`packaging/windows/facultyvote-simple.iss`)
so the two programs install side by side. Its build report is `build-report-simple.json`.

**Linux is deliberately not built.** The program is a tkinter window, so an AppImage would have
to carry the system Tk, and nobody has asked for it. The build tool will make a `.tar.gz` on
Linux if it is ever wanted; it is simply not in the workflow.

## The one version source

`version.py` holds `__version__`. The build refuses to run if `pyproject.toml` disagrees.
Change both, in one commit, and tag that commit `v<version>`.

## The build tool

The same tool runs in CI and on Sam's Mac:

```bash
PY=~/.venvs/faculty-vote/bin/python                    # made by venv-setup (CLAUDE.md)
$PY tools/build_installer.py --out dist                 # unsigned, for testing
$PY tools/build_installer.py --out dist --sign          # signed + notarised (macOS)
```

It draws the icon (no image file in git), runs PyInstaller, checks that no vote data or
credential-shaped file is in the build, **runs the finished program's own self-test from inside
the built program**, makes the installer, and writes `dist/build-report.json` with every file's
SHA-256 and — for a signed build — which form of credentials was used, never a value.

**Notarisation is retried.** Apple's notary service sometimes holds a submission for most of
an hour while a fresh one goes through in minutes; on 7 December 2026 that ran 3.0.1's
Apple-silicon job out of time. So the tool submits without waiting, waits up to five minutes,
and then asks about every submission so far. Any accepted one serves, because the ticket is
found by the file's hash. If none has finished, it submits again, up to eight times (40
minutes, inside the job's 60). A rejection stops it at once, with Apple's log beside the
`.dmg`. The report records how many tries it took. `test_build.py` checks this logic
against a stand-in for Apple.

That self-test is the step worth keeping. It is what catches a module PyInstaller failed to
collect: the window would open and then fail at the moment someone counted a ballot.

It needs PyInstaller and keyring, which it runs with the Python that runs it: on the Mac
the environment supplies both (from `pyproject.toml`), and CI installs both from
`pyproject.toml`. On Windows it also needs
Inno Setup. That Python must be able to open a window:
`$PY -c "import tkinter; tkinter.Tk().destroy(); print('ok')"`. A uv venv can do so only
once `venv-setup` has linked its base Python's Tcl/Tk into it. Built from the venv on 7
December 2026, the app carried Tcl/Tk and passed its self-test.

---

## What Sam does once, for this project

**1. The repository** is `sinafala/faculty-vote`, **public** (Sam, 7 December 2026), cloned at
`~/Documents/GitHub/faculty-vote`. Public means the Actions minutes cost nothing, build
attestations work, and anyone can read the counting code and run `verify_audit.py` on a record
themselves. It holds no secrets, no ballots and no correspondence: `.gitignore` keeps vote
folders and signing material out, and the project's notes stay outside the repository.
`packaging/windows/facultyvote.iss`, `tools/apple_secrets.sh` and `version.py` name it, and
`test_authorship.py` checks they agree.

**2. An app-specific password for Apple's notary service.**
account.apple.com › Sign-In and Security › App-Specific Passwords › "+", labelled
`faculty-vote-notary`. Apple shows it once.

**3. Export the Developer ID certificate.** Keychain Access › login › My Certificates ›
"Developer ID Application: Samuel Clark (YG832GR68M)" › right-click › Export… › .p12, with a
password of his choosing. Save it to the Desktop; the script offers to delete it afterwards.

**4. Run the secrets script.** In Terminal, in this folder:

```bash
REPO=sinafala/faculty-vote bash tools/apple_secrets.sh
```

It checks the notary login with Apple and imports the `.p12` into a throwaway keychain
**before** storing anything, so a wrong value is caught here rather than half way through a
release. It sets five repository secrets and offers to store the local keychain profile
(`faculty-vote-notary`) that a signed build on the Mac uses.

Afterwards `gh secret list -R sinafala/faculty-vote` shows the names and dates. Nothing is
printed, logged or kept.

---

## Releasing

1. **Rehearse first, smallest run first.** A run started by hand builds and tests but
   releases nothing:
   ```bash
   gh workflow run release.yml -R sinafala/faculty-vote                 # Windows alone
   gh workflow run release.yml -R sinafala/faculty-vote -f macos=true   # and both Macs
   ```
   Download each run's artefacts and open its `build-report-*.json` even when the run is green.
2. **Run the live dry run** whenever a release changes anything that talks to Qualtrics.
   It's a whole vote through the program against live Qualtrics, with no window. Sam runs
   it, because it needs the credentials:
   ```bash
   ~/.venvs/faculty-vote/bin/python tools/live_dry_run.py --folder "<a new folder>"
   ```
   The offline tests meet only the stand-in. 3.0.1's ranking question passed every one of
   them, and Qualtrics refused it.
3. Update `version.py`, `pyproject.toml` and `CITATION.cff` together; run every test file;
   commit.
4. Tag the release commit and push the tag:
   ```bash
   git tag -a v3.0.0 -m "Faculty Vote 3.0.0"
   git push origin v3.0.0
   ```
   The workflow first checks that the tag names the version in `version.py` and
   `pyproject.toml`, on Linux, before any build starts.
4. Actions builds all three targets. The release job attests where each installer was built
   (`actions/attest`) and makes a **draft** release with the installers, the build reports and
   `SHA256SUMS`; check it before publishing.
5. **Check the downloads, not only the build.** For each `.dmg`:
   ```bash
   shasum -a 256 FacultyVote-3.0.0-macos-arm64.dmg      # equals the build report's
   xcrun stapler validate FacultyVote-3.0.0-macos-arm64.dmg
   spctl -a -t open --context context:primary-signature -vv FacultyVote-3.0.0-macos-arm64.dmg
   gh attestation verify FacultyVote-3.0.0-macos-arm64.dmg -R sinafala/faculty-vote
   ```
   and open each build's `build-report-*.json` to confirm the self-test passed, even when the
   run is green.
6. Record the release in `CHANGELOG.md`: the commit, file names, sizes, SHA-256s and the
   notarisation ids, and anything that went wrong with its fix.

---

## Windows signing

Unsigned for now, which is Sam's standing decision. Users see **"Windows protected your PC"**
once: More info › Run anyway. A machine with **Smart App Control** on refuses it outright with
no override — worth knowing before handing it to a department whose laptops are managed.

Signing would not remove the SmartScreen warning anyway: since 2024 no certificate does, not
even EV — reputation builds per publisher over weeks of clean installs. What signing does buy
is that Smart App Control allows the program, and Windows names the publisher instead of
"Unknown publisher".

The route, when it is worth it, is **Azure Artifact Signing** at about $10 a month, billed from
the day the account is created. The full set-up is written out in the distribution guide. Do not
start it without Sam saying so.

---

## Checklist for this project

- [x] One version source; installer names carry version and architecture
- [x] A build tool that signs inside out, notarises, staples, checks with `spctl` and
      `stapler validate`, runs the program's self-test, and reports SHA-256s
- [x] A workflow with macOS arm64 and Intel and Windows; signing gated on the secrets;
      the temporary keychain deleted with `if: always()`; a draft release on a tag with
      `SHA256SUMS`
- [x] `tools/apple_secrets.sh` with this project's `REPO` and `PROFILE`
- [x] `*.p12`, `*.p8`, `*.cer` git-ignored — and vote folders too
- [x] Download instructions written (`.github/release-notes.md`)
- [x] The uninstaller names the program's settings folder; vote folders are left alone
- [x] A repository: `sinafala/faculty-vote`, public
- [x] The attestation step (`actions/attest`), which covers every platform's files
- [x] Authors, licence (PolyForm Noncommercial 1.0.0), `NOTICE`, `CITATION.cff` and the About
      box, checked by `test_authorship.py`
- [x] The workflow follows the Actions rules: tags and by hand only, `concurrency`,
      `timeout-minutes` on every job, macOS opt-in on a run by hand
- [x] An app-specific password, the `.p12`, and `tools/apple_secrets.sh` run (7 December 2026)
- [x] A rehearsal run before the first real tag (7 December 2026)
- [x] A whole vote through the program against live Qualtrics: `tools/live_dry_run.py`,
      7 December 2026, all steps; the invitation email and the voting page were proven by
      Sam's test with three voters, 14 December 2026
