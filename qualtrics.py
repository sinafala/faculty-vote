#!/usr/bin/env python3
"""
qualtrics.py — everything the ballot needs from Qualtrics, with every call on the record.

One class, Qualtrics. Give it the service-account credentials and a session's AuditLog, and
every request it makes — method, path, status, body sent, body returned — is written to that
log before the caller sees the answer. Credentials and bearer tokens are stripped by audit.py
on the way in, so the log is safe to hand to anyone.

What has been proven against the live OSU account, and how (be exact here: an unproven
request body is how 3.0.1's ranking question failed):
- 7 December 2026, api_check.py: the token, creating a survey with a multiple-choice
  question, the security settings, activation, contacts and mailing lists, individual
  invitations, sharing, export and deletion.
- 7 December 2026, tools/probe_ranking.py: the ranking question (Rank Order, radio buttons).
  Until then it had only met the stand-in, which accepted a definition Qualtrics refuses.
- 7 December 2026, tools/live_dry_run.py: a whole vote through the program (build, check,
  voters, open, three ballots through the API, close, download, count, seal, verify), and
  the export's shape for those ballots, which Qualtrics marks "Imported". Not covered: the
  invitation email and the voting page, which only a person's test can show.
Where Qualtrics needs a retry (survey indexing lag on export) that is built in, because it
is not an error, it is how the service behaves.

Standard library only, so the app bundles cleanly on both Mac and Windows.
"""
import base64
import datetime
import io
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

#: macOS's own list of trusted certificate authorities, kept current by system updates.
MAC_CERTS = "/etc/ssl/cert.pem"
_TLS = None


def tls_context():
    """The SSL context every connection uses: one that can check Qualtrics' certificate
    wherever the program runs.

    Python's defaults find the computer's trusted certificates when run from source, and on
    Windows (its own certificate store). A program frozen from python.org's Python on macOS
    looks for them in an installation that is not there, and every connection fails with
    "unable to get local issuer certificate" (3.0.0 did). So on macOS the system's own list
    is loaded as well. SSL_CERT_FILE, if set, still applies, through the defaults.
    """
    global _TLS
    if _TLS is None:
        ctx = ssl.create_default_context()
        if sys.platform == "darwin" and os.path.exists(MAC_CERTS):
            ctx.load_verify_locations(cafile=MAC_CERTS)
        _TLS = ctx
    return _TLS


def certificates_found():
    """How many trusted certificate authorities connections are checked against."""
    return tls_context().cert_store_stats()["x509_ca"]


def _certificate_failure(e):
    """True when a connection failed because the server's certificate could not be checked."""
    reason = getattr(e, "reason", e)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e)


CERTIFICATE_HELP = (
    "Qualtrics' certificate could not be checked, so the program refused the connection. "
    "This is a fault in the program on this computer, not in the network or the settings: "
    "send this message to whoever looks after the program.")

# The scopes the service account holds. Asking for one it does not hold fails the whole
# token request, so this list is exactly what was granted — nothing speculative.
SCOPES = [
    "read:directories", "read:directory_contacts", "read:distributions", "read:libraries",
    "read:mailing_list_contacts", "read:mailing_lists", "read:participants",
    "read:survey_responses", "read:surveys", "read:users",
    "write:directory_contacts", "write:distributions", "write:libraries",
    "write:mailing_list_contacts", "write:mailing_lists", "write:survey_responses",
    "write:surveys",
]

OFFER_MARK = "extending an offer to"
RANK_MARK = "Rank the candidates"


class QualtricsError(Exception):
    """A call failed. The message is written for the person running the vote."""

    def __init__(self, message, status=None, code=None, request_id=None):
        super().__init__(message)
        self.status, self.code, self.request_id = status, code, request_id


