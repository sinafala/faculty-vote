#!/usr/bin/env python3
"""
fake_qualtrics.py — a stand-in Qualtrics for testing, over real HTTP.

It speaks only the routes qualtrics.py uses, and it stores what it is given, so a survey
built by the app really is read back by preflight. Running against this exercises the actual
HTTP code — tokens, headers, error handling, retries — without touching the live account.

    python3 fake_qualtrics.py 8099 good  practice/export_1_clear_winner.csv

Modes:
    good        everything works
    noprivs     the contact-list call fails the way the real one did before it was fixed
    slowindex   the export 404s twice first, as the real one does on a new survey
    badsecret   the token endpoint rejects the client
    mailslow    a mailing reports nothing sent at the first look, everything at the next
    bounce      a mailing reports one invitation bounced
    nopages     Update Block is refused, so a ballot cannot be laid out in pages
    lostreply   the first request to send the invitations is taken, but its answer is lost
    dropped     the first request to send the invitations never arrives
    lagexport   the first export lacks the last ballot, as a lagging export would
    noright     a survey cannot be deleted: 403, as the real one told an account without
                the scope (7 December 2026). The survey stays, and is still shown and listed
"""
import io
import json
import re
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

MODE = "good"
EXPORT_CSV = None
STATE = {}


def reset():
    STATE.clear()
    STATE.update({"surveys": {}, "lists": {}, "contacts": {}, "messages": {},
                  "distributions": {}, "collabs": [], "export_hits": 0, "n": 0,
                  "mailed": {}, "lost": 0, "export_files": 0})


#: Qualtrics blocks an email identical to one it sent the same address within this many
#: seconds, even from another mailing (its Email Distribution Management page; Sam's test,
#: 14 December 2026: a second vote to the same three people was "3 blocked").
DUPLICATE_WINDOW = 12 * 3600


reset()


def nid(prefix):
    STATE["n"] += 1
    return f"{prefix}_{STATE['n']:04d}abcdefgh"


def forbidden():
    """What Qualtrics answers when asked to show a survey definition that is not there: seen
    live on 15 December 2026, for a survey deleted a second before. It gives an account
    without the right the same answer (7 December), so the answer does not say which."""
    return 403, err("QMST_2.1", "The operation is forbidden.", "403 - Forbidden")


def not_found(code, message="The requested resource was not found."):
    """What Qualtrics answers to the other requests about something already deleted, each
    with the code and the words seen live on 15 December 2026 (the second dry run):
    GET /surveys/{id}, GSI_12; a second DELETE of a survey, QMST_2.2; GET and DELETE of a
    contact list, GET_MAILING_LIST_NOT_FOUND and DELETE_MAILING_LIST_NOT_FOUND."""
    return 404, err(code, message, "404 - Not Found")


def err(code, message, status="401 - Unauthorized"):
    return {"meta": {"error": {"errorCode": code, "errorMessage": message},
                     "httpStatus": status, "requestId": nid("req")}}


#: The real service's rule for a Rank Order question, as it answered 3.0.1 (7 December 2026):
#: these selectors only, and no Answers. 3.0.1 sent "SAVR" with Answers; this stand-in
#: accepted it, and so the offline tests could not see what Qualtrics refused.
RANK_SELECTORS = ("DND", "RB", "HR", "VR", "SB")


#: The Status the stand-in gives ballots recorded through the API. Live, Qualtrics counts them
#: as "generated", not as respondents' ballots; which Status its export shows for them has not
#: been seen yet (tools/live_dry_run.py reports it). "Imported" is the stand-in's guess.
API_STATUS = "Imported"


#: The service account's user id, which is also its library's id.
USER_ID = "UR_fake000000000"

#: Carry forward, as Qualtrics' own survey files define it: a question whose DynamicChoices
#: Locator is q://<source>/ChoiceGroup/<kind> takes its choices from the source question.
CARRY_RE = re.compile(r"^q://(QID\d+)/ChoiceGroup/(SelectedChoices|UnselectedChoices|"
                      r"DisplayedChoices|NotDisplayedChoices|AllChoices)$")


