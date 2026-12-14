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

Python 3.9 or later, with a working tkinter. Nothing else — no packages to install. To check
a particular Python (opening a window is the real test; the import alone can succeed when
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
uv pip install --python ~/.venvs/faculty-vote/bin/python pyinstaller
~/.venvs/faculty-vote/bin/python tools/build_installer.py --out dist
```

(Any Python with a working tkinter and PyInstaller will do: the tool runs PyInstaller with
the Python that runs it.)

That makes a `.dmg` on a Mac and a setup program plus a portable zip on Windows. It cannot
cross-build: the Windows installer must be made on Windows, the Mac one on a Mac — which is
what the GitHub Actions workflow is for.

Releases, signing and notarisation: **DISTRIBUTION.md**.

---

## Running a vote

Before the day, you need three things: the Qualtrics **client id and secret** for the
service account, the **data centre** (`pdx1` for Ohio State), and a **list of eligible
voters**: an Excel workbook (`.xlsx`) or a CSV file with an email column.

The tabs are the vote, in order. A button is live only when its step is the one the
procedure allows next — so the order cannot be got wrong.

**What is done, and what is next.** Under each tab's buttons a pale gold strip says what is
still to do on the tab; when its tasks are complete, the strip turns green and a **Next**
button beside it leads to the tab that follows (after a tie, the Revote tab; otherwise
straight to Record). The line above the log names the step it reports: "Checking the ballot:
finished."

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
beforehand if you like, and the ballots, result and record all land there too. Use a new,
empty folder each time — the app refuses to start a second vote in a folder that already
holds one.

**2 Build.** Creates the survey: a Yes/No/Abstain question per candidate and one ranking
question, then invitation-only, one-vote-per-person, anonymous, and hidden from search
engines. **Check the ballot** reads all of that back out of Qualtrics and confirms it item
by item. Nothing can be sent to a voter until this passes.

**3 Voters.** Choose the list — the chooser opens in this vote's own folder. For a short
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
vote as well as how it went.

**4 Run.** Open the ballot, send the invitations (each voter gets a link that works once),
then **Check they were sent**. The ballot can be closed only once Qualtrics reports every
invitation sent and none failed, bounced, blocked or skipped. If one fails, the vote cannot go
on: correct the voter list and begin again in a new folder. (Only the mailing's totals are
read, never who was sent what.) Refresh the count as often as you like, and close the ballot.
Every check and refresh is recorded, so the file shows what was known when.

**5 Result.** Download the ballots — once. The times they were cast are taken out, the file
is made read-only and its fingerprint recorded. Count them. Only voters' ballots count: a
preview of the ballot or a test response is left out, and listed. The result appears in the
window and is written out in full.

**6 Revote.** Only if candidates finish level on all three tests. The revote is a fresh
ballot between just those candidates, recorded inside this vote's own folder, and runs
through the same steps from the start.

**7 Record.** Seal it. This first deletes the vote from Qualtrics — the survey, with its
responses and invitation records, and the voter list — then writes a list of every file with
its fingerprint and verifies the whole thing. If Qualtrics cannot delete them, nothing is
sealed, and sealing again retries.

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

A candidate qualifies if their Yes votes are more than half the Yes + No votes cast on them.
Qualifying candidates are then ordered by head-to-head wins (a tie counts ½), then by total
head-to-head votes, then by Yes votes. Anything still level goes to one revote between those
candidates, then to the chair.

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
    result.html         the written result
    audit_report.html   the log rendered to read, with the verdict on top
    manifest.json       a fingerprint of every file, written when sealed
    revote-1/           a nested vote of the same shape, if one was needed
```

Hand someone that folder and they can check the vote without talking to you or to Qualtrics:

```bash
python3 verify_audit.py "path/to/Feb 2027 search"
```

Seven checks, exit 0 or 1. Six confirm nothing has been altered. The seventh — the one that
matters — counts the stored ballots again from scratch and compares the answer with what was
reported at the time. A forger who rewrote the result and recomputed every hash in the chain
would pass the others and fail that one.

The folder lives on whichever machine runs the vote — normally a staff or chair laptop on
the OSU network. Back it up afterwards; it contains real ballots, and it should never go
into a git repository.

---

## The files

| File | What it is |
|---|---|
| `ballot_app.py` | The window. Only calls `votecontrol.py`. |
| `votecontrol.py` | The vote as a set of steps, with no window attached. |
| `qualtrics.py` | Every Qualtrics call, each one written to the audit log. |
| `session.py` | One vote as a folder, plus the state machine that refuses out-of-order steps. |
| `audit.py` | The hash-chained log, and the redaction of secrets. |
| `verify_audit.py` | Checks a finished record without trusting it. |
| `audit_report.py` | Renders the log as a readable page. |
| `config.py` | The few defaults remembered between runs. Nothing secret. |
| `tally.py` | The counting rule. |
| `report.py` | The written result. |
| `api_check.py` | Standalone Qualtrics access checker, for diagnosing permissions. |
| `cleanup_tests.py` | Deletes leftover `API ACCESS TEST` surveys. |
| `fake_qualtrics.py` | A stand-in Qualtrics, for the offline tests. |
| `Vote_Tally.xlsx` | For counting a vote run by hand, if the app is not used. |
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
