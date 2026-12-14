#!/usr/bin/env python3
"""
api_check.py — does this Qualtrics account let us run the ballot?

Standard library only. No virtual environment, no packages, nothing to install.
It exercises each permission the ballot needs, one at a time, in order of how likely
it is to be blocked, and prints a PASS/FAIL table with the exact wording to send to
the Qualtrics administrator for anything that fails.

OAuth service account (what OSU issued):

    export QUALTRICS_CLIENT_ID=...
    export QUALTRICS_CLIENT_SECRET=...
    export QUALTRICS_DATACENTER=iad1
    python3 api_check.py

Personal API token instead, if you ever have one:

    export QUALTRICS_API_TOKEN=...
    export QUALTRICS_DATACENTER=iad1
    python3 api_check.py

Options
    --email name.1234@osu.edu   also test contact lists and (with --send) a real invitation
    --send                actually send one invitation email to --email
    --share-with ID       try to share the test survey with that user (UR_... or an
                          email); checks whether you can see what the service account makes
    --scope "a b c"       ask for these OAuth scopes instead of the default set
    --keep                leave the throwaway survey behind instead of deleting it
    --log FILE            write every request and response to a JSON lines file
    --base-url URL        point at something other than Qualtrics (used for self-tests)

Everything it creates is named "API ACCESS TEST — safe to delete" and is deleted again
at the end unless --keep is given.
"""
import argparse, datetime, json, os, ssl, sys, time, urllib.error, urllib.request

TOKEN = os.environ.get("QUALTRICS_API_TOKEN", "")
CLIENT_ID = os.environ.get("QUALTRICS_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("QUALTRICS_CLIENT_SECRET", "")
DC = os.environ.get("QUALTRICS_DATACENTER", "")
BEARER = None                 # set when the OAuth flow succeeds
BASE = None
OAUTH_URL = None
LOG = None
MARK = "API ACCESS TEST - safe to delete"

RESULTS = []        # (capability, ok, detail, advice)
SCOPE_REPORT = {}   # filled in when scope discovery runs
DIR_STATE = {}      # directory and mailing list ids, for cleanup


def log(entry):
    if LOG:
        entry["at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        LOG.write(json.dumps(entry) + "\n")
        LOG.flush()


def api(method, path, body=None, raw=False):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json"}
    if BEARER:
        headers["Authorization"] = "Bearer " + BEARER
    else:
        headers["X-API-TOKEN"] = TOKEN
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=60) as r:
            payload = r.read()
        log({"method": method, "path": path, "status": r.status,
             "request": body, "response": None if raw else _safe(payload)})
        return (payload if raw else json.loads(payload)), r.status, None
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:600]
        log({"method": method, "path": path, "status": e.code, "request": body, "error": detail})
        note_dc(detail)
        return None, e.code, detail
    except Exception as e:                       # network, DNS, TLS
        log({"method": method, "path": path, "status": None, "request": body, "error": str(e)})
        return None, None, str(e)


def _safe(payload):
    try:
        return json.loads(payload)
    except Exception:
        return {"bytes": len(payload)}


# The scopes the ASC - Sociology service account was granted on 3 December 2026.
GRANTED_SCOPES = [
    "read:directories", "read:directory_contacts", "read:distributions", "read:libraries",
    "read:mailing_list_contacts", "read:mailing_lists", "read:participants", "read:reviews",
    "read:subscriptions", "read:survey_responses", "read:survey_sessions", "read:surveys",
    "read:tickets", "read:users", "read:workflows",
    "write:distributions", "write:libraries", "write:mailing_lists", "write:survey_responses",
    "write:surveys",
    # Confirmed granted on 3 December, 19:27, after the second round of admin changes.
    "write:mailing_list_contacts", "write:directory_contacts",
]
DEFAULT_SCOPES = " ".join(GRANTED_SCOPES)

# Scopes the ballot might also need but which were NOT granted. The token endpoint names any
# scope the client is not authorised for, so asking for these one at a time says, precisely,
# which ones are missing rather than which calls happen to fail.
EXTRA_SCOPES = [
    "write:participants",
    # read/write:library_messages are NOT real Qualtrics scope names — the token endpoint
    # answers "Invalid, unknown, or malformed scope". Kept out of the probe so the output
    # does not look like a refusal when it is simply a name that does not exist.
    "write:users",
    "manage:all",
]