def offered(s, qid, values):
    """What the voting page shows at question qid of survey s, given the answers on the pages
    before (values: question id -> the choice number chosen there), as (number, label) pairs.
    A carried choice keeps its source's number, with an "x" in front; an answer to it is
    recorded as the source's number. Only "Unselected Choices" is modelled: the choices the
    source showed, less the one chosen there."""
    q = s["questions"][qid]
    dc = q.get("DynamicChoices")
    if not dc:
        return [(cid, q["Choices"][cid]["Display"]) for cid in q.get("ChoiceOrder") or []]
    src, kind = CARRY_RE.match(dc["Locator"]).groups()
    if kind != "UnselectedChoices":
        raise NotImplementedError(kind)
    chosen = str(values.get(src, "")).lstrip("x")
    return [("x" + cid, label) for cid, label in offered(s, src, values)
            if cid.lstrip("x") != chosen]


def label(s, qid, value):
    """The export's label for an answer: a carried choice's is its source's."""
    q = s["questions"][qid]
    while q.get("DynamicChoices"):
        q = s["questions"][CARRY_RE.match(q["DynamicChoices"]["Locator"]).group(1)]
    return q["Choices"][str(value).lstrip("x")]["Display"]


def export_from(s):
    """The CSV export Qualtrics gives (labels, three header rows) for ballots recorded through
    the API: a column per multiple-choice question, holding the label chosen (Yes/No/Abstain
    for an offer, a candidate or No one for a place in the ranking, a carried choice's label
    being its source's; blank if unanswered); and
    for an older Rank Order question one per candidate (the rank, blank when unranked),
    headed '<question> - <candidate>'."""
    import csv
    cols, text, ids = [], [], []
    for qid, q in s["questions"].items():
        if q.get("QuestionType") == "RO":
            for cid in q.get("ChoiceOrder", []):
                cols.append((qid, cid))
                text.append(f"{q['QuestionText']} - {q['Choices'][cid]['Display']}")
                ids.append(f"{qid}_{cid}")
        else:
            cols.append((qid, None))
            text.append(q["QuestionText"])
            ids.append(qid)
    fixed = ["StartDate", "EndDate", "Status", "Progress", "Duration (in seconds)",
             "Finished", "RecordedDate", "ResponseId"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(fixed + ids)
    w.writerow(fixed + text)
    w.writerow([json.dumps({"ImportId": f.lower()}) for f in fixed]
               + [json.dumps({"ImportId": i}) for i in ids])
    for n, v in enumerate(s["responses"], start=1):
        row = ["2026-12-08 09:00:00", "2026-12-08 09:01:00", API_STATUS, "100", "60", "True",
               "2026-12-08 09:01:00", f"R_fake{n:04d}"]
        for qid, cid in cols:
            q = s["questions"][qid]
            if cid is None:
                choice = v.get(qid)
                row.append(label(s, qid, choice) if choice else "")
            else:
                rank = v.get(f"{qid}_{cid}")
                row.append(str(rank) if rank else "")
        w.writerow(row)
    return out.getvalue()


def question_problems(q, survey=None):
    """The validation errors Qualtrics would give for a question definition ([] if none)."""
    out = []
    dc = q.get("DynamicChoices")
    if dc is not None:
        m = CARRY_RE.match(str(dc.get("Locator", "")))
        if not m or dc.get("DynamicType") != "ChoiceGroup" or dc.get("Type") != "Dynamic":
            out.append({"Element": "Question.MC", "Field": "DynamicChoices",
                        "Value": dc, "Description": "Invalid DynamicChoices"})
        elif survey is not None and m.group(1) not in survey["questions"]:
            out.append({"Element": "Question.MC", "Field": "DynamicChoices",
                        "Value": dc, "Description": f"No question {m.group(1)}"})
    if q.get("QuestionType") == "RO":
        if q.get("Selector") not in RANK_SELECTORS:
            out.append({"Element": "Question.RO", "Field": "Selector", "Value": q.get("Selector"),
                        "Description": "Selector must be one of the following: "
                                       + ", ".join(f'"{s}"' for s in RANK_SELECTORS)})
        for extra in ("Answers", "AnswerOrder"):
            if extra in q:
                out.append({"Element": "Question.RO", "Field": extra,
                            "Description": f"Additional property {extra} is not allowed"})
    return out


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _hang_up(self):
        """End the connection without an answer, as a lost reply looks to the program."""
        import socket
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        if self.headers.get("Content-Type", "").startswith("application/json"):
            return json.loads(raw)
        # form-encoded, which is only the token request
        return dict(p.split("=", 1) for p in raw.decode().split("&") if "=" in p)

    def _authed(self):
        if MODE == "badtoken":
            return False
        return (self.headers.get("Authorization") or "").startswith("Bearer ")

    # ------------------------------------------------------------------ routes
    def do_POST(self):
        p, body = self.path.split("?")[0], self._body()

        if p == "/oauth2/token":
            if MODE == "badsecret":
                return self._send(400, {"error": "invalid_client",
                                        "error_description": "Client authentication failed"})
            return self._send(200, {"access_token": "FAKE-TOKEN", "token_type": "bearer",
                                    "expires_in": 3600, "scope": "read:surveys write:surveys"})

        if not self._authed():
            return self._send(401, err("AUTH_1", "Unauthorized"))

        if p == "/API/v3/survey-definitions":
            sid, bid = nid("SV"), nid("BL")
            STATE["surveys"][sid] = {"name": body.get("SurveyName"), "questions": {},
                                     "blocks": {bid: {"Type": "Default",
                                                      "Description": "Default Question Block",
                                                      "ID": bid, "BlockElements": []}},
                                     "trash": nid("BL"),
                                     "options": {"SurveyProtection": "PublicSurvey",
                                                 "BallotBoxStuffingPrevention": "false",
                                                 "AnonymizeResponse": "No", "NoIndex": "Yes",
                                                 "SaveAndContinue": "true"},
                                     "active": False, "finished": 0, "test": 0}
            return self._send(200, {"result": {"SurveyID": sid, "DefaultBlockID": bid}})

        m = re.match(r"^/API/v3/survey-definitions/([^/]+)/questions$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            block = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(
                "blockId", [""])[0]
            problems = question_problems(body, s)
            if block not in s["blocks"]:
                problems.append({"Element": "Question", "Field": "blockId", "Value": block,
                                 "Description": "No such block"})
            if problems:                              # as the real service answers (QMST_1)
                return self._send(400, {"meta": {"httpStatus": "400 - Bad Request", "error": {
                    "errorCode": "QMST_1", "errorMessage": "The request was invalid.",
                    "validationErrors": problems}}})
            qid = f"QID{len(s['questions']) + 1}"
            s["questions"][qid] = body
            s["blocks"][block]["BlockElements"].append({"Type": "Question", "QuestionID": qid})
            return self._send(200, {"result": {"QuestionID": qid}})

        m = re.match(r"^/API/v3/surveys/([^/]+)/responses$", p)
        if m:                                     # a ballot recorded through the API
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            if not s["active"]:
                return self._send(400, err("QVAL_1", "The survey is not active",
                                           "400 - Bad Request"))
            s.setdefault("responses", []).append(dict(body.get("values") or {}))
            s["test"] += 1                        # Qualtrics counts these as "generated"
            return self._send(200, {"result": {"responseId": nid("R")}})

        m = re.match(r"^/API/v3/surveys/([^/]+)/export-responses$", p)
        if m:
            STATE["export_hits"] += 1
            if MODE == "slowindex" and STATE["export_hits"] <= 2:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            return self._send(200, {"result": {"progressId": nid("ES")}})

        m = re.match(r"^/API/v3/directories/([^/]+)/mailinglists$", p)
        if m:
            if MODE == "noprivs":
                return self._send(401, err(
                    "FORBIDDEN_PRIVILEGE_ERROR",
                    "User does not have one or more required privilege(s)"
                    "([AccessXMDirectory, ManageMailingLists])."))
            lid = nid("CG")
            STATE["lists"][lid] = {"name": body.get("name"), "directory": m.group(1)}
            STATE["contacts"][lid] = []
            return self._send(200, {"result": {"id": lid}})

        m = re.match(r"^/API/v3/directories/([^/]+)/mailinglists/([^/]+)/contacts$", p)
        if m:
            STATE["contacts"].setdefault(m.group(2), []).append(body)
            return self._send(200, {"result": {"id": nid("CID"),
                                               "contactLookupId": nid("CGC")}})

        m = re.match(r"^/API/v3/libraries/([^/]+)/messages$", p)
        if m:
            mid = nid("MS")
            STATE["messages"][mid] = body
            return self._send(200, {"result": {"id": mid}})

        if p == "/API/v3/distributions":
            # "dropped": the first request to send never reaches Qualtrics (nothing is
            # mailed, and no answer comes). "lostreply": the first is taken and mailed, but
            # its answer is lost. Either way the program is left not knowing.
            if MODE == "dropped" and not STATE["lost"]:
                STATE["lost"] += 1
                return self._hang_up()
            did = nid("EMD")
            # Sent or blocked, contact by contact, as Qualtrics decides when it mails: an
            # identical message to the same address within 12 hours is blocked.
            text = (STATE["messages"].get(body.get("message", {}).get("messageId"), {})
                    .get("messages", {}).get("en", ""))
            sent = blocked = 0
            now = time.time()
            for c in STATE["contacts"].get(body.get("recipients", {}).get("mailingListId"), []):
                key = ((c.get("email") or "").lower(), text)
                if now - STATE["mailed"].get(key, -DUPLICATE_WINDOW) < DUPLICATE_WINDOW:
                    blocked += 1
                else:
                    sent += 1
                    STATE["mailed"][key] = now
            STATE["distributions"][did] = {**body, "checks": 0, "sent": sent,
                                           "blocked": blocked}
            if MODE == "lostreply" and not STATE["lost"]:
                STATE["lost"] += 1
                return self._hang_up()
            return self._send(200, {"result": {"id": did}})

        m = re.match(r"^/API/v3/surveys/([^/]+)/permissions/collaborations$", p)
        if m:
            STATE["collabs"].append({"survey": m.group(1), **body})
            return self._send(200, {"meta": {"httpStatus": "200 - OK"}})

        return self._send(404, err("RTE_1", f"No such route {p}", "404 - Not Found"))

    def do_GET(self):
        p = self.path.split("?")[0]
        if not self._authed():
            return self._send(401, err("AUTH_1", "Unauthorized"))

        if p == "/API/v3/whoami":
            return self._send(200, {"result": {
                "userId": USER_ID, "brandId": "osu", "datacenter": "pdx1",
                "email": "ASC-SOC-Qualtrics@osu.edu",
                "userName": "asc-soc-qualtrics@osu.edu#osu"}})

        if p == "/API/v3/surveys":                # every survey the account holds
            return self._send(200, {"result": {"nextPage": None, "elements": [
                {"id": sid, "name": s["name"], "isActive": s["active"],
                 "lastModified": "2026-12-08T00:00:00Z"}
                for sid, s in STATE["surveys"].items()]}})

        if p == "/API/v3/distributions":          # List Distributions: a survey's mailings
            sid = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(
                "surveyId", [""])[0]
            if not sid:
                return self._send(400, err("RTE_2", "surveyId is required", "400 - Bad Request"))
            return self._send(200, {"result": {"nextPage": None, "elements": [
                {"id": did, "requestType": "Invite", "requestStatus": "Done",
                 "sendDate": d.get("sendDate"), "recipients": d.get("recipients"),
                 "surveyLink": d.get("surveyLink")}
                for did, d in STATE["distributions"].items()
                if d["surveyLink"]["surveyId"] == sid]}})

        m = re.match(r"^/API/v3/distributions/([^/]+)$", p)
        if m:                                     # a mailing's totals (never who got what)
            d = STATE["distributions"].get(m.group(1))
            if d is None:
                return self._send(404, err("RTE_1", "No such distribution", "404 - Not Found"))
            sid = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(
                "surveyId", [""])[0]
            if sid != d["surveyLink"]["surveyId"]:  # Qualtrics needs the survey to find it
                return self._send(400, err("RTE_2", "surveyId is required", "400 - Bad Request"))
            d["checks"] += 1
            stats = {"sent": d["sent"], "failed": 0, "started": 0, "bounced": 0, "opened": 0,
                     "skipped": 0, "finished": 0, "complaints": 0, "blocked": d["blocked"]}
            if MODE == "mailslow" and d["checks"] == 1:   # still sending, at the first look
                stats["sent"] = 0
            if MODE == "bounce":                  # one address bounced
                stats["bounced"] = 1
            return self._send(200, {"result": {"id": m.group(1), "requestType": "Invite",
                                               "requestStatus": "Done", "stats": stats}})

        m = re.match(r"^/API/v3/directories/([^/]+)/mailinglists$", p)
        if m:                                     # every contact list in the directory
            return self._send(200, {"result": {"nextPage": None, "elements": [
                {"mailingListId": lid, "name": v["name"]}
                for lid, v in STATE["lists"].items() if v["directory"] == m.group(1)]}})

        m = re.match(r"^/API/v3/directories/([^/]+)/mailinglists/([^/]+)$", p)
        if m:                                     # one contact list
            v = STATE["lists"].get(m.group(2))
            if v is None or v["directory"] != m.group(1):
                return self._send(*not_found("GET_MAILING_LIST_NOT_FOUND"))
            return self._send(200, {"result": {"mailingListId": m.group(2),
                                               "name": v["name"]}})

        if p == "/API/v3/directories":
            return self._send(200, {"result": {"elements": [
                {"directoryId": "POOL_other", "isDefault": False, "name": "Something else"},
                {"directoryId": "POOL_default", "isDefault": True,
                 "name": "Default OSU's Directory"}]}})

        m = re.match(r"^/API/v3/survey-definitions/([^/]+)/options$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            return self._send(200, {"result": dict(s["options"])})

        m = re.match(r"^/API/v3/survey-definitions/([^/]+)$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(*forbidden())
            # As the live service gives it (the dry run's record, 7 December 2026): the
            # blocks, with an empty Trash block, and the survey flow.
            blocks = json.loads(json.dumps(s["blocks"]))
            blocks[s["trash"]] = {"Type": "Trash", "Description": "Trash / Unused Questions",
                                  "ID": s["trash"]}
            flow = [{"ID": b, "Type": "Block", "FlowID": f"FL_{i + 2}"}
                    for i, b in enumerate(s["blocks"])]
            return self._send(200, {"result": {"SurveyName": s["name"],
                                               "Questions": s["questions"],
                                               "Blocks": blocks,
                                               "SurveyFlow": {"Flow": flow, "FlowID": "FL_1",
                                                              "Type": "Root"},
                                               "SurveyOptions": dict(s["options"])}})

        m = re.match(r"^/API/v3/surveys/([^/]+)/export-responses/([^/]+)/file$", p)
        if m:
            buf = io.BytesIO()
            s = STATE["surveys"].get(m.group(1)) or {}
            if s.get("responses"):                # ballots recorded through the API
                data = export_from(s).encode("utf-8")
            else:                                 # otherwise the practice file given
                with open(EXPORT_CSV, "rb") as fh:
                    data = fh.read()
            STATE["export_files"] += 1
            if MODE == "lagexport" and STATE["export_files"] == 1:
                # Qualtrics' export running behind: the first one lacks the last ballot.
                data = b"\n".join(data.rstrip(b"\r\n").split(b"\n")[:-1]) + b"\n"
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("responses.csv", data)
            blob = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)
            return

        m = re.match(r"^/API/v3/surveys/([^/]+)/export-responses/([^/]+)$", p)
        if m:
            return self._send(200, {"result": {"status": "complete", "fileId": nid("FILE"),
                                               "percentComplete": 100}})

        m = re.match(r"^/API/v3/surveys/([^/]+)$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(*not_found("GSI_12", "Survey not found."))
            return self._send(200, {"result": {
                "name": s["name"], "isActive": s["active"],
                "responseCounts": {"auditable": s["finished"],
                                   "generated": s["test"], "deleted": 0}}})

        return self._send(404, err("RTE_1", f"No such route {p}", "404 - Not Found"))

    def do_PUT(self):
        p, body = self.path.split("?")[0], self._body()
        if not self._authed():
            return self._send(401, err("AUTH_1", "Unauthorized"))

        m = re.match(r"^/API/v3/survey-definitions/([^/]+)/options$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            s["options"].update(body)
            return self._send(200, {"meta": {"httpStatus": "200 - OK"}})

        m = re.match(r"^/API/v3/survey-definitions/([^/]+)/blocks/([^/]+)$", p)
        if m:                                     # Update Block: how pages are laid out
            s = STATE["surveys"].get(m.group(1))
            if s is None or m.group(2) not in s["blocks"]:
                return self._send(404, err("RTE_3", "Not found", "404 - Not Found"))
            els = body.get("BlockElements")
            # The live service refuses it without the owner's library id, and says only
            # this (Qualtrics Community, "Insert page break using Qualtrics Survey API").
            good = (MODE != "nopages" and body.get("LibraryID") == USER_ID
                    and body.get("ID") == m.group(2) and body.get("Type")
                    and isinstance(els, list)
                    and all(e.get("Type") == "Page Break"
                            or (e.get("Type") == "Question"
                                and e.get("QuestionID") in s["questions"]) for e in els))
            if not good:
                return self._send(400, err("QMST_1", "Invalid request. Missing or invalid "
                                           "parameter BlockElements.", "400 - Bad Request"))
            s["blocks"][m.group(2)]["BlockElements"] = [dict(e) for e in els]
            return self._send(200, {"meta": {"httpStatus": "200 - OK"}})

        m = re.match(r"^/API/v3/surveys/([^/]+)$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            if "isActive" in body:
                s["active"] = bool(body["isActive"])
            return self._send(200, {"meta": {"httpStatus": "200 - OK"}})

        return self._send(404, err("RTE_1", f"No such route {p}", "404 - Not Found"))

    def do_DELETE(self):
        p = self.path.split("?")[0]
        if not self._authed():
            return self._send(401, err("AUTH_1", "Unauthorized"))
        if MODE == "nodelete":                    # Qualtrics failing to delete
            return self._send(500, err("SRA_4", "Internal server error. Please contact "
                                       "Qualtrics support.", "500 - Internal Server Error"))
        m = re.match(r"^/API/v3/survey-definitions/([^/]+)$", p)
        if m:
            if m.group(1) not in STATE["surveys"]:
                return self._send(*not_found("QMST_2.2",
                                             "The requested resource could not be found"))
            if MODE == "noright":
                return self._send(*forbidden())
            del STATE["surveys"][m.group(1)]
            return self._send(200, {"result": {"DeletedDate": "now"}})
        m = re.match(r"^/API/v3/directories/([^/]+)/mailinglists/([^/]+)$", p)
        if m:
            if STATE["lists"].pop(m.group(2), None) is None:
                return self._send(*not_found("DELETE_MAILING_LIST_NOT_FOUND"))
            return self._send(200, {"meta": {"httpStatus": "200 - OK"}})
        return self._send(404, err("RTE_1", f"No such route {p}", "404 - Not Found"))


def serve(port=0, mode="good", export_csv=None):
    """Start the stand-in on a background thread. Returns (base_url, httpd)."""
    global MODE, EXPORT_CSV
    MODE, EXPORT_CSV = mode, export_csv
    reset()
    httpd = HTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{httpd.server_address[1]}", httpd


if __name__ == "__main__":
    import textout
    textout.utf8()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    mode = sys.argv[2] if len(sys.argv) > 2 else "good"
    csv_path = sys.argv[3] if len(sys.argv) > 3 else "practice/export_1_clear_winner.csv"
    url, httpd = serve(port, mode, csv_path)
    print(f"fake Qualtrics on {url}  mode={mode}  export={csv_path}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        httpd.shutdown()