def _utc_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def friendly(status, payload):
    """Turn a Qualtrics error body into something worth showing a non-technical operator."""
    meta = (payload or {}).get("meta", {}) if isinstance(payload, dict) else {}
    err = meta.get("error", {}) or {}
    code = err.get("errorCode", "")
    msg = err.get("errorMessage", "")
    rid = meta.get("requestId", "")
    hints = {
        "FORBIDDEN_PRIVILEGE_ERROR":
            "The service account is missing a Qualtrics privilege. Send this whole message to "
            "the Qualtrics administrator — the privilege names are in it.",
        "USI_2.1":
            "The service account is not allowed to do this to the survey, even though it owns "
            "it. This is a privilege on the account, not something the app can work around.",
        "RTE_3":
            "Qualtrics cannot find the survey yet. A newly created survey takes up to a minute "
            "to appear; the app retries on its own.",
        "AUTH_13.0":
            "The token does not carry the scope this call needs. The administrator sets scopes "
            "on the API client.",
    }
    text = f"HTTP {status}"
    if code:
        text += f" {code}"
    if msg:
        text += f": {msg}"
    if rid:
        text += f"  (Qualtrics request id {rid})"
    if code in hints:
        text += "\n\n" + hints[code]
    return text, code, rid


class Qualtrics:
    def __init__(self, client_id, client_secret, datacenter, log=None, timeout=60,
                 base_url=None):
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.datacenter = (datacenter or "").strip() or "pdx1"
        self.log = log
        self.timeout = timeout
        # Only the offline tests set this, to point the whole client at a local stand-in.
        self._base_url = (base_url or os.environ.get("QUALTRICS_BASE_URL") or "").rstrip("/")
        self._token = None
        self._token_expires = 0.0
        self._me = None

    # --------------------------------------------------------------- plumbing
    @property
    def host(self):
        return self._base_url or f"https://{self.datacenter}.qualtrics.com"

    @property
    def base(self):
        return self.host + "/API/v3"

    def _record(self, method, path, status, request=None, response=None, error=None):
        if self.log:
            self.log.api(method, path, status, request=request, response=response, error=error)

    def token(self):
        """A bearer token, fetched once and reused until shortly before it expires."""
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        if not self.client_id or not self.client_secret:
            raise QualtricsError(
                "No Qualtrics credentials. Enter the client id and client secret for the "
                "service account before starting a vote.")
        url = self.host + "/oauth2/token"
        data = urllib.parse.urlencode({"grant_type": "client_credentials",
                                       "scope": " ".join(SCOPES)}).encode()
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        req = urllib.request.Request(
            url, data=data, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded",
                     "Authorization": "Basic " + basic, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, context=tls_context(),
                                        timeout=self.timeout) as r:
                payload = json.loads(r.read() or b"{}")
            self._record("POST", "/oauth2/token", r.status,
                         request={"grant_type": "client_credentials", "scope": " ".join(SCOPES)},
                         response={k: v for k, v in payload.items() if k != "access_token"})
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            self._record("POST", "/oauth2/token", e.code, error=raw[:800])
            hint = ""
            if "unauthorized_client" in raw or "invalid_scope" in raw:
                hint = ("\n\nThe administrator has not granted one of the scopes this app asks "
                        "for. The message above names it.")
            elif "invalid_client" in raw:
                hint = "\n\nThe client id or client secret is wrong."
            raise QualtricsError(f"Could not sign in to Qualtrics.\n\nHTTP {e.code}: "
                                 f"{raw[:400]}{hint}", status=e.code)
        except Exception as e:
            self._record("POST", "/oauth2/token", None, error=str(e))
            if _certificate_failure(e):
                raise QualtricsError(f"{CERTIFICATE_HELP}\n\n{self.host}: {e}") from e
            raise QualtricsError(
                f"Could not reach Qualtrics at {self.host}.\n\n{e}\n\nCheck the network "
                f"connection and that the data centre is right (currently "
                f"{self.datacenter!r}).")
        self._token = payload.get("access_token")
        self._token_expires = time.time() + float(payload.get("expires_in", 3600))
        if not self._token:
            raise QualtricsError("Qualtrics did not return a token.")
        return self._token

    def call(self, method, path, body=None, raw=False, ok=(200, 201)):
        """One API call. Returns the parsed result, or raw bytes when raw=True."""
        url = path if path.startswith("http") else self.base + path
        data, headers = None, {"Accept": "application/json",
                               "Authorization": "Bearer " + self.token()}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, context=tls_context(),
                                        timeout=self.timeout) as r:
                blob = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            blob, status = e.read(), e.code
            try:
                payload = json.loads(blob or b"{}")
            except ValueError:
                payload = {"raw": blob.decode(errors="replace")[:600]}
            self._record(method, path, status, request=body, error=payload)
            text, code, rid = friendly(status, payload)
            raise QualtricsError(f"{method} {path}\n{text}", status=status, code=code,
                                 request_id=rid)
        except Exception as e:
            self._record(method, path, None, request=body, error=str(e))
            if _certificate_failure(e):
                raise QualtricsError(f"{method} {path}\n{CERTIFICATE_HELP}\n\n{e}") from e
            raise QualtricsError(f"{method} {path}\nCould not reach Qualtrics: {e}")

        if raw:
            self._record(method, path, status, request=body,
                         response={"bytes": len(blob)})
            return blob
        payload = json.loads(blob or b"{}")
        self._record(method, path, status, request=body, response=payload)
        return payload.get("result", payload)

    def retrying(self, method, path, body=None, raw=False, waits=(0, 4, 8, 15), on=("RTE_3",)):
        """Some calls fail only because Qualtrics has not caught up with itself yet."""
        last = None
        for i, w in enumerate(waits):
            if w:
                time.sleep(w)
            try:
                return self.call(method, path, body, raw=raw)
            except QualtricsError as e:
                last = e
                if e.code not in on or i == len(waits) - 1:
                    raise
        raise last

    # ------------------------------------------------------------- the account
    def whoami(self):
        if self._me is None:
            self._me = self.call("GET", "/whoami")
        return self._me

    @property
    def library_id(self):
        return self.whoami()["userId"]

    def check_access(self):
        """A quick proof that the credentials work, for the app to show at the start."""
        me = self.whoami()
        return {"user": me.get("userName"), "email": me.get("email"),
                "user_id": me.get("userId"), "brand": me.get("brandId"),
                "datacenter": self.datacenter}

    # -------------------------------------------------------- building a ballot
    @staticmethod
    def offer_question(name, tag):
        """Yes / No / Abstain on one candidate. A response is required."""
        return {
            "QuestionText": f"Do you support extending an offer to {name}?",
            "DataExportTag": tag,
            "QuestionType": "MC",
            "Selector": "SAVR",
            "SubSelector": "TX",
            "Configuration": {"QuestionDescriptionOption": "UseText"},
            "QuestionDescription": f"Offer vote: {name}",
            "Choices": {"1": {"Display": "Yes"}, "2": {"Display": "No"},
                        "3": {"Display": "Abstain"}},
            "ChoiceOrder": ["1", "2", "3"],
            "Validation": {"Settings": {"ForceResponse": "ON", "ForceResponseType": "ON",
                                        "Type": "None"}},
            "Language": [],
        }

    @staticmethod
    def rank_question(names, tag="RANK"):
        """Rank order as radio buttons (candidates against ranks), so a voter may leave a
        candidate unranked.

        Not drag-and-drop: drag-and-drop forces every candidate into an order, and the
        procedure allows a voter to decline to rank someone. Proven live on 7 December 2026
        by tools/probe_ranking.py: Qualtrics accepted this and stored it as sent. (3.0.1 sent
        the "SAVR" selector with Answers, which a Rank Order question does not take; it was
        refused with QMST_1, and nothing had sent it to Qualtrics before.)
        """
        choices = {str(i + 1): {"Display": n} for i, n in enumerate(names)}
        return {
            "QuestionText": ("Rank the candidates in order of preference (1 = most preferred). "
                             "You may leave a candidate unranked."),
            "DataExportTag": tag,
            "QuestionType": "RO",
            "Selector": "RB",
            "SubSelector": "TX",
            "Configuration": {"QuestionDescriptionOption": "UseText"},
            "QuestionDescription": "Preference ranking",
            "Choices": choices,
            "ChoiceOrder": list(choices.keys()),
            "Validation": {"Settings": {"ForceResponse": "OFF", "Type": "None"}},
            "Language": [],
        }

    SECURITY = {
        "SurveyProtection": "ByInvitation",      # only an invited link opens it
        "BallotBoxStuffingPrevention": "true",   # one submission per link
        "AnonymizeResponse": "Yes",              # no link between voter and ballot
        "NoIndex": "Yes",                        # not findable by search engines
        "SaveAndContinue": "false",              # no part-finished ballot left lying around
        "BackButton": "true",
    }

    def create_ballot(self, title, names):
        """Create the survey, add the questions, apply the security settings."""
        names = [n.strip() for n in names if n and n.strip()]
        if len(names) < 2:
            raise QualtricsError("A ballot needs at least two candidates.")
        r = self.call("POST", "/survey-definitions",
                      {"SurveyName": title, "Language": "EN", "ProjectCategory": "CORE"})
        sid, block = r["SurveyID"], r["DefaultBlockID"]
        for i, n in enumerate(names):
            self.call("POST", f"/survey-definitions/{sid}/questions?blockId={block}",
                      self.offer_question(n, f"OFFER{i + 1}"))
        self.call("POST", f"/survey-definitions/{sid}/questions?blockId={block}",
                  self.rank_question(names))
        self.apply_security(sid)
        return sid

    def apply_security(self, sid):
        """Merge our settings into the account's defaults, then read them back."""
        opts = self.call("GET", f"/survey-definitions/{sid}/options")
        opts.update(self.SECURITY)
        self.call("PUT", f"/survey-definitions/{sid}/options", opts)
        return self.call("GET", f"/survey-definitions/{sid}/options")

    def survey_url(self, sid):
        return f"{self.host}/survey-builder/{sid}/edit"

    # ------------------------------------------------------------- preflight
    def preflight(self, sid, expected_names=None):
        """Check the built survey against every requirement. Returns (passed, checks)."""
        d = self.call("GET", f"/survey-definitions/{sid}")
        o = d.get("SurveyOptions") or self.call("GET", f"/survey-definitions/{sid}/options")
        qs = d.get("Questions", {}) or {}
        checks = []

        def add(ok, label, detail=""):
            checks.append({"check": label, "ok": bool(ok), "detail": detail})

        add(str(o.get("SurveyProtection", "")).lower() == "byinvitation",
            "Only people who were invited can open the ballot",
            f"Qualtrics reports {o.get('SurveyProtection')!r}")
        add(str(o.get("BallotBoxStuffingPrevention", "")).lower() in ("true", "1", "yes"),
            "Nobody can vote twice",
            f"Qualtrics reports {o.get('BallotBoxStuffingPrevention')!r}")
        add(str(o.get("AnonymizeResponse", "")).lower() in ("yes", "true"),
            "Ballots are anonymous",
            f"Qualtrics reports {o.get('AnonymizeResponse')!r}")
        add(str(o.get("NoIndex", "")).lower() in ("yes", "true"),
            "The ballot is hidden from search engines",
            f"Qualtrics reports {o.get('NoIndex')!r}")

        offers, ranks = [], []
        for qid, q in qs.items():
            text = (q.get("QuestionText") or "").strip()
            if q.get("QuestionType") == "MC" and OFFER_MARK in text:
                offers.append((qid, q, text.split(OFFER_MARK, 1)[1].strip().rstrip("?").strip()))
            elif q.get("QuestionType") == "RO":
                ranks.append((qid, q))

        add(len(offers) >= 2, f"There is a Yes/No question for each candidate ({len(offers)})",
            "every candidate needs one")
        for qid, q, name in offers:
            v = ((q.get("Validation") or {}).get("Settings") or {})
            add(str(v.get("ForceResponse", "")).upper() == "ON",
                f"The question about {name} must be answered", f"{qid}")
            ch = [str(c.get("Display")).strip().lower()
                  for c in (q.get("Choices") or {}).values()]
            add(ch == ["yes", "no", "abstain"],
                f"The question about {name} offers Yes, No and Abstain", f"{qid}: {ch}")

        add(len(ranks) == 1, f"There is exactly one ranking question ({len(ranks)})", "")
        for qid, q in ranks:
            add(q.get("Selector") != "DND", "The ranking is not drag-and-drop",
                "drag-and-drop would not let a voter leave a candidate unranked")
            v = ((q.get("Validation") or {}).get("Settings") or {})
            add(str(v.get("ForceResponse", "OFF")).upper() != "ON",
                "The ranking may be left incomplete", f"{qid}")
            add("rank" not in str(v.get("Type", "")).lower() and not v.get("MinChoices"),
                "Voters need not rank every candidate", f"{qid}")
            listed = sorted(str(c.get("Display")).strip()
                            for c in (q.get("Choices") or {}).values())
            want = sorted(n for _, _, n in offers)
            add(listed == want, "The ranking lists exactly the same candidates",
                f"{listed} against {want}")

        if expected_names:
            found = sorted(n for _, _, n in offers)
            want = sorted(str(n).strip() for n in expected_names)
            add(found == want, "The candidates match the ones entered for this vote",
                f"{found} against {want}")

        return all(c["ok"] for c in checks), checks

    # --------------------------------------------------------------- the voters
    def default_directory(self):
        """The brand's default contact directory, which is where the voter list goes."""
        res = self.call("GET", "/directories")
        elements = res.get("elements", []) if isinstance(res, dict) else []
        if not elements:
            raise QualtricsError(
                "The service account cannot see any contact directory. This normally means "
                "the 'Access XM Directory' privilege is off.")
        for d in elements:
            if d.get("isDefault"):
                return d["directoryId"], d.get("name", "")
        return elements[0]["directoryId"], elements[0].get("name", "")

    def create_contact_list(self, directory_id, name):
        r = self.call("POST", f"/directories/{directory_id}/mailinglists",
                      {"name": name, "ownerId": self.library_id})
        return r["id"]

    def add_contacts(self, directory_id, list_id, people):
        """people: dicts with email and optionally firstName / lastName. Returns (added, bad)."""
        added, bad = 0, []
        for p in people:
            email = (p.get("email") or "").strip()
            if not email or "@" not in email:
                bad.append(p)
                continue
            self.call("POST",
                      f"/directories/{directory_id}/mailinglists/{list_id}/contacts",
                      {"firstName": (p.get("firstName") or "").strip(),
                       "lastName": (p.get("lastName") or "").strip(),
                       "email": email})
            added += 1
        return added, bad

    def delete_contact_list(self, directory_id, list_id):
        return self.call("DELETE", f"/directories/{directory_id}/mailinglists/{list_id}")

    # ------------------------------------------------------------ running a vote
    def activate(self, sid):
        return self.call("PUT", f"/surveys/{sid}", {"isActive": True})

    def deactivate(self, sid):
        """Close the ballot. Retried, because this is the step that must not fail."""
        return self.retrying("PUT", f"/surveys/{sid}", {"isActive": False},
                             waits=(0, 3, 8), on=("USI_2.1", "RTE_3"))

    def send_invitations(self, sid, list_id, subject, body_html=None,
                         from_name="Department of Sociology",
                         from_email="noreply@qemailserver.com"):
        """Email every voter an individual, single-use link."""
        body_html = body_html or (
            "<p>The ballot is open. Please vote now, before the meeting ends.</p>"
            "<p>${l://SurveyLink?d=Open the ballot}</p>")
        if "${l://SurveyLink" not in body_html:
            raise QualtricsError(
                "The invitation text has no ballot link in it. It must contain\n"
                "    ${l://SurveyLink?d=Open the ballot}\n"
                "or the voters will receive an email with no way to vote.")
        msg = self.call("POST", f"/libraries/{self.library_id}/messages",
                        {"category": "invite", "description": f"Ballot invitation {sid}",
                         "messages": {"en": body_html}})
        dist = self.call("POST", "/distributions", {
            "message": {"libraryId": self.library_id, "messageId": msg["id"]},
            "recipients": {"mailingListId": list_id},
            "header": {"fromEmail": from_email, "fromName": from_name, "subject": subject},
            "surveyLink": {"surveyId": sid, "type": "Individual"},
            "sendDate": _utc_stamp()})
        return dist["id"]

    def counts(self, sid):
        """How the vote is going. Qualtrics counts respondents' ballots as "auditable", and
        test, preview and API-made responses as "generated" (seen live on 7 December 2026:
        three ballots recorded through the API were all "generated"). Generated ones are not
        voters' ballots and are not counted; they are reported as "test"."""
        s = self.call("GET", f"/surveys/{sid}")
        c = s.get("responseCounts", {}) or {}
        return {"name": s.get("name"), "active": bool(s.get("isActive")),
                "finished": c.get("auditable", 0), "test": c.get("generated", 0),
                "deleted": c.get("deleted", 0)}

    def export_responses(self, sid, out_path, tries=150):
        """Download the responses as CSV, byte for byte as the website's export gives them."""
        start = self.retrying("POST", f"/surveys/{sid}/export-responses",
                              {"format": "csv", "useLabels": True})
        pid = start["progressId"]
        info = {}
        for _ in range(tries):
            info = self.call("GET", f"/surveys/{sid}/export-responses/{pid}")
            if info.get("status") == "complete":
                break
            if info.get("status") == "failed":
                raise QualtricsError("Qualtrics could not build the export file. Try again.")
            time.sleep(2)
        else:
            raise QualtricsError("The export is taking too long. Try again in a few minutes.")
        blob = self.call("GET", f"/surveys/{sid}/export-responses/{info['fileId']}/file",
                         raw=True)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            data = z.read(z.namelist()[0])
        with open(out_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        return out_path, len(data)

    # ----------------------------------------------------------------- tidying
    SHARE = {
        "surveyDefinitionManipulation": {
            "copySurveyQuestions": True, "editSurveyFlow": True, "useBlocks": True,
            "useSkipLogic": True, "useConjoint": True, "useTriggers": True, "useQuotas": True,
            "setSurveyOptions": True, "editQuestions": True, "deleteSurveyQuestions": True},
        "surveyManagement": {
            "editSurveys": True, "activateSurveys": True, "deactivateSurveys": True,
            "copySurveys": True, "distributeSurveys": True, "deleteSurveys": False,
            "translateSurveys": True},
        "response": {
            "editSurveyResponses": True, "createResponseSets": True, "viewResponseId": True,
            "useCrossTabs": True, "downloadSurveyResults": True, "viewSurveyResults": True,
            "filterSurveyResults": True, "viewPersonalData": True},
    }

    def share_with(self, sid, user_id):
        """Give a named Qualtrics user access to the ballot the service account owns.

        The service account makes this call itself, and it is the owner, which is why this
        works without an administrator doing anything.
        """
        return self.call("POST", f"/surveys/{sid}/permissions/collaborations",
                         {"recipientId": user_id, "permissions": self.SHARE})

    def delete_survey(self, sid):
        return self.call("DELETE", f"/survey-definitions/{sid}")

    def submit_test_ballot(self, sid, values):
        """Record a ballot through the API. For tools/live_dry_run.py only: in a real vote the
        ballots come only from the invited voters, through their own links, and nothing in
        the window calls this."""
        return self.call("POST", f"/surveys/{sid}/responses", {"values": values})
