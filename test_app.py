#!/usr/bin/env python3
"""
test_app.py — drive a whole vote through the app's own logic, with no window and no Qualtrics.

The window in ballot_app.py only calls the methods tested here, so a vote that works in this
file works in the app. Covers a clean vote end to end, a tie and its revote, every refusal
the state machine makes, the voter-list reader, and what happens when Qualtrics says no
half way through.

    python3 test_app.py
"""
import json
import os
import shutil
import sys
import tempfile

import audit
import config
import fake_qualtrics
import report
import session as session_mod
import subprocess
import tally
import verify_audit
import votecontrol
from session import StepError
from qualtrics import QualtricsError
from votecontrol import VoteRun, read_voters

PASSED = FAILED = 0
HERE = os.path.dirname(os.path.abspath(__file__))
ADMIN = "Dana Whitfield"
NAMES = ["Ana Rivera", "Ben Osei", "Chen Wu"]


def check(label, ok, detail=""):
    global PASSED, FAILED
    print(("  ok   " if ok else "  FAIL ") + label + (f"   [{detail}]" if detail else ""))
    PASSED += bool(ok)
    FAILED += (not ok)
    return ok


def unnamed_encodings():
    """Every place in the program's Python that reads or writes text without naming an
    encoding, as 'file:line'. Windows would use cp1252 there, which has no arrows, ticks or
    many names' letters (the first Windows build failed on exactly this)."""
    import ast
    import subprocess
    found = []
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=HERE, capture_output=True,
                           text=True, encoding="utf-8", check=False).stdout.split()
    if not files:                                     # not a git checkout: every .py file
        files = [os.path.relpath(os.path.join(b, f), HERE) for b, _, fs in os.walk(HERE)
                 for f in fs if f.endswith(".py")]
    for name in files:
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for c in ast.walk(tree):
            if not isinstance(c, ast.Call) or any(k.arg == "encoding" for k in c.keywords):
                continue
            f = c.func
            if isinstance(f, ast.Name) and f.id == "open":
                mode = c.args[1] if len(c.args) > 1 else next(
                    (k.value for k in c.keywords if k.arg == "mode"), None)
                text_mode = mode is None or (isinstance(mode, ast.Constant)
                                             and "b" not in str(mode.value))
            elif isinstance(f, ast.Attribute) and f.attr in ("read_text", "write_text"):
                text_mode = True
            elif isinstance(f, ast.Attribute) and f.attr == "run" and any(
                    k.arg in ("text", "universal_newlines") for k in c.keywords):
                text_mode = True                      # subprocess.run(..., text=True)
            else:
                continue
            if text_mode:
                found.append(f"{name}:{c.lineno}")
    return found


def voters_csv(path, rows=None, header="email,firstName,lastName"):
    rows = rows if rows is not None else [
        f"voter.{1000 + i}@osu.edu,Voter,Number{i}" for i in range(1, 26)]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(header + "\n" + "\n".join(rows) + "\n")
    return path


def xlsx_file(path, rows, shared=True):
    """A minimal Excel workbook, written by hand: its text in a shared-strings table (as Excel
    writes it) or inline (as some other programs do). An empty row is left blank in the
    sheet, and the third column is skipped (cells A, B, D), as a sheet with a gap would be."""
    import zipfile
    from xml.sax.saxutils import escape
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    strings, xml_rows = [], []
    for r, values in enumerate(rows, start=1):
        cells = []
        for col, v in zip("ABD", values):
            if shared:
                strings.append(v)
                cells.append(f'<c r="{col}{r}" t="s"><v>{len(strings) - 1}</v></c>')
            else:
                cells.append(f'<c r="{col}{r}" t="inlineStr"><is><t>{escape(v)}</t></is></c>')
        if cells:
            xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="{rel}"><sheets>'
                   '<sheet name="Faculty" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" '
                   f'Type="{rel}/worksheet"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml",
                   f'<worksheet {ns}><sheetData>{"".join(xml_rows)}</sheetData></worksheet>')
        if shared:
            z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(
                f"<si><t>{escape(s)}</t></si>" for s in strings) + "</sst>")
    return path


def run_revote(tmp, child, export):
    """Take a revote from begun to counted against the stand-in, which gives this export."""
    fake_qualtrics.EXPORT_CSV = (export if os.path.isabs(export)
                                 else os.path.join(HERE, "practice", export))
    child.build()
    child.preflight()
    child.load_voters(voters_csv(os.path.join(tmp, "voters_revote.csv")))
    child.open_ballot()
    child.invite(confirmed_by="yes")
    child.check_sent()
    child.close_ballot()
    child.download()
    child.count()
    return child


def refusal(fn):
    """What a call refuses with, as text, or "" if it was allowed."""
    try:
        fn()
    except (StepError, QualtricsError) as e:
        return str(e)
    return ""


def run_vote(tmp, export, title, mode="good", operator=ADMIN, eligible=25, names=None,
             upto=None):
    """Everything the operator would click, in order. upto: stop once this state is
    reached (the stand-in keeps running, for the test to go on)."""
    url, httpd = fake_qualtrics.serve(0, mode, export if os.path.isabs(export)
                                      else os.path.join(HERE, "practice", export))
    root = os.path.join(tmp, "records")
    r = VoteRun.start(root, title, names or NAMES, eligible, operator, "CID", "SECRET",
                      "pdx1", url)
    steps = [r.check_access, r.build, r.preflight,
             lambda: r.load_voters(voters_csv(os.path.join(tmp, "voters.csv"))),
             r.open_ballot, lambda: r.invite(confirmed_by="yes"), r.check_sent, r.progress,
             r.close_ballot, r.download, r.check_data, r.count]
    if upto:
        for step in steps:
            if r.state == upto:
                break
            step()
        return r, httpd
    r.check_access()
    r.build()
    r.preflight()
    r.load_voters(voters_csv(os.path.join(tmp, "voters.csv")))
    r.open_ballot()
    r.invite(confirmed_by="yes")
    r.check_sent()
    r.progress()
    r.close_ballot()
    r.download()
    r.check_data()
    r.count()
    return r, httpd


