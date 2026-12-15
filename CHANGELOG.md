# Changes

## 3.2.0, not yet released

The department's Faculty Candidate Voting Procedure (14 December 2026) and the findings of
three independent audits of 3.1.0, made the same day. What is proven only against the
stand-in, and still needs a live run, is listed at the end.

**The procedure's rulings**

- **The first question's wording** (ruling 6): "Does [candidate] meet the basic requirements
  of the search?", Yes / No / Abstain. Ballots built before, with "Do you support extending
  an offer to …?", are still read and verified.
- **Candidates are listed in a random order** (ruling 5), set afresh for each vote and each
  revote, and written in the record.
- **A vote on one candidate is held** (ruling 7): the one Yes/No/Abstain question, and no
  ranking. The result is whether the candidate qualifies.
- **A revote ranks only** (ruling 2). It has no Yes/No questions and does not apply the
  qualifying test again: who qualifies was settled by the first vote. A revote can no longer
  end with "no candidate qualifies".
- **Every tie is broken, wherever it sits** (ruling 3). Each group of candidates level on all
  three tests has its own revote, taken one at a time; the result names every group.
- **The chair's decision is part of the record** (ruling 4). Where a revote leaves
  candidates level again, **Record the chair's decision…** takes the order, the chair's name
  and the reasons in writing. The first vote cannot be sealed until every tie is settled, by
  a revote or by the chair.
- **A final ranking** (ruling 4). Where a revote or the chair settled a position, sealing the
  first vote writes `final_result.txt` and `final_result.html`: every qualifying candidate
  in order, each position with what decided it (one of the three tests, a revote, or the
  chair). The result of a vote with no tie already says what decided each position.
- **Below quorum the ballot decides nothing.** The result begins NO DECISION: quorum not
  met, in the window, `result.txt`, `result.html`, `session.json` and the audit report; the
  counts are given for the record only, and no revote is offered on them. The quorum applies
  to a revote as to a first vote: a revote below quorum is sealed as it stands and held
  again.
- **Voters are told a ballot is cast only on submitting**: the invitation says that a ballot
  left before its last page records nothing.
- **Voters are told how an unranked candidate counts**: the ranking's first page ends "A
  candidate you do not rank counts below every candidate you rank." (The procedure listed
  this among the things voters were not told.)

**Faults found by the audits**

- **The invitations cannot go out twice.** The program records that it is about to send them
  before it asks Qualtrics. If the answer is lost, sending again first asks Qualtrics which
  mailings it holds for the ballot, and takes that one up; it sends afresh only when
  Qualtrics holds none and enough time has passed for one to have shown.
- **The ballots stored are compared with what Qualtrics holds**, twice. At the download, the
  file must hold at least as many ballots as Qualtrics reports received (it is asked for
  again if not, and nothing is stored until it does). Before the vote is deleted from
  Qualtrics, the count is asked once more, and nothing is deleted if Qualtrics holds more
  than were stored. A ballot that reached Qualtrics after closing is reported as a problem.
- **A first vote cannot be sealed while its revote is unfinished,** and reopening the first
  vote's folder goes to the revote under way.
- **An export the count cannot read no longer hangs the window.** The count raises an error
  that is shown, instead of stopping the program's thread; nothing is deleted, and the vote
  can still be sealed or looked at.
- **A step interrupted between its two records is picked up again:** a download stored but
  not yet logged, or a state saved but not yet logged, is completed when the vote is next
  opened, instead of refusing every later step.
- **The window refuses to close during a step,** so a step cannot be cut off half-way by
  the close button.
- **The verifier catches more.** Check 3 compares the candidates, the number eligible, the
  quorum, what the ballot asked, the result and the chair's decision with the log, not only
  the state; check 6 uses the log's own copy of the list of files, and a sealed record with
  no list fails; a new row checks that the final ranking follows from the counts. Files the
  system leaves (`.DS_Store`, `Thumbs.db`) and a report made before sealing are no longer
  listed, so they cannot fail a record later.
