#!/usr/bin/env python3
"""
cleanup_tests.py — delete the leftover "API ACCESS TEST" surveys.

Earlier access checks could not delete the surveys they created, because the service account
lacked the privilege. It has it now, so these can be cleared out. This script touches nothing
else: it only deletes surveys whose name begins with the test prefix, and it shows you what
it would do before it does anything.

    export QUALTRICS_CLIENT_ID=...  QUALTRICS_CLIENT_SECRET=...  QUALTRICS_DATACENTER=pdx1
    python3 cleanup_tests.py              # list what would go
    python3 cleanup_tests.py --delete     # actually delete them

Standard library only.
"""
import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

PREFIX = "API ACCESS TEST"
# Only scopes the service account actually holds. The token endpoint refuses the whole
# request if any one scope is not granted, so asking for a convenient extra fails everything.
SCOPES = "read:surveys write:surveys"


def base_url():
    dc = os.environ.get("QUALTRICS_DATACENTER", "").strip() or "pdx1"
    return f"https://{dc}.qualtrics.com/API/v3"


def call(method, path, token=None, body=None, basic=None, form=None):
    url = path if path.startswith("http") else base_url() + path
    data, headers = None, {"Accept": "application/json"}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if basic:
        headers["Authorization"] = "Basic " + base64.b64encode(basic.encode()).decode()
    elif token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"raw": raw[:400]}


def bearer():
    cid = os.environ.get("QUALTRICS_CLIENT_ID", "").strip()
    sec = os.environ.get("QUALTRICS_CLIENT_SECRET", "").strip()
    if not cid or not sec:
        sys.exit("Set QUALTRICS_CLIENT_ID and QUALTRICS_CLIENT_SECRET first.")
    host = base_url().rsplit("/API/v3", 1)[0]
    st, body = call("POST", host + "/oauth2/token", basic=f"{cid}:{sec}",
                    form={"grant_type": "client_credentials", "scope": SCOPES})
    if st != 200 or "access_token" not in body:
        sys.exit(f"Could not get a token ({st}): {json.dumps(body)[:300]}")
    return body["access_token"]


def main():
    import textout
    textout.utf8()
    ap = argparse.ArgumentParser()
    ap.add_argument("--delete", action="store_true",
                    help="actually delete; without it, only list")
    ap.add_argument("--prefix", default=PREFIX)
    args = ap.parse_args()

    tok = bearer()
    found, nxt = [], "/surveys"
    while nxt:
        st, body = call("GET", nxt, token=tok)
        if st != 200:
            sys.exit(f"Could not list surveys ({st}): {json.dumps(body)[:300]}")
        res = body.get("result", {})
        for s in res.get("elements", []):
            if (s.get("name") or "").startswith(args.prefix):
                found.append(s)
        nxt = res.get("nextPage")

    if not found:
        print(f"Nothing to clean up: no surveys named {args.prefix!r}.")
        return 0

    print(f"{len(found)} test survey(s) named {args.prefix!r}:\n")
    for s in found:
        print(f"  {s['id']}   active={str(s.get('isActive')):5}  {s.get('lastModified', '')[:19]}"
              f"  {s.get('name')}")
    if not args.delete:
        print("\nNothing deleted. Re-run with --delete to remove them.")
        return 0

    print()
    failed = 0
    for s in found:
        sid = s["id"]
        if s.get("isActive"):
            call("PUT", f"/surveys/{sid}", token=tok, body={"isActive": False})
        st, body = call("DELETE", f"/survey-definitions/{sid}", token=tok)
        if st == 200:
            print(f"  deleted  {sid}")
        else:
            failed += 1
            err = (body.get("meta", {}).get("error", {}) or {})
            print(f"  FAILED   {sid}  ({st}) {err.get('errorCode', '')} "
                  f"{err.get('errorMessage', json.dumps(body)[:120])}")
    print(f"\n{len(found) - failed} deleted, {failed} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