def main():
    import textout
    textout.utf8()
    tmp = tempfile.mkdtemp(prefix="apptest_")
    config.app_dir = lambda: os.path.join(tmp, "settings")
    try:
        # --------------------------------------------------------- a whole vote
        print("\nA whole vote, start to finish")
        r, httpd = run_vote(tmp, "export_1_clear_winner.csv", "Clear winner")
        check("it ends up counted", r.state == "counted", r.state)
        res = r.s.meta["result"]
        check("it names a winner", res["order"][0] == "Ana Rivera",
              " > ".join(res["order"]))
        check("no revote is needed", not r.needs_revote())
        check("next, it says, is to seal the record (not to count again)",
              r.next_step()[0] == "archive", r.next_step()[0])
        sid, lid = r.s.meta["survey_id"], r.s.meta["mailing_list_id"]
        check("before sealing, the ballot is still in Qualtrics",
              sid in fake_qualtrics.STATE["surveys"])
        out = r.archive()
        check("the record seals", r.state == "archived", r.state)
        check("sealing deleted the ballot (the survey) from Qualtrics",
              sid not in fake_qualtrics.STATE["surveys"] and r.s.meta.get("survey_id_deleted"),
              sid)
        check("and the voter list (the contact list)",
              lid not in fake_qualtrics.STATE["lists"] and r.s.meta.get("mailing_list_id_deleted"))
        check("the record says so, once for each", sum(
            "from Qualtrics; the ballots are kept in this folder" in str(e.get("summary", ""))
            for e in r.s.log.entries()) == 2, f"{out['deleted']}")
        check("it verifies", out["verified"],
              "; ".join(f"{c}" for _, c, _ in out["failures"]))
        check("the readable report is written", os.path.exists(out["report"]))
        for f in ("audit.jsonl", "session.json", "responses.csv", "result.txt",
                  "result.html", "audit_report.html", "manifest.json"):
            check(f"the record contains {f}", os.path.exists(r.s.path(f)))
        listed = sorted(os.listdir(r.folder))
        one = [{"email": "late.1@osu.edu", "firstName": "", "lastName": ""}]
        for what, fn in (("typed", lambda: r.save_typed_voters(one)),
                         ("corrected", lambda: r.save_corrected_voters(one, None))):
            try:
                fn()
                check(f"a {what} voter list cannot be saved into a sealed vote", False, "saved")
            except StepError:
                check(f"a {what} voter list cannot be saved into a sealed vote",
                      sorted(os.listdir(r.folder)) == listed)
        check("the ballots are read-only",
              oct(os.stat(r.s.path("responses.csv")).st_mode)[-3:] == "444")
        blob = open(r.s.path("audit.jsonl"), encoding="utf-8").read()
        check("no secret reached the record", "SECRET" not in blob and "FAKE-TOKEN" not in blob)
        check("the operator is named throughout",
              all(e["operator_name"] == ADMIN for e in r.s.log.entries()))
        httpd.shutdown()

        # ------------------------------------------- nothing that could identify a voter
        print("\nThe stored ballots carry no times, and no identifiers")
        import csv
        with open(r.s.path("responses.csv"), encoding="utf-8-sig") as fh:
            stored = next(csv.reader(fh))
        check("the stored ballots carry no times",
              not set(stored) & set(votecontrol.TIME_COLUMNS), ", ".join(stored[:6]))
        check("no copy of the download is left in the folder",
              not any(os.path.exists(r.s.path(f)) for f in ("_download.csv", "_ballots.csv")))
        with open(os.path.join(HERE, "practice", "export_1_clear_winner.csv"),
                  encoding="utf-8") as fh:
            table = list(csv.reader(fh))
        named = [row[:8] + (["RecipientEmail", "IPAddress"] if i == 0 else
                            ["Recipient Email", "IP Address"] if i == 1 else
                            ['{"ImportId":"recipientEmail"}', '{"ImportId":"ipAddress"}'] if i == 2
                            else [f"voter.{1000 + i}@osu.edu", f"10.0.0.{i}"]) + row[8:]
                 for i, row in enumerate(table)]
        leaky = os.path.join(tmp, "export_with_identifiers.csv")
        with open(leaky, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(named)
        ri, httpdi = run_vote(tmp, leaky, "Not anonymised")
        with open(ri.s.path("responses.csv"), encoding="utf-8-sig") as fh:
            blob = fh.read()
        check("identifying columns in a download are not stored",
              "RecipientEmail" not in blob and "@osu.edu" not in blob and "10.0.0." not in blob)
        problems = [m for lvl, m in ri.check_data() if lvl == "PROBLEM"]
        check("and the check before counting says the ballot was not secret",
              any("carried voter identifiers" in m for m in problems), "; ".join(problems)[:80])
        with open(ri.s.path("result.txt"), encoding="utf-8") as fh:
            check("so does the written result", "carried voter identifiers" in fh.read())
        check("the result is the same as without them",
              ri.s.meta["result"]["order"] == res["order"])
        outi = ri.archive()
        check("and the record verifies", outi["verified"],
              "; ".join(f"{c}" for _, c, _ in outi["failures"]))
        httpdi.shutdown()

        # ---------------------------------------- Qualtrics refuses to delete the vote
        print("\nWhen Qualtrics cannot delete the vote, nothing is sealed")
        rd, httpdd = run_vote(tmp, "export_1_clear_winner.csv", "Delete refused", mode="nodelete")
        try:
            rd.archive()
            check("sealing is refused while the ballot is still in Qualtrics", False, "sealed")
        except QualtricsError as e:
            check("sealing is refused while the ballot is still in Qualtrics",
                  rd.state == "counted" and "not sealed" in str(e), str(e)[:60])
        check("no manifest was written", not os.path.exists(rd.s.path("manifest.json")))
        check("the failed deletion is in the record",
              any("could not delete" in str(e.get("summary", "")) for e in rd.s.log.entries()))
        fake_qualtrics.MODE = "good"                      # Qualtrics answers again
        outd = rd.archive()
        check("sealing again deletes it and seals", rd.state == "archived"
              and rd.s.meta["survey_id"] not in fake_qualtrics.STATE["surveys"])
        check("and that record verifies", outd["verified"],
              "; ".join(f"{c}" for _, c, _ in outd["failures"]))
        httpdd.shutdown()

        # ------- what is already gone answers "forbidden", as the live service does
        print("\nSomething already deleted is seen as gone, and nothing else is")

        def forbidden(*a, **k):
            raise QualtricsError("HTTP 403 QMST_2.1: The operation is forbidden.", status=403,
                                 code="QMST_2.1")

        def not_found(*a, **k):
            raise QualtricsError("HTTP 404 RTE_3: Survey not found", status=404, code="RTE_3")

        def calls(run, method, ident):
            return [e["data"]["status"] for e in run.s.log.entries() if e["kind"] == "api"
                    and e["data"]["method"] == method and e["data"]["path"].endswith(ident)]

        rg, httpdg = run_vote(tmp, "export_1_clear_winner.csv", "Gone before sealing")
        check("a vote records which Qualtrics account made its ballot",
              rg.s.meta.get("qualtrics_user") == fake_qualtrics.USER_ID,
              str(rg.s.meta.get("qualtrics_user")))
        sidg, lidg = rg.s.meta["survey_id"], rg.s.meta["mailing_list_id"]
        del fake_qualtrics.STATE["surveys"][sidg]     # deleted, and this folder never heard
        del fake_qualtrics.STATE["lists"][lidg]
        outg = rg.archive()
        check("asked to delete a survey or a list already deleted, the stand-in answers 404 "
              "as Qualtrics does", calls(rg, "DELETE", sidg) == [404]
              and calls(rg, "DELETE", lidg) == [404],
              str(calls(rg, "DELETE", sidg) + calls(rg, "DELETE", lidg)))
        check("the record is sealed all the same, and verifies",
              rg.state == "archived" and outg["verified"],
              "; ".join(f"{c}" for _, c, _ in outg["failures"]))
        said = [e["summary"] for e in rg.s.log.entries()]
        check("it says the ballot and the voter list were already gone",
              any("the ballot (the survey) already gone" in s for s in said)
              and any("the voter list (the contact list) already gone" in s for s in said))
        httpdg.shutdown()

        rf, httpdf = run_vote(tmp, "export_1_clear_winner.csv", "Gone, and told 403")
        sidf = rf.s.meta["survey_id"]
        del fake_qualtrics.STATE["surveys"][sidf]
        real_delete, rf.q.delete_survey = rf.q.delete_survey, forbidden
        outf = rf.archive()
        rf.q.delete_survey = real_delete
        said = [e["summary"] for e in rf.s.log.entries()]
        check("were Qualtrics to answer 403 about a ballot that is gone, the record is "
              "still sealed", rf.state == "archived" and outf["verified"],
              "; ".join(f"{c}" for _, c, _ in outf["failures"]))
        check("and it says how the program knew: Qualtrics will not show the survey (403, "
              "as it answers), and does not list it",
              any("will not show it, and does not list it" in s for s in said)
              and calls(rf, "GET", sidf)[-1] == 403 and calls(rf, "GET", "/surveys") == [200])
        httpdf.shutdown()

        rn, httpdn = run_vote(tmp, "export_1_clear_winner.csv", "No right to delete",
                              mode="noright")
        sidn = rn.s.meta["survey_id"]
        why = refusal(rn.archive)
        check("the same 403 about a ballot still in Qualtrics is a refusal: nothing is sealed",
              rn.state == "counted" and "not sealed" in why
              and sidn in fake_qualtrics.STATE["surveys"]
              and not rn.s.meta.get("survey_id_deleted")
              and not os.path.exists(rn.s.path("manifest.json")), why[:70])
        check("the message says what that answer can mean",
              "also when the survey has been deleted" in why, why[-120:])
        check("and the program looked before deciding", calls(rn, "GET", sidn)[-1] == 200)
        fake_qualtrics.MODE = "good"
        outn = rn.archive()
        check("sealing again, once Qualtrics allows it, deletes the ballot and seals",
              rn.state == "archived" and outn["verified"]
              and sidn not in fake_qualtrics.STATE["surveys"])
        httpdn.shutdown()

        ro, httpdo = run_vote(tmp, "export_1_clear_winner.csv", "Another account's keys")
        sido = ro.s.meta["survey_id"]
        theirs = fake_qualtrics.STATE["surveys"].pop(sido)   # as other keys see it: nothing
        ro.s.meta["qualtrics_user"] = "UR_someone_else"
        ro.s.save()
        why = refusal(ro.archive)
        check("with another account's keys, a ballot that cannot be seen is not taken as "
              "gone", ro.state == "counted" and "not sealed" in why
              and "not those of the account that made this vote" in why
              and not ro.s.meta.get("survey_id_deleted"), why[-150:])
        real_delete, ro.q.delete_survey = ro.q.delete_survey, not_found
        why = refusal(ro.archive)
        ro.q.delete_survey = real_delete
        check("not even when Qualtrics answers 404 to those keys",
              ro.state == "counted" and "not those of the account" in why, why[-150:])
        ro.s.meta["qualtrics_user"] = fake_qualtrics.USER_ID
        ro.s.save()
        real_who, ro.q.whoami = ro.q.whoami, forbidden
        why = refusal(ro.archive)
        ro.q.whoami = real_who
        check("nor when Qualtrics will not say whose keys they are",
              ro.state == "counted" and "not sealed" in why
              and not ro.s.meta.get("survey_id_deleted"), why[:70])
        fake_qualtrics.STATE["surveys"][sido] = theirs
        ro.s.meta["qualtrics_user"] = fake_qualtrics.USER_ID
        ro.s.save()
        outo = ro.archive()
        check("with the right keys it is deleted and sealed", ro.state == "archived"
              and outo["verified"] and sido not in fake_qualtrics.STATE["surveys"])
        httpdo.shutdown()

        rc, httpdc = run_vote(tmp, "export_1_clear_winner.csv", "Asked how many, forbidden")
        sidc = rc.s.meta["survey_id"]
        real_counts, rc.q.counts = rc.q.counts, forbidden
        why = refusal(rc.archive)
        check("told 403 when asking how many ballots a vote still in Qualtrics holds, "
              "nothing is deleted or sealed", rc.state == "counted"
              and "how many ballots" in why and sidc in fake_qualtrics.STATE["surveys"],
              why[:70])
        del fake_qualtrics.STATE["surveys"][sidc]
        outc = rc.archive()
        rc.q.counts = real_counts
        check("told the same about a vote already gone, sealing goes on",
              rc.state == "archived" and outc["verified"],
              "; ".join(f"{c}" for _, c, _ in outc["failures"]))
        httpdc.shutdown()

        rl, httpdl = run_vote(tmp, "export_1_clear_winner.csv", "Lists", upto="voters_loaded")
        sidl, lidl = rl.s.meta["survey_id"], rl.s.meta["mailing_list_id"]
        real_dl, rl.q.delete_contact_list = rl.q.delete_contact_list, forbidden
        try:
            rl._remove(rl.s, "contact list", lidl)
            still = False
        except QualtricsError:
            still = True
        check("a contact list still in Qualtrics is not taken as gone on a 403",
              still and lidl in fake_qualtrics.STATE["lists"])
        del fake_qualtrics.STATE["lists"][lidl]
        check("one that Qualtrics neither shows nor lists is",
              rl._remove(rl.s, "contact list", lidl) == "already gone")
        rl.q.delete_contact_list = real_dl
        fake_qualtrics.MODE = "nodelete"
        try:
            rl._remove(rl.s, "survey", sidl)
            failed = False
        except QualtricsError as e:
            failed = e.status == 500
        fake_qualtrics.MODE = "good"
        check("Qualtrics failing (500) is never taken as gone, and nothing more is asked",
              failed and calls(rl, "GET", "/surveys") == [])
        del fake_qualtrics.STATE["surveys"][sidl]
        done = rl.abandon("its ballot was deleted by hand", confirmed_by="yes")
        check("a vote whose ballot is already gone can be abandoned",
              rl.state == "abandoned" and any("already gone" in d for d in done),
              "; ".join(done))
        httpdl.shutdown()

        # ------------------- nothing leaves Qualtrics until the record here verifies
        print("\nNothing is deleted from Qualtrics until the record here verifies")
        rt, httpdt = run_vote(tmp, "export_1_clear_winner.csv", "Ballots altered")
        resp = rt.s.path("responses.csv")
        with open(resp, "rb") as fh:
            original = fh.read()
        mode = os.stat(resp).st_mode
        os.chmod(resp, 0o644)                             # they are read-only once stored
        with open(resp, "ab") as fh:                      # the stored ballots, altered
            fh.write(b"\n")
        try:
            rt.archive()
            check("sealing is refused when the stored ballots have changed", False, "sealed")
        except StepError as e:
            check("sealing is refused when the stored ballots have changed",
                  rt.state == "counted" and "did not verify" in str(e)
                  and "responses.csv" in str(e), str(e)[:80])
        check("the ballot is still in Qualtrics",
              rt.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"])
        check("and so is the voter list",
              rt.s.meta["mailing_list_id"] in fake_qualtrics.STATE["lists"])
        check("nothing was sealed", not os.path.exists(rt.s.path("manifest.json")))
        check("the refusal is in the record",
              any("did not verify" in str(e.get("summary", "")) for e in rt.s.log.entries()))
        with open(resp, "wb") as fh:                      # put back as downloaded
            fh.write(original)
        os.chmod(resp, mode)
        outt = rt.archive()
        check("once the record verifies, sealing deletes the vote and seals",
              rt.state == "archived"
              and rt.s.meta["survey_id"] not in fake_qualtrics.STATE["surveys"]
              and rt.s.meta["mailing_list_id"] not in fake_qualtrics.STATE["lists"])
        order = [e.get("summary", "") for e in rt.s.log.entries()
                 if "verified, so the vote may be deleted" in e.get("summary", "")
                 or "from Qualtrics; the ballots are kept" in e.get("summary", "")]
        check("the record says it verified before anything was deleted",
              len(order) >= 2 and order[0].startswith("the record in this folder verified"),
              "; ".join(order)[:80])
        check("and that record verifies", outt["verified"],
              "; ".join(f"{c}" for _, c, _ in outt["failures"]))
        httpdt.shutdown()

        # ------------------------- a download of the older ballot, through a whole vote
        print("\nA vote whose download is in the older form (one Rank Order question)")
        rl, httpdl = run_vote(tmp, "export_1_clear_winner_rank_order.csv", "Older form")
        outl = rl.archive()
        check("it counts as the same ballots do in the new form",
              rl.s.meta["result"]["order"] == res["order"], str(rl.s.meta["result"]["order"]))
        check("and its record verifies, the recount included", outl["verified"],
              "; ".join(f"{c}" for _, c, _ in outl["failures"]))
        httpdl.shutdown()

        # ------------------------------------------------ one eligible voter is allowed
        print("\nOne eligible voter is unusual, but a valid vote")
        one = VoteRun.start(os.path.join(tmp, "records"), "One voter", NAMES, 1, ADMIN,
                            "CID", "SECRET", "pdx1", "http://127.0.0.1:9",
                            folder=os.path.join(tmp, "one voter"))
        check("a vote for one eligible voter begins", one.s.meta["eligible"] == 1)
        try:
            VoteRun.start(os.path.join(tmp, "records"), "No voters", NAMES, 0, ADMIN,
                          "CID", "SECRET", "pdx1", "http://127.0.0.1:9",
                          folder=os.path.join(tmp, "no voters"))
            check("a vote for nobody does not", False, "began")
        except StepError as e:
            check("a vote for nobody does not", "at least 1" in str(e), str(e))

        # ----------------------------------- previews and test responses are not ballots
        print("\nPreviews and test responses are not counted")
        import csv
        with open(os.path.join(HERE, "practice", "export_1_clear_winner.csv"),
                  encoding="utf-8") as fh:
            table = list(csv.reader(fh))
        st, text = table[0].index("Status"), table[1]
        extra = []
        for k in range(5):                    # five previews, all against the clear winner
            row = list(table[3])
            row[st] = "Survey Preview" if k < 4 else "Survey Test"
            for i, t in enumerate(text):
                if "Does Ana Rivera meet" in t:
                    row[i] = "No"
                elif t.endswith(" - Ben Osei"):
                    row[i] = "1"
                elif t.endswith(" - Ana Rivera"):
                    row[i] = "3"
            extra.append(row)
        doctored = os.path.join(tmp, "export_with_previews.csv")
        with open(doctored, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(table + extra)
        rp, httpdp = run_vote(tmp, doctored, "With previews")
        check("the previews change nothing: the same winner",
              rp.s.meta["result"]["order"] == res["order"], " > ".join(rp.s.meta["result"]["order"]))
        check("and the same number of ballots", rp.s.meta["result"]["ballots"] == res["ballots"],
              f"{rp.s.meta['result']['ballots']} against {res['ballots']}")
        notes = " ".join(m for _, m in rp.check_data())
        check("the check before counting says five responses are not counted",
              "5 response(s) in the file are not ballots" in notes, notes[-90:])
        with open(rp.s.path("result.txt"), encoding="utf-8") as fh:
            check("so does the written result", "Not counted: 5 response(s)" in fh.read())
        outp = rp.archive()
        check("and the record verifies: the recount leaves out the same ones",
              outp["verified"], "; ".join(f"{c}" for _, c, _ in outp["failures"]))
        httpdp.shutdown()

        # ------------------------------------------------------------- a revote
        print("\nA tie, and the revote it causes")
        r2, httpd2 = run_vote(tmp, "export_3_tie_revote_needed.csv", "Tied vote")
        check("the tie is recognised", r2.needs_revote(),
              r2.s.meta["result"].get("status", "")[:46])
        check("next, it says, is the revote (before sealing)", r2.next_step()[0] == "revote",
              r2.next_step()[0])
        child = r2.start_revote()
        step, what = r2.next_step()
        check("once the revote has started, the first vote waits for it",
              step is None and "under way" in what and not r2.can("archive")[0], what[:50])
        check("the first vote cannot be sealed over an open revote",
              "is not finished" in refusal(r2.archive) and r2.state == "counted")
        check("the revote carries only the tied candidates",
              child.s.meta["candidates"] == r2.s.meta["result"]["tied"][0],
              ", ".join(child.s.meta["candidates"]))
        check("the revote sits inside the parent record",
              os.path.dirname(child.folder) == r2.folder)
        check("the revote starts at the beginning", child.state == "created", child.state)
        check("the revote keeps the same operator", child.s.operator_name == ADMIN)
        check("a second revote cannot start while one is under way", not r2.can("revote")[0])
        child.abandon("tried out abandoning a revote")
        check("a revote that is abandoned leaves the tie to decide: next is a revote again",
              r2.next_step()[0] == "revote" and r2.can("revote")[0], r2.next_step()[0])
        child2 = r2.start_revote()
        check("and a new one can be started", child2.s.meta["session_id"] == "revote-2")
        check("the ballots are counted once; sealing counts them again, as a check",
              not r2.can("count")[0] and not r2.can("download")[0])
        run_revote(tmp, child2, "export_4_revote_two_candidates.csv")
        asked = fake_qualtrics.STATE["surveys"][child2.s.meta["survey_id"]]["questions"]
        check("the revote's ballot asks for the ranking only: no Yes/No question",
              len(asked) == 2 and all("choice" in q["QuestionText"] for q in asked.values())
              and not any("basic requirements" in q["QuestionText"] for q in asked.values()),
              [q["QuestionText"][-20:] for q in asked.values()])
        check("and it decides between them, without reopening who qualifies",
              child2.s.meta["result"]["status"] == "Revote decided: Ana Rivera, then Ben Osei."
              and child2.s.meta["result"]["qualified"] == ["Ana Rivera", "Ben Osei"],
              child2.s.meta["result"]["status"])
        with open(child2.s.path("result.txt"), encoding="utf-8") as fh:
            text = fh.read()
        check("its written result has no offer table, and says why",
              "Support for an offer" not in text and "asked for the ranking only" in text)
        check("the first vote still waits until the revote is sealed",
              not r2.can("archive")[0] and r2.next_step()[0] is None)
        outc = child2.archive()
        check("the revote seals and verifies", outc["verified"], outc["failures"])
        check("now next is to seal the first vote", r2.next_step()[0] == "archive"
              and not r2.needs_revote(), r2.next_step()[0])
        out2 = r2.archive()
        check("parent and both revotes (one abandoned) verify together",
              out2["verified"] and out2["sessions"] == 3,
              f"{out2['sessions']} session(s); {out2['failures']}")
        check("sealing gives the final ranking, with what decided each place",
              out2["final"]["order"][:2] == ["Ana Rivera", "Ben Osei"]
              and out2["final"]["decided_by"][0] == "the revote: head-to-head wins"
              and os.path.exists(r2.s.path("final_result.txt"))
              and os.path.exists(r2.s.path("final_result.html")), str(out2["final"])[:90])
        with open(r2.s.path("audit_report.html"), encoding="utf-8") as fh:
            readable = fh.read()
        check("the readable report shows the final ranking", "Final ranking" in readable)
        check("and gives it before anything else about the vote, the first ballot's own "
              "result after it",
              readable.index("<dl>") < readable.index("<dt>Final ranking</dt>")
              < readable.index("<dt>The first ballot's result</dt>")
              < readable.index("<dt>Run by</dt>")
              and "<dt>Result</dt>" not in readable
              and "<b>REVOTE REQUIRED" not in readable)
        with open(child2.s.path("audit_report.html"), encoding="utf-8") as fh:
            readable_c = fh.read()
        check("a revote's own readable report gives its result first",
              readable_c.index("<dl>") < readable_c.index("<dt>Result</dt><dd><b>Revote decided")
              < readable_c.index("<dt>Run by</dt>"))

        def read(path):
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        import html as html_mod
        rule_foot = f"<footer>{html_mod.escape(report.RULE)}</footer>"
        page2, text2 = read(r2.s.path("final_result.html")), read(r2.s.path("final_result.txt"))
        top2 = page2.split("<div class='step'>")[0]
        check("the whole vote's result says the final result before anything else",
              text2.splitlines()[3] == "FINAL RESULT: The order is decided."
              and "  1. Ana Rivera" in text2.split("Every step of this vote")[0]
              and "FINAL RESULT: The order is decided." in top2
              and top2.index("<div class='result'>") < top2.index("<table")
              and "placed above Ben Osei by: the revote: head-to-head wins" in top2
              and "Does not qualify: Chen Wu" in top2, top2[-300:])
        first2 = report.page_body(read(r2.s.path("result.html")))
        rev2 = report.page_body(read(child2.s.path("result.html")))
        check("then every step in full, as each was recorded: the first vote, then the revote "
              "that decided (not the one abandoned)",
              page2.count("<div class='step'>") == 2
              and first2.replace(rule_foot, "") in page2 and rev2.replace(rule_foot, "") in page2
              and page2.index("1. The first vote") < page2.index("REVOTE REQUIRED")
              < page2.index("<p class='n'>2. ") < page2.index("Revote decided")
              and page2.count(rule_foot) == 1)
        check("the text says the same, in the same order",
              read(r2.s.path("result.txt")) in text2 and read(child2.s.path("result.txt")) in text2
              and text2.index("FINAL RESULT") < text2.index("\n1. The first vote\n")
              < text2.index("\n2. ") < text2.index("RESULT: Revote decided"))
        httpd2.shutdown()

        # ------------------------------------- a revote still level goes to the chair
        print("\nA revote that leaves them level: the chair decides")
        r7, httpd7 = run_vote(tmp, "export_3_tie_revote_needed.csv", "Tied twice")
        c7 = run_revote(tmp, r7.start_revote(), "export_9_revote_still_level.csv")
        st7 = c7.s.meta["result"]["status"]
        check("the revote's result says they are still level, and the chair decides",
              st7.startswith("STILL LEVEL AFTER THE REVOTE") and "The chair decides" in st7
              and "REVOTE REQUIRED" not in st7, st7[:70])
        with open(c7.s.path("result.txt"), encoding="utf-8") as fh:
            check("so does its written result", "The chair decides" in fh.read())
        ok7, why7 = c7.can("revote")
        check("a revote cannot have a revote of its own", not ok7 and "chair" in why7, why7[:60])
        check("nothing calls for one, and next is to seal it",
              not c7.needs_revote() and c7.next_step()[0] == "archive", c7.next_step()[0])
        out7 = c7.archive()
        check("it seals and verifies", out7["verified"], out7["failures"])
        check("the first vote now waits for the chair's decision",
              r7.next_step()[0] == votecontrol.CHAIR and not r7.needs_revote()
              and r7.needs_chair() == [["Ana Rivera", "Ben Osei"]], r7.next_step())
        check("and cannot be sealed without it", "chair decides" in refusal(r7.archive))
        r7.record_chair_decision(["Ben Osei", "Ana Rivera"],
                                 "Stronger fit with the search's stated needs.", "Maria Delgado")
        check("with the chair's decision recorded, next is to seal",
              r7.next_step()[0] == "archive" and r7.needs_chair() == [])
        out7b = r7.archive()
        check("then the first vote seals, and both verify", out7b["verified"]
              and out7b["sessions"] == 2, out7b["failures"])
        check("the final ranking is the chair's, and says so",
              out7b["final"]["order"][:2] == ["Ben Osei", "Ana Rivera"]
              and out7b["final"]["decided_by"][0] == "the chair", str(out7b["final"])[:90])
        with open(r7.s.path("final_result.txt"), encoding="utf-8") as fh:
            text = fh.read()
        check("the final result carries the chair's name and written reasons",
              "Maria Delgado" in text and "Stronger fit with the search" in text)
        page7 = read(r7.s.path("final_result.html"))
        parts7 = page7.split("<div class='step'>")
        check("it says the final order first, and that the chair decided it",
              text.splitlines()[3] == "FINAL RESULT: The order is decided."
              and "FINAL RESULT: The order is decided." in parts7[0]
              and "placed above Ana Rivera by: the chair" in parts7[0]
              and parts7[0].index("Ben Osei") < parts7[0].index("Ana Rivera"), parts7[0][-300:])
        check("then the vote, the revote that left them level, and the chair's decision last",
              len(parts7) == 4 and "REVOTE REQUIRED" in parts7[1]
              and "STILL LEVEL AFTER THE REVOTE" in parts7[2]
              and "3. The chair&#x27;s decision between Ana Rivera and Ben Osei" in parts7[3]
              and "Stronger fit with the search" in parts7[3] and "Maria Delgado" in parts7[3]
              and text.index("\n1. The first vote\n") < text.index("\n2. ")
              < text.index("\n3. The chair's decision between"), parts7[3][:200])
        httpd7.shutdown()

        # --------------------------------------------- every tie, wherever it sits
        print("\nTwo ties in one vote: each gets its revote")
        four = NAMES + ["Dee Park"]
        r8, httpd8 = run_vote(tmp, "export_7_two_ties.csv", "Two ties", names=four)
        check("both ties are in the result", len(r8.s.meta["result"]["tied"]) == 2
              and r8.needs_revote(), r8.s.meta["result"]["status"][:60])
        a8 = run_revote(tmp, r8.start_revote(), "export_4_revote_two_candidates.csv")
        a8.archive()
        check("after the first revote, the lower tie still calls for its own",
              r8.needs_revote() and r8.next_step()[0] == "revote"
              and "Chen Wu and Dee Park are still level" in refusal(r8.archive))
        b8 = r8.start_revote()
        check("which is between the lower pair", b8.s.meta["candidates"] == ["Chen Wu", "Dee Park"])
        run_revote(tmp, b8, "export_10_revote_lower_pair.csv")
        b8.archive()
        out8 = r8.archive()
        check("then the vote seals with a complete ranking of all four",
              out8["verified"] and out8["sessions"] == 3 and out8["final"]["complete"]
              and out8["final"]["order"] == ["Ana Rivera", "Ben Osei", "Dee Park", "Chen Wu"],
              str(out8["final"])[:120])
        httpd8.shutdown()

        # ------------------------------------------------------------ quorum
        print("\nBelow quorum the result states no decision")
        r9, httpd9 = run_vote(tmp, "export_3_tie_revote_needed.csv", "Short", eligible=60)
        st9 = r9.s.meta["result"]["status"]
        check("the result begins NO DECISION, and names the shortfall",
              st9.startswith("NO DECISION: quorum not met. 24 ballots were received against "
                             "a quorum of 30"), st9[:70])
        check("no revote is called for, and next is to seal the record",
              not r9.needs_revote() and r9.next_step()[0] == "archive"
              and "did not reach quorum" in r9.can("revote")[1])
        with open(r9.s.path("result.html"), encoding="utf-8") as fh:
            page = fh.read()
        check("the written result says so before the counts",
              page.index("Quorum not met") < page.index("Support for an offer")
              and "NO DECISION" in page and "REVOTE REQUIRED" not in page)
        out9 = r9.archive()
        check("it seals and verifies as no decision", out9["verified"] and out9["final"] is None,
              out9["failures"])
        httpd9.shutdown()

        # ------------------------------------------------------- one candidate
        print("\nA vote on one candidate: the offer question only")
        r10, httpd10 = run_vote(tmp, "export_8_one_candidate.csv", "One candidate",
                                names=["Ana Rivera"])
        asked = fake_qualtrics.STATE["surveys"][r10.s.meta["survey_id"]]["questions"]
        check("the ballot has one question, and no ranking", len(asked) == 1 and next(
            iter(asked.values()))["QuestionText"]
            == "Does Ana Rivera meet the basic requirements of the search?")
        check("the result says whether the candidate qualifies",
              r10.s.meta["result"]["status"].startswith("Ana Rivera qualifies")
              and not r10.needs_revote(), r10.s.meta["result"]["status"])
        out10 = r10.archive()
        check("and the record seals and verifies", out10["verified"], out10["failures"])
        httpd10.shutdown()

        # ------------------------------------------------- the ballot's order
        print("\nCandidates are listed in a random order, set for each ballot")
        six = ["Ana", "Ben", "Chen", "Dee", "Eli", "Fay"]
        url, httpdo = fake_qualtrics.serve(0, "good", os.path.join(
            HERE, "practice", "export_1_clear_winner.csv"))
        orders = []
        for k in range(6):
            ro = VoteRun.start(os.path.join(tmp, "records"), f"Order {k}", six, 25, ADMIN,
                               "CID", "SECRET", "pdx1", url)
            ro.build()
            orders.append(ro.s.meta["ballot_order"])
            qs = fake_qualtrics.STATE["surveys"][ro.s.meta["survey_id"]]["questions"]
            on_ballot = [q["QuestionText"][5:].split(" meet ")[0] for q in qs.values()
                         if q["QuestionText"].startswith("Does ")]
            first_place = [c["Display"] for q in qs.values() if q["QuestionText"].endswith(
                "Your 1st choice") for c in q["Choices"].values()]
        check("each ballot lists every candidate once", all(sorted(o) == six for o in orders))
        check("the order differs from ballot to ballot", len({tuple(o) for o in orders}) > 1,
              orders[:2])
        check("the questions and the first place follow the recorded order",
              on_ballot == orders[-1] and first_place == orders[-1] + ["No one"], on_ballot)
        check("the record says which order was used", any(
            en["data"].get("ballot_order") == orders[-1] for en in ro.s.log.entries()))
        ro.preflight()
        check("and the ballot passes its check whatever the order", ro.state == "preflighted")
        httpdo.shutdown()

        # ------------------------------------------- invitations are sent once
        print("\nAn attempt to send that gets no answer is never simply made again")
        rl, httpdl2 = run_vote(tmp, "export_1_clear_winner.csv", "Lost reply",
                               mode="lostreply", upto="open")
        why = refusal(lambda: rl.invite(confirmed_by="yes"))
        check("the lost answer is reported, and the vote is not marked as sent",
              "ended without an answer" in why and rl.state == "open"
              and len(fake_qualtrics.STATE["distributions"]) == 1, why[:60])
        did = rl.invite(confirmed_by="yes")
        check("sending again finds the mailing Qualtrics took, and sends nothing more",
              rl.state == "invited" and len(fake_qualtrics.STATE["distributions"]) == 1
              and did in fake_qualtrics.STATE["distributions"]
              and any("did reach Qualtrics" in en["summary"] for en in rl.s.log.entries()))
        check("and the vote goes on", rl.check_sent()[0])
        httpdl2.shutdown()

        rd, httpdd = run_vote(tmp, "export_1_clear_winner.csv", "Dropped", mode="dropped",
                              upto="open")
        refusal(lambda: rd.invite(confirmed_by="yes"))
        why = refusal(lambda: rd.invite(confirmed_by="yes"))
        check("where Qualtrics shows no mailing yet, it waits before sending again",
              "Wait" in why and rd.state == "open"
              and len(fake_qualtrics.STATE["distributions"]) == 0, why[:60])
        keep, votecontrol.RESEND_AFTER = votecontrol.RESEND_AFTER, 0
        rd.invite(confirmed_by="yes")
        votecontrol.RESEND_AFTER = keep
        check("and after the wait, with still none, it sends: once",
              rd.state == "invited" and len(fake_qualtrics.STATE["distributions"]) == 1)
        httpdd.shutdown()

        rr, httpdr = run_vote(tmp, "export_1_clear_winner.csv", "Refused request", upto="open")
        real_send = rr.q.send_invitations

        def refuse(*a, **k):
            raise QualtricsError("the mailing list is not valid", status=400)
        rr.q.send_invitations = refuse
        refusal(lambda: rr.invite(confirmed_by="yes"))
        rr.q.send_invitations = real_send
        check("a request Qualtrics refused outright sent nothing, so it may be made again",
              "invite_attempt" not in rr.s.meta and rr.state == "open")
        rr.invite(confirmed_by="yes")
        check("and then goes through", rr.state == "invited"
              and len(fake_qualtrics.STATE["distributions"]) == 1)
        httpdr.shutdown()

        # ---------------------------------- the ballots stored against Qualtrics' count
        print("\nThe ballots stored are counted against what Qualtrics holds")
        quiet = lambda seconds: None

        def held(run, n):
            fake_qualtrics.STATE["surveys"][run.s.meta["survey_id"]]["finished"] = n

        rg, httpdg = run_vote(tmp, "export_1_clear_winner.csv", "Lagging export",
                              mode="lagexport", upto="invited")
        rg.check_sent()
        held(rg, 25)
        rg.close_ballot()
        rg.download(wait=quiet)
        check("a download that lacks a ballot is asked for again, and then stored whole",
              rg.state == "downloaded" and rg.s.meta["ballots_stored"] == 25
              and fake_qualtrics.STATE["export_files"] == 2
              and any("asking for it again" in en["summary"] for en in rg.s.log.entries()))
        httpdg.shutdown()

        rs, httpds = run_vote(tmp, "export_1_clear_winner.csv", "Short export", upto="invited")
        rs.check_sent()
        held(rs, 24)
        rs.close_ballot()
        held(rs, 26)
        why = refusal(lambda: rs.download(wait=quiet))
        check("a download still short of Qualtrics' count is not stored",
              "has only 25" in why and rs.state == "closed"
              and not os.path.exists(rs.s.path("responses.csv")), why[:70])
        held(rs, 25)
        rs.download(wait=quiet)
        check("and may be taken again, once the two agree", rs.state == "downloaded")
        check("a ballot that arrived after closing is recorded as a problem",
              rs.s.meta.get("arrived_after_closing") == 1
              and any(lvl == "PROBLEM" and "after the vote was closed" in msg
                      for lvl, msg in rs.check_data()))
        rs.count()
        held(rs, 26)
        sid = rs.s.meta["survey_id"]
        why = refusal(rs.archive)
        check("sealing refuses to delete a vote that now holds more ballots than are stored",
              "after the download" in why and rs.state == "counted"
              and sid in fake_qualtrics.STATE["surveys"], why[:70])
        held(rs, 25)
        check("and seals once nothing would be left behind", rs.archive()["verified"])
        httpds.shutdown()

        # --------------------------------------------- an interrupted download
        print("\nA download interrupted after storing the ballots is taken up, not refused")
        ri, httpdi = run_vote(tmp, "export_1_clear_winner.csv", "Interrupted", upto="closed")
        real_complete = ri.s.complete

        def stop(step, **data):
            raise KeyboardInterrupt("the program was closed here")
        ri.s.complete = stop
        try:
            ri.download()
        except KeyboardInterrupt:
            pass
        ri.s.complete = real_complete
        files_before = fake_qualtrics.STATE["export_files"]
        check("the ballots are stored, and the step is not recorded",
              ri.state == "closed" and ri.s.responses_stored())
        ri.download()
        check("downloading again records the step without a second download",
              ri.state == "downloaded" and fake_qualtrics.STATE["export_files"] == files_before
              and any("were not downloaded" in en["summary"] for en in ri.s.log.entries()))
        ri.count()
        check("and the vote seals and verifies", ri.archive()["verified"])
        httpdi.shutdown()

        rl, httpdl = run_vote(tmp, "export_1_clear_winner.csv", "Late and interrupted",
                              upto="invited")
        rl.check_sent()
        held(rl, 24)
        rl.close_ballot()
        held(rl, 25)
        rl.s.complete = stop
        try:
            rl.download(wait=quiet)
        except KeyboardInterrupt:
            pass
        rl = VoteRun.resume(rl.folder, ADMIN, "CID", "SECRET", rl.q._base_url)
        rl.download(wait=quiet)
        check("what the download found (a ballot after closing) is kept when the step is "
              "taken up after a stop",
              rl.state == "downloaded" and rl.s.meta.get("arrived_after_closing") == 1
              and any(lvl == "PROBLEM" and "after the vote was closed" in msg
                      for lvl, msg in rl.check_data()))
        httpdl.shutdown()

        # ------------------------------- a file that cannot be written, then a retry
        print("\nA file that cannot be written stops the step; trying again goes on")
        real_replace = os.replace
        keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, ()

        def in_use(src, dst):
            raise PermissionError(13, "the file is in use")

        rw, httpdw = run_vote(tmp, "export_1_clear_winner.csv", "Write fails", upto="open")
        real_send, sends = rw.q.send_invitations, []

        def send_then_fail(*a, **k):
            did = real_send(*a, **k)          # the mailing goes out, and then the save fails
            sends.append(did)
            os.replace = in_use
            return did
        rw.q.send_invitations = send_then_fail
        try:
            rw.invite(confirmed_by="yes")
            raised = False
        except OSError:
            raised = True
        finally:
            os.replace = real_replace
        check("the invitations went out and the step could not be saved: the vote is as it "
              "was, and remembers that sending was tried",
              raised and rw.state == "open" and bool(rw.s.meta.get("invite_attempt"))
              and len(fake_qualtrics.STATE["distributions"]) == 1)
        rw.invite(confirmed_by="yes")
        check("trying again takes up the mailing Qualtrics holds, and sends nothing twice",
              rw.state == "invited" and len(sends) == 1
              and len(fake_qualtrics.STATE["distributions"]) == 1
              and rw.s.meta["distribution_id"] == sends[0]
              and "invite_attempt" not in rw.s.meta)
        rw.check_sent()
        os.replace = in_use
        try:
            rw.close_ballot()
            raised = False
        except OSError:
            raised = True
        finally:
            os.replace = real_replace
        check("closing that cannot be saved leaves the vote not closed", raised
              and rw.state == "invited")
        rw.close_ballot()
        rw.download()
        rw.count()
        sid = rw.s.meta["survey_id"]

        def no_manifest(src, dst):
            if os.path.basename(dst) == "manifest.json":
                raise PermissionError(13, "the file is in use")
            return real_replace(src, dst)
        os.replace = no_manifest
        why = refusal(rw.archive)
        os.replace = real_replace
        check("sealing that cannot write its manifest says the vote is already deleted from "
              "Qualtrics, and to seal again",
              "already deleted from Qualtrics" in why and "Seal the record again" in why
              and rw.state == "counted" and sid not in fake_qualtrics.STATE["surveys"],
              why[:80])
        real_verify = rw.verify_before_deleting
        rw.verify_before_deleting = lambda: ([("folder", "a check", "that failed")], 1)
        why = refusal(rw.archive)
        rw.verify_before_deleting = real_verify
        check("and a record that does not verify then is not told its ballots are still in "
              "Qualtrics", "still in Qualtrics" not in why
              and "already deleted the vote from Qualtrics" in why, why[:80])
        done = rw.archive()
        check("sealing again finishes the job, and the record verifies",
              rw.state == "archived" and done["verified"] and done["deleted"] == [],
              str(done["failures"])[:80])
        session_mod.SAVE_PAUSES = keep_pauses
        httpdw.shutdown()

        # ------------------------------------------------ two copies of one vote
        print("\nA window left open while the vote moved on elsewhere")
        r1, httpd1 = run_vote(tmp, "export_1_clear_winner.csv", "Left open", upto="invited")
        r1.check_sent()
        stale = VoteRun.resume(r1.folder, ADMIN, "CID", "SECRET", r1.q._base_url)
        r1.close_ballot()
        r1.download()
        r1.count()
        why = refusal(stale.close_ballot)
        check("it cannot close a vote that has been counted", bool(why)
              and stale.state == "counted" and r1.s._read()["state"] == "counted", why[:60])
        why = refusal(lambda: stale.abandon("left open", confirmed_by="yes"))
        check("nor abandon it", bool(why) and r1.s._read()["state"] == "counted"
              and r1.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"], why[:60])
        check("and the vote seals and verifies from either", stale.archive()["verified"])
        why = refusal(lambda: r1.abandon("the other one", confirmed_by="yes"))
        check("once sealed, the other window can do nothing to it", bool(why)
              and r1.s._read()["state"] == "archived"
              and not [f for f in r1.verify_before_deleting()[0]], why[:60])
        httpd1.shutdown()

        # ------------------------------------------- an abandonment half done
        print("\nAn abandonment that deleted the ballot and then stopped")
        rh, httpdh = run_vote(tmp, "export_1_clear_winner.csv", "Half abandoned",
                              upto="invited")
        real_list = rh.q.delete_contact_list

        def no_list(*a, **k):
            raise QualtricsError("Qualtrics could not delete the list", status=500)
        rh.q.delete_contact_list = no_list
        why = refusal(lambda: rh.abandon("the invitations bounced", confirmed_by="yes"))
        rh.q.delete_contact_list = real_list
        check("the ballot is gone from Qualtrics and the vote is not yet abandoned",
              bool(why) and rh.state == "invited" and bool(rh.s.meta.get("survey_id_deleted")))
        ok, why = rh.can("close")
        check("the vote cannot be closed or carried on: it says to abandon it again",
              not ok and "Abandon it again" in why and not rh.can("confirm_sent")[0], why[:60])
        step, what = rh.next_step()
        check("what comes next is to abandon it again, not that the record is sealed",
              step == "abandon" and "abandon this vote again" in what
              and "sealed" not in what, what[:60])
        check("and abandoning again finishes the job", rh.can("abandon")[0]
              and rh.abandon("the invitations bounced", confirmed_by="yes") is not None
              and rh.state == "abandoned")
        httpdh.shutdown()

        # ------------------------ a ballot made in Qualtrics that could not be recorded
        print("\nA ballot made in Qualtrics, and a folder that cannot record it")
        url3, h3a = fake_qualtrics.serve(0, "good", os.path.join(
            HERE, "practice", "export_1_clear_winner.csv"))
        v3a = VoteRun.start(os.path.join(tmp, "records"), "Unrecorded ballot", NAMES, 25,
                            ADMIN, "CID", "SECRET", "pdx1", url3)
        v3a.check_access()
        keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, ()
        os.replace = in_use
        try:
            v3a.build()
            raised = False
        except OSError:
            raised = True
        finally:
            os.replace = real_replace
        check("it is deleted from Qualtrics again, and the vote is as it was",
              raised and v3a.state == "created" and not v3a.s.meta.get("survey_id")
              and not fake_qualtrics.STATE["surveys"]
              and any("deleted from Qualtrics again" in en["summary"]
                      for en in v3a.s.log.entries()))
        os.replace = in_use
        fake_qualtrics.MODE = "nodelete"
        try:
            why = refusal(v3a.build)
        finally:
            os.replace = real_replace
            fake_qualtrics.MODE = "good"
        left = list(fake_qualtrics.STATE["surveys"])
        check("if Qualtrics will not delete it either, the operator is told which survey is "
              "left there", len(left) == 1 and left[0] in why
              and "refused to delete it" in why and v3a.state == "created", why[:80])
        sid = v3a.build()
        check("building again makes a ballot, recorded this time", v3a.state == "built"
              and v3a.s.meta["survey_id"] == sid and sid in fake_qualtrics.STATE["surveys"])
        v3a.abandon("only a test", confirmed_by="yes")
        check("and abandoning the vote deletes that one",
              list(fake_qualtrics.STATE["surveys"]) == left)
        h3a.shutdown()

        url3, h3b = fake_qualtrics.serve(0, "good", os.path.join(
            HERE, "practice", "export_1_clear_winner.csv"))
        v3b = VoteRun.start(os.path.join(tmp, "records"), "Recorded, not logged", NAMES, 25,
                            ADMIN, "CID", "SECRET", "pdx1", url3)
        v3b.check_access()

        def log_in_use(*a, **k):
            raise PermissionError(13, "the log is in use")
        v3b.s.log.state = log_in_use
        try:
            v3b.build()
            raised = False
        except OSError:
            raised = True
        del v3b.s.log.state
        check("a ballot that was recorded, with only its log entry failing, is kept",
              raised and v3b.state == "built"
              and v3b.s.meta.get("survey_id") in fake_qualtrics.STATE["surveys"])
        v3b.preflight()
        check("and the vote goes on, the entry written late", v3b.state == "preflighted"
              and sum("entered late" in en["summary"] for en in v3b.s.log.entries()) == 1)
        v3b.abandon("only a test", confirmed_by="yes")
        session_mod.SAVE_PAUSES = keep_pauses
        h3b.shutdown()

        # What decides is the folder, not this copy's memory of it: a save that did reach
        # the folder, and then failed or was interrupted, has recorded the ballot.
        for n, stop in enumerate((PermissionError(13, "reported as failed, though written"),
                                  KeyboardInterrupt("the program was closed here"))):
            url3, h3g = fake_qualtrics.serve(0, "good", os.path.join(
                HERE, "practice", "export_1_clear_winner.csv"))
            v3g = VoteRun.start(os.path.join(tmp, "records"), f"Saved, then stopped {n}",
                                NAMES, 25, ADMIN, "CID", "SECRET", "pdx1", url3)
            v3g.check_access()
            keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, ()

            def replace_then(src, dst, stop=stop):
                real_replace(src, dst)
                if os.path.basename(dst) == "session.json":
                    raise stop
            os.replace = replace_then
            try:
                v3g.build()
                raised = False
            except (OSError, KeyboardInterrupt):
                raised = True
            finally:
                os.replace = real_replace
                session_mod.SAVE_PAUSES = keep_pauses
            with open(v3g.s.path("session.json"), encoding="utf-8") as fh:
                recorded = json.load(fh).get("survey_id")
            check("a ballot the folder did record is not deleted, though the save "
                  + ("reported a failure" if n == 0 else "was interrupted"),
                  raised and bool(recorded) and recorded in fake_qualtrics.STATE["surveys"])
            passed, _ = v3g.preflight()
            check("and the vote goes on from what the folder holds",
                  passed and v3g.state == "preflighted")
            v3g.abandon("only a test", confirmed_by="yes")
            h3g.shutdown()

        v3h, h3h = run_vote(tmp, "export_1_clear_winner.csv", "Unrecorded list",
                            upto="preflighted")
        list_csv = voters_csv(os.path.join(tmp, "voters.csv"))
        keep_pauses, session_mod.SAVE_PAUSES = session_mod.SAVE_PAUSES, ()
        os.replace = in_use
        try:
            v3h.load_voters(list_csv)
            raised = False
        except OSError:
            raised = True
        finally:
            os.replace = real_replace
            session_mod.SAVE_PAUSES = keep_pauses
        check("a voter list made in Qualtrics that the folder could not record is deleted "
              "from Qualtrics again", raised and v3h.state == "preflighted"
              and not fake_qualtrics.STATE["lists"] and not v3h.s.meta.get("contact_lists"))
        v3h.load_voters(list_csv)
        check("loading it again leaves the one list", v3h.state == "voters_loaded"
              and list(fake_qualtrics.STATE["lists"]) == [v3h.s.meta["mailing_list_id"]])
        v3h.abandon("only a test", confirmed_by="yes")
        h3h.shutdown()

        # -------------------------------- sealed, and then the last writes cannot be made
        print("\nSealed, and then the log's last entry or the readable copy cannot be written")
        v3c, h3c = run_vote(tmp, "export_1_clear_winner.csv", "Sealed, log held a moment")
        real_state, tries = v3c.s.log.state, []

        def held_once(*a, **k):
            tries.append(1)
            if len(tries) == 1:
                raise PermissionError(13, "the log is in use")
            return real_state(*a, **k)
        v3c.s.log.state = held_once
        done = v3c.archive()
        del v3c.s.log.state
        check("the log's last entry fails once: the record is sealed, the entry is written "
              "late, and the record verifies",
              v3c.state == "archived" and done["verified"] and not done["notes"]
              and os.path.exists(v3c.s.path("audit_report.html"))
              and sum("entered late" in en["summary"] for en in v3c.s.log.entries()) == 1,
              str(done["failures"])[:80])
        h3c.shutdown()

        v3d, h3d = run_vote(tmp, "export_1_clear_winner.csv", "Sealed, log held for good")
        v3d.s.log.state = log_in_use
        done = v3d.archive()
        del v3d.s.log.state
        check("held for good: the operator is told the record is sealed and what is still to "
              "be written, not that it could not be sealed",
              v3d.state == "archived" and not done["verified"] and len(done["notes"]) == 1
              and "is sealed" in done["notes"][0] and "next opened" in done["notes"][0]
              and not os.path.exists(v3d.s.path("audit_report.html")),
              str(done["notes"])[:80])
        v3d = VoteRun.resume(v3d.folder, ADMIN, "CID", "SECRET", v3d.q._base_url)
        check("opening the vote again writes the entry, and the record verifies",
              not v3d.verify_before_deleting()[0]
              and sum("entered late" in en["summary"] for en in v3d.s.log.entries()) == 1)
        check("and its readable copy is written on asking for it",
              v3d.readable_report() == os.path.join(v3d.folder, "audit_report.html")
              and os.path.exists(v3d.s.path("audit_report.html")))
        h3d.shutdown()

        v3e, h3e = run_vote(tmp, "export_1_clear_winner.csv", "Sealed, no readable copy")
        real_render = votecontrol.audit_report.render

        def no_room(folder):
            raise OSError(28, "No space left on device")
        votecontrol.audit_report.render = no_room
        try:
            done = v3e.archive()
            check("the readable copy cannot be written: the record is sealed and verified, "
                  "and a note says so",
                  v3e.state == "archived" and done["verified"] and done["report"] is None
                  and len(done["notes"]) == 1 and "audit_report.html" in done["notes"][0],
                  str(done["notes"])[:80])
            check("while it still cannot be written, asking for it gives nothing",
                  v3e.readable_report() is None)
        finally:
            votecontrol.audit_report.render = real_render
        check("and it is written on asking, once it can be",
              v3e.readable_report() is not None
              and os.path.exists(v3e.s.path("audit_report.html")))
        check("an unsealed vote has no readable copy to ask for", rh.readable_report() is None)
        h3e.shutdown()

        # --------------------------- session.json held just after the invitations went out
        print("\nsession.json cannot be read for a moment, just after the invitations went out")
        v3f, h3f = run_vote(tmp, "export_1_clear_winner.csv", "Held after sending",
                            upto="open")
        real_send3 = v3f.q.send_invitations

        def send_then_held(*a, **k):
            did = real_send3(*a, **k)

            def held():
                raise PermissionError(13, "The process cannot access the file")
            v3f.s._text = held
            return did
        v3f.q.send_invitations = send_then_held
        why = refusal(lambda: v3f.invite(confirmed_by="yes"))
        del v3f.s._text
        v3f.q.send_invitations = real_send3
        check("the message does not say that nothing was done, nor that another copy "
              "changed the vote",
              "could not be read just now" in why and "nothing was done" not in why
              and "Another copy" not in why and v3f.state == "open"
              and len(fake_qualtrics.STATE["distributions"]) == 1, why[:80])
        v3f.invite(confirmed_by="yes")
        check("sending again takes up the mailing that went out: nobody is mailed twice",
              v3f.state == "invited" and len(fake_qualtrics.STATE["distributions"]) == 1)
        h3f.shutdown()

        # ------------------------------ a revote whose sealing was saved and not logged
        print("\nA revote whose sealing was saved and never logged")
        rk, httpdk = run_vote(tmp, "export_3_tie_revote_needed.csv", "Cut short")
        ck = run_revote(tmp, rk.start_revote(), "export_4_revote_two_candidates.csv")
        real_state = ck.s.log.state

        def cut(*a, **k):
            raise KeyboardInterrupt("the program was closed here")
        ck.s.log.state = cut
        try:
            ck.archive()
        except KeyboardInterrupt:
            pass
        ck.s.log.state = real_state
        rk = VoteRun.resume(rk.folder, ADMIN, "CID", "SECRET", rk.q._base_url)
        done = rk.archive()
        check("the first vote still seals, and both records verify",
              done["verified"] and done["sessions"] == 2, str(done["failures"])[:80])
        check("and the revote's readable copy, never written when it was cut short, is "
              "written now", os.path.exists(os.path.join(ck.folder, "audit_report.html")))
        with open(rk.s.path("audit_report.html"), encoding="utf-8") as fh:
            page = fh.read()
        check("the readable record writes the first vote's level pair as level, not in an "
              "order", "Ana Rivera = Ben Osei" in page and "Ana Rivera &gt; Ben Osei" in page)
        httpdk.shutdown()

        # ------------------------------------------ a response never submitted
        print("\nA response that was never submitted is not a ballot")
        with open(os.path.join(HERE, "practice", "export_1_clear_winner.csv"),
                  encoding="utf-8-sig", newline="") as fh:
            lines = fh.read().splitlines()
        unf = os.path.join(tmp, "unfinished.csv")
        with open(unf, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(lines + [lines[3].replace(",True,", ",False,", 1)]) + "\n")
        with open(unf, encoding="utf-8-sig", newline="") as fh:
            _, got_u, left_u = tally.read_qualtrics_full(fh, quiet=True)
        check("it is left out of the ballots, and listed as never submitted",
              len(got_u) == 25 and left_u == [(len(lines) + 1, tally.UNFINISHED)], str(left_u))
        rn, httpdn = run_vote(tmp, unf, "Unfinished", upto="invited")
        rn.check_sent()
        held(rn, 26)                  # Qualtrics may count it among the responses it holds
        rn.close_ballot()
        rn.download(wait=quiet)
        a_n, _ = rn.count()
        with open(rn.s.path("result.txt"), encoding="utf-8") as fh:
            text_n = fh.read()
        check("the download is set against Qualtrics' count with it, and counted without it",
              rn.s.meta["ballots_stored"] == 26 and a_n["ballots"] == 25
              and "never submitted" in text_n, f"{rn.s.meta['ballots_stored']} stored")
        check("and the vote seals and verifies", rn.archive()["verified"])
        httpdn.shutdown()

        # --------------------------------------------- the result comes first
        print("\nEvery result says what was decided before anything else")

        def top_of(name, **kw):
            text, page = report.build_report(os.path.join(HERE, "practice", name), **kw)
            lines = text.splitlines()
            head = lines[3:lines.index("", 3)]          # from RESULT to the first empty line
            box = page[page.index("<div class='result'>"):]
            box = box[:box.index("</div>") + 6]
            first = (text.index("RESULT: ") < text.index("Ballots received")
                     and page.index("<div class='result'>") < page.index("Ballots received")
                     and page.count("<div class='result'>") == 1
                     and text.count("RESULT: ") == 1)
            return head, box, first
        head, box, first = top_of("export_1_clear_winner.csv", eligible=25)
        check("a decided vote: the sentence, then the order, then who does not qualify",
              first and head == ["RESULT: Order decided; no revote needed.", "  The order:",
                                 "    1.  Ana Rivera", "    2.  Ben Osei",
                                 "  Does not qualify: Chen Wu"]
              and "<td class='pl'>1</td><td>Ana Rivera</td>" in box
              and "<td class='pl'>2</td><td>Ben Osei</td>" in box
              and "Does not qualify: Chen Wu" in box, " | ".join(head))
        head, box, first = top_of("export_3_tie_revote_needed.csv", eligible=25)
        check("a tied vote: that a revote is needed, between whom, and the order so far",
              first and head[0].startswith("RESULT: REVOTE REQUIRED between Ana Rivera and Ben "
                                           "Osei")
              and head[1:] == ["  The order so far:",
                               ("    1=  Ana Rivera and Ben Osei   "
                                "(level: a revote decides their order)"),
                               "  Does not qualify: Chen Wu"]
              and "<td class='pl'>1=</td><td>Ana Rivera and Ben Osei" in box, " | ".join(head))
        head, box, first = top_of("export_7_two_ties.csv", eligible=25)
        check("two ties: each pair is shown level in the place it shares",
              first and "    1=  Ana Rivera and Ben Osei   (level: a revote decides their "
              "order)" in head and "    3=  Chen Wu and Dee Park   (level: a revote decides "
              "their order)" in head, " | ".join(head))
        head, box, first = top_of("export_9_revote_still_level.csv", eligible=25, revote=True,
                                  names=["Ana Rivera", "Ben Osei"])
        check("a revote still level: that the chair decides",
              first and head[0].startswith("RESULT: STILL LEVEL AFTER THE REVOTE")
              and head[2] == "    1=  Ana Rivera and Ben Osei   (level: the chair decides "
                             "their order)", " | ".join(head))
        head, box, first = top_of("export_4_revote_two_candidates.csv", eligible=25,
                                  revote=True, names=["Ana Rivera", "Ben Osei"])
        check("a revote that decides: the order it gave",
              first and head[0].startswith("RESULT: Revote decided: ")
              and head[1] == "  The order:" and len(head) == 4 and "<table>" in box,
              " | ".join(head))
        head, box, first = top_of("export_6_no_qualifier.csv", eligible=25)
        check("no candidate qualifying: the sentence says so, and no order is given",
              first and head == [("RESULT: No candidate qualifies. The recommendation is that "
                                  "no offer be made; the chair consults the dean on whether "
                                  "the search continues.")]
              and "<table" not in box, " | ".join(head))
        head, box, first = top_of("export_1_clear_winner.csv", eligible=100)
        check("below quorum: NO DECISION, and no order, whatever the counts show",
              first and len(head) == 1 and head[0].startswith("RESULT: NO DECISION: quorum not "
                                                              "met") and "<table" not in box,
              " | ".join(head))
        head, box, first = top_of("export_8_one_candidate.csv", eligible=25)
        check("one candidate: whether they qualify",
              first and head == [("RESULT: Ana Rivera qualifies: more than half of the Yes "
                                  "and No votes cast were Yes.")] and "<table" not in box,
              " | ".join(head))
        check("a page's body is what lies between its body tags, or nothing",
              report.page_body("<html><BODY class='x'>\n<p>in</p>\n</body></html>") == "<p>in</p>"
              and report.page_body("no page") is None)
        half = {"order": ["A", "B", "C", "D"], "complete": False, "needs_revote": [["B", "C"]],
                "needs_chair": [],
                "decided_by": ["head-to-head wins", report.NEEDS_REVOTE, "Yes votes"]}
        text_h = report.final_text("T", half, not_qualified=["E"])
        page_h = report.final_html("T", half, not_qualified=["E"])
        check("an order not yet complete says so first, and shows the undecided level",
              text_h.splitlines()[3] == "FINAL RESULT: The order is NOT yet decided: a revote "
                                        "is needed between B and C."
              and "  2=  B and C   (not yet decided)" in text_h and "  4.  D" in text_h
              and "  B and C: not yet decided: a revote is needed" in text_h
              and "  C placed above D by: Yes votes" in text_h
              and "<td class='pl'>2=</td><td>B and C</td><td class='how'>not yet decided: a "
                  "revote is needed; placed above D by: Yes votes</td>" in page_h
              and "Does not qualify: E" in page_h and "class='step'" not in page_h,
              text_h[:300])

        # --------------------------------------------- level is shown as level
        print("\nCandidates level with each other are shown level, not in an order")
        check("places and the one-line order mark them",
              tally.places(["A", "B", "C"], [["B", "C"]]) == ["1", "2=", "2="]
              and tally.order_text(["A", "B", "C"], [["B", "C"]]) == "A > B = C"
              and tally.places(["A", "B"]) == ["1", "2"])
        text_t, html_t = report.build_report(
            os.path.join(HERE, "practice", "export_3_tie_revote_needed.csv"), eligible=25)
        check("a tied vote's result gives both the place they share, and says there is no "
              "order between them", text_t.count("\n  1=  ") == 2 and "\n  2 " not in text_t
              and "are level on all three tests: there is no order between them" in text_t
              and html_t.count(">1=<") == 3)     # twice in the ranking, once at the top
        text_r, _ = report.build_report(
            os.path.join(HERE, "practice", "export_9_revote_still_level.csv"), eligible=25,
            revote=True, names=["Ana Rivera", "Ben Osei"])
        check("a revote's result says level on both tests: it has no Yes votes",
              "are level on both tests (a revote has no Yes votes)" in text_r
              and "until the chair gives one" in text_r)
        cli = subprocess.run([sys.executable, os.path.join(HERE, "tally.py"), "--qualtrics",
                              os.path.join(HERE, "practice", "export_1_clear_winner.csv")],
                             capture_output=True, text=True, encoding="utf-8",
                             check=False)
        cli25 = subprocess.run([sys.executable, os.path.join(HERE, "tally.py"), "--qualtrics",
                                os.path.join(HERE, "practice", "export_1_clear_winner.csv"),
                                "--eligible", "25"],
                               capture_output=True, text=True, encoding="utf-8",
                               check=False)
        check("the count run by hand without the electorate says quorum was not checked",
              "QUORUM NOT CHECKED" in cli.stdout and "QUORUM NOT CHECKED" not in cli25.stdout,
              cli.stderr[:80])

        # ------------------------------------------- identifiers in the download
        print("\nA download that carried voter identifiers")
        ident = os.path.join(tmp, "identifiers.csv")
        with open(ident, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(
                line + "," + ("RecipientEmail" if i == 0 else "Recipient Email" if i == 1
                              else '"{""ImportId"":""recipientEmail""}"' if i == 2
                              else f"voter{i}@osu.edu")
                for i, line in enumerate(lines)) + "\n")
        rj, httpdj = run_vote(tmp, ident, "Identifiers", upto="downloaded")
        found = rj.check_data()
        with open(rj.s.path("responses.csv"), encoding="utf-8") as fh:
            stored_j = fh.read()
        check("is reported as a problem, with no line beside it saying there were none",
              any(lvl == "PROBLEM" and "carried voter identifiers" in msg for lvl, msg in found)
              and not any("No voter identifiers" in msg for _, msg in found)
              and "osu.edu" not in stored_j, "; ".join(m[:40] for _, m in found))
        httpdj.shutdown()

        # --------------------------------- names that look like the log's secrets
        print("\nCandidates whose names are words the log blanks as secrets")
        check("a count is never blanked; text under such a name still is",
              audit.redact({"token": 5, "secret": "abc", "yes": {"Bearer": 3}})
              == {"token": 5, "secret": "[redacted]", "yes": {"Bearer": 3}})
        odd = {"Ana Rivera": "Bearer", "Ben Osei": "Token", "Chen Wu": "Secret"}
        renamed = {}
        for name in ("export_3_tie_revote_needed.csv", "export_9_revote_still_level.csv"):
            with open(os.path.join(HERE, "practice", name), encoding="utf-8-sig",
                      newline="") as fh:
                text = fh.read()
            for was, now in odd.items():
                text = text.replace(was, now)
            renamed[name] = os.path.join(tmp, "odd_" + name)
            with open(renamed[name], "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        ro, httpdo = run_vote(tmp, renamed["export_3_tie_revote_needed.csv"], "Odd names",
                              names=["Bearer", "Token", "Secret"])
        co = run_revote(tmp, ro.start_revote(), renamed["export_9_revote_still_level.csv"])
        co.archive()
        ro.record_chair_decision(["Token", "Bearer"], "Closer fit to the search.", "The Chair")
        done = ro.archive()
        check("their vote, its revote and the chair's decision seal and verify",
              done["verified"] and done["final"]["order"] == ["Token", "Bearer"]
              and ro.s.meta["result"]["yes"] == {"Bearer": 24, "Token": 24, "Secret": 0},
              str(done["failures"])[:90])
        httpdo.shutdown()

        # -------------------------------------------- ballots that cannot be read
        print("\nBallots the count cannot read are reported, not a silent stop")
        bad = os.path.join(tmp, "unreadable.csv")
        with open(os.path.join(HERE, "practice", "export_1_clear_winner.csv"),
                  encoding="utf-8") as fh:
            text = fh.read()
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write(text.replace("meet the basic requirements of the search",
                                  "deserve our warm regard"))
        ru, httpdu = run_vote(tmp, bad, "Unreadable", upto="downloaded")
        checks = ru.check_data()
        check("the check before counting says the ballots cannot be read",
              any(lvl == "PROBLEM" and "cannot be read" in msg for lvl, msg in checks))
        try:
            ru.count()
            why = ""
        except StepError as e:
            why = str(e)
        except BaseException as e:    # noqa: BLE001  (SystemExit would hang a window)
            why = f"raised {type(e).__name__}"
        check("counting refuses in plain words, and nothing is deleted",
              "could not be counted" in why and "Nothing has been deleted" in why
              and ru.state == "downloaded"
              and ru.s.meta["survey_id"] in fake_qualtrics.STATE["surveys"], why[:70])
        httpdu.shutdown()

        # -------------------------------------------------- what cannot be done
        print("\nThe app cannot be made to skip a step")
        url, httpd3 = fake_qualtrics.serve(0, "good",
                                           os.path.join(HERE, "practice",
                                                        "export_1_clear_winner.csv"))
        r3 = VoteRun.start(os.path.join(tmp, "records"), "Order", NAMES, 25, ADMIN,
                           "CID", "SECRET", "pdx1", url)
        for step, fn, word in (("invite", r3.invite, "invite anyone"),
                               ("open", r3.open_ballot, "open the ballot"),
                               ("close", r3.close_ballot, "close the ballot"),
                               ("download", r3.download, "download ballots"),
                               ("count", r3.count, "count ballots")):
            try:
                fn()
                check(f"it will not {word} yet", False, "it was allowed")
            except (StepError, KeyError, TypeError) as e:
                check(f"it will not {word} yet", isinstance(e, StepError), type(e).__name__)
        step, what = r3.next_step()
        check("it says what to do next", step == "build", f"{step}: {what}")
        r3.build()
        try:
            r3.open_ballot()
            check("it will not open a ballot that has not passed preflight", False)
        except StepError:
            check("it will not open a ballot that has not passed preflight", True)
        check("next step is now the preflight check", r3.next_step()[0] == "preflight")
        httpd3.shutdown()

        # -------------------------------------------- every invitation sent
        print("\nEvery invitation must be sent before the ballot can close")
        from votecontrol import sent_verdict
        export1 = os.path.join(HERE, "practice", "export_1_clear_winner.csv")

        def invited_vote(mode, name):
            url_, httpd_ = fake_qualtrics.serve(0, mode, export1)
            r_ = VoteRun.start(os.path.join(tmp, "records"), name, NAMES, 25, ADMIN,
                               "CID", "SECRET", "pdx1", url_)
            r_.build()
            r_.preflight()
            r_.load_voters(voters_csv(os.path.join(tmp, f"{name}.csv")))
            r_.open_ballot()
            r_.invite(confirmed_by="yes")
            return r_, httpd_

        url8, httpd8 = fake_qualtrics.serve(0, "good", export1)
        r8 = VoteRun.start(os.path.join(tmp, "records"), "Not yet sent", NAMES, 25, ADMIN,
                           "CID", "SECRET", "pdx1", url8)
        r8.build()
        r8.preflight()
        r8.load_voters(voters_csv(os.path.join(tmp, "voters8.csv")))
        r8.open_ballot()
        ok8, why8 = r8.can("close")
        check("an open ballot nobody has been invited to cannot be closed",
              not ok8 and "Nobody has been invited" in why8, why8[:60])
        r9 = VoteRun.start(os.path.join(tmp, "records"), "Dry run", NAMES, 3, ADMIN,
                           "CID", "SECRET", "pdx1", url8)
        r9.build()
        r9.preflight()
        r9.load_voters(voters_csv(os.path.join(tmp, "voters9.csv"),
                                  [f"voter{i}@example.edu,V,N{i}" for i in range(3)]),
                       require_osu=False)
        r9.open_ballot()
        check("the dry run, with placeholder addresses and nobody invited, may close it",
              r9.can("close")[0], r9.can("close")[1][:60])
        r8.abandon("test over", confirmed_by="yes")
        r9.abandon("test over", confirmed_by="yes")
        httpd8.shutdown()

        r6, httpd6 = invited_vote("mailslow", "Mail slow")
        check("after sending, the next step is to check they were sent",
              r6.next_step()[0] == "confirm_sent", r6.next_step()[0])
        try:
            r6.close_ballot()
            check("the ballot cannot be closed before the check", False, "it was allowed")
        except StepError as e:
            check("the ballot cannot be closed before the check",
                  "check that every invitation was sent" in str(e), str(e)[:60] + "…")
        passed, text, t = r6.check_sent()
        check("while Qualtrics is still sending, the check does not pass",
              not passed and "check again in a minute" in text, text[:60])
        check("and the ballot still cannot be closed", not r6.can("close")[0])
        passed, text, t = r6.check_sent()
        check("once every invitation is sent, it passes",
              passed and t["sent"] == r6.s.meta["invited"] == 25, text)
        check("both looks are in the record, with their totals",
              [e["data"].get("sent") for e in r6.s.log.entries()
               if e.get("kind") == "invitations"] == [0, 25])
        check("now the ballot can be closed", r6.can("close")[0])
        check("only the mailing's totals were asked for, never who was sent what",
              not any("/history" in json.dumps(e) for e in r6.s.log.entries()))
        try:
            r6.invite(confirmed_by="yes")
            check("the invitations cannot be sent a second time", False, "it was allowed")
        except StepError as e:
            check("the invitations cannot be sent a second time (a second link each)",
                  "second link" in str(e), str(e)[:60])
        check("nor checked again, once confirmed sent", not r6.can("confirm_sent")[0])
        httpd6.shutdown()

        r7, httpd7 = invited_vote("bounce", "Bounced")
        passed, text, t = r7.check_sent()
        check("a bounced invitation stops the vote",
              not passed and "1 bounced" in text and "cannot go on" in text, text[:70])
        check("and the ballot cannot be closed", not r7.can("close")[0])
        httpd7.shutdown()
        check("a failure, a block or a skip each stops it too",
              all(not sent_verdict({"sent": 25, k: 1}, 25)[0]
                  for k in ("failed", "blocked", "skipped")))
        check("an invitation marked as junk by its recipient does not, but is reported",
              sent_verdict({"sent": 25, "complaints": 1}, 25)[0]
              and "junk" in sent_verdict({"sent": 25, "complaints": 1}, 25)[1])

        # -------------------------- two votes to the same faculty, the same day
        print("\nA second vote to the same faculty the same day reaches them "
              "(Sam's test, 14 December 2026)")
        from votecontrol import contact_lists_of, invitation_html
        url8, httpd8 = fake_qualtrics.serve(0, "good", export1)
        same = voters_csv(os.path.join(tmp, "same voters.csv"))

        def to_invite(name, body=None):
            r_ = VoteRun.start(os.path.join(tmp, "records"), name, NAMES, 25, ADMIN,
                               "CID", "SECRET", "pdx1", url8)
            r_.build()
            r_.preflight()
            r_.load_voters(same)
            r_.open_ballot()
            r_.invite(confirmed_by="yes", body_html=body)
            return r_
        fixed = "<p>The ballot is open.</p><p>${l://SurveyLink?d=Open the ballot}</p>"
        a1 = to_invite("Same day, one text", fixed)
        a2 = to_invite("Same day, one text again", fixed)
        passed, text, t = a2.check_sent()
        check("the stand-in blocks an identical email to the same people within 12 hours, "
              "as Qualtrics did", not passed and t["blocked"] == 25 and t["sent"] == 0, text[:50])
        check("and the operator is told why, and to abandon the vote, not to tell someone",
              "12 hours" in text and "Abandon it" in text
              and "whoever looks after" not in text, text[:90])
        check("the next step is then to abandon it", a2.next_step()[0] == "abandon",
              a2.next_step()[0])
        b1 = to_invite("Same day, first vote")
        b2 = to_invite("Same day, second vote")
        check("each vote's invitation is its own: it names the vote and its ballot",
              "Same day, second vote" in b2.s.meta["invitation_text"]
              and b2.s.meta["survey_id"] in b2.s.meta["invitation_text"]
              and b1.s.meta["invitation_text"] != b2.s.meta["invitation_text"])
        check("so the first vote's invitations all go out", b1.check_sent()[0])
        check("and so do the second's, to the same faculty minutes later", b2.check_sent()[0])
        check("every voter gets the same text: nothing in it tells one voter from another",
              "${l://SurveyLink" in invitation_html("A vote", "SV_x")
              and "${m://" not in invitation_html("A vote", "SV_x"))

        print("\nAbandoning a vote that cannot go on")
        try:
            a2.abandon("")
            check("it must say why", False, "it was allowed")
        except StepError:
            check("abandoning asks why, for the record", True)
        sid, lists = a2.s.meta["survey_id"], contact_lists_of(a2.s)
        deleted = a2.abandon("the invitations were blocked", confirmed_by="yes")
        check("it deletes the ballot and the voter list from Qualtrics",
              sid not in fake_qualtrics.STATE["surveys"]
              and not any(lid in fake_qualtrics.STATE["lists"] for lid in lists)
              and len(deleted) == 2, "; ".join(deleted))
        check("the vote is marked abandoned, and nothing more can be done to it",
              a2.state == "abandoned"
              and not any(a2.can(s_)[0] for s_ in session_mod.STEPS), a2.state)
        check("the reason is in the record", any(
            e["kind"] == "note" and "the invitations were blocked" in e["summary"]
            for e in a2.s.log.entries()))
        check("the banner's next step says to begin again",
              a2.next_step()[0] is None and "Begin a new vote" in a2.next_step()[1])
        rep_a2 = verify_audit.verify_session(a2.folder)
        check("its record still verifies: the steps were legal",
              not [r_ for _, rp_ in rep_a2 for r_ in rp_.rows if r_[0] == verify_audit.FAIL],
              "; ".join(r_[1] for _, rp_ in rep_a2 for r_ in rp_.rows
                        if r_[0] == verify_audit.FAIL))
        a1.check_sent()
        a1.close_ballot()
        try:
            a1.abandon("too late")
            check("a closed ballot cannot be abandoned (it is counted and sealed)", False)
        except StepError:
            check("a closed ballot cannot be abandoned (it is counted and sealed)", True)

        print("\nLoading the voters again replaces the list in Qualtrics")
        c1 = VoteRun.start(os.path.join(tmp, "records"), "Reloaded", NAMES, 25, ADMIN,
                           "CID", "SECRET", "pdx1", url8)
        c1.build()
        c1.preflight()
        c1.load_voters(same)
        first = c1.s.meta["mailing_list_id"]
        check("the voters can be loaded again, to correct them, until the ballot opens",
              c1.can("load_voters")[0])
        c1.load_voters(voters_csv(os.path.join(tmp, "fewer.csv"),
                                  rows=["one.1001@osu.edu,One,Voter"]))
        check("the earlier list is deleted from Qualtrics, not left behind",
              first not in fake_qualtrics.STATE["lists"]
              and c1.s.meta["mailing_list_id"] in fake_qualtrics.STATE["lists"]
              and contact_lists_of(c1.s) == [first, c1.s.meta["mailing_list_id"]])
        check("and the record says so", any("replaced by this one" in e["summary"]
                                            for e in c1.s.log.entries()))
        c1.open_ballot()
        check("once the ballot is open, the list can no longer be changed",
              not c1.can("load_voters")[0])
        check("nor the ballot checked again, once passed", not c1.can("preflight")[0])
        httpd8.shutdown()

        # ------------------------------------------------- Qualtrics refuses
        print("\nWhen Qualtrics refuses half way through")
        url4, httpd4 = fake_qualtrics.serve(0, "noprivs",
                                            os.path.join(HERE, "practice",
                                                         "export_1_clear_winner.csv"))
        r4 = VoteRun.start(os.path.join(tmp, "records"), "Refused", NAMES, 25, ADMIN,
                           "CID", "SECRET", "pdx1", url4)
        r4.build()
        r4.preflight()
        before = r4.state
        try:
            r4.load_voters(voters_csv(os.path.join(tmp, "v2.csv")))
            check("the refusal stops the step", False, "it was allowed")
        except QualtricsError as e:
            check("the refusal stops the step", True)
            check("the message names the missing privilege", "AccessXMDirectory" in str(e))
        check("the session does not advance on a failure", r4.state == before, r4.state)
        check("the failure is in the record",
              any("FORBIDDEN" in str(e.get("data", {})) for e in r4.s.log.entries()))
        httpd4.shutdown()

        # ------------------------------------------------------- the voter list
        print("\nReading the list of eligible voters")
        p = voters_csv(os.path.join(tmp, "ok.csv"))
        people, probs = read_voters(p)
        check("a plain list reads", len(people) == 25 and not probs, f"{len(people)}")

        p = voters_csv(os.path.join(tmp, "odd.csv"),
                       ["Rivera,Ana,rivera.1234@osu.edu", "Osei,Ben,osei.2741@osu.edu"],
                       "Last Name,First Name,E-Mail Address")
        people, probs = read_voters(p)
        check("unusual column headings still read", len(people) == 2, f"{len(people)}")
        check("names are picked up", people[0]["firstName"] == "Ana", people[0]["firstName"])

        p = voters_csv(os.path.join(tmp, "bad.csv"),
                       ["good.1@osu.edu,A,B", ",No,Email", "not-an-email,C,D",
                        "good.1@osu.edu,A,B", "second.2@osu.edu,E,F"])
        people, probs = read_voters(p)
        check("good rows are kept", len(people) == 2, f"{len(people)}")
        check("every bad row is reported", len(probs) == 3, f"{len(probs)}")
        check("the duplicate is named", any("more than once" in m for m in probs))
        check("the missing address is named", any("no email" in m for m in probs))
        check("the malformed address is named", any("not an email" in m for m in probs))

        p = voters_csv(os.path.join(tmp, "noemail.csv"), ["Ana,Rivera"], "first,last")
        people, probs = read_voters(p)
        check("a file with no email column says so", not people and "email" in probs[0],
              probs[0][:48])

        print("\nReading an Excel workbook, and CSV as Excel saves it")
        sheet = [["Last Name", "First Name", "E-mail"], ["Rivera", "Ana", "rivera.1234@osu.edu"], [],
                 ["Wu", "Chen", "not-an-email"], ["Osei", "Ben", "osei.2741@osu.edu"]]
        for shared, how in ((True, "shared strings, as Excel writes"),
                            (False, "inline strings, as other programs write")):
            x = xlsx_file(os.path.join(tmp, f"list-{shared}.xlsx"), sheet, shared=shared)
            people, probs = read_voters(x)
            check(f"a workbook reads ({how})",
                  [p_["email"] for p_ in people] == ["rivera.1234@osu.edu", "osei.2741@osu.edu"]
                  and people[0]["firstName"] == "Ana", f"{people[:1]}")
            check(f"its bad row is named by its row in the sheet ({how})",
                  len(probs) == 1 and probs[0].startswith("Row 4:"), "; ".join(probs))
        people, probs = read_voters(os.path.join(HERE, "practice", "example_voter_list.xlsx"))
        check("the example workbook (made by openpyxl) reads, accents and all",
              len(people) == 6 and any(p_["firstName"] == "Zoë" for p_ in people)
              and not probs, f"{len(people)}")

        p = os.path.join(tmp, "windows-excel.csv")
        with open(p, "w", encoding="cp1252", newline="") as fh:
            fh.write("Email,First,Last\r\nnunez.318@osu.edu,José,Núñez\r\n")
        people, probs = read_voters(p)
        check("a CSV saved by Excel on Windows (cp1252) reads, accents and all",
              people and people[0]["firstName"] == "José" and people[0]["lastName"] == "Núñez",
              f"{people[:1]}")

        p = os.path.join(tmp, "old.xls")
        with open(p, "wb") as fh:
            fh.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
        people, probs = read_voters(p)
        check("an old .xls file is refused, saying what to do",
              not people and ".xlsx" in probs[0] and "CSV" in probs[0], probs[0][:60])
        p = os.path.join(tmp, "broken.xlsx")
        with open(p, "wb") as fh:
            fh.write(b"this is not a workbook")
        people, probs = read_voters(p)
        check("a damaged workbook says so", not people and "could not be read" in probs[0],
              probs[0][:60])

        url6, httpd6 = fake_qualtrics.serve(
            0, "good", os.path.join(HERE, "practice", "export_1_clear_winner.csv"))
        r6 = VoteRun.start(os.path.join(tmp, "records"), "From Excel", NAMES, 2, ADMIN,
                           "CID", "SECRET", "pdx1", url6)
        r6.build()
        r6.preflight()
        added, _ = r6.load_voters(os.path.join(tmp, "list-True.xlsx"))
        check("a workbook loads into Qualtrics", added == 2, f"{added}")
        check("the workbook is kept with the vote, as .xlsx",
              os.path.exists(r6.s.path("voters.xlsx"))
              and not os.path.exists(r6.s.path("voters.csv")))
        httpd6.shutdown()

        print("\nTyping the addresses in, instead of a file")
        typed = ("rivera.1234@osu.edu\n"
                 "Ben Osei <osei.2741@osu.edu>\n"
                 'Wu, Chen <wu.1@osu.edu>; "Müller, Zoë" <muller.7@osu.edu>\n'
                 "Dana Whitfield <whitfield.88@osu.edu>, José Núñez <nunez.3@osu.edu>, plain.4@osu.edu\n"
                 "\n"
                 "see you Tuesday\n"
                 "RIVERA.1234@osu.edu\n"
                 "o'brien.5@osu.edu   Pat O'Brien\n")
        people, probs = votecontrol.voters_from_text(typed)
        check("one address per line reads", people[0] == {
            "email": "rivera.1234@osu.edu", "firstName": "", "lastName": ""}, f"{people[:1]}")
        check("a name with its address reads, as an email program writes it",
              people[1]["firstName"] == "Ben" and people[1]["lastName"] == "Osei")
        check("'Last, First', semicolons and quotes read, accents and all",
              (people[2]["firstName"], people[2]["lastName"]) == ("Chen", "Wu")
              and (people[3]["firstName"], people[3]["lastName"]) == ("Zoë", "Müller"))
        check("several on a line, separated by commas, read",
              [p_["email"] for p_ in people[4:7]] == ["whitfield.88@osu.edu", "nunez.3@osu.edu",
                                                      "plain.4@osu.edu"]
              and people[5]["lastName"] == "Núñez")
        check("a name after the address, and an apostrophe, read",
              people[7] == {"email": "o'brien.5@osu.edu", "firstName": "Pat",
                            "lastName": "O'Brien"}, f"{people[7]}")
        check("eight voters in all", len(people) == 8, f"{len(people)}")
        check("a line with no address is named by the line it was typed on",
              any(m.startswith("Line 6: no email address") for m in probs), "; ".join(probs))
        check("an address typed twice is kept once, and said so",
              any(m.startswith("Line 7:") and "more than once" in m for m in probs))
        check("nothing typed gives nothing", votecontrol.voters_from_text("  \n\n") == ([], []))

        url7, httpd7 = fake_qualtrics.serve(
            0, "good", os.path.join(HERE, "practice", "export_1_clear_winner.csv"))
        r7 = VoteRun.start(os.path.join(tmp, "records"), "Typed in", NAMES, 8, ADMIN,
                           "CID", "SECRET", "pdx1", url7)
        r7.build()
        try:
            r7.save_typed_voters(people)
            check("a typed list is refused before the ballot has passed its check", False)
        except StepError:
            check("a typed list is refused before the ballot has passed its check", True)
        r7.preflight()
        saved = r7.save_typed_voters(people)
        check("the typed list is saved as a file in the vote's folder",
              os.path.dirname(saved) == r7.folder and os.path.exists(saved),
              os.path.basename(saved))
        again, again_probs = read_voters(saved)
        check("and reads back the same, as any voter list", again == people and not again_probs)
        added, _ = r7.load_voters(saved)
        check("it loads into Qualtrics like a file", added == 8, f"{added}")
        check("and is kept with the vote as voters.csv, the typed file beside it",
              os.path.exists(r7.s.path("voters.csv")) and os.path.exists(saved))
        check("the record says the list was typed in",
              any("typed in a voter list of 8" in str(e.get("summary", ""))
                  for e in r7.s.log.entries()))
        httpd7.shutdown()

        # -------------------------------------- one folder holds the whole vote
        print("\nEvery voter's address must be an OSU name.# address")
        good = ["rivera.1234@osu.edu", "smith-jones.1@osu.edu", "o'brien.5@osu.edu",
                "Wu.12@OSU.EDU", "brutus.1@osu.edu", "nguyen.10234@osu.edu"]
        check("name.# addresses pass: any length of number, hyphens, capitals",
              all(votecontrol.osu_problem(a_) is None for a_ in good),
              ", ".join(a_ for a_ in good if votecontrol.osu_problem(a_)))
        refused = {"ana@gmail.com": "not an OSU address",
                   "rivera.1234@buckeyemail.osu.edu": "mailbox address",
                   "ana.rivera@osu.edu": "not a name.# address",
                   "rivera@osu.edu": "not a name.# address",
                   "rivera.12a@osu.edu": "not a name.# address",
                   "rivera.1234@osu.edu.example.com": "not an OSU address",
                   "rivera.1234@sociology.osu.edu": "not an OSU address"}
        check("anything else is refused, saying why",
              all(why in (votecontrol.osu_problem(a_) or "") for a_, why in refused.items()),
              "; ".join(f"{a_}: {votecontrol.osu_problem(a_)}" for a_ in refused))
        url8, httpd8 = fake_qualtrics.serve(
            0, "good", os.path.join(HERE, "practice", "export_1_clear_winner.csv"))
        r8 = VoteRun.start(os.path.join(tmp, "records"), "OSU only", NAMES, 3, ADMIN,
                           "CID", "SECRET", "pdx1", url8)
        r8.build()
        r8.preflight()
        mixed = voters_csv(os.path.join(tmp, "mixed.csv"),
                           ["rivera.1234@osu.edu,Ana,Rivera", "ben.osei@gmail.com,Ben,Osei",
                            "chen.wu@osu.edu,Chen,Wu"])
        try:
            r8.load_voters(mixed)
            check("a list with any other address is refused, whole", False, "it loaded")
        except StepError as e:
            check("a list with any other address is refused, whole, naming each one",
                  "ben.osei@gmail.com" in str(e) and "chen.wu@osu.edu" in str(e)
                  and "rivera.1234@osu.edu is" not in str(e), str(e)[:60] + "…")
        check("nothing was loaded, and the refusal is in the record",
              r8.state == "preflighted" and not fake_qualtrics.STATE["lists"]
              and any("not OSU name.# addresses" in e_["summary"]
                      for e_ in r8.s.log.entries()), r8.state)
        people, _ = read_voters(mixed)
        lines = votecontrol.as_lines(people)
        check("the list is offered for correcting as lines the address box reads back",
              votecontrol.voters_from_text(lines)[0] == people, lines.splitlines()[1])
        fixed, _ = votecontrol.voters_from_text(
            lines.replace("ben.osei@gmail.com", "osei.2741@osu.edu")
                 .replace("chen.wu@osu.edu", "wu.77@osu.edu"))
        corrected = r8.save_corrected_voters(fixed, mixed)
        check("the corrected list is kept in the vote's folder, beside the list as supplied",
              os.path.dirname(corrected) == r8.folder
              and os.path.exists(r8.s.path("voter list as supplied.csv")))
        added, _ = r8.load_voters(corrected)
        check("once corrected, it loads", added == 3 and r8.state == "voters_loaded",
              f"{added}, {r8.state}")
        httpd8.shutdown()

        print("\nThe operator nominates one folder, and everything lives in it")
        url5, httpd5 = fake_qualtrics.serve(
            0, "good", os.path.join(HERE, "practice", "export_1_clear_winner.csv"))
        nominated = os.path.join(tmp, "Feb 2027 search")
        os.makedirs(nominated)
        # the voter list is already sitting in the folder, as it would be in practice
        voters_csv(os.path.join(nominated, "eligible faculty.csv"))
        r5 = VoteRun.start(None, "Feb search", NAMES, 25, ADMIN, "CID", "SECRET", "pdx1",
                           url5, folder=nominated)
        check("the vote is created in the nominated folder",
              os.path.abspath(r5.folder) == os.path.abspath(nominated), r5.folder)
        check("the folder's own name identifies the vote",
              r5.s.meta["session_id"] == "Feb 2027 search", r5.s.meta["session_id"])
        check("a voter list already there is left alone",
              os.path.exists(os.path.join(nominated, "eligible faculty.csv")))
        r5.build()
        r5.preflight()
        check("once the ballot has passed its check, next is the voters (not checking again)",
              r5.next_step()[0] == "load_voters", r5.next_step()[0])
        r5.load_voters(os.path.join(nominated, "eligible faculty.csv"))
        check("then opening the ballot", r5.next_step()[0] == "open", r5.next_step()[0])
        check("the voter list is kept with the vote",
              os.path.exists(r5.s.path("voters.csv")))
        r5.open_ballot()
        r5.invite(confirmed_by="yes")
        r5.check_sent()
        r5.close_ballot()
        r5.download()
        r5.count()
        out5 = r5.archive()
        check("the sealed record verifies", out5["verified"])
        check("the voter list is sealed with everything else",
              any(f["file"] == "voters.csv" for f in out5["manifest"]["files"]))
        inside = sorted(os.listdir(nominated))
        check("inputs and outputs sit together",
              {"voters.csv", "responses.csv", "result.html", "audit.jsonl",
               "manifest.json", "eligible faculty.csv"} <= set(inside),
              ", ".join(inside))
        try:
            VoteRun.start(None, "Again", NAMES, 25, ADMIN, "CID", "SECRET", "pdx1", url5,
                          folder=nominated)
            check("a folder that already holds a vote is refused", False, "it was allowed")
        except StepError as e:
            check("a folder that already holds a vote is refused", True, str(e)[:34] + "…")
        httpd5.shutdown()

        # ------------------------------------------------------- each tab's tasks
        print("\nEach tab's tasks: what is still to do, and where Next leads")
        import guide
        all_steps = {"create", "build", "preflight", "load_voters", "open", "invite",
                     "confirm_sent", "close", "download", "count"}
        st = guide.tab_status("start", False, False, set())
        check("with nothing done, the Start tab lists both its tasks",
              st["state"] == "todo" and st["todo"] == ["check", "new"] and st["next"] is None)
        st = guide.tab_status("start", True, False, {"create"})
        check("a vote opened without checking the connection still has that to do",
              st["todo"] == ["check"], f"{st['todo']}")
        st = guide.tab_status("start", True, True, {"create"})
        check("with both done, Start is complete and Next leads to Build",
              st["state"] == "done" and st["next"] == "build" and "complete" in st["text"])
        check("the other tabs wait for a vote",
              guide.tab_status("run", False, False, set())["state"] == "idle")
        st = guide.tab_status("build", True, True, {"create", "build"})
        check("Build is not complete until the ballot has passed its check",
              st["state"] == "todo" and st["todo"] == ["preflight"])
        check("then Next leads to Voters",
              guide.tab_status("build", True, True, {"create", "build", "preflight"})["next"]
              == "voters")
        check("Run needs the ballot opened, the invitations sent and checked, and the "
              "ballot closed",
              guide.tab_status("run", True, True, {"create", "build", "preflight",
                                                   "load_voters", "open"})["todo"]
              == ["invite", "checksent", "close"])
        check("a vote closed before the check existed does not ask for it",
              guide.button_state("checksent", True, True, {"invite", "close"}) == "done")
        check("after a clear result, Next skips the Revote tab",
              guide.tab_status("result", True, True, all_steps, {"tied": []}, "none")["next"]
              == "rec")
        tie = {"tied": [["Ana", "Ben"]]}
        check("after a tie, Next leads to the Revote tab",
              guide.tab_status("result", True, True, all_steps, tie, "start")["next"]
              == "revote")
        check("where starting the revote is the task",
              guide.tab_status("revote", True, True, all_steps, tie, "start")["todo"]
              == ["revote"] and guide.button_state("revote", True, True, all_steps, tie,
                                                   "start") == "todo")
        st = guide.tab_status("revote", True, True, all_steps, tie, "under_way")
        check("while the revote runs there is nothing to do on the tab but finish it",
              st["state"] == "idle" and "under way" in st["text"]
              and guide.button_state("revote", True, True, all_steps, tie, "under_way")
              == "done")
        st = guide.tab_status("revote", True, True, all_steps, tie, "chair")
        check("a revote that left them level makes the chair's decision the task",
              st["todo"] == ["chair"] and guide.TASK_NAME["chair"].startswith("Record the")
              and guide.button_state("chair", True, True, all_steps, tie, "chair") == "todo"
              and guide.tab_status("result", True, True, all_steps, tie, "chair")["next"]
              == "revote")
        st = guide.tab_status("revote", True, True, all_steps, tie, "done")
        check("once every tie is decided the tab is complete, and leads to the Record tab",
              st["state"] == "done" and st["next"] == "rec" and "final ranking" in st["text"]
              and guide.button_state("chair", True, True, all_steps, tie, "done") == "idle")
        st = guide.tab_status("revote", True, True, {"count"}, tie, "level")
        check("in the revote itself, a result still level points to the chair and leads on",
              "chair decides" in st["text"] and st["next"] == "rec"
              and guide.button_state("revote", True, True, {"count"}, tie, "level") == "idle")
        st = guide.tab_status("revote", True, True, all_steps,
                              {"tied": [["Ana", "Ben"]], "quorum_met": False}, "none")
        check("below quorum the tab says the ballot decided nothing, and offers no revote",
              "did not reach quorum" in st["text"] and st["next"] == "rec" and not st["todo"])
        check("with no tie the Revote tab says none is needed, and leads on",
              guide.tab_status("revote", True, True, all_steps, {"tied": []}, "none")["next"]
              == "rec")
        check("before any result the Revote tab has nothing to do",
              guide.tab_status("revote", True, True, {"create"})["state"] == "idle")
        check("the chair's decision has its place in the guide, on the Revote tab",
              guide.tab_for("chair") == "revote" and any(
                  s.points_to == "chair" for s in guide.BY_TAB["revote"].steps))
        st = guide.tab_status("rec", True, True, all_steps | {"archive"}, {"tied": []}, "none")
        check("a sealed record is the end: complete, with no Next",
              st["state"] == "done" and st["next"] is None and "finished" in st["text"])
        check("an optional button is never a task",
              guide.button_state("preview", True, True, set()) == "idle"
              and guide.button_state("revote", True, True, all_steps, {"tied": []}, "none")
              == "idle")

        # ---------------------------------------------- listing past votes
        print("\nFinding earlier votes")
        rows = votecontrol.list_sessions(os.path.join(tmp, "records"))
        check("every vote is listed", len(rows) >= 4, f"{len(rows)}")
        check("each shows where it got to", all(r_["state"] for r_ in rows))
        check("the newest is first", rows[0]["created"] >= rows[-1]["created"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\nThe ranking: one question per place")
    import csv as csv_mod
    import io as io_mod

    import tally as tally_mod
    from qualtrics import CARRY, NO_ONE, PLACE_RE, RANK_MARK, Qualtrics, ordinal
    cands = ["Ana Rivera", "Ben Osei", "Chen Wu"]
    qs = [Qualtrics.place_question(1, cands), Qualtrics.place_question(2, cands, "QID4"),
          Qualtrics.place_question(3, cands, "QID5")]
    check("a question for each place, ending Your 1st choice, Your 2nd choice, …",
          [PLACE_RE.search(q["QuestionText"]).group(1) for q in qs] == ["1", "2", "3"]
          and qs[1]["QuestionText"] == "Your 2nd choice")
    check("the first says how to rank, as the count expects it to begin",
          qs[0]["QuestionText"].startswith(RANK_MARK)
          and "only the candidates you have not yet ranked" in qs[0]["QuestionText"])
    check("and that a candidate left unranked counts below every candidate ranked",
          "A candidate you do not rank counts below every candidate you rank."
          in qs[0]["QuestionText"])
    with open(os.path.join(HERE, "practice", "export_1_clear_winner.csv"), newline="",
              encoding="utf-8") as fh:
        practice_head = list(csv_mod.reader(fh))[1]
    check("the practice exports carry the ranking's words as the ballot has them",
          qs[0]["QuestionText"] in practice_head,
          next((t for t in practice_head if t.startswith(RANK_MARK)), "no ranking question"))
    check("each takes one answer, and may be left empty",
          all(q["Validation"]["Settings"]["ForceResponse"] == "OFF"
              and q["QuestionType"] == "MC" and q["Selector"] == "SAVR" for q in qs))
    check("the 1st offers the candidates, then No one",
          [c["Display"] for c in qs[0]["Choices"].values()] == cands + [NO_ONE]
          and "DynamicChoices" not in qs[0])
    check("each later one offers only what the place before did not choose",
          [q["DynamicChoices"]["Locator"] for q in qs[1:]]
          == [CARRY.format("QID4"), CARRY.format("QID5")]
          and all(q["Choices"] == {} for q in qs[1:]))
    try:
        Qualtrics.place_question(2, cands)
        check("a later place without the place before it is refused", False)
    except ValueError:
        check("a later place without the place before it is refused", True)
    check("ordinals", [ordinal(k) for k in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23)]
          == ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd"])

    def export(ballots):
        """A download of these ballots: (yes, no, abstain per candidate; the place answers)."""
        buf = io_mod.StringIO()
        w = csv_mod.writer(buf)
        w.writerow(["Status"] + [f"OFFER{i}" for i in (1, 2, 3)] + [f"PLACE{k}" for k in (1, 2, 3)])
        w.writerow(["Response Type"]
                   + [f"Do you support extending an offer to {c}?" for c in cands]
                   + [q["QuestionText"] for q in qs])
        w.writerow(["{}"] * 7)
        for yes, places in ballots:
            w.writerow(["IP Address"] + yes + places)
        buf.seek(0)
        return tally_mod.read_qualtrics(buf, quiet=True)
    names, rows = export([
        (["Yes", "Yes", "No"], ["Ben Osei", "Ana Rivera", "Chen Wu"]),     # a full ranking
        (["Yes", "No", "Abstain"], ["Chen Wu", "", ""]),                   # a first choice only
        (["Yes", "Yes", "Yes"], [NO_ONE, "Ana Rivera", ""]),               # a gap, then one
        (["No", "Yes", "Yes"], ["", "", ""]),                              # no ranking
        (["Yes", "Yes", "Yes"], ["Ana Rivera", "Ben Osei", "Ana Rivera"]),  # Ana twice
    ])
    check("the download is read: three candidates, five ballots",
          names == cands and len(rows) == 5, f"{names}, {len(rows)}")
    check("a full ranking gives each candidate its place",
          [rows[0][f"rank_{c}"] for c in cands] == ["2", "1", "3"], str(rows[0]))
    check("a first choice alone ranks one candidate",
          [rows[1][f"rank_{c}"] for c in cands] == ["", "", "1"])
    check("No one and blank both leave a place empty; a later place still counts",
          [rows[2][f"rank_{c}"] for c in cands] == ["2", "", ""])
    check("a ballot with no ranking ranks nobody",
          not any(rows[3][f"rank_{c}"] for c in cands))
    a5 = tally_mod.analyze(names, rows)
    check("a ranking naming a candidate in two places is not used, but its offer votes are",
          a5["spoiled"] == 1 and a5["yes"]["Ana Rivera"] == 4, f"spoiled {a5['spoiled']}")
    p = a5["pairwise"]
    check("ranked above unranked, as before: Ana over Ben once, Ben over Ana once",
          p[("Ana Rivera", "Ben Osei")] == 1 and p[("Ben Osei", "Ana Rivera")] == 1,
          f"{p[('Ana Rivera', 'Ben Osei')]} / {p[('Ben Osei', 'Ana Rivera')]}")
    try:
        export([(["Yes", "1", "No"], ["", "", ""])])
        check("an answer that is not Yes, No or Abstain stops the count", False, "it counted")
    except tally_mod.CountError as e:
        check("an answer that is not Yes, No or Abstain stops the count: it is not taken "
              "for an abstention", "Ben Osei" in str(e) and "'1'" in str(e), str(e)[:70])
    check("a blank answer is still an abstention (ballots from before answers were required)",
          export([(["Yes", "", "No"], ["", "", ""])])[1][0]["yes_Ben Osei"] == "")

    def counted(name):
        with open(os.path.join(HERE, "practice", name), encoding="utf-8-sig") as fh:
            return tally_mod.analyze(*tally_mod.read_qualtrics(fh, quiet=True))
    old = counted("export_1_clear_winner_rank_order.csv")
    new = counted("export_1_clear_winner.csv")
    check("a download of the older ballot (one Rank Order question) is still counted, alike",
          all(old[k] == new[k] for k in ("order", "yes", "no", "pairwise", "spoiled")),
          " > ".join(old["order"]))

    print("\nThe Qualtrics keys, kept in the system's store")
    import keystore
    mem = keystore.use_memory()                     # never the computer's real Keychain
    check("nothing kept, nothing loaded", keystore.load() is None)
    keystore.save(" CID ", " SECRET ")
    check("kept keys load back, trimmed", keystore.load() == ("CID", "SECRET"))
    check("they are one entry, under the program's own name",
          list(mem.items) == [(keystore.SERVICE, keystore.ACCOUNT)])
    try:
        keystore.save("CID", "")
        check("a key without its secret is refused", False, "kept")
    except keystore.KeystoreError:
        check("a key without its secret is refused", keystore.load() == ("CID", "SECRET"))
    check("Forget removes them", keystore.forget() and keystore.load() is None)
    check("forgetting again is harmless", keystore.forget() is False)
    mem.items[(keystore.SERVICE, keystore.ACCOUNT)] = "not keys"
    try:
        keystore.load()
        check("something else kept there is reported, not used", False, "loaded")
    except keystore.KeystoreError as e:
        check("something else kept there is reported, not used", "not a pair" in str(e))

    class Refusing(keystore._Memory):           # a store whose errors quote what it was given
        def set_password(self, service, account, value):
            raise RuntimeError(f"refused {value}")
    keystore._memory = Refusing()
    try:
        keystore.save("CID", "SECRET")
        check("a store's refusal is reported without the keys", False, "kept")
    except keystore.KeystoreError as e:
        check("a store's refusal is reported without the keys",
              "SECRET" not in str(e) and "CID" not in str(e), str(e))

    print("\nSaying why, when the Mac is about to ask for the login password")

    class Guarded(keystore._Memory):
        """A store that asks its user before it opens or removes what another program kept,
        as a Mac's Keychain does, and that can be forbidden to ask."""

        def __init__(self):
            super().__init__()
            self.trusted, self.asked, self.quiet = True, 0, False

        def quietly(self, read):
            self.quiet = True
            try:
                return read()
            finally:
                self.quiet = False

        def _ask(self, service, account):
            if (service, account) in self.items and not self.trusted:
                if self.quiet:
                    raise keystore.WouldAsk
                self.asked += 1                  # the system's own dialog

        def get_password(self, service, account):
            self._ask(service, account)
            return super().get_password(service, account)

        def delete_password(self, service, account):
            self._ask(service, account)
            super().delete_password(service, account)

    g = keystore._memory = Guarded()
    check("with nothing kept, the system is not about to ask", keystore.will_ask() is False)
    keystore.save("CID", "SECRET")
    check("nor about keys this copy of the program kept",
          keystore.will_ask() is False and g.asked == 0)
    g.trusted = False                            # as another copy of the program finds them
    check("about keys another copy kept, it is", keystore.will_ask() is True)
    check("and finding that out raised no dialog", g.asked == 0)
    check("reading them then does, once",
          keystore.load() == ("CID", "SECRET") and g.asked == 1, str(g.asked))
    said = {d: keystore.why_asked("Faculty Vote", d)
            for d in ("read", "again", "replace", "remove")}
    check("what is said first names the program, the store, the login password and what "
          "each button does",
          all(w in said["read"] for w in ("Faculty Vote is about to read", keystore.where(),
                                          "login password", "Always Allow", "Allow lets",
                                          "Deny stops")), said["read"][:70])
    check("it says the system may ask more than once, and that every request is for the "
          "one step",
          all("more than once in a row" in s and "this one step" in s for s in said.values()))
    check("each time the system asks has its own words",
          len(set(said.values())) == 4 and "again" in said["again"]
          and "in place of" in said["replace"] and "remove" in said["remove"])
    check("none of them carries a key",
          not any("CID" in s or "SECRET" in s for s in said.values()))
    g.asked = 0
    check("Forget looks without a dialog and then removes: the system asks once, not twice",
          keystore.forget() is True and g.asked == 1 and not g.items, str(g.asked))
    check("forgetting again asks nothing", keystore.forget() is False and g.asked == 1)
    keystore._memory = keystore._Memory()        # a store that cannot be told not to ask
    keystore.save("CID", "SECRET")
    check("where the system never asks, or cannot be told not to, nothing is said first",
          keystore.will_ask() is False and keystore.load() == ("CID", "SECRET"))
    check("and there the self-test has nothing to try", keystore.can_look_quietly() is None)
    keystore._memory = Guarded()
    check("a store that can be told not to ask passes the self-test's look, with nothing "
          "kept touched", keystore.can_look_quietly() is True and not keystore._memory.items)
    if sys.platform == "darwin":                 # the Mac's own switch; no item is touched
        def refused():
            try:
                raise OSError(-25293, "Security Auth Failure")
            except OSError as inner:
                raise ValueError("Can't get password from keychain") from inner

        def broken():
            raise ValueError("something else")
        try:
            keystore._mac_quietly(refused)
            check("the Keychain's refusal, when it may not ask, is read as 'it would ask'",
                  False, "returned")
        except keystore.WouldAsk:
            check("the Keychain's refusal, when it may not ask, is read as 'it would ask'",
                  True)
        try:
            keystore._mac_quietly(broken)
            check("any other failure stays what it was", False, "returned")
        except ValueError:
            check("any other failure stays what it was", True)
        check("and what was read is handed back", keystore._mac_quietly(lambda: "x") == "x")
        keystore._memory = None                  # the Mac's own Keychain; no item is touched
        check("this Mac's Keychain can be forbidden to ask, and allowed again",
              keystore.can_look_quietly() is True)

    keystore._memory = None
    check("this computer has a store the program can use",
          keystore.available() or sys.platform not in ("darwin", "win32"),
          keystore.backend_name())

    print("\nWindows: every text file names its encoding")
    bad = unnamed_encodings()
    check("no open(), read_text, write_text or text-mode subprocess without an encoding",
          not bad, ", ".join(bad[:8]) + (" …" if len(bad) > 8 else ""))

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
