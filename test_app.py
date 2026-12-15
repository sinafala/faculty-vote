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
import session as session_mod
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


def run_vote(tmp, export, title, mode="good", operator=ADMIN, eligible=25):
    """Everything the operator would click, in order."""
    url, httpd = fake_qualtrics.serve(0, mode, os.path.join(HERE, "practice", export))
    root = os.path.join(tmp, "records")
    r = VoteRun.start(root, title, NAMES, eligible, operator, "CID", "SECRET", "pdx1", url)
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
                if "offer to Ana Rivera" in t:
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
        check("once the revote has started, next is to seal the parent",
              r2.next_step()[0] == "archive", r2.next_step()[0])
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
        out2 = r2.archive()
        check("parent and both revotes (one abandoned) verify together",
              out2["verified"] and out2["sessions"] == 3,
              f"{out2['sessions']} session(s)")
        httpd2.shutdown()

        # ------------------------------------- a revote still tied goes to the chair
        print("\nOne revote, then the chair: a revote that is still tied")
        import csv
        with open(os.path.join(HERE, "practice", "export_4_revote_two_candidates.csv"),
                  newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        head, ballots = rows[:3], rows[3:]
        ballots = ballots[:len(ballots) // 2 * 2]
        cols = head[0]
        for i, b in enumerate(ballots):          # every Yes; half rank each first
            b[cols.index("OFFER1")] = b[cols.index("OFFER2")] = "Yes"
            first, second = (("Ana Rivera", "Ben Osei") if i % 2 else ("Ben Osei", "Ana Rivera"))
            b[cols.index("PLACE1")], b[cols.index("PLACE2")] = first, second
        still_tied = os.path.join(tmp, "export_revote_still_tied.csv")
        with open(still_tied, "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(head + ballots)
        r7, httpd7 = run_vote(tmp, "export_3_tie_revote_needed.csv", "Tied twice")
        c7 = r7.start_revote()
        fake_qualtrics.EXPORT_CSV = still_tied
        c7.build()
        c7.preflight()
        c7.load_voters(voters_csv(os.path.join(tmp, "voters7.csv")))
        c7.open_ballot()
        c7.invite(confirmed_by="yes")
        c7.check_sent()
        c7.close_ballot()
        c7.download()
        c7.count()
        st7 = c7.s.meta["result"]["status"]
        check("the revote's result says it is still tied, and the chair decides",
              st7.startswith("STILL TIED AFTER THE REVOTE") and "the chair decides" in st7
              and "REVOTE REQUIRED" not in st7, st7[:70])
        with open(c7.s.path("result.txt"), encoding="utf-8") as fh:
            check("so does its written result", "the chair decides" in fh.read())
        ok7, why7 = c7.can("revote")
        check("a revote cannot have a revote of its own", not ok7 and "chair" in why7, why7[:60])
        check("nothing calls for one, and next is to seal it",
              not c7.needs_revote() and c7.next_step()[0] == "archive", c7.next_step()[0])
        out7 = c7.archive()
        check("it seals and verifies, recounted with the same wording", out7["verified"],
              out7["failures"])
        out7b = r7.archive()
        check("then the first vote seals, and both verify", out7b["verified"]
              and out7b["sessions"] == 2, out7b["failures"])
        import guide as guide_mod
        check("the Revote tab, for the revote, says the chair decides and points on",
              "chair decides" in guide_mod.tab_status("revote", True, True, {"count"},
                                                      c7.s.meta["result"],
                                                      is_revote=True)["text"]
              and guide_mod.button_state("revote", True, True, {"count"}, c7.s.meta["result"],
                                         is_revote=True) == "idle")
        httpd7.shutdown()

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
              guide.tab_status("result", True, True, all_steps, {"tied": []})["next"] == "rec")
        tie = {"tied": [["Ana", "Ben"]]}
        check("after a tie, Next leads to the Revote tab",
              guide.tab_status("result", True, True, all_steps, tie)["next"] == "revote")
        check("where starting the revote is the task",
              guide.tab_status("revote", True, True, all_steps, tie)["todo"] == ["revote"])
        check("and is done once it has started",
              guide.tab_status("revote", True, True, all_steps, tie, ["revote-1"])["state"]
              == "done")
        check("with no tie the Revote tab says none is needed, and leads on",
              guide.tab_status("revote", True, True, all_steps, {"tied": []})["next"] == "rec")
        check("before any result the Revote tab has nothing to do",
              guide.tab_status("revote", True, True, {"create"})["state"] == "idle")
        st = guide.tab_status("rec", True, True, all_steps | {"archive"}, {"tied": []})
        check("a sealed record is the end: complete, with no Next",
              st["state"] == "done" and st["next"] is None and "finished" in st["text"])
        check("an optional button is never a task",
              guide.button_state("preview", True, True, set()) == "idle"
              and guide.button_state("revote", True, True, all_steps, {"tied": []}) == "idle")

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
