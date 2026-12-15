# The audit trail and session structure

Phase 2 of the plan, built 3 December 2026. No Qualtrics access needed — this is the part of
the system that works entirely offline, and it is now done and tested.

## What a vote looks like on disk

```
sessions/2027-02-11_soc-search/
    session.json        what this vote is, and which step it has reached
    audit.jsonl         the hash-chained log of everything that happened
    responses.csv       the ballots as downloaded, without their times; read-only
    result.txt
    result.html         the written result of this ballot, the result first
    final_result.txt
    final_result.html   the whole vote's result, where a revote or the chair settled a
                        position: the final result first, then every step in full
    audit_report.html   the log rendered for a human, with the verification verdict
    manifest.json       checksums of every content file, written when the record is sealed
    revote-1/           a nested session, same shape, if a revote was needed
```

The folder *is* the record. Hand someone that directory and they can check the whole vote
without talking to you or to Qualtrics.

## The five files

| File | What it does |
|---|---|
| `audit.py` | The hash-chained log. Every entry carries the SHA-256 of the one before it. Also redacts secrets before anything is written. |
| `session.py` | One vote as a folder, plus the state machine that refuses out-of-order steps. |
| `verify_audit.py` | Checks a finished record, without trusting it. Run by anyone, any time. |
| `audit_report.py` | Renders the log as a readable page with the verdict at the top. |
| `config.py` | The few defaults the app remembers between sessions: the folder for votes, the data centre, and whether the guide is shown. Never the operator's name. |

## Who ran the vote

Every session names its operator, normally the department's administrative assistant. The
name is **typed each time the program is used**, never filled in or remembered, so the
record names whoever is actually at the keyboard. A blank or one-character name is refused
outright, because the record is worth nothing without it.

A vote often changes hands — the assistant builds the ballot and sends the invitations, and
days later someone else closes it and counts. That is supported and recorded:

```python
s = Session.load(folder, operator_name="Maria Delgado")   # or s.set_operator(...)
```

Each entry carries the name that was current when it was written, and the change of hands is
itself an entry. So the record shows who took which step rather than attributing the whole
vote to whoever started it, and `session.json` keeps the roster of everyone who touched it.
The settings file lives per Windows user account (`%APPDATA%\\BallotApp\\config.json`), never
in the session folders, so a shared drive of vote records carries no assumption about who ran
them. Nothing secret is stored there; the Qualtrics keys, if kept, are in the system's own
secure store (the Mac's Keychain, Windows' Credential Manager), never in a file.

## The steps, and what cannot happen

```
create → build → preflight → load_voters → open → invite → confirm_sent → close → download
       → count → archive
                ↘ revote (a nested vote of the same shape, when the result is tied)
any step before close → abandon (deletes the vote from Qualtrics; the folder stays)
```

The session stores which step it has reached and refuses to skip one. That means certain
sequences are not merely discouraged but impossible to record:

* nobody can be invited before the ballot has **passed** its preflight check
* the ballot cannot be closed until Qualtrics reports every invitation sent
* votes cannot be counted while the ballot is still open
* a revote cannot be started unless the parent result was actually tied
* the invitations are sent once, and the ballots downloaded and counted once
* nothing is deleted from Qualtrics at sealing unless the record verifies first

A refused step is itself written to the log, so an attempt to go out of order leaves a trace.

## What the log records

Every API call with its request, response and status; every operator action; every
confirmation and its answer; survey state changes; response counts at each check; the
SHA-256 of the ballot file the moment it lands; the full counting inputs and outputs; and
anything refused.

Each entry also carries **who was at the keyboard** — name, OS user, host, platform. This
matters because Qualtrics will record the service account as the actor on every call it
makes, so the human identity has to come from here.

Client secrets and bearer tokens are stripped before writing, at any depth of nesting.

## Verifying a record

```bash
python3 verify_audit.py sessions/2027-02-11_soc-search
```

Seven checks, recursing into revotes, exit status 0 or 1:

1. the audit chain is unbroken — nothing edited, removed or reordered
2. the steps were taken in a legal order
3. `session.json` agrees with the state changes in the log
4. `responses.csv` is byte-for-byte what was logged at download
5. **counting the stored ballots again, from scratch, gives the answer that was reported**
6. if sealed, every file still matches its manifest checksum
7. every entry names the person who took it, and the names follow the recorded handovers

Check 5 is the one that matters. The chain proves the record has not been *altered*;
re-counting proves the reported result actually *follows from the ballots*. A forger who
rewrote the result and then recomputed every hash in the chain would pass every other check
— and fail check 5. That exact attack is in the test suite, as is its cousin: a run of
entries silently re-attributed to someone else, with the chain recomputed, which passes
check 1 and fails check 7.

Then, for a readable version:

```bash
python3 audit_report.py sessions/2027-02-11_soc-search   # writes audit_report.html
```

## Tests

```bash
python3 test_audit.py
```

55 checks, all passing, nothing to install. They build complete records from the practice
ballots and then try to forge them eight ways:

* a value edited inside the log
* a log line deleted
* a log line edited **and re-hashed**
* the whole ballot file swapped for another
* one vote changed inside the ballot file
* the written result altered after sealing
* a swap with the read-only flag carefully put back
* a stretch of the log re-attributed to a different operator, chain recomputed

plus the deepest case: a result rewritten with the **entire chain recomputed** so it is
internally perfect — caught only by the recount. The suite also checks every state-machine
refusal, the revote nesting, the operator handover, and that secrets never reach the log.
They write to a temporary settings file, so running them never changes the app's settings.

## Requirements

Python 3.9 or later. The audit trail, the verifier and the report use the standard library
only.
