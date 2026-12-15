# Changes

## 3.1.0, not yet released

- **The simple window** (`simple_app.py`, on the `simple-gui` branch; Sam, 14 December
  2026: "automates absolutely everything except the required inputs from the user ...
  don't reveal any of the intermediate steps; only feed back an error message if something
  goes wrong"). The operator gives their name, the keys if none are kept, the title, the
  candidates and the voters; sends the ballot; closes the vote; sends a revote if one is
  needed. Everything else is done out of sight by `autopilot.py`, through `votecontrol.py`,
  so the record is the full window's. Errors are shown with what may be done (try again,
  or abandon). A vote left open is carried on at the next start. The number who may vote
  is the number of voters listed. `--stand-in` runs it with nobody emailed. Tested by
  `test_simple.py`, against the stand-in. While voting is open, **Refresh the count** asks
  at once how many have voted; it is otherwise asked every 5 minutes. The vote is closed
  with **Close the vote and tally**. It is its own program, Faculty Vote Simple, with a
  green icon and its own installers (`tools/build_installer.py --app simple`; the
  workflow on this branch builds both programs), and its own self-test inside the built
  program. **Forget the kept Qualtrics keys…** removes kept keys.

- **One revote, then the chair, as the rule says** (Sam, 14 December 2026, after the last
  read of the texts found the program offered a second revote). A revote cannot have a
  revote of its own. If the revote is still tied, its result says so, STILL TIED AFTER THE
  REVOTE, and that the chair decides; the window says the same on the Revote tab, and the
  next step is to seal the record. verify_audit.py recounts a revote with this wording, and
  still accepts a revote counted before, with the old.
- **The ballot cannot be closed before the invitations are sent** (Sam, 14 December 2026).
  Closing an open ballot nobody has been invited to is refused, with what to do instead
  (send and check the invitations, or abandon the vote). The live dry run, which loads
  placeholder addresses and invites nobody, may still close it.
- **Below quorum, no decision** (Sam, 14 December 2026: quorum as the department's policy
  defines it; the project's notes give it as half the eligible faculty not on leave, against
  the ballots received, on each ballot). tally.py's printout no longer says that quorum is
  set by who attended: below quorum, it says no decision can be made, as the window and the
  result do.

- **A last read of every text against what the program does** (14 December 2026). After
  abandoning, the message names the log (audit.jsonl) as the record, not the readable report
  that only sealing writes; the confirmation no longer says the vote is begun again (it is
  not), and for a revote says the window returns to the vote it was for. Starting a revote,
  and returning to the first vote once the revote is sealed, clear the first vote's checks,
  counts and record from the window (the voter list is kept: a revote goes to the same
  people), and the invitation's subject names the revote. Opening a counted vote, or
  returning to it, shows its result. The line under the title says where the vote stands in
  plain words ("voters loaded", "sealed"), not the record's state names. The Record tab no
  longer says "verified" by itself: the box below it says whether the last check passed.
  The texts say what the folder may hold (empty, or only its voter list), that loading a
  voter list copies it into the folder, and that closing cannot be undone;
  the Run tab says that nobody has a link until the invitations are sent; the guide says
  where the keys are kept on Windows as well as on a Mac, and that a revote is sealed on
  the Record tab too. The audit report labels problems as Problem (not Refused) and labels
  the invitations' totals. The Mac's Trash is the Trash.