- A candidate's name may not hold `|`, a candidate cannot be listed twice, and a vote whose
  `session.json` cannot be read is left out of the list of votes instead of stopping it.
- The result no longer says a sole qualifier "beats every other qualifying candidate".
- **An answer that is not Yes, No or Abstain stops the count.** It used to be counted as an
  abstention without a word, which could change who qualifies. A blank is still an
  abstention.
- **The audit log is safe against two writers.** Each entry is chained, under a lock, to
  the last entry in the file at that moment, so two copies of a vote open in the program,
  or two threads, cannot break the chain between them (and, as below, two programs).

**Faults found by three reviews of this version** (15 December: one of the rule as
programmed, two of what the windows do when something goes wrong)

- **A response that was never submitted is not counted.** Qualtrics can keep one as a
  partial response. The count leaves it out and says so: a ballot that was never submitted
  does not exist. It still counts when the stored file is set against the number Qualtrics
  says it holds.
- **Candidates level with each other are shown level.** The result gives them the place
  they share ("1=", "1=") and says there is no order between them until a revote or the
  chair gives one. The audit report writes "Ana = Ben", where it wrote "Ana > Ben".
- **A file that cannot be written no longer leaves a vote that cannot be sealed.** A step
  that cannot be saved has not been taken: the vote stays exactly as it was, and trying
  again takes the step. Saving `session.json` and opening the log are first tried again for
  a moment, because a virus scanner or a syncing service can hold a file for an instant. A
  step saved whose log entry could not be written is entered in the log before the next
  step.
- **A window left open cannot undo what another has done.** Every step first reads the vote
  as it stands in its folder. A copy of the program that has fallen behind acts on the vote
  as it is, cannot write over what the other saved, and changes nothing when its step is
  refused. A sealed vote can no longer be abandoned from a window left open.
- **Two copies of the program cannot break the log's chain.** The log file is held between
  programs while an entry is added (the lock used to be within one program only).
- **The program stopping between two writes of one step no longer strands the vote.** A
  revote's folder made and not yet recorded is taken up when the revote is started again.
  A revote begun, a decision of the chair, or a sealing that was saved and not logged is
  entered in the log when the vote is next opened, a sealed vote included. A sealing that
  stopped before its list of files was written is reported as not finished, and sealing
  again finishes it.
- **What is said after a sealing that stopped half-way is true.** If the vote was already
  deleted from Qualtrics, the message says so, instead of saying the ballots are still
  there.
- **An abandonment that deleted the ballot and then stopped can only be finished.** Every
  other step is refused, with that reason, instead of failing against a ballot that is
  gone.
- **The verifier checks more of `session.json` against the log:** the final ranking, and
  the list of revotes. A revote whose folder has been removed fails the record.
- What the download found (a ballot after closing, identifiers) is saved before the ballots
  are stored, so it is not lost if the program stops there.
- A download that carried voter identifiers no longer also says there were none.
- When one of several candidates qualifies, the result says so: "Ana Rivera is the only
  candidate who qualifies".
- A revote below quorum is said to be held again from the first vote, in every place.
- A candidate whose name is a word the log blanks as a secret (Token, Secret, Bearer) keeps
  their counts in the log.
- `tally.py` run by hand without `--eligible` says QUORUM NOT CHECKED (and no longer stops
  with an error on a Qualtrics export).
- **Two copies of the program cannot enter one step in the log twice.** A second copy that
  looked at the vote in the instant between the first copy's saving a step and logging it
  entered the step itself, and the first then entered it again: the record no longer
  verified, and the vote could not be sealed. Each such entry (a step, a revote begun, a
  decision of the chair) is now written only if the log, while it is held, still lacks it.
- **Nothing made in Qualtrics is left there unrecorded because a file could not be
  written.** A ballot or a voter list that Qualtrics made, and the vote's folder or its log
  could not record, is deleted from Qualtrics again; if Qualtrics will not delete it, the
  message names it. What the folder did record is never deleted. (The program being
  stopped outright at that moment can still leave one: `tools/qualtrics_leftovers.py`
  finds it.)
