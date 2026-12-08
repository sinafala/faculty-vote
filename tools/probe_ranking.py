#!/usr/bin/env python3
"""
probe_ranking.py — which ranking-question definitions does Qualtrics accept?

3.0.1's ranking question was refused (QMST_1: a Rank Order question does not take the
"SAVR" selector, or Answers). The definition had never been sent to Qualtrics before:
api_check.py only ever made a multiple-choice question. This tries each candidate
definition on one throwaway survey, reads back what Qualtrics stored, deletes the survey,
and writes the findings to a JSON file. Nothing is sent to anyone.

    ~/.venvs/faculty-vote/bin/python tools/probe_ranking.py --out ranking-probe.json

The client id and secret are read from QUALTRICS_CLIENT_ID and QUALTRICS_CLIENT_SECRET, or
asked for (the secret without echo). They are never printed or written.
"""
import argparse
import datetime
import getpass
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import textout
from qualtrics import Qualtrics, QualtricsError

NAMES = ["Test Candidate A", "Test Candidate B", "Test Candidate C"]
TEXT = ("Rank the candidates in order of preference (1 = most preferred). "
        "You may leave a candidate unranked.")


def ranking(selector, subselector):
    q = {"QuestionText": TEXT, "DataExportTag": f"RANK_{selector}_{subselector or 'none'}",
         "QuestionType": "RO", "Selector": selector,
         "Configuration": {"QuestionDescriptionOption": "UseText"},
         "QuestionDescription": "Preference ranking",
         "Choices": {str(i + 1): {"Display": n} for i, n in enumerate(NAMES)},
         "ChoiceOrder": [str(i + 1) for i in range(len(NAMES))],
         "Validation": {"Settings": {"ForceResponse": "OFF", "Type": "None"}},
         "Language": []}
    if subselector:
        q["SubSelector"] = subselector
    return q


#: The definitions to try, most likely first. Radio buttons (RB) and select boxes (SB) both
#: let a voter leave a candidate unranked; drag-and-drop (DND) does not, so it is not tried.
CANDIDATES = [("RB", "TX"), ("RB", None), ("SB", "TX"), ("SB", None)]


def main():
    textout.utf8()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="ranking-probe.json", help="where the findings go")
    ap.add_argument("--datacenter", default=os.environ.get("QUALTRICS_DATACENTER", "pdx1"))
    a = ap.parse_args()
    cid = os.environ.get("QUALTRICS_CLIENT_ID") or input("Qualtrics client id: ").strip()
    secret = (os.environ.get("QUALTRICS_CLIENT_SECRET")
              or getpass.getpass("Qualtrics client secret (not shown): ").strip())
    q = Qualtrics(cid, secret, a.datacenter)

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    r = q.call("POST", "/survey-definitions", {"SurveyName": f"API ACCESS TEST — ranking "
                                                             f"probe {stamp}",
                                               "Language": "EN", "ProjectCategory": "CORE"})
    sid, block = r["SurveyID"], r["DefaultBlockID"]
    print(f"Made the throwaway survey {sid}.")
    findings = {"when": stamp, "survey": sid, "tried": []}
    try:
        for selector, sub in CANDIDATES:
            label = f"RO / {selector} / {sub or '(no SubSelector)'}"
            sent = ranking(selector, sub)
            entry = {"definition": label, "sent": sent}
            try:
                made = q.call("POST", f"/survey-definitions/{sid}/questions?blockId={block}",
                              sent)
                qid = made.get("QuestionID")
                stored = q.call("GET", f"/survey-definitions/{sid}/questions/{qid}")
                entry.update(accepted=True, question_id=qid, stored=stored)
                print(f"  accepted   {label}  -> {qid}: Selector {stored.get('Selector')!r}, "
                      f"SubSelector {stored.get('SubSelector')!r}, "
                      f"Validation {json.dumps((stored.get('Validation') or {}).get('Settings'))}")
            except QualtricsError as e:
                entry.update(accepted=False, error=str(e))
                print(f"  REFUSED    {label}: {str(e).splitlines()[-1][:160]}")
            findings["tried"].append(entry)
    finally:
        try:
            q.delete_survey(sid)
            print(f"Deleted the throwaway survey {sid}.")
            findings["deleted"] = True
        except QualtricsError as e:
            print(f"Could not delete {sid} ({e}); cleanup_tests.py removes it.")
            findings["deleted"] = False
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(findings, fh, indent=2, ensure_ascii=False)
        print(f"The findings are in {os.path.abspath(a.out)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
