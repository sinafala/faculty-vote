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
"""
import io
import json
import re
import sys
import threading
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

MODE = "good"
EXPORT_CSV = None
STATE = {}


def reset():
    STATE.clear()
    STATE.update({"surveys": {}, "lists": {}, "contacts": {}, "messages": {},
                  "distributions": {}, "collabs": [], "export_hits": 0, "n": 0})


reset()


def nid(prefix):
    STATE["n"] += 1
    return f"{prefix}_{STATE['n']:04d}abcdefgh"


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


def export_from(s):
    """The CSV export Qualtrics gives (labels, three header rows) for ballots recorded through
    the API: a column per Yes/No question (its label), and one per candidate for the ranking
    (the rank, blank when unranked), headed '<question> - <candidate>'."""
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
                row.append(q["Choices"][str(choice)]["Display"] if choice else "")
            else:
                rank = v.get(f"{qid}_{cid}")
                row.append(str(rank) if rank else "")
        w.writerow(row)
    return out.getvalue()


def question_problems(q):
    """The validation errors Qualtrics would give for a question definition ([] if none)."""
    out = []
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
            sid = nid("SV")
            STATE["surveys"][sid] = {"name": body.get("SurveyName"), "questions": {},
                                     "options": {"SurveyProtection": "PublicSurvey",
                                                 "BallotBoxStuffingPrevention": "false",
                                                 "AnonymizeResponse": "No", "NoIndex": "Yes",
                                                 "SaveAndContinue": "true"},
                                     "active": False, "finished": 0, "test": 0}
            return self._send(200, {"result": {"SurveyID": sid,
                                               "DefaultBlockID": nid("BL")}})

        m = re.match(r"^/API/v3/survey-definitions/([^/]+)/questions$", p)
        if m:
            s = STATE["surveys"].get(m.group(1))
            if s is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            problems = question_problems(body)
            if problems:                              # as the real service answers (QMST_1)
                return self._send(400, {"meta": {"httpStatus": "400 - Bad Request", "error": {
                    "errorCode": "QMST_1", "errorMessage": "The request was invalid.",
                    "validationErrors": problems}}})
            qid = f"QID{len(s['questions']) + 1}"
            s["questions"][qid] = body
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
            did = nid("EMD")
            STATE["distributions"][did] = {**body, "checks": 0}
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
                "userId": "UR_fake000000000", "brandId": "osu", "datacenter": "pdx1",
                "email": "ASC-SOC-Qualtrics@osu.edu",
                "userName": "asc-soc-qualtrics@osu.edu#osu"}})

        if p == "/API/v3/surveys":                # every survey the account holds
            return self._send(200, {"result": {"nextPage": None, "elements": [
                {"id": sid, "name": s["name"], "isActive": s["active"],
                 "lastModified": "2026-12-08T00:00:00Z"}
                for sid, s in STATE["surveys"].items()]}})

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
            n = len(STATE["contacts"].get(d["recipients"]["mailingListId"], []))
            stats = {"sent": n, "failed": 0, "started": 0, "bounced": 0, "opened": 0,
                     "skipped": 0, "finished": 0, "complaints": 0, "blocked": 0}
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
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            return self._send(200, {"result": {"SurveyName": s["name"],
                                               "Questions": s["questions"],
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
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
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
            if STATE["surveys"].pop(m.group(1), None) is None:
                return self._send(404, err("RTE_3", "Survey not found", "404 - Not Found"))
            return self._send(200, {"result": {"DeletedDate": "now"}})
        m = re.match(r"^/API/v3/directories/([^/]+)/mailinglists/([^/]+)$", p)
        if m:
            if STATE["lists"].pop(m.group(2), None) is None:
                return self._send(404, err("RTE_3", "Not found", "404 - Not Found"))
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