- **Sealing never reports a sealed record as not sealed.** If the log's last entry or the
  readable copy (`audit_report.html`) cannot be written once the record is sealed, the
  program says the record is sealed and what is still to be written. The entry is written
  when the vote is next opened. The readable copy is written then in the simple window,
  and on **Open the audit report** in the full one, which is live for any sealed vote. A
  sealed revote's missing copy is written when its first vote is sealed.
- **A vote half abandoned is said to need abandoning again** in the full window's Next
  line, which said "the record is sealed".
- **`session.json` held by another program for a moment is read again,** as a write already
  was. If it stays unreadable the message says that; it no longer says that another copy
  changed the vote, or that nothing was done when the invitations had gone out.

**The simple window** (on the `simple-gui` branch)

- It follows every ruling above: a vote on one candidate; a revote for each tied group, one
  at a time, each asking for the ranking only; a revote below quorum held again; **Record
  the chair's decision…** where a revote leaves candidates level; and a result that gives
  the final ranking with what decided each position.
- **It no longer seals over a problem unasked.** If the checks on the ballots find one
  (below quorum, more ballots than voters, a late ballot, identifiers in the download), the
  problem is shown and the record is sealed only on **Seal the record**; that the operator
  saw the problems goes in the record.
- **"Sealed and verified" is said only of a record just checked.** The result screen
  verifies the sealed record itself, and says plainly when it did not verify.
- **Try again goes on from where the vote stands.** A revote whose sending failed is
  carried on, not begun a second time. When a step the program takes by itself keeps
  failing, the window stops there with **Try again**, instead of repeating the failure.
- **An unfinished vote no longer blocks the window.** **Begin a new vote instead…** leaves
  it as it is; several unfinished votes are listed to choose from; a vote begun but never
  sent, declined for abandoning, returns to the start instead of asking again without end;
  a record that cannot be read does not stop the window starting.
- **One thing at a time.** Work asked for while a step runs waits its turn, and the turnout
  is not asked for while a question is on the screen, so no two steps ever write to a
  vote's record at once. The audit log is also safe against two writers in itself: each
  entry is chained, under a lock, to the last entry in the file.
- The window does not close while a step is running; a step that ends its thread outright
  is shown as an error; when a vote is over, nothing of it is left in the window's hidden
  screens or in memory (the candidates, the keys that were checked).
- A revote goes to the voter list the vote loaded last, where both a workbook and a CSV
  are in its folder.
- **A problem is shown before anything rests on the count.** A late ballot, or more ballots
  than voters, in a vote that is also tied used to appear only after the revote had been
  sent and sealed. It is now shown first; **Go on** enters in the record that it was seen.
- A vote begun in the full window, where fewer voters may be listed than may vote, is
  carried on as it stands. Its revote no longer stops over and over on "Only 24 of the 25
  voters were loaded".
- The screen asking for a second group's revote says which candidates are already revoted,
  instead of repeating that they need one.
- The result says who qualifies and who does not.
- A click on **Close the vote and tally** or **Abandon** while the turnout is being asked
  for is no longer lost: it waits its turn.
- An abandonment that deleted the ballot and then stopped is offered again to finish, not
  shown as a vote still open.
