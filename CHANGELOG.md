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
- A guide on every tab (what to prepare before it, then each step on it, marked done or next
  from the vote's record), and a one-page Quick Guide shipped with the program, both written
  in `guide.py`. The window fits a laptop's screen.
- The voter list may be an Excel workbook (`.xlsx`), or a CSV as Excel on Windows saves it
  (cp1252); a bad row is named by its row number.
- The banner's "Next" is the next step not yet taken (it used to offer a step that may be
  repeated, such as checking the ballot again), a tie's revote before sealing, and names the
  tab it is on.
- Every file and every printed line is UTF-8, so the program works on Windows, where the
  default is cp1252 (the first Windows build failed on exactly this).
- Installers for macOS (Apple silicon and Intel; signed and notarised) and Windows (setup
  program and portable zip; unsigned), built by GitHub Actions from one tagged commit, with
  `SHA256SUMS` and build attestations. The Mac builds need macOS 11 (Apple silicon) or
  10.13 (Intel).

Tested offline against a stand-in Qualtrics (`fake_qualtrics.py`). The Qualtrics calls were
proven against the live account on 7 December 2026 with `api_check.py`, but a whole vote has
not yet been run through the program against live Qualtrics.
