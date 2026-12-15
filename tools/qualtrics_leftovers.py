#!/usr/bin/env python3
"""
qualtrics_leftovers.py — what does the service account still hold in Qualtrics?

Sealing a vote deletes its survey and its contact lists from Qualtrics, once its record
verifies on this computer, and abandoning a vote deletes them too. So between votes the
service account should hold nothing. This lists every survey and every contact list it
holds, so that can be checked, and removes what a test or a lost folder left behind.

    ~/.venvs/faculty-vote/bin/python tools/qualtrics_leftovers.py             # list only
    ~/.venvs/faculty-vote/bin/python tools/qualtrics_leftovers.py --delete SV_abc CG_def

--delete removes exactly the ids named (SV_… a survey, CG_… a contact list): it shows them
all and asks once, then deletes them and lists what is left. Nothing is ever deleted by
name or pattern. Deleting a survey deletes its responses: never name a vote whose ballots
have not been downloaded.

The client id and secret come from QUALTRICS_CLIENT_ID and QUALTRICS_CLIENT_SECRET, or are
asked for (the secret without echo); they are never printed or written down.
"""
import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import textout
from qualtrics import Qualtrics, QualtricsError


def pages(q, path):
    """Every element of a paged Qualtrics listing."""
    out = []
    while path:
        r = q.call("GET", path)
        out += r.get("elements") or []
        path = r.get("nextPage")
    return out


def main():
    textout.utf8()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--delete", nargs="+", metavar="ID", default=[],
                    help="survey ids (SV_…) and contact-list ids (CG_…) to delete")
    ap.add_argument("--datacenter", default=os.environ.get("QUALTRICS_DATACENTER", "pdx1"))
    ap.add_argument("--base-url", help=argparse.SUPPRESS)       # the stand-in, for testing
    a = ap.parse_args()
    cid = os.environ.get("QUALTRICS_CLIENT_ID") or input("Qualtrics client id: ").strip()
    secret = (os.environ.get("QUALTRICS_CLIENT_SECRET")
              or getpass.getpass("Qualtrics client secret (not shown): ").strip())
    q = Qualtrics(cid, secret, a.datacenter, base_url=a.base_url)

    surveys = pages(q, "/surveys")
    dirid, dirname = q.default_directory()
    lists = pages(q, f"/directories/{dirid}/mailinglists")
    print(f"\nSurveys the service account holds: {len(surveys)}")
    for s in surveys:
        print(f"  {s.get('id')}   {'open  ' if s.get('isActive') else 'closed'}   "
              f"{(s.get('lastModified') or '')[:10]}   {s.get('name')}")
    print(f"\nContact lists in {dirname}: {len(lists)}")
    for m in lists:
        print(f"  {m.get('mailingListId')}   {m.get('name')}")
    if not surveys and not lists:
        print("\nNothing is left in Qualtrics.")

    known = {s.get("id"): s.get("name") for s in surveys}
    known.update({m.get("mailingListId"): m.get("name") for m in lists})
    named = list(dict.fromkeys(a.delete))
    missing = [i for i in named if i not in known]
    for ident in missing:
        print(f"\n{ident} is not in the lists above (already gone?); it is left alone.")
    todo = [i for i in named if i in known]
    if not todo:
        return 0
    print(f"\nTo delete, for good ({len(todo)}):")
    for ident in todo:
        print(f"  {ident}   {known[ident]}")
    if input(f"\nDelete all {len(todo)} of these from Qualtrics? Type yes: ").strip().lower() \
            != "yes":
        print("Nothing deleted.")
        return 0
    failed = 0
    for ident in todo:
        try:
            if ident.startswith("SV_"):
                q.delete_survey(ident)
            else:
                q.delete_contact_list(dirid, ident)
            print(f"  deleted   {ident}")
        except QualtricsError as e:
            failed += 1
            print(f"  NOT deleted   {ident}: {e}")
    left_s, left_l = pages(q, "/surveys"), pages(q, f"/directories/{dirid}/mailinglists")
    print(f"\nDeleted {len(todo) - failed} of {len(todo)}. Left in Qualtrics now: "
          f"{len(left_s)} survey(s), {len(left_l)} contact list(s).")
    for s in left_s:
        print(f"  {s.get('id')}   {s.get('name')}")
    for m in left_l:
        print(f"  {m.get('mailingListId')}   {m.get('name')}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
