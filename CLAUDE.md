# Working on Faculty Vote

Python standard library only. Run and test with any Python 3.12+ that has tkinter (uv's own
3.12 does; check with `python3 -c "import tkinter"`). No environment is needed except
PyInstaller, and only to build. The repository is **public**.

## Before and after any change

```bash
python3 test_audit.py && python3 test_qualtrics.py && python3 test_app.py \
  && python3 test_authorship.py && python3 test_gui.py && python3 ballot_app.py --self-test
```

None touches the network. All must pass before a commit; CI only confirms them.

## Things to know before changing the code

- **The layout.** `ballot_app.py` (tkinter, no logic) → `votecontrol.py` (the steps, no
  window) → `qualtrics.py` + `session.py` + `audit.py` + `tally.py` + `report.py`. Keep logic
  out of the window: that split is what makes `test_app.py` possible.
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
- **Vote folders are evidence.** `responses.csv` is made read-only on download. Nothing may
  edit it, and no vote folder, voter list or signing file may ever be committed.
- **Authorship lives in `version.py`.** Change it there; `test_authorship.py` checks the rest.

## Releases and CI

`DISTRIBUTION.md` has the mechanics. The workflow runs only on a `v*` tag or by hand; never
push to start a run, and ask before tagging. Credentials are set by Sam with
`tools/apple_secrets.sh`; never ask for one.
