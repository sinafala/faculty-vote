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
        q.delete_contact_list(dirid, lid)
        q.delete_survey(sid)
        check("the survey is deleted", sid not in fake_qualtrics.STATE["surveys"])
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
