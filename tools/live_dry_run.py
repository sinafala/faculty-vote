#!/usr/bin/env python3
"""
live_dry_run.py — a whole vote through the program, against live Qualtrics, with no window.

It drives the program's own steps (votecontrol.VoteRun, exactly what the window calls) in a
new folder, so every call lands in that folder's audit log as in a real vote:

  check the credentials; build the ballot and check it; load a voter list of three
  placeholder addresses (@example.edu: nobody is emailed, and no invitation is sent); open
  the ballot; ask Qualtrics which mailings it holds for the ballot (none); build, check and
  delete the two other kinds of ballot (a revote's, which asks for the ranking only, and a
  one-candidate vote's, which has one question and no ranking); ask to delete one of those
  again, and a contact list made and deleted for the purpose, which the program must see
  are already gone (what a second try at sealing meets); record three test ballots
  through Qualtrics' API (a full ranking; a partial one, with an abstention; another
  partial one); close; download; count, and compare the result with what the counting rule
  gives for those three ballots; seal the record, which deletes the survey and the contact
  list from Qualtrics; check with Qualtrics that both are gone; verify.

If it stops part-way, it deletes whatever it made. The folder stays, as the record of the
run. What it cannot cover is the invitation email and the voting page: that
is what the manual test is for.

    ~/.venvs/faculty-vote/bin/python tools/live_dry_run.py --folder "<a new folder>"
    ~/.venvs/faculty-vote/bin/python tools/live_dry_run.py --folder "<a new folder>" --stand-in

--stand-in runs it against fake_qualtrics.py instead, with no credentials: the check of this
script itself. Live, the client id and secret come from QUALTRICS_CLIENT_ID and
QUALTRICS_CLIENT_SECRET, or are asked for (the secret without echo); they are never printed
or written down.
"""
import argparse
import datetime
import getpass
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import fake_qualtrics
import tally
import textout
import votecontrol
from qualtrics import QualtricsError
from session import StepError

NAMES = ["Dry Run A", "Dry Run B", "Dry Run C"]
#: The three test ballots: Yes/No/Abstain on each candidate, and ranks (absent = unranked).
BALLOTS = [
    {"yes": {"Dry Run A": "Yes", "Dry Run B": "Yes", "Dry Run C": "No"},
     "rank": {"Dry Run A": 1, "Dry Run B": 2, "Dry Run C": 3}},
    {"yes": {"Dry Run A": "Yes", "Dry Run B": "No", "Dry Run C": "Abstain"},
     "rank": {"Dry Run A": 1, "Dry Run C": 2}},
    {"yes": {"Dry Run A": "Yes", "Dry Run B": "Yes", "Dry Run C": "Yes"},
     "rank": {"Dry Run B": 1, "Dry Run A": 2}},
]


def expected():
    """What the counting rule gives for BALLOTS, computed by tally.py directly."""
    rows = [{**{f"yes_{n}": {"Yes": "Y", "No": "N"}.get(b["yes"][n], "") for n in NAMES},
             **{f"rank_{n}": str(b["rank"].get(n, "")) for n in NAMES}} for b in BALLOTS]
    return tally.analyze(NAMES, rows)


def ballot_values(definition, ballot):
    """A ballot as the values Qualtrics records, keyed by Qualtrics' own question ids: each
    Yes/No question's choice number, and at each place in the ranking the choice number of
    the candidate ranked there (No one where nobody is). Each later place carries its
    choices forward from the place before, and so from the 1st, so its numbers are the 1st
    place's: an export of a carried question gives the source's number (seen in Qualtrics'
    own exports). That the API takes it so, and that the labelled export then names the
    candidate, is part of what this run proves."""
    from qualtrics import NO_ONE, PLACE_RE
    at = {k: name for name, k in ballot["rank"].items()}
    values, places, first = {"finished": 1}, {}, {}
    for qid, q in (definition.get("Questions") or {}).items():
        choices = {c["Display"]: cid for cid, c in (q.get("Choices") or {}).items()}
        text = q.get("QuestionText") or ""
        place = PLACE_RE.search(text.strip())
        name = tally.offer_name(text)
        if q.get("QuestionType") == "MC" and name and not place:
            values[qid] = int(choices[ballot["yes"][name]])
        elif q.get("QuestionType") == "MC" and place:
            places[qid] = int(place.group(1))
            if places[qid] == 1:
                first = choices
    for qid, k in places.items():
        values[qid] = int(first[at.get(k, NO_ONE)])
    return values


