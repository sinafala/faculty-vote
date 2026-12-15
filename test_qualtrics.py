#!/usr/bin/env python3
"""
test_qualtrics.py — exercise qualtrics.py over real HTTP against the stand-in.

    python3 test_qualtrics.py

Checks the plumbing the live account already proved, so a change here cannot quietly break
it: tokens, the build sequence, the security settings sticking, preflight catching a bad
survey, the export retry, error messages that name the problem, and — the point of all this —
that every call lands in the audit log with no secret in it.
"""
import os
import shutil
import sys
import tempfile

import audit
import fake_qualtrics
import tally
from qualtrics import Qualtrics, QualtricsError

PASSED = FAILED = 0
HERE = os.path.dirname(os.path.abspath(__file__))


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


def client(tmp, mode="good", export="export_1_clear_winner.csv"):
    url, httpd = fake_qualtrics.serve(0, mode, os.path.join(HERE, "practice", export))
    log = audit.AuditLog(os.path.join(tmp, f"{mode}.jsonl"), operator_name="Dana Whitfield")
    return Qualtrics("CID", "SECRET", "pdx1", log=log, base_url=url), log, httpd


def main():
    import textout
    textout.utf8()
    tmp = tempfile.mkdtemp(prefix="qtest_")
    names = ["Ana Rivera", "Ben Osei", "Chen Wu"]
    try:
        print("\nBuilding a ballot")
        q, log, httpd = client(tmp)
        who = q.check_access()
        check("the credentials are accepted", who["user"].startswith("asc-soc"), who["user"])
        sid = q.create_ballot("Test ballot", names)
        check("a survey is created", sid.startswith("SV_"), sid)

        opts = q.call("GET", f"/survey-definitions/{sid}/options")
        for k, want in (("SurveyProtection", "ByInvitation"),
                        ("BallotBoxStuffingPrevention", "true"),
                        ("AnonymizeResponse", "Yes"), ("NoIndex", "Yes")):
            check(f"{k} is stored as {want}", opts.get(k) == want, repr(opts.get(k)))

        print("\nPreflight")
        ok, checks = q.preflight(sid, expected_names=names)
        check("a correctly built ballot passes", ok,
              "; ".join(c["check"] for c in checks if not c["ok"]))
        check("every requirement is checked", len(checks) >= 15, f"{len(checks)} checks")

        bad = q.call("POST", "/survey-definitions",
                     {"SurveyName": "Bad", "Language": "EN", "ProjectCategory": "CORE"})
        badsid = bad["SurveyID"]
        ok2, checks2 = q.preflight(badsid)
        failed = [c["check"] for c in checks2 if not c["ok"]]
        check("an unconfigured ballot fails preflight", not ok2, f"{len(failed)} failures")
        check("it says the ballot is not invitation-only",
              any("invited" in c for c in failed))
        check("it says voters could vote twice", any("twice" in c for c in failed))
        check("it says ballots are not anonymous", any("anonymous" in c for c in failed))

        print("\nThe ranking, as the check sees it")
        import qualtrics as qmod
        labels = [c["check"] for c in checks]
        check("a correct ballot has a question for each place, and no drag-and-drop",
              any("a question for each place, 1st to 3rd" in c for c in labels)
              and any("not a drag-and-drop" in c for c in labels), "; ".join(labels)[-120:])
        check("and its check covers the pages and the carrying forward",
              any("new page" in c for c in labels) and any("page of its own" in c for c in labels)
              and any("not yet ranked" in c for c in labels))
        s0 = fake_qualtrics.STATE["surveys"][sid]
        place = {int(qmod.PLACE_RE.search(v["QuestionText"]).group(1)): qid
                 for qid, v in s0["questions"].items() if qmod.PLACE_RE.search(v["QuestionText"])}
        pages = qmod.pages_of(q.call("GET", f"/survey-definitions/{sid}"))
        check("the Yes/No questions are on page 1, and each place on a page of its own after",
              [pages[f"QID{i}"] for i in (1, 2, 3)] == [0, 0, 0]
              and [pages[place[k]] for k in (1, 2, 3)] == [1, 2, 3], str(pages))
        check("each later place carries forward what the place before did not choose",
              [s0["questions"][place[k]].get("DynamicChoices", {}).get("Locator") for k in (2, 3)]
              == [f"q://{place[1]}/ChoiceGroup/UnselectedChoices",
                  f"q://{place[2]}/ChoiceGroup/UnselectedChoices"])

        def shows(k, chosen):
            """What the voting page offers at the k-th place, after these earlier choices."""
            first = {c["Display"]: cid for cid, c in s0["questions"][place[1]]["Choices"].items()}
            values = {place[j]: first[n] for j, n in chosen.items()}
            return [lbl for _, lbl in fake_qualtrics.offered(s0, place[k], values)]
        check("the 1st place offers every candidate, and No one",
              shows(1, {}) == names + ["No one"], str(shows(1, {})))
        check("after Ben first, the 2nd place offers only Ana, Chen and No one",
              shows(2, {1: "Ben Osei"}) == ["Ana Rivera", "Chen Wu", "No one"],
              str(shows(2, {1: "Ben Osei"})))
        check("after Ben, then Ana, the 3rd place offers only Chen and No one",
              shows(3, {1: "Ben Osei", 2: "Ana Rivera"}) == ["Chen Wu", "No one"])
        check("after a 1st place left empty, the 2nd offers everyone still",
              shows(2, {}) == names + ["No one"])
        check("after No one, a later place offers those not yet ranked (No one is used up)",
              shows(3, {1: "Chen Wu", 2: "No one"}) == ["Ana Rivera", "Ben Osei"])

        def ballot_with(change):
            """A correctly built ballot, changed in the stand-in, then checked."""
            sid_ = q.create_ballot("Ranking test", names)
            s_ = fake_qualtrics.STATE["surveys"][sid_]
            at = {int(qmod.PLACE_RE.search(v["QuestionText"]).group(1)): qid
                  for qid, v in s_["questions"].items()
                  if qmod.PLACE_RE.search(v.get("QuestionText", ""))}
            change(s_, at)
            ok_, cs = q.preflight(sid_, expected_names=names)
            return ok_, [c["check"] for c in cs if not c["ok"]]
        ok3, f3 = ballot_with(lambda s_, at: s_["questions"].update({"QID99": {
            "QuestionText": "Rank the candidates", "QuestionType": "RO", "Selector": "DND",
            "Choices": {"1": {"Display": names[0]}}, "ChoiceOrder": ["1"]}}))
        check("a drag-and-drop ranking fails the check", not ok3
              and any("drag-and-drop" in c for c in f3), "; ".join(f3))
        ok4, f4 = ballot_with(lambda s_, at: s_["questions"].update(
            {"QID98": q.place_question(len(names) + 1, names, before=at[len(names)])}))
        check("a place too many fails the check", not ok4
              and any("each place" in c for c in f4), "; ".join(f4))

        def required(s_, at):
            s_["questions"][at[2]]["Validation"] = {
                "Settings": {"ForceResponse": "ON", "Type": "None"}}
        ok5, f5 = ballot_with(required)
        check("a place that must be answered fails the check", not ok5
              and any("left empty" in c for c in f5), "; ".join(f5))

        print("\nA revote's ballot ranks only; a ballot on one candidate has no ranking")
        two = names[:2]
        rsid = q.create_ballot("Revote", two, offer=False)
        rqs = fake_qualtrics.STATE["surveys"][rsid]["questions"]
        check("a revote's ballot has a page per place and no Yes/No question",
              len(rqs) == 2 and not any("basic requirements" in v["QuestionText"]
                                        for v in rqs.values()))
        okr, cr = q.preflight(rsid, expected_names=two, offer=False)
        check("it passes its check, which looks for the ranking only", okr
              and any("ranking only" in c["check"] for c in cr),
              "; ".join(c["check"] for c in cr if not c["ok"]))
        okr2, _ = q.preflight(rsid, expected_names=two, offer=True)
        check("checked as a first vote, the same ballot fails: it asks no Yes/No question",
              not okr2)
        fsid = q.create_ballot("Full ballot, wrongly used for a revote", two)
        okr3, cr3 = q.preflight(fsid, expected_names=two, offer=False)
        check("a revote ballot that asks the Yes/No questions again fails its check",
              not okr3 and any("ranking only" in c["check"] and not c["ok"] for c in cr3))
        okr4, cr4 = q.preflight(rsid, expected_names=[two[0], "Somebody Else"], offer=False)
        check("so does one whose first place offers other candidates", not okr4
              and any("1st place offers exactly" in c["check"] and not c["ok"] for c in cr4))
        osid = q.create_ballot("One candidate", names[:1])
        oqs = fake_qualtrics.STATE["surveys"][osid]["questions"]
        check("a ballot on one candidate asks the one question",
              [v["QuestionText"] for v in oqs.values()]
              == [f"Does {names[0]} meet the basic requirements of the search?"])
        oko, co = q.preflight(osid, expected_names=names[:1])
        check("and passes its check, which wants no ranking", oko
              and any("nothing to rank" in c["check"] for c in co),
              "; ".join(c["check"] for c in co if not c["ok"]))
        fake_qualtrics.STATE["surveys"][osid]["questions"]["QID77"] = q.place_question(
            1, names[:1])
        oko2, co2 = q.preflight(osid, expected_names=names[:1])
        check("with a ranking added, it fails", not oko2
              and any("nothing to rank" in c["check"] and not c["ok"] for c in co2))
        try:
            q.create_ballot("Nobody", [])
            check("a ballot with no candidate is refused", False, "it was built")
        except QualtricsError as e:
            check("a ballot with no candidate is refused", "at least one" in str(e))
        try:
            q.create_ballot("Revote of one", names[:1], offer=False)
            check("so is a revote with one", False, "it was built")
        except QualtricsError as e:
            check("so is a revote with one", "at least two" in str(e))
        check("the offer question is read in the procedure's wording and the older one",
              tally.offer_name("Does Ana Rivera meet the basic requirements of the search?")
              == "Ana Rivera"
              and tally.offer_name("Do you support extending an offer to Ana Rivera?")
              == "Ana Rivera" and tally.offer_name("Your 1st choice") is None)
        lst = q.invitations_for(rsid)
        check("a ballot never sent has no mailings", lst == [], str(lst))

        def no_no_one(s_, at):
            v = s_["questions"][at[1]]
            v["Choices"] = {k: c for k, c in v["Choices"].items() if c["Display"] != "No one"}
        ok6, f6 = ballot_with(no_no_one)
        check("a 1st place without No one fails the check", not ok6
              and any("No one" in c for c in f6), "; ".join(f6))

        def own_choices(s_, at):
            s_["questions"][at[2]] = q.place_question(1, names)
            s_["questions"][at[2]]["QuestionText"] = "Your 2nd choice"
        ok7, f7 = ballot_with(own_choices)
        check("a later place offering every candidate again fails the check", not ok7
              and any("not yet ranked" in c for c in f7), "; ".join(f7))

        def skips_one(s_, at):
            s_["questions"][at[3]]["DynamicChoices"]["Locator"] = (
                f"q://{at[1]}/ChoiceGroup/UnselectedChoices")
        ok8, f8 = ballot_with(skips_one)
        check("a place carrying forward from any but the place before fails the check",
              not ok8 and any("not yet ranked" in c for c in f8), "; ".join(f8))

        def one_page(s_, at):
            for b in s_["blocks"].values():
                b["BlockElements"] = [e for e in b["BlockElements"] if e["Type"] != "Page Break"]
        ok9, f9 = ballot_with(one_page)
        check("a ballot all on one page fails the check (carried choices need a page each)",
              not ok9 and any("page of its own" in c for c in f9)
              and any("new page" in c for c in f9), "; ".join(f9))

        def first_with_offers(s_, at):
            for b in s_["blocks"].values():
                els = b["BlockElements"]
                i = els.index({"Type": "Question", "QuestionID": at[1]})
                del els[i - 1]                    # the break before the 1st place
        ok10, f10 = ballot_with(first_with_offers)
        check("a 1st place on the Yes/No page fails the check", not ok10
              and f10 == ["The Yes/No questions come first, and the ranking starts on a new page"],
              "; ".join(f10))
        try:
            q.create_ballot("No one", ["Ana", "No one"])
            check("a candidate called No one is refused", False, "built")
        except QualtricsError as e:
            check("a candidate called No one is refused", "No one" in str(e), str(e))

        print("\nA ballot that cannot be laid out in pages")
        held = set(fake_qualtrics.STATE["surveys"])
        fake_qualtrics.MODE = "nopages"
        try:
            q.create_ballot("No pages", names)
            check("the build fails when Qualtrics refuses the pages", False, "built")
        except QualtricsError as e:
            check("the build fails when Qualtrics refuses the pages", "BlockElements" in str(e),
                  str(e).splitlines()[1] if "\n" in str(e) else str(e))
        finally:
            fake_qualtrics.MODE = "good"
        check("and the half-built ballot is deleted, not left in the account",
              set(fake_qualtrics.STATE["surveys"]) == held)

        print("\nThe voters")
        dirid, dirname = q.default_directory()
        check("the default directory is chosen", dirid == "POOL_default", f"{dirname}")
        lid = q.create_contact_list(dirid, "Test voters")
        added, badrows = q.add_contacts(dirid, lid, [
            {"email": "one.1001@osu.edu", "firstName": "A", "lastName": "One"},
            {"email": "two.1002@osu.edu"},
            {"email": "", "firstName": "No"},
            {"email": "not-an-email"}])
        check("good addresses are loaded", added == 2, str(added))
        check("bad addresses are reported, not loaded", len(badrows) == 2, str(len(badrows)))

        print("\nRunning the vote")
        q.activate(sid)
        check("the ballot opens", q.counts(sid)["active"])
        did = q.send_invitations(sid, lid, "Ballot", from_name="Dept of Sociology")
        check("invitations are sent", did.startswith("EMD_"), did)
        dist = list(fake_qualtrics.STATE["distributions"].values())[0]
        check("each voter gets an individual link",
              dist["surveyLink"]["type"] == "Individual", dist["surveyLink"]["type"])
        tot = q.invitation_totals(did, sid)
        check("the mailing's totals say how many were sent, and none failed",
              tot["sent"] == len(fake_qualtrics.STATE["contacts"][lid])
              and not any(tot[k] for k in ("failed", "bounced", "blocked", "skipped")),
              str(tot))
        try:
            q.send_invitations(sid, lid, "Ballot", body_html="<p>no link here</p>")
            check("an invitation with no ballot link is refused", False, "it was allowed")
        except QualtricsError as e:
            check("an invitation with no ballot link is refused", True, str(e)[:34] + "…")
        q.deactivate(sid)
        check("the ballot closes", not q.counts(sid)["active"])

        print("\nDownloading and counting")
        out = os.path.join(tmp, "responses.csv")
        path, n = q.export_responses(sid, out)
        check("the responses download", os.path.exists(path) and n > 0, f"{n} bytes")
        got, rows = tally.read_qualtrics(open(path, encoding="utf-8-sig"), quiet=True)
        check("the downloaded file counts", sorted(got) == sorted(names), ", ".join(got))
        a = tally.analyze(got, rows)
        check("it gives a result", bool(a["order"]), " > ".join(a["order"]))

        print("\nTidying up")
        check("a survey and a contact list in Qualtrics are not gone",
              not q.survey_gone(sid) and not q.contact_list_gone(dirid, lid))
        check("the listings give what the account holds",
              sid in [s["id"] for s in q.listing("/surveys")]
              and [m["mailingListId"] for m in q.listing(
                  f"/directories/{dirid}/mailinglists")] == [lid])
        q.delete_contact_list(dirid, lid)
        q.delete_survey(sid)
        check("the survey is deleted", sid not in fake_qualtrics.STATE["surveys"])
        def answer(method, path):
            try:
                q.call(method, path)
                return "200", ""
            except QualtricsError as e:
                return f"{e.status} {e.code}", str(e)

        lists = f"/directories/{dirid}/mailinglists"
        got = [answer("DELETE", f"/survey-definitions/{sid}")[0],
               answer("GET", f"/surveys/{sid}")[0],
               answer("GET", f"{lists}/{lid}")[0], answer("DELETE", f"{lists}/{lid}")[0]]
        check("about things already deleted the stand-in answers 404, with the codes "
              "Qualtrics gave", got == ["404 QMST_2.2", "404 GSI_12",
                                        "404 GET_MAILING_LIST_NOT_FOUND",
                                        "404 DELETE_MAILING_LIST_NOT_FOUND"], "; ".join(got))
        code, text = answer("GET", f"/survey-definitions/{sid}")
        check("but 403 when asked to show the deleted survey, as Qualtrics does",
              code == "403 QMST_2.1", code)
        check("and the message says a deleted survey gets that answer too",
              "also when the survey has been deleted" in text)
        check("the survey and the contact list are seen to be gone",
              q.survey_gone(sid) and q.contact_list_gone(dirid, lid))
        real_listing = q.listing
        q.listing = lambda path: [{"id": sid}, {"mailingListId": lid}]
        check("not while Qualtrics still lists them, whatever it answers when asked for one",
              not q.survey_gone(sid) and not q.contact_list_gone(dirid, lid))
        q.listing = real_listing
        fake_qualtrics.MODE = "badtoken"
        try:
            q.survey_gone(sid)
            check("when Qualtrics cannot be asked, that is an error, not an answer", False)
        except QualtricsError:
            check("when Qualtrics cannot be asked, that is an error, not an answer", True)
        fake_qualtrics.MODE = "good"
        httpd.shutdown()

        print("\nThe audit log")
        blob = open(log.path, encoding="utf-8").read()
        entries = log.entries()
        check("every call is logged", len(entries) > 25, f"{len(entries)} entries")
        check("the client secret is never written", "SECRET" not in blob)
        check("the bearer token is never written", "FAKE-TOKEN" not in blob)
        check("the operator is named on every entry",
              all(e["operator_name"] == "Dana Whitfield" for e in entries))
        ok, msgs, _ = audit.verify_chain(log.path)
        check("the log's hash chain is intact", ok, msgs[0] if not ok else "")

        print("\nSomething made in Qualtrics whose log entry cannot be written")
        q5, log5, httpd5 = client(tmp)
        q5.check_access()
        real_api = log5.api

        def log_fails_on(path_end):
            def api(method, path, status, **k):
                if method == "POST" and path.endswith(path_end):
                    raise PermissionError(13, "the log is in use")
                return real_api(method, path, status, **k)
            return api
        log5.api = log_fails_on("/survey-definitions")
        try:
            q5.create_ballot("Unlogged ballot", names)
            raised = False
        except OSError:
            raised = True
        check("a survey whose making could not be logged is deleted again",
              raised and not fake_qualtrics.STATE["surveys"])
        dirid5, _ = q5.default_directory()
        log5.api = log_fails_on("/mailinglists")
        try:
            q5.create_contact_list(dirid5, "Unlogged list")
            raised = False
        except OSError:
            raised = True
        check("and so is a contact list", raised and not fake_qualtrics.STATE["lists"])
        log5.api = real_api
        sid5 = q5.create_ballot("Logged ballot", names)
        check("with the log writable again, a ballot is made as usual",
              sid5 in fake_qualtrics.STATE["surveys"])
        q5.delete_survey(sid5)
        httpd5.shutdown()

        print("\nWhen Qualtrics says no")
        q2, log2, httpd2 = client(tmp, "noprivs")
        try:
            d2, _ = q2.default_directory()
            q2.create_contact_list(d2, "Voters")
            check("a missing privilege is reported", False, "it was allowed")
        except QualtricsError as e:
            msg = str(e)
            check("a missing privilege is reported", True)
            check("the message names the privileges", "AccessXMDirectory" in msg)
            check("it says who to ask", "administrator" in msg)
            check("the error code is kept", e.code == "FORBIDDEN_PRIVILEGE_ERROR", str(e.code))
        httpd2.shutdown()

        q3, log3, httpd3 = client(tmp, "slowindex")
        sid3 = q3.create_ballot("Slow", names)
        out3 = os.path.join(tmp, "slow.csv")
        path3, n3 = q3.export_responses(sid3, out3)
        check("the export retries through the indexing delay", n3 > 0, f"{n3} bytes")
        httpd3.shutdown()

        q4, log4, httpd4 = client(tmp, "badsecret")
        try:
            q4.whoami()
            check("a wrong secret is reported plainly", False, "it was allowed")
        except QualtricsError as e:
            check("a wrong secret is reported plainly", "client id or client secret is wrong"
                  in str(e), str(e)[:50])
        httpd4.shutdown()

        print("\nChecking Qualtrics' certificate")
        import ssl
        import subprocess
        import urllib.error
        import urllib.request

        import qualtrics
        n = qualtrics.certificates_found()
        check("connections are checked against trusted certificate authorities", n > 0,
              f"{n}")
        if sys.platform == "darwin":
            # 3.0.0's frozen Mac program found no certificates where Python's defaults look.
            # Reproduce that here, and show the program's own context still finds them.
            probe = ("import ssl, qualtrics; "
                     "print(ssl.create_default_context().cert_store_stats()['x509_ca'], "
                     "qualtrics.certificates_found())")
            env = dict(os.environ, SSL_CERT_FILE="/nonexistent", SSL_CERT_DIR="/nonexistent")
            out = subprocess.run([sys.executable, "-c", probe], cwd=HERE, env=env,
                                 capture_output=True, text=True, encoding="utf-8",
                                 check=False).stdout.split()
            check("with no certificates where Python looks (as in 3.0.0's Mac build), "
                  "Python's defaults find none", out[:1] == ["0"], " ".join(out))
            check("but the program still finds macOS's own list",
                  len(out) == 2 and int(out[1]) > 0, " ".join(out))
        real_urlopen = urllib.request.urlopen

        def refuse(*a, **k):
            raise urllib.error.URLError(ssl.SSLCertVerificationError(
                1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get "
                   "local issuer certificate (_ssl.c:1010)"))
        urllib.request.urlopen = refuse
        try:
            Qualtrics("CID", "SECRET", "pdx1").token()
            check("a certificate failure is reported as one", False, "no error")
        except QualtricsError as e:
            check("a certificate failure is reported as one, not as a network problem",
                  "certificate could not be checked" in str(e)
                  and "Check the network" not in str(e), str(e)[:60])
        finally:
            urllib.request.urlopen = real_urlopen
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
