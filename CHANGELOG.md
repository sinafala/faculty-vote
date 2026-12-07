# Changes

## 3.0.0 — not yet released

The first version distributed as installers.

- The vote is a state machine and the window a face on it: a button is live only when its
  step is the one the procedure permits next, and a refused step is itself recorded.
- Each vote is one folder holding its inputs and outputs, with a hash-chained audit log;
  `verify_audit.py` runs seven checks, the last of which counts the stored ballots again
  from scratch. Revotes are nested folders of the same shape.
- The operator's name is asked for every session and carried on every entry; a vote that
  changes hands records the handover.
- `ballot_app.py --self-test`, run by the build inside the frozen program; an About box.
- Installers for macOS (Apple silicon and Intel; signed and notarised) and Windows (setup
  program and portable zip; unsigned), built by GitHub Actions from one tagged commit, with
  `SHA256SUMS` and build attestations.

Tested offline against a stand-in Qualtrics (`fake_qualtrics.py`). The Qualtrics calls were
proven against the live account on 7 December 2026 with `api_check.py`, but a whole vote has
not yet been run through the program against live Qualtrics.
