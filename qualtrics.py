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
  invitations, export and deletion. (Sharing a survey was proven too; the program no
  longer shares a ballot with anyone.)
- 7 December 2026, tools/probe_ranking.py: the ranking question (Rank Order, radio buttons).
  Until then it had only met the stand-in, which accepted a definition Qualtrics refuses.
- 7 December 2026, tools/live_dry_run.py: a whole vote through the program (build, check,
  voters, open, three ballots through the API, close, download, count, seal, verify), and
  the export's shape for those ballots, which Qualtrics marks "Imported". Not covered: the
  invitation email and the voting page, which only a person's test can show.
- Proven live by Sam's test with three voters, 14 December 2026 (from source, 3.1.0 before
  the fix below): the invitation email and the voting page (all three voted);
  invitation_totals (GET /distributions/{id}?surveyId=…: a "stats" object, "sent": 3); its
  "blocked" total (a second vote to the same three people minutes later: "blocked": 3,
  Qualtrics' rule against an identical email to the same address within 12 hours); the
  download without times; and sealing's deletion of the survey and the contact list.
- Not yet proven live: the per-mailing invitation text (votecontrol.invitation_html, 14
  December 2026) that gets past that rule. Prove it with two votes to the same people
  within an hour: the second's invitations must all be sent. Nor the ranking as one
  multiple-choice question per place, each on its own page (place_question, set_pages, 14
  December 2026), which replaced the Rank Order question that voters saw as drag-and-drop.
  Proven: a multiple-choice question's definition (the offer questions'); the survey
  definition's Blocks and SurveyFlow, which the check reads for the pages (seen in the 7
  December dry run's record); and QuestionID in the answer to adding a question. Taken from
  Qualtrics' own survey files but not yet sent to Qualtrics by this program: the carried
  choices (DynamicChoices; CARRY) and the page break ({"Type": "Page Break"}). Taken from a
  Qualtrics Community answer: Update Block with LibraryID. Unproven: an API-recorded ballot's
  answer at a carried place (the source's choice number), and the export's label for it.
  tools/live_dry_run.py proves all of these but the voting page; a person's test proves that.
  Added 15 December 2026 and not yet proven live: the offer question's new wording ("Does
  <name> meet the basic requirements of the search?"), a ballot with the ranking only (a
  revote) or with one offer question and no ranking (a vote on one candidate), and List
  Distributions (invitations_for: GET /distributions?surveyId=…, read only after an attempt
  to send ended without an answer).
