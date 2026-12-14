# Working on Faculty Vote

Python standard library only. The repository is **public**.

**The environment is `~/.venvs/faculty-vote`**, made by `venv-setup` in this folder from
`pyproject.toml`: Python 3.12 (from `.python-version`) and the build group's PyInstaller.
- Run Python by its full path. Never `uv run` or `uv sync` here: they would make a `.venv` in
  the repository. Not the bare `python3` either: in shells started from Positron it is
  another project's environment.
- `venv-setup` must be the version of 7 December 2026 or later, which links uv's Tcl/Tk into
  the venv. Without that link the window cannot open, and `test_gui.py` now fails rather than
  passing as "no screen".

## Before and after any change

```bash
PY=~/.venvs/faculty-vote/bin/python
$PY test_audit.py && $PY test_qualtrics.py && $PY test_app.py \
  && $PY test_authorship.py && $PY test_build.py && $PY test_gui.py \
  && $PY ballot_app.py --self-test
```

None touches the network. All must pass before a commit; CI only confirms them.

## Things to know before changing the code

- **The layout.** `ballot_app.py` (tkinter, no logic) → `votecontrol.py` (the steps, no
  window) → `qualtrics.py` + `session.py` + `audit.py` + `tally.py` + `report.py`. Keep logic
  out of the window: that split is what makes `test_app.py` possible.
- **Every word of guidance is in `guide.py`** (the tabs' guides, the new-vote dialog's, and
  the Quick Guide). A step names the session step it completes and the button or box it is
  about; `test_gui.py` checks that both exist.
- **Windows: name the encoding.** Every `open()`, `read_text`/`write_text` and text-mode
  subprocess says `encoding="utf-8"`, and every script calls `textout.utf8()` before it
  prints; `test_app.py` fails otherwise. (The first Windows build failed on this.)
- **Never read a tkinter variable from a worker thread.** `App.work()` runs steps on a
  background thread; capture every widget value on the main thread first. (`do_invite` once
  read `self.subject` there and failed with "main thread is not in main loop".)
- **Qualtrics quirks that are not bugs.** A new survey 404s with `RTE_3` on export for up to a
  minute; `qualtrics.py` retries. `/whoami` reports datacenter `az1`; the working one is
  `pdx1`. The token endpoint refuses the whole request if any one requested scope is not
  granted, so never add a speculative scope to `SCOPES`.
- **The call sequence in `qualtrics.py` is the one proven live** (routes, request bodies,
  security settings, `type: "Individual"` distributions). Change it only with a reason, and
  re-run `test_qualtrics.py`.
- **The seven verification checks are the point of the whole thing.** After changing
  `tally.py`, `session.py` or `audit.py`, run `test_audit.py`: its eight forgery attempts
  include one that rewrites the result and recomputes the whole hash chain, caught only by
  the independent recount.
- **Ballots are anonymous, and a finished vote leaves nothing in Qualtrics** (Sam, 8 December
  2026). Never request, store or log anything that could link a ballot to a person: no
  names or addresses with ballots, no IP addresses, no times of voting, no per-voter status
  from Qualtrics, and no sharing of a ballot with anyone. Sealing the record deletes the
  survey and the voter list from Qualtrics, and nothing is sealed if that fails; keep it so.
- **Every voter's address must be an OSU name.# address** (Sam, 8 December 2026):
  `votecontrol.OSU_ADDRESS`, a name (hyphen or apostrophe allowed), a dot and a number of
  any length, at osu.edu. Not exactly four digits: OSU's own example is brutus.1, and real
  addresses have numbers of every length. `load_voters` refuses a list with any other address;
  `require_osu=False` is for the dry run's placeholders only. Example addresses in code,
  tests and documents use this form (`rivera.1234@osu.edu`).
- **Every invitation must be sent before the ballot can close** (Sam, 8 December 2026).
  `confirm_sent` passes only when Qualtrics' totals for the mailing show every invitation
  sent and none failed, bounced, blocked or skipped. It reads totals only: never a
  distribution's per-person history, which would show who has voted.
- **Only what has been sent to Qualtrics is proven.** The stand-in accepts what it is told
  to; 3.0.1's ranking question passed every offline test and Qualtrics refused it. After
  changing any request, Sam runs `tools/live_dry_run.py` (it needs the credentials), and
  `qualtrics.py`'s opening comment says exactly what has been proven live.
- **Vote folders are evidence.** `responses.csv` is made read-only on download. Nothing may
  edit it, and no vote folder, voter list or signing file may ever be committed.
- **Authorship lives in `version.py`.** Change it there; `test_authorship.py` checks the rest.

## Releases and CI

`DISTRIBUTION.md` has the mechanics. The workflow runs only on a `v*` tag or by hand; never
push to start a run, and ask before tagging. Credentials are set by Sam with
`tools/apple_secrets.sh`; never ask for one.