- **When a vote is over, the window is cleared** (Sam, 14 December 2026: "clear the whole
  app when a vote is complete and sealed ... a new vote has to absolutely start from
  scratch"). Once a vote is sealed and verified, or abandoned, the program says where its
  folder is, then puts the window back as it is at the start: no vote open, no name, the
  log empty, and nothing of the vote anywhere, the typed addresses included. The kept keys
  are filled in again. Beginning or opening another vote also clears the last one's voter
  list, typed addresses and results. Begin a new vote… is no longer filled in from an
  abandoned vote. A record that fails to verify at sealing stays on screen. Saving a typed
  or corrected voter list is refused, in the program itself as well as in the window, once
  the list can no longer be loaded (from the ballot's opening on). A settings file's
  operator name, from an older version, is dropped the next time settings are saved.

- **Fixed: a second vote to the same faculty the same day was blocked** (Sam's test, 14
  December 2026: "0 of 3 invitations sent; 3 blocked"). Qualtrics blocks an email identical
  to one it sent the same address in the last 12 hours, even from another mailing, and every
  vote's invitation had the same text. A revote the same day would have been blocked too.
  Each invitation now names the vote and carries its ballot's reference and the time it was
  sent; the text is the same for every voter. The stand-in Qualtrics blocks duplicates as
  Qualtrics does, and the tests send two votes to the same 25 voters minutes apart.
- **The Qualtrics keys are typed once on each computer.** When the connection check passes,
  the program offers to keep them in the computer's own secure store (the Mac's Keychain,
  Windows' Credential Manager, through the `keyring` package, the program's first package
  outside the standard library), and fills them in each time it starts. Other keys typed
  over them replace them once checked; **Forget them…** removes them. Keys already kept are
  never offered again. A save is read back, and a failure is shown, not only logged. No key
  is built into the program, whose installers are public. The self-test checks that the
  built program finds the system's store; `--keychain-probe` writes, reads back and deletes
  a throwaway item from inside it.
- **The ranking is a question for each place** (Sam, 14 December 2026). The ranking was one
  Rank Order question, which voters saw as drag-and-drop (since 3 June 2026 Qualtrics' new
  survey taking experience offers no other form); a tester did not find it intuitive, a
  voter had to rank every candidate or none, and an untouched list was recorded as
  unanswered. Now "Your 1st choice", "Your 2nd choice" and so on each have a page of their
  own, after the page of Yes/No questions: the 1st offers the candidates and No one, and
  each later place only what the place before offered and the voter did not choose
  (Qualtrics' carry forward), so nobody can be ranked twice (Sam's design). None is
  required, so a voter ranks as many as they like. Should a ballot still name a candidate
  in two places, its ranking is set aside; its offer votes still count. Records of the
  older ballot are still read and counted alike. The ballot's check confirms every place,
  its page and what it carries forward, and that no drag-and-drop question is present. A
  build that fails part-way deletes the survey it began. No candidate may be called "No
  one". (Not yet proven against the live account.)
- **One eligible voter is allowed** (Sam, 14 December 2026): unusual, but a valid vote.
  Before, the dialog refused anything under 2.
- **After a revote is sealed, the program returns to the first vote**, to be sealed too.
  Nothing led the operator back to it, so its survey could be left in Qualtrics.
- **Nothing is deleted from Qualtrics until the record here verifies** (Sam, 14 December
  2026). Sealing used to delete the vote from Qualtrics first and verify the record after.
  It now verifies the folder first (the log unbroken, the ballots as stored, the count
  reproduced); only then does it delete the vote, seal and verify again. If the record does
  not verify, nothing is deleted and nothing sealed, and the record says why.
- **`tools/qualtrics_leftovers.py --delete`** shows every id it will delete and asks once,
  not once for each; an id already gone is left alone, and it ends by listing what is left.
- **Abandon this vote…** (Start tab) for a vote that cannot go on: it deletes the survey and
  every voter list the vote made from Qualtrics and records why; the folder stays as the
  record. The program offers it when invitations fail. An abandoned revote lets a new one be
  started. This replaces "tell whoever looks after the program".
- **Steps done once cannot be taken again:** sending the invitations (a second mailing gave
  every voter a second link), the sent check once passed, the ballot's check once passed,
  the download and the count. **Loading the voters again**, to correct them before the
  ballot opens, deletes the list it replaces from Qualtrics; before, it was left behind.
- **Each tab's tasks are numbered buttons,** light coral until done and light yellow once
  done, greyed when they cannot be used, and switched off once done unless they correct
  something (Sam, 14 December 2026). The strips under them take the same colours, paler. The
  Voters tab's list is chosen with its own task button, **1 Choose the voter list…**.
- **The window moves on by itself** when a tab's tasks are complete, to the tab where the vote
  goes next, and says so in the log. Opening a vote already under way goes to the tab where
  it is waiting.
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
  the vote cannot go on: abandon it (Start tab) and begin it again. Only totals are read,
  never who was sent what. Each check is in the record. (The totals were proven against
  the live account by Sam's test of 14 December 2026.)
- **Each tab shows where it stands.** A pale strip under the buttons names what is still to
  do on the tab; when its tasks are complete it turns pale yellow, with a Next button beside
  it to the tab that follows. The window still fits a 13-inch laptop's screen.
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
  Qualtrics". The advice is now: check again after a minute, and if it still fails, abandon
  the vote (Start tab) and begin it again.
- **The voters' addresses can be typed in** instead of chosen as a file: "Type the addresses
  instead…" on the Voters tab. One address per line, or pasted from an email's To line, with
  or without names. A line with no address is reported by its line number. The typed list
  is saved as a file in the vote's folder, so it is checked, loaded and sealed like any
  other.
- **The Mac program states its version to macOS.** 3.0.0 to 3.0.2 left PyInstaller's "0.0.0"
  in Info.plist, so Finder's Get Info showed that (the About box was right). The build tool
  now writes the version there before signing; `test_build.py` checks it. An unsigned build
  is then signed ad hoc again: the stamp broke PyInstaller's signature, and macOS refused
  such a program the Keychain.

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