- 15 December 2026, tools/live_dry_run.py (Sam's run, 20 of 21 steps): everything in the
  two paragraphs above but the voting page. The ranking as one question per place, each on
  its own page; the carried choices; the page break; Update Block; an API-recorded
  ballot's answer at a carried place, and the export's label for it; the new wording; the
  ranking-only ballot and the one-question ballot; and List Distributions (an empty list).
- The same run showed what the stand-in had wrong. Asked for a survey it had deleted a
  second before (GET /survey-definitions/{id}), Qualtrics answers 403 QMST_2.1 "The
  operation is forbidden", not 404. That is also its answer to a DELETE the account lacks
  the scope for (7 December). So that answer does not say a survey is gone: survey_gone
  and contact_list_gone ask Qualtrics for the thing and read its listing as well (GET
  /surveys and GET /directories/{id}/mailinglists, proven on 14 December by
  tools/qualtrics_leftovers.py).
- 15 December 2026, tools/live_dry_run.py again (Sam's run, 22 of 22 steps): what
  Qualtrics answers about things already deleted, and survey_gone and contact_list_gone
  themselves. A second DELETE of a survey: 404 QMST_2.2 "The requested resource could not
  be found". GET /surveys/{id} for a deleted survey: 404 GSI_12 "Survey not found." GET
  /survey-definitions/{id}: 403 QMST_2.1 again. A deleted contact list: 404
  GET_MAILING_LIST_NOT_FOUND to GET, 404 DELETE_MAILING_LIST_NOT_FOUND to a second
  DELETE. So a second try at deleting is answered 404 throughout, which the program takes
  as "already gone"; the 403 comes only when a deleted survey is asked for by its
  definition. The stand-in answers each of these as Qualtrics did.
- Added 15 December 2026, after that run, and not yet sent live: the last sentence of the
  ranking's first page ("A candidate you do not rank counts below every candidate you
  rank."). It is more text in a question whose definition is proven; tools/live_dry_run.py
  sends it.
Where Qualtrics needs a retry (survey indexing lag on export) that is built in, because it
is not an error, it is how the service behaves.

Standard library only, so the client bundles cleanly on both Mac and Windows.
"""
import base64
import contextlib
import datetime
import io
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from tally import offer_name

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

#: The offer question is read by tally.offer_name, in the procedure's wording and in that of
#: ballots built before 15 December 2026 (which contain OFFER_MARK).
OFFER_MARK = "extending an offer to"
RANK_MARK = "Rank the candidates"           # the ranking's opening words, in either form
#: The ranking is one question per place: "Your 1st choice", "Your 2nd choice", and so on,
#: each at the very end of its question's text, which is how the count finds them.
PLACE_RE = re.compile(r"Your (\d+)(?:st|nd|rd|th) choice\s*$")
#: The last choice at the 1st place, carried to each later place until it is chosen: it
#: leaves a place empty, and undoes a mistaken click.
NO_ONE = "No one"
#: Where each later place gets its choices: those the place before it showed and the voter
#: did not choose (Qualtrics' carry forward of "Unselected Choices"). So a candidate chosen
#: at one place is not offered at any later one. Each place has a page of its own, because
#: Qualtrics works out carried choices when it sends a page. A carried choice keeps its
#: source's number, with an "x" in front for each carry ("2", "x2", "xx2"), and the export
#: gives its label, the candidate's name, as for any other choice. (The definition is that of
#: Qualtrics' own survey files: DynamicChoices, with this Locator.)
CARRY = "q://{}/ChoiceGroup/UnselectedChoices"


def pages_of(definition):
    """Each question's page in a survey definition, numbered from 0 in the order a voter sees
    them: a block starts a new page, and so does a page break within one. Blocks are taken in
    the survey flow's order (or as listed, if there is no flow); a question in no block that
    is shown has no page."""
    blocks = definition.get("Blocks") or {}
    flow = [f.get("ID") for f in ((definition.get("SurveyFlow") or {}).get("Flow") or [])]
    page, out = -1, {}
    for bid in [b for b in flow if b in blocks] or list(blocks):
        page += 1
        for e in blocks[bid].get("BlockElements") or []:
            if e.get("Type") == "Page Break":
                page += 1
            elif e.get("Type") == "Question":
                out[e.get("QuestionID")] = page
    return out


def ordinal(k):
    """1st, 2nd, 3rd, 4th, … 11th, 12th, 13th, … 21st."""
    k = int(k)
    end = "th" if 10 <= k % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(k % 10, "th")
    return f"{k}{end}"


#: What Qualtrics answers when asked to show something that is not there. For a deleted
#: survey's definition it is 403; for a deleted contact list, 404 (both seen live, 15
#: December 2026). 400 and 410 are allowed for, and have not been seen.
ABSENT = (400, 403, 404, 410)


def _made(error, key):
    """The id of what Qualtrics made in a call whose answer could not be logged (the error
    Qualtrics.call raised carries the answer), or None."""
    answer = getattr(error, "answer", None)
    return answer.get(key) if isinstance(answer, dict) else None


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
        "QMST_2.1":
            "Qualtrics gives this answer when the account is not allowed to do this to the "
            "survey, and also when the survey has been deleted.",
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
        try:
            self._record(method, path, status, request=body, response=payload)
        except OSError as e:
            # Qualtrics did what was asked, and the log could not be written. The error
            # carries the answer, so a caller that made something can undo it (see _made)
            # rather than leave in Qualtrics what no record knows of.
            e.answer = payload.get("result", payload)
            raise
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
            "QuestionText": f"Does {name} meet the basic requirements of the search?",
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

    #: What voters read before the first place. The ranking was one Rank Order question
    #: until 14 December 2026; Qualtrics' new survey taking experience (every new survey's,
    #: since 3 June 2026) shows that only as drag-and-drop, on which a voter ranks every
    #: candidate or none, and records an untouched list as unanswered. One multiple-choice
    #: question per place, each on its own page, lets a voter rank as few candidates as they
    #: like, and never the same one twice. Its last sentence (15 December 2026) tells voters
    #: the count's rule for a candidate left unranked, which the procedure listed among the
    #: things voters were not told.
    RANK_INTRO = ("Rank the candidates in order of preference, one place per page, starting "
                  "with your first choice. Each later page lists only the candidates you have "
                  "not yet ranked. To rank fewer, leave the remaining places empty, or choose "
                  "No one. A candidate you do not rank counts below every candidate you rank.")

    @staticmethod
    def place_question(k, names, before=None):
        """The k-th place in the ranking (k from 1): one candidate, or No one. Not required,
        so a voter may leave it empty. Its text ends "Your <k-th> choice" (PLACE_RE), and
        the first place's text begins with RANK_INTRO. The 1st place offers the candidates
        and No one; each later place offers what the place before it (the question `before`)
        showed and the voter did not choose (CARRY), so nobody can be chosen twice. Built
        like the offer questions (multiple choice, one answer), whose definition Qualtrics
        accepted live."""
        label = f"Your {ordinal(k)} choice"
        q = {
            "QuestionText": f"{Qualtrics.RANK_INTRO}<br><br>{label}" if k == 1 else label,
            "DataExportTag": f"PLACE{k}",
            "QuestionType": "MC",
            "Selector": "SAVR",
            "SubSelector": "TX",
            "Configuration": {"QuestionDescriptionOption": "UseText"},
            "QuestionDescription": f"Ranking: {ordinal(k)} choice",
            "Choices": {},
            "ChoiceOrder": [],
            "Validation": {"Settings": {"ForceResponse": "OFF", "Type": "None"}},
            "Language": [],
        }
        if k == 1:
            shown = list(names) + [NO_ONE]
            q["Choices"] = {str(i + 1): {"Display": n} for i, n in enumerate(shown)}
            q["ChoiceOrder"] = list(q["Choices"])
        elif not before:
            raise ValueError("a later place needs the question id of the place before it")
        else:
            q["DynamicChoices"] = {"DynamicType": "ChoiceGroup", "Type": "Dynamic",
                                   "Locator": CARRY.format(before)}
            q["DynamicChoicesData"] = []
        return q

    SECURITY = {
        "SurveyProtection": "ByInvitation",      # only an invited link opens it
        "BallotBoxStuffingPrevention": "true",   # one submission per link
        "AnonymizeResponse": "Yes",              # no link between voter and ballot
        "NoIndex": "Yes",                        # not findable by search engines
        "SaveAndContinue": "false",              # no part-finished ballot left lying around
        "BackButton": "true",
    }

    def create_ballot(self, title, names, offer=True):
        """Create the survey, add the questions, apply the security settings. The candidates
        appear in the order given (the caller sets a random one for each vote).

        offer: ask the Yes/No/Abstain question about each candidate, all on the first page.
        A revote does not: it ranks only. The ranking, a page per place, is asked whenever
        there are two candidates or more; a vote on one candidate has nothing to rank."""
        names = [n.strip() for n in names if n and n.strip()]
        if not names:
            raise QualtricsError("A ballot needs at least one candidate.")
        if len(names) < 2 and not offer:
            raise QualtricsError("A revote needs at least two candidates.")
        if any(n.lower() == NO_ONE.lower() for n in names):
            raise QualtricsError(f"A candidate cannot be called {NO_ONE!r}: it is the "
                                 f"ranking's choice for an empty place.")
        try:
            r = self.call("POST", "/survey-definitions",
                          {"SurveyName": title, "Language": "EN", "ProjectCategory": "CORE"})
        except OSError as e:               # made, and the log could not record it: undo it
            made = _made(e, "SurveyID")
            if made:
                with contextlib.suppress(QualtricsError, OSError):
                    self.delete_survey(made)
            raise
        sid, block = r["SurveyID"], r["DefaultBlockID"]
        add = f"/survey-definitions/{sid}/questions?blockId={block}"
        try:
            offers = [self.call("POST", add, self.offer_question(n, f"OFFER{i + 1}"))
                      ["QuestionID"] for i, n in enumerate(names)] if offer else []
            places = []
            for k in range(1, len(names) + 1 if len(names) > 1 else 1):
                q = self.place_question(k, names, before=places[-1] if places else None)
                places.append(self.call("POST", add, q)["QuestionID"])
            self.set_pages(sid, block, ([offers] if offers else []) + [[p] for p in places])
            self.apply_security(sid)
        except Exception:
            # A ballot only part built is of no use, and the vote's record never learns its
            # id: delete it now rather than leave it in the account. If even that fails,
            # tools/qualtrics_leftovers.py lists it.
            try:
                self.delete_survey(sid)
            except QualtricsError:
                pass
            raise
        return sid

    def set_pages(self, sid, block, pages):
        """Lay the block out as these pages (each a list of question ids), with a page break
        between each, through Qualtrics' Update Block. That needs the owner's library id,
        which Qualtrics' own reading of a block leaves out; without it the service refuses
        the BlockElements (Qualtrics Community, "Insert page break using Qualtrics Survey
        API"). The block must hold exactly these questions already: none is added or lost."""
        b = (self.call("GET", f"/survey-definitions/{sid}").get("Blocks") or {}).get(block)
        if not b:
            raise QualtricsError(f"Qualtrics did not show the ballot's block {block}.")
        held = sorted(e.get("QuestionID") for e in b.get("BlockElements") or []
                      if e.get("Type") == "Question")
        if held != sorted(q for page in pages for q in page):
            raise QualtricsError("The ballot's questions are not the ones just added to it.")
        elements = []
        for i, page in enumerate(pages):
            if i:
                elements.append({"Type": "Page Break"})
            elements += [{"Type": "Question", "QuestionID": q} for q in page]
        self.call("PUT", f"/survey-definitions/{sid}/blocks/{block}",
                  {"Type": b.get("Type", "Default"),
                   "Description": b.get("Description", "Default Question Block"),
                   "ID": block, "LibraryID": self.library_id, "BlockElements": elements})

    def apply_security(self, sid):
        """Merge our settings into the account's defaults, then read them back."""
        opts = self.call("GET", f"/survey-definitions/{sid}/options")
        opts.update(self.SECURITY)
        self.call("PUT", f"/survey-definitions/{sid}/options", opts)
        return self.call("GET", f"/survey-definitions/{sid}/options")

    # ------------------------------------------------------------- preflight
    def preflight(self, sid, expected_names=None, offer=True):
        """Check the built survey against every requirement. Returns (passed, checks).

        offer: the ballot should ask the Yes/No/Abstain questions (a first vote). A revote's
        should not: it ranks only, among expected_names. A ballot on one candidate should
        have no ranking."""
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

        offers, places, dragged = [], [], []
        for qid, q in qs.items():
            text = (q.get("QuestionText") or "").strip()
            place = PLACE_RE.search(text)
            if q.get("QuestionType") == "MC" and offer_name(text):
                offers.append((qid, q, offer_name(text)))
            elif q.get("QuestionType") == "MC" and place:
                places.append((int(place.group(1)), qid, q))
            elif q.get("QuestionType") == "RO":
                dragged.append(qid)

        if offer:
            add(len(offers) >= 1,
                f"There is a Yes/No/Abstain question for each candidate ({len(offers)})",
                "every candidate needs one")
        else:
            add(not offers, "The revote asks for the ranking only: it has no Yes/No questions",
                f"{len(offers)} found" if offers else "who qualifies was settled by the first "
                                                      "vote")
        for qid, q, name in offers:
            v = ((q.get("Validation") or {}).get("Settings") or {})
            add(str(v.get("ForceResponse", "")).upper() == "ON",
                f"The question about {name} must be answered", f"{qid}")
            ch = [str(c.get("Display")).strip().lower()
                  for c in (q.get("Choices") or {}).values()]
            add(ch == ["yes", "no", "abstain"],
                f"The question about {name} offers Yes, No and Abstain", f"{qid}: {ch}")

        names = ([n for _, _, n in offers] if offer
                 else [str(n).strip() for n in expected_names or []])
        places.sort(key=lambda p: p[0])
        if len(names) == 1 and offer:
            # One candidate: Part A only. There is nothing to rank.
            add(not places and not dragged,
                "With one candidate there is nothing to rank: the ballot has no ranking",
                f"{len(places) + len(dragged)} ranking question(s) found"
                if places or dragged else "")
            if expected_names:
                want = sorted(str(n).strip() for n in expected_names)
                add(names == want, "The candidate matches the one entered for this vote",
                    f"{names} against {want}")
            return all(c["ok"] for c in checks), checks
        add([k for k, _, _ in places] == list(range(1, len(names) + 1)),
            f"The ranking has a question for each place, 1st to {ordinal(max(len(names), 1))}",
            f"{len(places)} found for {len(names)} candidates")
        add(not dragged, "The ranking is not a drag-and-drop question",
            "on drag-and-drop a voter must rank every candidate or none")
        add(places and all(q.get("Selector") == "SAVR" for _, _, q in places),
            "Each place takes one candidate", ", ".join(qid for _, qid, _ in places))
        add(places and all(str(((q.get("Validation") or {}).get("Settings") or {})
                               .get("ForceResponse", "OFF")).upper() != "ON"
                           for _, _, q in places),
            "Each place may be left empty, so a voter need not rank every candidate", "")
        first = [q for k, _, q in places if k == 1]
        shown = sorted(str(c.get("Display")).strip()
                       for c in ((first[0].get("Choices") or {}).values() if first else []))
        add(first and shown == sorted(names + [NO_ONE]) and not first[0].get("DynamicChoices"),
            f"The 1st place offers exactly the candidates, and {NO_ONE}", f"{shown}")
        # A later place may hold no choice of its own (only carried ones, numbered "x…"):
        # one of its own could offer a candidate already ranked.
        wrong = [ordinal(k) for i, (k, _, q) in enumerate(places) if k > 1
                 and not (i and (q.get("DynamicChoices") or {}).get("Locator")
                          == CARRY.format(places[i - 1][1])
                          and all(str(c).startswith("x") for c in q.get("Choices") or {}))]
        add(len(places) > 1 and not wrong,
            "Each later place offers only the candidates not yet ranked",
            f"not so at the {', '.join(wrong)}" if wrong
            else "each carries forward what the place before offered, less the one chosen")
        page = pages_of(d)
        at = [page.get(qid) for _, qid, _ in places]
        before = [page.get(qid) for qid, _, _ in offers]
        if offer:
            add(places and None not in at + before and max(before, default=-1) < at[0],
                "The Yes/No questions come first, and the ranking starts on a new page", "")
        add(places and None not in at and all(a < b for a, b in zip(at, at[1:])),
            "Each place in the ranking has a page of its own, in order",
            "a place sharing a page could still offer a candidate already chosen")

        if expected_names and offer:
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
        try:
            r = self.call("POST", f"/directories/{directory_id}/mailinglists",
                          {"name": name, "ownerId": self.library_id})
        except OSError as e:               # made, and the log could not record it: undo it
            made = _made(e, "id")
            if made:
                with contextlib.suppress(QualtricsError, OSError):
                    self.delete_contact_list(directory_id, made)
            raise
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

    def invitations_for(self, sid):
        """The mailings Qualtrics holds for this ballot (its List Distributions call), as
        [{"id", "mailing_list", "type", "sent_at"}]: which exist, never who was sent what.
        Used when an attempt to send the invitations ended without an answer, to learn
        whether Qualtrics took it before anything is sent again."""
        out, path = [], f"/distributions?surveyId={urllib.parse.quote(sid)}"
        for _ in range(20):
            page = self.call("GET", path)
            for d in (page.get("elements") or []) if isinstance(page, dict) else []:
                out.append({"id": d.get("id"),
                            "mailing_list": (d.get("recipients") or {}).get("mailingListId"),
                            "type": d.get("requestType"), "sent_at": d.get("sendDate")})
            nxt = page.get("nextPage") if isinstance(page, dict) else None
            if not nxt:
                break
            path = nxt
        return out

    #: The totals Qualtrics reports for a mailing that say whether it went out.
    MAIL_TOTALS = ("sent", "failed", "bounced", "blocked", "skipped", "complaints")

    def invitation_totals(self, did, sid):
        """How many of a mailing's invitations Qualtrics has sent, and how many failed,
        bounced, were blocked or skipped: totals for the whole mailing, nothing else. Never
        the per-person history, which would say who has voted."""
        d = self.call("GET", f"/distributions/{did}?surveyId={urllib.parse.quote(sid)}")
        stats = d.get("stats") if isinstance(d, dict) else None
        if not isinstance(stats, dict) or "sent" not in stats:
            raise QualtricsError(
                "Qualtrics did not say how many invitations it has sent. Check again in a "
                "minute; if this goes on, tell whoever looks after the program.")
        return {k: int(stats.get(k) or 0) for k in self.MAIL_TOTALS}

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
    def delete_survey(self, sid):
        return self.call("DELETE", f"/survey-definitions/{sid}")

    def listing(self, path):
        """Every element of a paged Qualtrics listing."""
        out = []
        while path:
            r = self.call("GET", path)
            r = r if isinstance(r, dict) else {}
            out += r.get("elements") or []
            path = r.get("nextPage")
        return out

    def _shown(self, path):
        """Does Qualtrics show the thing at this path? False when it answers as it does for
        something that is not there; any other failure is raised."""
        try:
            self.call("GET", path)
        except QualtricsError as e:
            if e.status in ABSENT:
                return False
            raise
        return True

    def survey_gone(self, sid):
        """Is this survey gone from Qualtrics? True only when Qualtrics both will not show
        it and leaves it out of the list of the surveys the account holds.

        Neither answer is enough alone. Asked to show a deleted survey, Qualtrics answers
        403 "forbidden", which is also what an account without the right is told; and a
        survey made a moment ago may not be in the list yet. A survey the account holds is
        shown when asked for, whatever else the account may not do to it. Raises
        QualtricsError if Qualtrics cannot be asked."""
        return (not self._shown(f"/survey-definitions/{sid}")
                and all(s.get("id") != sid for s in self.listing("/surveys")))

    def contact_list_gone(self, directory_id, list_id):
        """Is this contact list gone from Qualtrics? Decided as survey_gone decides."""
        lists = f"/directories/{directory_id}/mailinglists"
        return (not self._shown(f"{lists}/{list_id}")
                and all(m.get("mailingListId") != list_id for m in self.listing(lists)))

    def submit_test_ballot(self, sid, values):
        """Record a ballot through the API. For tools/live_dry_run.py only: in a real vote the
        ballots come only from the invited voters, through their own links, and nothing in
        the window calls this."""
        return self.call("POST", f"/surveys/{sid}/responses", {"values": values})