def main():
    textout.utf8()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--folder", required=True, help="a new folder for this run's record")
    ap.add_argument("--stand-in", action="store_true", help="use fake_qualtrics.py")
    ap.add_argument("--datacenter", default=os.environ.get("QUALTRICS_DATACENTER", "pdx1"))
    a = ap.parse_args()
    folder = os.path.abspath(os.path.expanduser(a.folder))
    if os.path.exists(os.path.join(folder, "session.json")):
        sys.exit(f"{folder} already holds a vote. Give a new folder.")
    os.makedirs(folder, exist_ok=True)

    httpd = None
    if a.stand_in:
        base, httpd = fake_qualtrics.serve(0, "good", os.path.join(
            ROOT, "practice", "export_1_clear_winner.csv"))
        cid, secret = "CID", "SECRET"
    else:
        base = None
        cid = os.environ.get("QUALTRICS_CLIENT_ID") or input("Qualtrics client id: ").strip()
        secret = (os.environ.get("QUALTRICS_CLIENT_SECRET")
                  or getpass.getpass("Qualtrics client secret (not shown): ").strip())

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    results, run, extra = [], None, []

    def step(label, fn):
        print(f"  …    {label}", end="\r", flush=True)
        try:
            out = fn()
            results.append((label, True, ""))
            print(f"  ok   {label}")
            return out
        except (QualtricsError, StepError, AssertionError, KeyError, ValueError) as e:
            detail = str(e).strip().replace("\n", " ")[:600]
            results.append((label, False, detail))
            print(f"  FAIL {label}\n       {detail}")
            raise

    print(f"\nLive dry run {stamp}{' (against the stand-in)' if a.stand_in else ''}")
    print(f"The record goes in {folder}\n")
    try:
        run = step("begin the vote", lambda: votecontrol.VoteRun.start(
            None, f"API ACCESS TEST — live dry run {stamp}", NAMES, len(BALLOTS),
            "Live dry run", cid, secret, a.datacenter, base_url=base, folder=folder))
        step("check the credentials", run.check_access)
        step("build the ballot", run.build)

        def preflight():
            passed, checks = run.preflight()
            failed = [c["check"] + f" ({c['detail']})" for c in checks if not c["ok"]]
            assert passed, "the ballot failed its check: " + "; ".join(failed)
            return checks
        step("check the ballot", preflight)

        voters = os.path.join(folder, "dry run voters.csv")
        with open(voters, "w", encoding="utf-8", newline="") as fh:
            fh.write("Email,First name,Last name\n" + "".join(
                f"dry.run.voter{i}@example.edu,Dry,Run {i}\n" for i in range(1, 4)))
        step("load the voter list (placeholder addresses; nobody is emailed)",
             lambda: run.load_voters(voters, require_osu=False))
        step("open the ballot", run.open_ballot)

        sid = run.s.meta["survey_id"]

        def no_mailings():
            # The call the program makes when an attempt to send the invitations ended
            # without an answer. Nothing was sent here, so Qualtrics must list nothing.
            held = run.q.invitations_for(sid)
            assert held == [], f"Qualtrics lists {len(held)} mailing(s) for a ballot none was sent for"
        step("ask Qualtrics which mailings it holds for this ballot (none was sent)",
             no_mailings)

        def other_ballot(label, names, offer):
            # Built, checked and deleted at once: it is never opened and nobody sees it.
            other = run.q.create_ballot(f"API ACCESS TEST — {label} {stamp}", names,
                                        offer=offer)
            extra.append(other)
            passed, checks = run.q.preflight(other, expected_names=names, offer=offer)
            failed = [c["check"] + f" ({c['detail']})" for c in checks if not c["ok"]]
            assert passed, "the ballot failed its check: " + "; ".join(failed)
            run.q.delete_survey(other)
            extra.remove(other)
            return other
        step("a revote's ballot (the ranking only) builds and passes its check",
             lambda: other_ballot("revote ballot", NAMES[:2], False))
        deleted = step("a one-candidate ballot (one question, no ranking) builds and passes "
                       "its check", lambda: other_ballot("one-candidate ballot", NAMES[:1],
                                                         True))

        def said(fn):
            # What Qualtrics answers to a request about something already deleted.
            try:
                fn()
                return "200"
            except QualtricsError as e:
                return f"{e.status} {e.code or ''}".strip()

        def deleted_again():
            # A second try at sealing, after a deletion this folder could not record, asks
            # Qualtrics to delete what is already gone. The program must see that it is
            # gone, whatever Qualtrics answers. The answers are printed, and are in the log.
            dirid = run.s.meta["directory_id"]
            spare = run.q.create_contact_list(dirid, f"API ACCESS TEST — spare list {stamp}")
            try:
                run.q.delete_contact_list(dirid, spare)
            except QualtricsError:
                print(f"       the spare contact list {spare} could not be deleted; "
                      f"tools/qualtrics_leftovers.py removes it")
                raise
            print("       about a deleted survey Qualtrics answers: to GET /surveys/{id} "
                  + said(lambda: run.q.call("GET", f"/surveys/{deleted}"))
                  + "; to GET /survey-definitions/{id} "
                  + said(lambda: run.q.call("GET", f"/survey-definitions/{deleted}"))
                  + "; to DELETE " + said(lambda: run.q.delete_survey(deleted)))
            print("       about a deleted contact list: to GET "
                  + said(lambda: run.q.call(
                      "GET", f"/directories/{dirid}/mailinglists/{spare}"))
                  + "; to DELETE " + said(lambda: run.q.delete_contact_list(dirid, spare)))
            for kind, ident in (("survey", deleted), ("contact list", spare)):
                # Either answer lets a vote go on. A refusal is raised, and fails this step.
                print(f"       the program takes the {kind} as: "
                      f"{run._remove(run.s, kind, ident)}")
        step("asked to delete a survey and a contact list already deleted, the program sees "
             "they are already gone", deleted_again)

        definition = run.q.call("GET", f"/survey-definitions/{sid}")
        time.sleep(0 if a.stand_in else 5)        # a moment for the survey just opened

        def record(b):
            # Qualtrics sometimes answers a valid request with its own internal error
            # (500 SRA_4, seen live on 7 December 2026); the same request a run earlier had
            # gone through. Here, and only here, try again. A duplicate would show: the
            # export is checked for exactly three ballots.
            for attempt in range(1, 4):
                try:
                    return run.q.submit_test_ballot(sid, ballot_values(definition, b))
                except QualtricsError as e:
                    if (e.status or 0) >= 500 and attempt < 3:
                        print(f"       Qualtrics answered {e.status} {e.code or ''}; trying "
                              f"again in 10 seconds")
                        time.sleep(10)
                        continue
                    raise
        for i, b in enumerate(BALLOTS, start=1):
            step(f"record test ballot {i} through the API", lambda b=b: record(b))

        def held_by_qualtrics():
            # Qualtrics files ballots made through the API as "generated" (test), not as a
            # respondent's ("auditable"): seen live on 7 December 2026.
            for _ in range(30):                       # up to a minute
                c = run.progress()
                if c["finished"] + c["test"] >= len(BALLOTS):
                    print(f"       Qualtrics holds them as {c['finished']} respondents' "
                          f"ballot(s) and {c['test']} test response(s)")
                    return c
                time.sleep(2)
            raise AssertionError(f"Qualtrics holds {c['finished']} ballots and {c['test']} "
                                 f"test responses, not {len(BALLOTS)}")
        step("Qualtrics holds the three ballots", held_by_qualtrics)
        step("close the ballot", run.close_ballot)
        step("download the ballots", run.download)

        def statuses():
            with open(run.s.path("responses.csv"), encoding="utf-8-sig") as fh:
                _, ballots, left_out = tally.read_qualtrics_full(fh, quiet=True)
            kinds = sorted({s for _, s in left_out})
            print(f"       the export has {len(ballots)} respondents' ballot(s)"
                  + (f" and {len(left_out)} other response(s), Status {kinds}" if left_out
                     else ""))
            assert len(ballots) + len(left_out) == len(BALLOTS), (
                f"the export has {len(ballots) + len(left_out)} responses, not {len(BALLOTS)}")
            return len(ballots), left_out
        counted, _ = step("the export holds the three ballots", statuses)
        step("count them (the program's own count)", run.count)
        want = expected()

        if counted == len(BALLOTS):
            def same_result():
                got = run.s.meta["result"]
                assert list(got["order"]) == list(want["order"]), (
                    f"the program counted {got['order']}, the rule gives {want['order']}")
            step("the result is what the rule gives for these ballots", same_result)
        else:
            def left_out_of_the_count():
                got = run.s.meta["result"]
                assert got["ballots"] == counted, (
                    f"the program counted {got['ballots']} ballots, not {counted}")
            step("the program leaves the API's test ballots out of a real count",
                 left_out_of_the_count)

            def read_as_ballots():
                with open(run.s.path("responses.csv"), encoding="utf-8-sig") as fh:
                    names, rows, _ = tally.read_qualtrics_full(fh, quiet=True,
                                                               include_all=True)
                a = tally.analyze(names, rows)
                assert list(a["order"]) == list(want["order"]), (
                    f"counted as ballots, the export gives {a['order']}; the rule gives "
                    f"{want['order']}")
            step("counted as ballots anyway, the export gives the rule's answer "
                 "(so the export reads correctly)", read_as_ballots)

        def sealed():
            out = run.archive()
            assert out["verified"], "the record does not verify: " + "; ".join(
                f"{c}: {d}" for _, c, d in out["failures"])
            return out
        step("seal the record (deleting the vote from Qualtrics), and verify it", sealed)

        def gone_from_qualtrics():
            # Asked the way the program asks: Qualtrics will not show it, and does not list
            # it among what the account holds. (Qualtrics answers 403 "forbidden" for a
            # deleted survey, not 404: this run's first try, 15 December 2026.)
            m = run.s.meta
            assert run.q.survey_gone(m["survey_id"]), "the survey is still in Qualtrics"
            assert run.q.contact_list_gone(m["directory_id"], m["mailing_list_id"]), (
                "the contact list is still in Qualtrics")
        step("Qualtrics no longer has the survey or the contact list", gone_from_qualtrics)
    except Exception as e:  # noqa: BLE001 -- any failure is reported, then cleaned up
        if not results or results[-1][1]:
            results.append(("unexpected error", False, f"{type(e).__name__}: {e}"))
            print(f"  FAIL unexpected error: {type(e).__name__}: {e}")
    finally:
        if run is not None:
            m = run.s.meta
            if m.get("survey_id") and not m.get("survey_id_deleted"):
                try:
                    run.q.delete_survey(m["survey_id"])
                    print(f"\n  deleted the survey {m['survey_id']} from Qualtrics")
                except QualtricsError as e:
                    print(f"\n  could not delete the survey {m['survey_id']}: {e}")
            if m.get("mailing_list_id") and not m.get("mailing_list_id_deleted"):
                try:
                    run.q.delete_contact_list(m["directory_id"], m["mailing_list_id"])
                    print(f"  deleted the contact list {m['mailing_list_id']}")
                except QualtricsError as e:
                    print(f"  could not delete the contact list: {e}")
            for other in extra:
                try:
                    run.q.delete_survey(other)
                    print(f"  deleted the extra test ballot {other}")
                except QualtricsError as e:
                    print(f"  could not delete the extra test ballot {other}: {e}")
        if httpd:
            httpd.shutdown()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n{passed} of {len(results)} steps passed."
          + ("" if passed == len(results) else "  The first failure above is the one to fix."))
    print(f"The record of this run is in {folder} (audit.jsonl has every call).")
    return 0 if results and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