CANDIDATE_SCOPES = GRANTED_SCOPES + EXTRA_SCOPES


def is_network_error(err):
    """True when the request never reached Qualtrics, so the answer tells us nothing.

    A refusal arrives as an HTTP 400 naming the scope. Anything else — DNS failure, dropped
    connection, timeout — means we did not get an answer at all, and must never be recorded
    as 'the client does not have this scope'. Getting that wrong once already cost a run:
    a momentary DNS failure dropped read:directories from the token and every directory call
    then failed with insufficient_scope, which looked exactly like a withdrawn privilege.
    """
    return bool(err) and not str(err).startswith("HTTP ")


def discover_scopes():
    """Ask for each candidate scope on its own.

    Returns (allowed, refused, unknown). A scope only lands in 'refused' when Qualtrics
    actually said no.
    """
    allowed, refused, unknown = [], [], []
    for sc in CANDIDATE_SCOPES:
        tok, granted, err = get_bearer(sc)
        if not tok and is_network_error(err):
            for pause in (2, 5):                       # the network, not the answer
                time.sleep(pause)
                tok, granted, err = get_bearer(sc)
                if tok or not is_network_error(err):
                    break
        if tok:
            allowed.append(sc)
        elif is_network_error(err):
            unknown.append(sc)
        else:
            refused.append(sc)
    return allowed, refused, unknown


def get_bearer(scope):
    """Client-credentials flow. Returns (token, granted_scope, error)."""
    import base64, urllib.parse
    body = {"grant_type": "client_credentials"}
    if scope:
        body["scope"] = scope
    data = urllib.parse.urlencode(body).encode()
    basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    req = urllib.request.Request(
        OAUTH_URL, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Authorization": "Basic " + basic, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=60) as r:
            payload = json.loads(r.read())
        log({"method": "POST", "path": "/oauth2/token", "status": r.status,
             "request": {"grant_type": "client_credentials", "scope": scope},
             "response": {k: v for k, v in payload.items() if k != "access_token"}})
        return payload.get("access_token"), payload.get("scope", ""), None
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:600]
        log({"method": "POST", "path": "/oauth2/token", "status": e.code,
             "request": {"grant_type": "client_credentials", "scope": scope}, "error": detail})
        return None, "", f"HTTP {e.code} {detail}"
    except Exception as e:
        log({"method": "POST", "path": "/oauth2/token", "status": None, "error": str(e)})
        return None, "", str(e)


DC_HINT = {}


def note_dc(detail):
    """Spot Qualtrics telling us the account lives in a different datacenter."""
    if detail and "datacenter the API user belongs to" in detail:
        import re as _re
        m = _re.search(r"belongs to:\s*([a-z0-9]+)\.qualtrics\.com", detail)
        if m:
            DC_HINT["dc"] = m.group(1)


def record(capability, ok, detail="", advice=""):
    RESULTS.append((capability, ok, detail, advice))
    print(("  PASS  " if ok else "  FAIL  ") + capability + (f"   [{detail}]" if detail else ""))
    return ok


