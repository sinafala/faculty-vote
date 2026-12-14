# Changes

## 3.1.0, not yet released

- **Every voter's address must be an OSU name.# address** (a name, a dot and a number, at
  osu.edu: `rivera.1234@osu.edu`; the number may have any length, and a name may be
  hyphenated). A list with any other address is not loaded. The program names each address
  and why, opens the list for the operator to correct, and keeps the corrected list beside
  the list as supplied. The same check runs on typed addresses.
- **No name is filled in for the operator;** whoever runs the vote types their own.
- **The log's title sits above its box,** flush with its left edge. The read-out has a little
  room all round, and every read-out (log, checks, result, record, address box) uses one
  font, a point smaller than the ordinary text.
- **The ballot cannot be closed until every invitation is confirmed sent.** After sending,
  Check they were sent asks Qualtrics for the mailing's totals. It passes only when every
  invitation is reported sent and none failed, bounced, was blocked or skipped. If any did,
  the vote cannot go on: correct the voter list and begin again. Only totals are read,
  never who was sent what. Each check is in the record. (Not yet proven against the live
  account.)
- **Each tab shows where it stands.** A pale strip under the buttons names what is still to
  do on the tab; when its tasks are complete it turns green, with a Next button beside it to
  the tab that follows. The window still fits a 13-inch laptop's screen.
- **The guide can be hidden on every tab** with its Hide the guide button, and brought back
  with Show the guide at the bottom of the window (which replaces "Start the guide on each
  tab"). The program remembers which.
- **Text sizes are balanced:** the log's title, "What is/has happened", is a heading like the
  tabs' own, and headings keep their proportion to the ordinary text on Windows as on a Mac.
- **Readable in dark mode.** Text on the window's own background takes the system's colour
  (white in dark mode), not navy or grey. The guide keeps its light green box, in dark ink,
  with its buttons under the box, where dark mode no longer draws dark bands round them.
- **The log lines up with the tabs** above it, and its read-out fills its frame.
- **The line about the running step names it** ("Checking the ballot: finished.") and sits
  with the log it describes. A bare "Done." in the corner read as "this tab is done".
- **"View it in Qualtrics" is gone.** Nobody can open the service account's surveys in
  Qualtrics, so the button led nowhere, and a failed check cannot be "put right in
  Qualtrics". The advice is now: check again after a minute, and if it still fails, begin
  the vote again in a new folder.
- **The voters' addresses can be typed in** instead of chosen as a file: "Type the addresses
  instead…" on the Voters tab. One address per line, or pasted from an email's To line, with
  or without names. A line with no address is reported by its line number. The typed list
  is saved as a file in the vote's folder, so it is checked, loaded and sealed like any
  other.
- **The Mac program states its version to macOS.** 3.0.0 to 3.0.2 left PyInstaller's "0.0.0"
  in Info.plist, so Finder's Get Info showed that (the About box was right). The build tool
  now writes the version there before signing; `test_build.py` checks it.

## 3.0.2 — 7 December 2026

Found by Sam's live test of 3.0.1, and by the first live dry run.

- **The ballot could not be built.**
  - Qualtrics refused the ranking question (`QMST_1`). It was sent as Rank Order with the
    "SAVR" selector and Answers, which that question type does not take.
  - Nothing had sent it to Qualtrics before: `api_check.py` only ever made a
    multiple-choice question, and the stand-in accepted anything.
  - It is now Rank Order with radio buttons, so a voter may still leave a candidate
    unranked. `tools/probe_ranking.py` proved Qualtrics accepts that definition.
  - The stand-in now refuses what Qualtrics refuses.
- **Previews and test responses are never counted.**
  - Nothing read the export's Status column, so a preview of the ballot would have been
    counted as a vote.
  - Only respondents' ballots count now. Anything else is listed as not counted, in the
    check before counting and in the written result.
  - The verifier's recount leaves out the same responses.
- **The progress count reported test responses as "part-way through".** It now calls them
  test responses, not counted.
- **Sealing the record deletes the vote from Qualtrics** (Sam's rule): the survey, with
  its responses and invitation records, and the voter list, for the vote and any revote.
  - The ballots stay in the vote's folder.
  - If Qualtrics cannot delete them, nothing is sealed, and sealing again retries.
  - The seal button asks first, and the record says what was deleted.
- **Nothing kept can be matched to a voter.**
  - The ballots are stored without the times they were cast.
  - An identifying column in a download is removed and reported as a problem.
  - The ballot is no longer shared to the operator's own Qualtrics account; that box is gone.
- **The live dry run, `tools/live_dry_run.py`,** runs a whole vote through the program
  against live Qualtrics, with no window. It passed every step on 7 December 2026.
- **Notarisation is retried:** the build submits again if Apple has not answered in five
  minutes.
- **The About box and `CITATION.cff`** say "every software development decision is the
  author's".

## 3.0.1 — 7 December 2026

- **The Mac programs could not connect to Qualtrics.** 3.0.0's Mac builds found no trusted
  certificate authorities, so every connection failed with "unable to get local issuer
  certificate". The builds are made from python.org's Python, which looks for them inside
  its own installation, and the frozen program does not carry it. The program now also loads
  macOS's own list (`/etc/ssl/cert.pem`, kept current by system updates). Windows was not
  affected: there Python uses the Windows certificate store. Nothing new is needed on any
  computer; the only secrets are still the Qualtrics client id and secret.
- A certificate failure is now reported as a fault in the program, not as a network problem.
  The program says at start-up if it finds no certificate authorities, and the self-test that
  every build runs inside the frozen program checks that it finds them. The offline tests
  could not catch this: they talk to the stand-in over plain HTTP.
- Found by Sam's first live test of the released program.

## 3.0.0 — 7 December 2026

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
