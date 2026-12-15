# Faculty Vote

Runs an OSU Sociology faculty-candidate vote end to end through Qualtrics: builds the ballot,
checks it, invites the eligible faculty, watches the count, closes it, downloads the ballots,
counts them by the rule the faculty adopted, writes the result, runs a revote if one is
needed, and seals a record anyone can verify afterwards.

No spreadsheet. No downloading CSVs by hand. Nothing to install on the machine that runs the
finished app.

---

## Get it

Installers for macOS and Windows are on the
[Releases](https://github.com/sinafala/faculty-vote/releases) page, which says which file to
download and what to click the first time it opens.

## Run it from the source

```bash
git clone https://github.com/sinafala/faculty-vote.git
cd faculty-vote
python3 ballot_app.py
```

Python 3.9 or later, with a working tkinter, and one package: `keyring`
(`python3 -m pip install keyring`), which keeps the Qualtrics keys in the computer's secure
store. Without it the program still runs, but the keys must be typed each time. To check a
particular Python (opening a window is the real test; the import alone can succeed when
Tcl/Tk cannot start):

```bash
python3 -c "import tkinter; tkinter.Tk().destroy(); print('ok')"
```

If you want a virtual environment, keep it **outside** this folder, as the maintainer does:

```bash
uv venv ~/.venvs/faculty-vote --python 3.12
~/.venvs/faculty-vote/bin/python ballot_app.py
```

A venv made from one of uv's own Pythons can fail to open the window with "Cannot find a
usable init.tcl": Tcl looks for its library beside the venv's `python`, not the Python it was
made from. Symbolic links in the venv's `lib/` to that Python's `lib/tcl*` and `lib/tk*`
folders fix it.

## Build a double-clickable app

```bash
uv pip install --python ~/.venvs/faculty-vote/bin/python pyinstaller keyring
~/.venvs/faculty-vote/bin/python tools/build_installer.py --out dist
```

(Any Python 3.11 or later with a working tkinter, keyring and PyInstaller will do: the tool
runs PyInstaller with the Python that runs it. The built program's self-test fails, and so
the build, if it finds no secure store for the keys.)

That makes a `.dmg` on a Mac and a setup program plus a portable zip on Windows. It cannot
cross-build: the Windows installer must be made on Windows, the Mac one on a Mac — which is
what the GitHub Actions workflow is for.

Releases, signing and notarisation: **DISTRIBUTION.md**.

---

## Running a vote

Before the day, you need three things: the Qualtrics **client id and secret** for the
service account, the **data centre** (`pdx1` for Ohio State), and a **list of eligible
voters**: an Excel workbook (`.xlsx`) or a CSV file with an email column.

**The keys are typed once on each computer.** When the connection check passes, the program
offers to keep the client id and secret in the computer's own secure store (the Mac's
Keychain, Windows' Credential Manager), which opens them only to that user's login; after
that they are filled in each time it starts. To use other keys, type them over and check
the connection: it offers to put them in place of the kept ones. **Forget them…**, beside
the secret, removes them. No key is built into the program: its installers are public, and
anything inside them could be read out.

The tabs are the vote, in order. A button is live only when the procedure allows its step
now — so the order cannot be got wrong.

**What is done, and what is next.** Each tab's tasks are numbered buttons, in the order they
are done: **light coral** until done, **light yellow** once done. A task that cannot be
taken again is then switched off — the invitations are sent once, the ballots downloaded and
counted once — while one that corrects something stays live: the voter list can be loaded
again until the ballot opens. When a tab's tasks are complete, the program moves to the tab
where the vote goes next (after a tie, the Revote tab; otherwise straight to Record), and a
**Next** button beside the strip under the buttons does the same when you go back to look.
Opening a vote already under way goes to the tab where it is waiting. The line above the log
names the step it reports: "Checking the ballot: finished."

**When a vote cannot go on** — its invitations did not all go out, or its ballot keeps
failing its check — **Abandon this vote…** (on the Start tab; the program offers it when the
invitations fail) deletes it from Qualtrics, the survey and every voter list it made, and
records why. Its folder stays, as the record of what happened, and the window is cleared:
the vote is begun again from scratch, in a new folder. A ballot that has closed is not
abandoned: its ballots are counted and sealed.

**The guide.** Every tab has **Guide me through this tab**: one step at a time, first what
to prepare before the tab, then what to do on it, each marked done or "do this now" from the
vote's own record. It opens by itself as each tab is reached. **Hide the guide** hides it on
every tab, and **Show the guide** (at the bottom of the window) brings it back; the program
remembers which. **Quick guide** opens the one-page summary, which also comes with the
program (`Faculty Vote Quick Guide.html`: beside the program in the `.dmg`, in the Windows
Start menu and in the portable zip). All of it is written in `guide.py`.

**1 Start.** Your name — this goes on every entry in the record, and is the only place the
person actually running the vote is written down, because Qualtrics records the service
account as the actor on everything. Then the credentials. Press **Check the connection**
before anything else.

**Begin a new vote** asks for a folder. That folder is the vote: put the voter list in it
beforehand if you like, and the ballots, result and record all land there too. Use a new
folder each time, empty or holding only its voter list: the app refuses to start a second
vote in a folder that already holds one.

**2 Build.** Creates the survey. Its first page asks, of each candidate, "Does [candidate]
meet the basic requirements of the search?": Yes, No or Abstain, and each needs an answer.
Then the ranking, a question for each place ("Your 1st choice", "Your 2nd choice", …), each
on a page of its own. The 1st place offers the candidates and "No one"; each later place
offers only those not yet ranked (Qualtrics' carry forward), so nobody can be ranked twice.
No place is required, so a voter ranks as many as they like; the first of these pages says
that a candidate left unranked counts below every candidate ranked. (Should a ballot still
name a candidate in two places, its ranking is set aside; its offer votes still count.) The
candidates are listed in a random order, which the program sets afresh for each vote and
each revote, and records. A vote on one candidate has the first page only: there is nothing
to rank. A revote has the ranking only. Then invitation-only, one-vote-per-person,
anonymous, and hidden from search engines. **Check the ballot** reads all of that back out
of Qualtrics, pages included, and confirms it item by item. Nothing can be sent to a voter
until this passes.

**3 Voters.** **Choose the voter list…** — the chooser opens in this vote's own folder. For a short
list, **Type the addresses instead…** takes them one per line, or pasted from an email's To
line (`Ana Rivera <rivera.1234@osu.edu>; …`), and saves them as a file in the vote's folder.
An Excel workbook is read from its first sheet; a CSV may be UTF-8 or what Excel on Windows
saves as plain "CSV". An old `.xls` file must first be saved as `.xlsx`. **Every address
must be the voter's OSU name.# address**: a name, a dot and a number, at osu.edu
(`rivera.1234@osu.edu`, `smith-jones.1@osu.edu`; the number may have any length). Qualtrics
appears to send the ballot only to OSU addresses. **Look at the file first** tells you how
many it found, names every row it could not use by its row number, and lists any address
that is not a name.# address. Then load them. If any address is not, nothing is loaded: the
list opens for you to correct, and the corrected list is saved in the vote's folder beside
the list as supplied. The list is copied into the vote's folder as `voters.xlsx` or
`voters.csv` and sealed along with everything else, so the record shows who was entitled to
vote as well as how it went. Until the ballot opens, a list can be loaded again to correct
it; the one it replaces is deleted from Qualtrics.

**4 Run.** Open the ballot, send the invitations (each voter gets a link that works once),
then **Check they were sent**. The ballot can be closed only once the invitations are sent
and Qualtrics reports every one sent, none failed, bounced, blocked or skipped. If any did, the vote cannot go
on (sending again would give the others a second link): abandon it and begin again. (Only the
mailing's totals are read, never who was sent what.) Each vote's invitation names the vote and
carries its ballot's reference and the time it was sent, because Qualtrics blocks an email
identical to one it sent the same person in the last 12 hours: with one fixed text, a second
vote or a revote to the same faculty the same day was blocked whole. The invitation tells
each voter that a ballot is cast only when its last page is reached and submitted: one left
part-way records nothing. Refresh the count as often as you like, and close the ballot.
Every check and refresh is recorded, so the file shows what was known when.

The invitations go out once. The program records that it is about to send them before it
asks Qualtrics, so if the answer is lost (the network drops, the lid is closed), sending
again first asks Qualtrics whether it holds the mailing, and takes that one up instead of
mailing everyone a second link.

**5 Result.** Download the ballots — once. The file must hold at least as many ballots as
Qualtrics says it received; if it holds fewer, the download is asked for again, and nothing
is stored until it does. The times they were cast are taken out, the file is made read-only
and its fingerprint recorded. Count them. Only voters' ballots count: a preview of the
ballot or a test response is left out, and listed. The result appears in the window and is
written out in full. **Below quorum the result is NO DECISION**, whatever the counts show:
the counts are given for the record only, and the vote is held again.

**6 Revote.** Only if candidates finish level on all three tests. Every tie is broken,
wherever it sits: two level for first and two level for third are two revotes, taken one at
a time. A revote is a fresh ballot between just those candidates, in a fresh random order,
recorded inside this vote's own folder, and it runs through the same steps from the start.
It asks for the ranking only: who qualifies was settled by the first vote. The quorum
applies to it as to the first vote, and below quorum it is held again. Once a revote is
sealed, the program returns to the first vote. If a revote leaves candidates level again,
the chair decides their order: **Record the chair's decision…** takes the order, the
chair's name and the reasons, and puts them in the record.

**7 Record.** Seal it. The first vote can be sealed only when the ranking is complete: every
revote sealed, and the chair's decision recorded where voting could not separate candidates.
Sealing first verifies the record in the vote's folder: the log is unbroken, the ballots are
byte for byte as stored at the download, and counting them again gives the result. It then
asks Qualtrics once more how many ballots it holds, and stops if that is more than were
stored. Only then does it delete the vote from Qualtrics (the survey, with its responses
and invitation records, and the voter list), since Qualtrics holds the only other copy of
the ballots. Where a revote or the chair settled a position, it then writes the **whole
vote's result** (`final_result.txt` and `final_result.html`). It gives the final result
first: every qualifying candidate in order, and what decided each position, one of the three
tests, a revote, or the chair. Below that it holds every step in full, as each was recorded:
the first vote's result, each revote's, and the chair's decision. A vote with no tie has all
of that in its result already. Every result says what was decided before anything else: the
order, or that there is none and why, or that a revote is needed and between whom. Last, it writes a list of every file with its
fingerprint and verifies the whole thing again. If the record does not verify, nothing is
deleted and nothing sealed. If Qualtrics cannot delete the vote, nothing is sealed, and
sealing again retries.

**When a vote is over** (sealed and verified, or abandoned), the program says where its
folder is, then clears the window, as when it starts: no vote open, no name, an empty log,
and nothing of the vote anywhere, not even the addresses typed in. The keys kept in the
system's store are filled in again; nothing else carries over. The vote's folder is then the
only place it can be found, and the next vote begins from scratch. (A revote's sealing
returns to its first vote instead, as above; the window is cleared once that is sealed.)

### The simple window (on the `simple-gui` branch, not yet released)

`simple_app.py` runs the same vote with only what a person must give: their name, the
Qualtrics keys (once, if none are kept), the vote's title, its candidates and its voters
(typed, pasted or from a file). **Send the ballot** then builds it, checks it, loads the
voters, opens it, sends the invitations and confirms they all went out, with none of those
steps shown. Voting stays open, with the turnout shown (asked for every 5 minutes, or
at once with **Refresh the count**), until **Close the vote and tally**:
the program closes, downloads, counts and seals the vote, and shows the result, with the
ranking and what decided each position. It says the record is verified only after checking
it.

It stops for a person in four more places, and nowhere else:

- **The checks on the ballots found a problem** (below quorum, more ballots than voters, a
  ballot that arrived late). The problem is shown before anything more rests on that count.
  If a revote or the chair's decision comes next, **Go on** leads to it; otherwise the
  record is sealed only on **Seal the record**, which deletes the vote from Qualtrics.
  Either way the record says the problem was seen.
- **Candidates are level.** **Send the revote** sends a revote between them to the same
  voters. With two tied groups there are two revotes, one after the other. A revote below
  quorum decides nothing and is held again.
- **A revote leaves them level again.** **Record the chair's decision…** takes the order,
  the chair's name and the reasons; then the vote is sealed.
- **Something went wrong.** The window shows only the error, with what may be done: try
  again, or abandon the vote (until its ballot closes). Where the failed step is one the
  program takes by itself, it stops there with **Try again**, and does not repeat the
  failure.

When the vote is over, the window is cleared. A vote left unfinished when the program closes
is offered when it starts again (with several, there is a list to choose from); **Begin a
new vote instead…** leaves it as it is. The window does not close while a step is running.

Two things differ from the full window: the number who may vote is the number of voters
listed, not entered separately; and each vote's folder is made for it, under the folder the
last vote went in (or `Documents/Faculty votes`), named by the date and the title.

The record is the full window's, step for step: `autopilot.py` drives `votecontrol.py`, so
every rule is the procedure's own, and any vote can be opened in the full window too.

It is its own program, **Faculty Vote Simple** (a green icon), installed beside Faculty Vote
from its own installer: `FacultyVoteSimple-<version>-…` (`tools/build_installer.py --app
simple`). Both programs share the kept Qualtrics keys; **Forget the kept Qualtrics keys…**,
on its first screen while keys are kept, removes them.

```bash
python3 simple_app.py                  # against Qualtrics
python3 simple_app.py --stand-in          # the stand-in: nobody is emailed
python3 simple_app.py --stand-in tie      # the same, with a tie and its revote
python3 simple_app.py --stand-in chair    # a revote that leaves them level: the chair
python3 simple_app.py --stand-in two      # two tied groups, a revote for each
python3 simple_app.py --stand-in one      # a vote on one candidate
python3 simple_app.py --stand-in quorum   # a vote below quorum: no decision
```

### Anonymity

- Every ballot is built with Qualtrics' "Anonymize responses" on, and no invitation goes out
  until the check confirms it. The program never asks Qualtrics who has voted.
- The stored ballots hold the answers and nothing else that could be matched to a person:
  no name, address or IP address, and no times. If a download ever carries an identifying
  column, it is removed and reported as a problem.
- The ballot is shared with nobody, and sealing the record deletes it from Qualtrics with
  its invitation records. Until then, Qualtrics itself (and whoever administers the
  account) holds those records.
- The voter list is kept in the vote's folder as the record of who was entitled to vote. It
  is never linked to a ballot.

### The rule being applied

The department's Faculty Candidate Voting Procedure (14 December 2026). Where the program
and that document disagree, it is a defect in one of them.

- **Who qualifies.** A candidate qualifies when more than half of the Yes + No votes cast on
  them are Yes. Abstentions are not votes. A candidate who does not qualify takes no part in
  the ordering; if none qualifies, no offer is made.
- **The order.** Qualifying candidates are ordered by head-to-head wins against each other
  (a tied pair counts ½ to each), then by total head-to-head votes, then by Yes votes, each
  test used only to separate candidates the one before left level. A candidate a voter did
  not rank is below every candidate that voter did rank.
- **Anything still level** goes to a revote between those candidates, wherever the tie sits.
  A revote ranks only. Where a revote leaves them level again, the chair decides and
  explains the reasons in writing.
- **Quorum** is half the eligible faculty, rounded up, against the ballots received, on a
  revote as on a first vote. Below quorum the ballot decides nothing.
- **The end** is a complete ranking of every qualifying candidate, each position recording
  what decided it.

Not in the program: the separate vote on the proposed rank (APT III.A.1), whose electorate
differs. It is run as a vote of its own.

---

## The record

Each vote is one folder:

```
Feb 2027 search/            <- the folder the operator nominated
    voters.csv          the eligible faculty, as supplied
    session.json        what this vote is and how far it got
    audit.jsonl         every action, hash-chained
    responses.csv       the ballots as downloaded, without their times; read-only
    result.txt
    result.html         the written result of this ballot, the result first
    final_result.txt
    final_result.html   the whole vote's result, where a revote or the chair settled a
                        position: the final result first, then every step in full
    audit_report.html   the log rendered to read, with the verdict on top
    manifest.json       a fingerprint of every file, written when sealed
    revote-1/           a nested vote of the same shape, one for each revote held
```

Hand someone that folder and they can check the vote without talking to you or to Qualtrics:

```bash
python3 verify_audit.py "path/to/Feb 2027 search"
```

Seven checks, exit 0 or 1. Checks 1 to 4 and 6 confirm nothing has been altered, and check
7 that every action names who took it. Check 5 — the one that matters — counts the stored
ballots again from scratch and compares the answer with what was reported at the time. A forger who rewrote the result and recomputed every hash in the chain
would pass the others and fail that one.

The folder lives on whichever machine runs the vote — normally a staff or chair laptop on
the OSU network. Back it up afterwards; it contains real ballots, and it should never go
into a git repository.

---

## The files

| File | What it is |
|---|---|
| `ballot_app.py` | The window. Every step of the vote goes through `votecontrol.py`. |
| `simple_app.py` | The simple window: the inputs, then the whole vote done out of sight. |
| `autopilot.py` | Its driver: each step through `votecontrol.py`, stopping only for a person. |
| `votecontrol.py` | The vote as a set of steps, with no window attached. |
| `qualtrics.py` | Every Qualtrics call, each one written to the audit log. |
| `session.py` | One vote as a folder, plus the state machine that refuses out-of-order steps. |
| `audit.py` | The hash-chained log, and the redaction of secrets. |
| `verify_audit.py` | Checks a finished record without trusting it. |
| `audit_report.py` | Renders the log as a readable page. |
| `config.py` | The few defaults remembered between runs. Nothing secret. |
| `keystore.py` | The Qualtrics keys, kept in the system's secure store if the operator agrees. |
| `tally.py` | The counting rule. |
| `report.py` | The written result. |
| `api_check.py` | Standalone Qualtrics access checker, for diagnosing permissions. |
| `cleanup_tests.py` | Deletes leftover `API ACCESS TEST` surveys. |
| `fake_qualtrics.py` | A stand-in Qualtrics, for the offline tests. |
| `Vote_Tally.xlsx` | For counting a vote run by hand, if the app is not used. Its own survey design (a head-to-head question per pair, up to five candidates); it cannot count the app's ballots. |
| `guide.py` | Every word of the guide and the one-page Quick Guide. |
| `textout.py` | Printed output in UTF-8 on every system (Windows needs telling). |
| `version.py` | The one place the version is written. |
| `tools/build_installer.py` | Builds the program and its installer, and signs it on macOS. |

## Tests

```bash
python3 test_audit.py        # the record and the state machine
python3 test_qualtrics.py    # the Qualtrics client, over real HTTP to a stand-in
python3 test_app.py          # a whole vote, driven through the app's own logic
python3 test_gui.py          # the real window, clicked through a whole vote
python3 test_simple.py       # the simple window and its driver: every flow, on the stand-in
python3 test_authorship.py   # authors, licence and repository stated alike everywhere
python3 test_build.py        # the build's notarisation retries, against a stand-in Apple
python3 ballot_app.py --self-test     # what the built program checks about itself
```

None of them touch Qualtrics or the network. `test_gui.py` needs a screen; on a machine
without one, `xvfb-run -a python3 test_gui.py`.

## When something goes wrong

The app shows the Qualtrics error in full and writes it to the record. The ones worth
recognising:

**`FORBIDDEN_PRIVILEGE_ERROR`** — the service account is missing a Qualtrics privilege. The
message names it. This is for the Qualtrics administrator; the app cannot work around it.

**`RTE_3 Survey not found`** right after creating a survey — Qualtrics has not finished
indexing it. The app already retries; if it still fails, wait a minute and try again.

**`Could not sign in`** — wrong client id or secret, or the data centre is wrong. OSU is
`pdx1`.

A step that fails does not move the vote on. Fix the cause and press the same button again.

---

## Authors and contributors

| Person | Roles | |
|---|---|---|
| Samuel J. Clark | author, maintainer, copyright holder | Department of Sociology, The Ohio State University; [ORCID 0000-0002-4929-6231](https://orcid.org/0000-0002-4929-6231); work@samclark.net |

The roles are R's (`aut`, `cre`, `cph`).

Developed with the assistance of Claude (Anthropic) as a research assistant; every software
development decision is the author's, and the author reviewed everything it produced.

## Licence

The [PolyForm Noncommercial License 1.0.0](LICENSE.md): free for any non-commercial use, with
credit; commercial use needs a separate licence from the author. The required notices are in
[`NOTICE`](NOTICE), and [`CITATION.cff`](CITATION.cff) says how to cite it.