- The tests take a whole vote (a tie, a revote, the chair's decision, the sealing) through
  the driver with each write to its folder failing in turn, and with the program stopping
  there: every one of them must still seal and verify, with one mailing for each ballot.
- `--stand-in` has a practice vote for each flow: `tie`, `chair`, `two`, `one`, `quorum`.

**Found by this version's live dry runs** (15 December: 20 of 21 steps, then 22 of 22)

- **Whether something is gone from Qualtrics is decided from more than one answer.** Asked
  to show a survey it has deleted, Qualtrics answers 403 "forbidden", which is also what it
  tells an account without the right. The dry run's last check expected 404 there, and
  failed. The second dry run showed the rest: asked to delete a survey or a contact list a
  second time, Qualtrics answers 404, which the program already took as "already gone", so
  a second try at sealing or abandoning was sound as it stood. It no longer rests on that
  alone. A refusal other than 404 counts as "already gone" only when Qualtrics will not
  show the thing and does not list it among those the account holds, and the record says
  so. A ballot still in Qualtrics is never taken as gone.
- **A vote records which Qualtrics account made its ballot.** With another account's keys,
  a ballot that cannot be seen is not taken as gone, and the message says to use the keys
  of the account that made the vote.
- The stand-in answers about things already deleted exactly as Qualtrics did (403 to
  showing a deleted survey; 404, with Qualtrics' own codes, to the rest), and can play an
  account without the right to delete.
- `tools/live_dry_run.py` asks whether the vote is gone the way the program asks. A new
  step deletes a survey and a contact list a second time, prints what Qualtrics answers,
  and checks the program sees both as already gone. It has 22 steps.

**The Mac's requests for the login password** (15 December, from Sam's test)

- **The program says why, just before macOS asks.** The Keychain asks for the Mac login
  password before a program may read, replace or remove keys that another copy of the
  program kept, and its dialog says only which program wants which item. Each program now
  finds out, without that dialog appearing, whether it is about to appear, and if so says
  first what is happening, that macOS may ask more than once in a row for the one step,
  and what Always Allow, Allow and Deny each do. It says so at the start, when the window
  is cleared after a vote and reads the keys again, and before keys are replaced or
  forgotten. When macOS is not about to ask, nothing is said.
- Both keys are one Keychain item, read with one call: where macOS asks twice in a row,
  both requests are its own, for that one reading. They come when the keys were kept by a
  copy of the program signed differently (every local test build is; so is the other of the
  two programs).
- **Forget them…** no longer reads the keys before removing them, which could bring the
  request up once more than needed.
- The built program's self-test checks, on a Mac, that the program can tell when macOS is
  about to ask. It touches nothing kept.

**The result first, and every step on one page** (15 December, from Sam's test votes)

- **Every result says what was decided before anything else.** A ballot's result
  (`result.txt` and `result.html`) used to give the counts first and the result under them.
  It now opens with the result: the sentence, and under it the order; or that there is
  none, and why (no candidate qualifies, or quorum was not met); or that a revote is
  needed, between whom, and the order so far, with the candidates still level shown level.
  The counts and the checks follow.
- **A vote with a revote has one page that holds all of it.** `final_result.html` used to
  give the final ranking and link to each ballot's result. It now gives the final result
  first, with what decided each position and who did not qualify, and below it every step
  in full, in order, as each was recorded: the first vote's result, each revote's, and the
  chair's decision. `final_result.txt` says the same in the same order.
- Both windows show and open that page wherever there is one. The simple window's last
  screen gives the final ranking first, then each ballot's result.
- The audit record's summary does the same: where a revote or the chair settled a position
  it gives the final ranking first, and the first ballot's own result (a revote was needed)
  after it, named as that.

**Building**

- Notarisation survives a call to Apple that fails outright: a question that fails is asked
  again at the next try, and a submission that fails is made again after a pause (3.1.0's
  Intel build stopped on one such failure and passed when run again).
- `tools/live_dry_run.py` follows the new wording, and adds three live proofs: Qualtrics'
  list of a ballot's mailings, a revote's ballot, and a one-candidate ballot (each built,
  checked and deleted).

**Proven against live Qualtrics by the dry runs of 15 December:** the ranking as one question
per place; the new wording, the ranking-only ballot and the one-question ballot, each built
and checked; the list of a ballot's mailings; ballots recorded through the API, and the
export read back from them; what Qualtrics answers about a survey and a contact list
already deleted, and the program's check that a vote is gone.

**Not yet proven against live Qualtrics** (the stand-in only): the ballots as voters see
them; that Qualtrics' count of ballots received equals the rows of its export, and whether
its export carries a response that was never submitted (a test vote covers these).
The lock that holds the log between two programs is tested on macOS and Linux only: on
Windows it is written from the documentation, and falls back to the lock within one
program if it cannot be taken.

**Not in the program:** the separate vote on the proposed rank (APT III.A.1).

## 3.1.0, 14 December 2026 (installers built for testing; not released)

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