def main():
    import textout
    textout.utf8()
    global BASE, LOG, TOKEN, DC, BEARER, OAUTH_URL
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--email")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--share-with", dest="share_with")
    ap.add_argument("--scope")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--log")
    ap.add_argument("--base-url")
    a = ap.parse_args()

    oauth = bool(CLIENT_ID and CLIENT_SECRET)
    if not (oauth or TOKEN) or not (DC or a.base_url):
        sys.exit("Set QUALTRICS_DATACENTER, plus either QUALTRICS_CLIENT_ID and "
                 "QUALTRICS_CLIENT_SECRET (an OAuth service account) or QUALTRICS_API_TOKEN.")
    root = a.base_url.rstrip("/") if a.base_url else f"https://{DC}.qualtrics.com"
    BASE = root if root.endswith("/API/v3") else root + "/API/v3"
    OAUTH_URL = (root[: -len("/API/v3")] if root.endswith("/API/v3") else root) + "/oauth2/token"
    if a.log:
        LOG = open(a.log, "a", encoding="utf-8")
    log({"method": "RUN", "path": BASE, "status": None,
         "request": {"datacenter": DC or "(base-url override)",
                     "auth": "oauth" if oauth else "api-token"}})
    print(f"Testing {BASE}")
    print("Authenticating as " + ("an OAuth service account" if oauth else "a personal API token") + "\n")

    sid = mlid = None

    # 0 ----------------------------------------------------------------- oauth
    if oauth:
        print("0. Getting an OAuth token")
        tok, granted, err = get_bearer(a.scope or DEFAULT_SCOPES)
        # A network failure here says nothing about the credential. Retry before concluding
        # anything, or one dropped packet sends the whole run down the discovery path.
        for pause in (2, 5, 10):
            if tok or not is_network_error(err):
                break
            print(f"       could not reach Qualtrics ({err}); retrying in {pause}s")
            time.sleep(pause)
            tok, granted, err = get_bearer(a.scope or DEFAULT_SCOPES)
        if not tok and not a.scope:
            print("       the granted set was refused — working out which scopes this client has")
            allowed, refused, unknown = discover_scopes()
            if unknown:
                print("       could not test (network trouble, NOT refused): " +
                      " ".join(unknown))
            if allowed or unknown:
                # Ask for everything not actually refused: a scope we failed to test is far
                # more likely to be granted than not, and leaving it out silently breaks the
                # calls that need it.
                wanted = [s for s in CANDIDATE_SCOPES if s in allowed or s in unknown]
                print("       the token endpoint accepts: " + " ".join(allowed))
                tok, granted, err = get_bearer(" ".join(wanted))
                if not tok and unknown:
                    tok, granted, err = get_bearer(" ".join(allowed))
                if not tok:
                    print("       asking for all of them together failed; trying them singly")
                    for sc in allowed:
                        tok, granted, err = get_bearer(sc)
                        if tok:
                            print(f"       using the single scope {sc}")
                            break
            else:
                print("       the token endpoint accepts NO scope we know of")
                tok, granted, err = get_bearer(None)
                if tok:
                    print("       a token with no scopes was issued; it will not open any "
                          "endpoint")
            SCOPE_REPORT["allowed"] = allowed
            SCOPE_REPORT["refused"] = refused
            SCOPE_REPORT["untested"] = unknown
        BEARER = tok
        if not record("exchange client id and secret for a token", bool(tok), err or "",
                      "The client id or secret is wrong, or the service account is not enabled "
                      "for the client-credentials grant. Send the administrator the exact error "
                      "above and ask them to confirm the credential is active and which grant "
                      "type it allows."):
            return summarise()
        print(f"       scopes granted: {granted or '(none reported)'}")
        if granted:
            missing_now = [x for x in EXTRA_SCOPES[:3] if x in (granted or "")]
            if "write:mailing_list_contacts" not in (granted or ""):
                print("       NOTE: write:mailing_list_contacts was NOT granted. Adding voters "
                      "to a contact\n             list may fail at step 9 — that is the one to "
                      "watch.")

    # 1 -------------------------------------------------------------- identity
    print("\n1. Who the credential belongs to")
    r, code, err = api("GET", "/whoami")
    me = (r or {}).get("result", {})
    ok = record("credential is accepted", bool(me),
                f"HTTP {code}" if not me else me.get("userName", ""),
                "The credential is rejected, or API access is switched off for this account. "
                "Ask the Qualtrics administrator to confirm the service account is active and "
                "has API access. If the error says insufficient_scope, ask for manage:all.")
    if not ok:
        print("\nNothing else can be tested until the credential works.")
        return summarise()
    lib = me.get("userId")
    print(f"       account {me.get('userName')}  ({lib}), brand {me.get('brandId')}, "
          f"data centre {me.get('datacenter')}")

    # 2 ----------------------------------------------------------------- read
    print("\n2. Reading surveys")
    r, code, err = api("GET", "/surveys")
    record("list surveys (read access)", r is not None, f"HTTP {code}",
           "Ask for read access to surveys for this account's API token.")

    # 3 --------------------------------------------------------------- create
    print("\n3. Creating a survey")
    r, code, err = api("POST", "/survey-definitions",
                       {"SurveyName": MARK, "Language": "EN", "ProjectCategory": "CORE"})
    sid = ((r or {}).get("result") or {}).get("SurveyID")
    block = ((r or {}).get("result") or {}).get("DefaultBlockID")
    if not record("create a survey", bool(sid), f"HTTP {code}" + (f" {err[:120]}" if err else ""),
                  "The ballot cannot be built without this. If the error mentions "
                  "insufficient_scope, ask the administrator to add write:surveys to the "
                  "service account's OAuth client."):
        return summarise()
    print(f"       created {sid}")

    # 4 ------------------------------------------------------------ questions
    print("\n4. Adding a question")
    q = {"QuestionText": "Test question - safe to delete", "DataExportTag": "TEST1",
         "QuestionType": "MC", "Selector": "SAVR", "SubSelector": "TX",
         "Configuration": {"QuestionDescriptionOption": "UseText"},
         "Choices": {"1": {"Display": "Yes"}, "2": {"Display": "No"}, "3": {"Display": "Abstain"}},
         "ChoiceOrder": ["1", "2", "3"], "Language": []}
    r, code, err = api("POST", f"/survey-definitions/{sid}/questions?blockId={block}", q)
    record("add a question", r is not None, f"HTTP {code}",
           "Ask for write access to survey definitions.")

    # 5 ------------------------------------------- the four security settings
    print("\n5. The security settings the ballot depends on")
    r, code, err = api("GET", f"/survey-definitions/{sid}/options")
    opts = (r or {}).get("result")
    if record("read survey options", opts is not None, f"HTTP {code}",
              "Ask for access to survey options."):
        want = {"SurveyProtection": "ByInvitation", "BallotBoxStuffingPrevention": "true",
                "AnonymizeResponse": "Yes", "NoIndex": "Yes"}
        opts.update(want)
        r, code, err = api("PUT", f"/survey-definitions/{sid}/options", opts)
        record("write survey options", r is not None, f"HTTP {code}",
               "Ask for write access to survey options.")
        r, _, _ = api("GET", f"/survey-definitions/{sid}/options")
        back = (r or {}).get("result", {})
        for k, v in want.items():
            got = str(back.get(k, "")).lower()
            record(f"setting stuck: {k} = {v}", got == v.lower(), f"stored as {back.get(k)!r}",
                   f"The account accepted the call but did not store {k}. This may be a brand "
                   "policy. Ask whether the setting is locked for this account.")

    # 6 ------------------------------------------------------------- activate
    print("\n6. Opening and closing the survey")
    r, code, err = api("PUT", f"/surveys/{sid}", {"isActive": True})
    ok = record("open the survey for responses", r is not None, f"HTTP {code}",
                "Ask for permission to activate surveys through the API.")
    if ok:
        closed, code2, err2 = None, None, None
        for wait in (0, 3, 8):            # a just-activated survey can need a moment
            if wait:
                time.sleep(wait)
            closed, code2, err2 = api("PUT", f"/surveys/{sid}", {"isActive": False})
            if closed is not None:
                break
        if not record("close the survey to new responses", closed is not None,
                      f"HTTP {code2}",
                      "This matters: the ballot must be closable before the meeting ends. "
                      "The fallback below was tried automatically."):
            # Fallback: expire the survey through its options. The options schema wants
            # SurveyExpiration as a mode string plus separate date fields.
            now = datetime.datetime.now()
            past = (now - datetime.timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
            start = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            done = False
            for mode, extra in (("on", {"SurveyExpirationDate": past}),
                                ("DateRange", {"SurveyStartDate": start,
                                               "SurveyExpirationDate": past})):
                r3, code3, err3 = api("GET", f"/survey-definitions/{sid}/options")
                o3 = (r3 or {}).get("result") or {}
                o3["SurveyExpiration"] = mode
                o3.update(extra)
                r4, code4, err4 = api("PUT", f"/survey-definitions/{sid}/options", o3)
                if r4 is not None:
                    chk, _, _ = api("GET", f"/survey-definitions/{sid}/options")
                    got = ((chk or {}).get("result") or {}).get("SurveyExpirationDate")
                    done = bool(got)
                    if done:
                        print(f"       closed it by setting an expiry ({mode} -> {got})")
                        break
            record("fallback: close it by setting an expiry instead", done,
                   "" if done else f"HTTP {code4}",
                   "Neither route closes the ballot. Ask the administrator why the service "
                   "account may activate a survey but not deactivate it (error USI_2.1, "
                   "privilege-style error), quoting a request id from the log.")

    # 7 ------------------------------------------------------- response count
    print("\n7. Reading the response count")
    r, code, err = api("GET", f"/surveys/{sid}")
    counts = ((r or {}).get("result") or {}).get("responseCounts")
    record("read response counts", counts is not None, f"HTTP {code}",
           "Needed to watch the count during the vote. Ask for read access to survey metadata.")

    # 8 --------------------------------------------------------------- export
    print("\n8. Exporting responses")
    r = None
    for wait in (0, 4, 8, 15):      # a newly created survey is not immediately exportable
        if wait:
            print(f"       not ready yet; waiting {wait}s and trying again")
            time.sleep(wait)
        r, code, err = api("POST", f"/surveys/{sid}/export-responses",
                           {"format": "csv", "useLabels": True})
        if r is not None or "Survey not found" not in str(err):
            break
    pid = ((r or {}).get("result") or {}).get("progressId")
    if record("start a response export", bool(pid), f"HTTP {code}",
              "Needed to download the ballots. If this says 'Survey not found' even after the "
              "retries, the export service is not seeing surveys the service account owns — "
              "worth raising with the administrator, quoting the request id in the log."):
        for _ in range(30):
            r, code, err = api("GET", f"/surveys/{sid}/export-responses/{pid}")
            st = ((r or {}).get("result") or {}).get("status")
            if st in ("complete", "failed"):
                break
            time.sleep(1)
        fid = ((r or {}).get("result") or {}).get("fileId")
        if fid:
            blob, code, err = api("GET", f"/surveys/{sid}/export-responses/{fid}/file", raw=True)
            record("download the export file", blob is not None,
                   f"{len(blob) if blob else 0} bytes",
                   "Ask for access to download exported response files.")
        else:
            record("download the export file", False, f"status {st}",
                   "The export never finished. Report this to the administrator.")

    # 9 -------------------------------------------------------- contact lists
    if a.email:
        print("\n9. Contact lists and invitations  (XM Directory API)")
        r, code, err = api("GET", "/directories")
        dirs = ((r or {}).get("result") or {}).get("elements") or []
        if not record("list directories", bool(dirs), f"HTTP {code}",
                      "The contact list lives in a directory (a POOL_... id). Without this the "
                      "app cannot build the voter list. Ask for read:directories, or supply the "
                      "directory id by hand."):
            dirid = None
        else:
            default = next((d for d in dirs if d.get("isDefault")), dirs[0])
            dirid = default.get("directoryId") or default.get("id")
            print(f"       using directory {dirid}  ({default.get('name')})")
        if dirid:
            r, code, err = api("POST", f"/directories/{dirid}/mailinglists",
                               {"name": MARK, "ownerId": lib})
            mlid = ((r or {}).get("result") or {}).get("mailingListId") or \
                   ((r or {}).get("result") or {}).get("id")
            if record("create a contact list", bool(mlid), f"HTTP {code}",
                      "If the error names required privilege(s) such as AccessXMDirectory or "
                      "ManageMailingLists, these are ACCOUNT PRIVILEGES on the service account, "
                      "not OAuth scopes — the administrator sets them on the user, not on the "
                      "OAuth client. Ask for both by name."):
                r, code, err = api(
                    "POST", f"/directories/{dirid}/mailinglists/{mlid}/contacts",
                    {"firstName": "Test", "lastName": "Voter", "email": a.email})
                record("add a contact to the list", r is not None, f"HTTP {code}",
                       "This most likely needs the scope write:mailing_list_contacts, which "
                       "was not granted. Ask for it by name — without it the app cannot load "
                       "the voter list from a file.")
            DIR_STATE["dirid"] = dirid
            DIR_STATE["mlid"] = mlid

        if mlid and a.send:
            r, code, err = api("POST", f"/libraries/{lib}/messages",
                               {"category": "invite", "description": MARK,
                                "messages": {"en": "<p>Test message - safe to delete. "
                                                   "${l://SurveyLink?d=Open}</p>"}})
            mid = ((r or {}).get("result") or {}).get("id")
            record("create a library message", bool(mid), f"HTTP {code}",
                   "The invitation needs a message in the library first. If this fails with "
                   "insufficient_scope, ask for write:libraries on the library the service "
                   "account owns.")
            if mid:
                api("PUT", f"/surveys/{sid}", {"isActive": True})
                r, code, err = api("POST", "/distributions", {
                    "message": {"libraryId": lib, "messageId": mid},
                    "recipients": {"mailingListId": mlid},
                    "header": {"fromEmail": "noreply@qemailserver.com",
                               "fromName": "API access test", "subject": MARK},
                    "surveyLink": {"surveyId": sid, "type": "Individual"},
                    "sendDate": datetime.datetime.now(datetime.timezone.utc)
                                .strftime("%Y-%m-%dT%H:%M:%SZ")})
                record("send an invitation email", r is not None, f"HTTP {code}",
                       "Ask for write:distributions.")
                print(f"       check {a.email} — the message may take a few minutes")
        elif mlid:
            print("       (skipped actually sending; add --send to test delivery)")
    else:
        print("\n9. Contact lists and invitations — skipped (pass --email name.1234@osu.edu to test)")

    # 9b ----------------------------------------------- who can see what it made
    print("\n9b. Who owns what the service account creates")
    print("       Surveys this credential creates belong to the service account, not to you.")
    print("       You will not see them in your own Qualtrics unless they are shared back.")
    if a.share_with:
        target = a.share_with
        if target in ("UR_yourIdHere", "UR_xxxxx", "UR_..."):
            record("share a survey with your own account", False, "placeholder id",
                   "That was the example id from the instructions, not a real one. Find yours "
                   "in your own Qualtrics account under Account Settings > Qualtrics IDs — the "
                   "User row, starting UR_ — and pass that.")
            target = None
        elif target.startswith("UR_"):
            print(f"       using the user id you gave: {target}")
        elif "@" in target:
            r, code, err = api("GET", "/users")
            users = ((r or {}).get("result") or {}).get("elements") or []
            hit = next((u for u in users
                        if target.lower() in str(u.get("username", "")).lower()
                        or target.lower() in str(u.get("email", "")).lower()), None)
            if hit:
                target = hit.get("id")
                print(f"       resolved {a.share_with} to {target}")
            else:
                record("find your user id by email", False, f"HTTP {code}",
                       "Listing brand users needs admin rights the service account does not "
                       "have. This does not matter: pass --share-with with your own UR_... id "
                       "instead, from Account Settings > Qualtrics IDs in your Qualtrics "
                       "account. Then the sharing test can run.")
                target = None
        if target:
            perms = {"surveyDefinitionManipulation": {"copySurveyQuestions": True,
                                                      "editSurveyFlow": True,
                                                      "useBlocks": True, "useSkipLogic": True,
                                                      "useConjoint": True, "useTriggers": True,
                                                      "useQuotas": True, "setSurveyOptions": True,
                                                      "editQuestions": True,
                                                      "deleteSurveyQuestions": True},
                     "surveyManagement": {"editSurveys": True, "activateSurveys": True,
                                          "deactivateSurveys": True, "copySurveys": True,
                                          "distributeSurveys": True, "deleteSurveys": False,
                                          "translateSurveys": True},
                     "response": {"editSurveyResponses": True, "createResponseSets": True,
                                  "viewResponseId": True, "useCrossTabs": True,
                                  "downloadSurveyResults": True, "viewSurveyResults": True,
                                  "filterSurveyResults": True, "viewPersonalData": True}}
            r, code, err = api("POST", f"/surveys/{sid}/permissions/collaborations",
                               {"recipientId": target, "permissions": perms})
            record("share a survey with your own account", r is not None, f"HTTP {code}",
                   "Without this, surveys the service account makes are invisible to you in "
                   "the Qualtrics website. Ask the administrator how to grant collaboration, "
                   "or plan to work entirely through the app.")
    else:
        print("       (pass --share-with your UR_... id or email to test sharing it back)")

    # 10 ------------------------------------------------------------- cleanup
    print("\n10. Cleaning up")
    if a.keep:
        print(f"       keeping survey {sid}" + (f" and contact list {mlid}" if mlid else ""))
    else:
        if mlid and DIR_STATE.get("dirid"):
            _, code, _ = api("DELETE",
                             f"/directories/{DIR_STATE['dirid']}/mailinglists/{mlid}")
            record("delete the test contact list", code in (200, 204), f"HTTP {code}",
                   "Delete it by hand in the website; not needed for the ballot.")
        _, code, _ = api("DELETE", f"/survey-definitions/{sid}")
        record("delete the test survey", code in (200, 204), f"HTTP {code}",
               "The service account cannot delete its own surveys. Not fatal — the app never "
               "needs to — but test surveys will accumulate and an administrator has to clear "
               "them. Worth asking whether that is intended.")
    return summarise()


def scope_block():
    """What the token endpoint said about scopes, and what to ask for."""
    if not SCOPE_REPORT:
        return []
    allowed = SCOPE_REPORT.get("allowed") or []
    need = ["read:users", "read:surveys", "write:surveys", "read:survey_responses",
            "write:survey_responses", "read:mailing_lists", "write:mailing_lists",
            "write:mailing_list_contacts", "read:distributions", "write:distributions",
            "read:libraries", "write:libraries"]
    missing = [] if "manage:all" in allowed else [n for n in need if n not in allowed]
    out = ["", "OAuth scopes, as far as the token endpoint will say:",
           "  accepted: " + (" ".join(allowed) if allowed else "(none of the ones tried)"),
           "  refused:  " + " ".join(SCOPE_REPORT.get("refused") or [])]
    if missing:
        out += ["", "ASK THE ADMINISTRATOR FOR THESE, by name, on the OAuth client for",
                "asc-soc-qualtrics@osu.edu#osu:"]
        out += [f"      {n}" for n in missing]
        out += ["  (OSU cannot grant manage:all on a service account, so ask for these "
                "by name.)"]
    return out, missing


def summarise():
    print("\n" + "=" * 72)
    if DC_HINT.get("dc"):
        d = DC_HINT["dc"]
        print()
        print("  !!  WRONG DATACENTER. Qualtrics says this account lives in " + d + ".")
        print("  !!  Several calls were proxied and some refused outright because of it.")
        print("  !!  Set QUALTRICS_DATACENTER=" + d + " and run this again before reading")
        print("  !!  anything below as a real result.")
        print()
    fails = [r for r in RESULTS if not r[1]]
    print(f"{len(RESULTS) - len(fails)} of {len(RESULTS)} checks passed.")
    sb = scope_block()
    missing = sb[1] if sb else []
    lines = sb[0] if sb else []
    if fails:
        print("\nWhat failed, and what to ask for:\n")
        for cap, _, detail, advice in fails:
            print(f"  * {cap}" + (f"  ({detail})" if detail else ""))
            if advice:
                for line in _wrap(advice, 68):
                    print(f"      {line}")
            print()
    for line in lines:
        print(line)
    if not fails and not missing:
        print("\nEverything the ballot needs is available. Go ahead with the dry run.")
        return 0
    if not fails and missing:
        print("\nEvery call that could be tried worked, but the scopes above are missing, so "
              "the\nreal endpoints will refuse. Get the scopes added, then run this again.")
        return 1
    print("\nSend the lines above to the Qualtrics administrator, with your account name and "
          "the\ndate, and attach the --log file: it has the exact requests and responses.")
    return 1


def _wrap(text, width):
    words, line, out = text.split(), "", []
    for w in words:
        if len(line) + len(w) + 1 > width:
            out.append(line); line = w
        else:
            line = (line + " " + w).strip()
    if line:
        out.append(line)
    return out


if __name__ == "__main__":
    sys.exit(main())
