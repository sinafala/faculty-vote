#!/usr/bin/env python3
"""
report.py — checks on an export, and the written result of a vote.

check_export(path)        -> list of (level, message); level is "ok", "note" or "PROBLEM"
build_report(...)         -> (plain text, html)

The counting itself lives in tally.py; this module only inspects and presents it.
"""
import csv, datetime, html, os
from fractions import Fraction

import tally

IDENTIFIER_COLUMNS = ["RecipientEmail", "RecipientFirstName", "RecipientLastName",
                      "IPAddress", "ExternalReference", "LocationLatitude", "LocationLongitude"]
RULE = ("A candidate qualifies when more than half of the Yes + No votes cast for them are Yes; "
        "abstentions are not votes. Qualifying candidates are ordered by head-to-head wins "
        "against the other qualifying candidates (a tie counting one half), then by total "
        "head-to-head votes received, then by Yes votes. Anything still tied goes to one revote "
        "among the tied candidates, and then to the chair.")


def check_export(path, eligible=None):
    """Look over an export before it is counted. Returns a list of (level, message)."""
    out = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    if len(rows) < 4:
        return [("PROBLEM", "This file has no ballots in it.")]
    header = rows[0]
    found = [c for c in IDENTIFIER_COLUMNS if c in header]
    if found:
        out.append(("PROBLEM", "The export carries voter identifiers (" + ", ".join(found) +
                    "). Anonymize responses was not switched on when these ballots were cast, "
                    "so the ballot was not secret."))
    else:
        out.append(("ok", "No voter identifiers in the export — the ballot was anonymous."))

    with open(path, newline="", encoding="utf-8-sig") as fh:
        names, ballots, left_out = tally.read_qualtrics_full(fh, quiet=True)
    out.append(("ok", f"{len(names)} candidates detected: " + ", ".join(names)))
    out.append(("ok", f"{len(ballots)} ballots in the file."))
    if left_out:
        out.append(("note", left_out_text(left_out)))

    a = tally.analyze(names, ballots)
    if a["spoiled"]:
        out.append(("note", f"{a['spoiled']} ballot(s) had a ranking that cannot be read as an "
                            "order (the same candidate named in two places, or, in the older "
                            "form, two candidates given the same rank). Their offer votes "
                            "still count; their rankings do not."))
    blank = sum(1 for b in ballots
                if not any((b.get(f"yes_{n}") or "").strip() for n in names))
    if blank:
        out.append(("note", f"{blank} ballot(s) answered none of the offer questions."))
    unranked = sum(1 for b in ballots
                   if not any((b.get(f"rank_{n}") or "").strip() for n in names))
    if unranked:
        out.append(("note", f"{unranked} ballot(s) ranked nobody. That is allowed; those ballots "
                            "count towards the offer votes only."))
    if eligible:
        if len(ballots) > eligible:
            out.append(("PROBLEM", f"There are more ballots ({len(ballots)}) than eligible "
                                   f"faculty ({eligible})."))
        quorum = -(-eligible // 2)
        if len(ballots) < quorum:
            out.append(("PROBLEM", f"Below quorum: {len(ballots)} ballots against a quorum of "
                                   f"{quorum} (half of {eligible})."))
        else:
            out.append(("ok", f"Quorum met: {len(ballots)} ballots against a quorum of {quorum}."))
    return out


def _decided_by(key, a, b):
    for i, label in enumerate(("head-to-head wins", "total head-to-head votes", "Yes votes")):
        if key[a][i] != key[b][i]:
            return label
    return "TIED on all three tests"


def status_line(a, revote=False):
    """One sentence saying what the vote decided. revote: this is the revote, the only one
    the procedure allows, so anything still tied goes to the chair."""
    if not a["qualified"]:
        return ("No candidate qualifies. The recommendation is that no offer be made; the chair "
                "consults the dean on whether the search continues.")
    if a["tied"] and revote:
        g = a["tied"][0]
        still = (" and ".join(g) + " are still tied on head-to-head wins, total head-to-head "
                 "votes and Yes votes. The procedure allows one revote, so the chair decides.")
        if a["order"][:len(g)] == g:
            return "STILL TIED AFTER THE REVOTE: " + still
        return "Top candidate decided. STILL TIED AFTER THE REVOTE: " + still
    if a["tied"]:
        g = a["tied"][0]
        if a["order"][:len(g)] == g:
            return ("REVOTE REQUIRED between " + " and ".join(g) + ": they are tied on "
                    "head-to-head wins, total head-to-head votes and Yes votes.")
        return ("Top candidate decided. REVOTE REQUIRED between " + " and ".join(g) +
                ": tied on all three tests.")
    return "Order decided; no revote needed."


def left_out_text(left_out):
    """One sentence on the responses that are not voters' ballots, and are not counted."""
    kinds = sorted({s for _, s in left_out})
    rows = ", ".join(str(n) for n, _ in left_out[:12]) + (" …" if len(left_out) > 12 else "")
    return (f"{len(left_out)} response(s) in the file are not ballots from voters (Qualtrics "
            f"marks them {', '.join(repr(k) for k in kinds)}; rows {rows}) and are not counted. "
            f"A preview of the survey, or a test response, is kept by Qualtrics like a ballot.")


def build_report(path, eligible=None, title="Faculty candidate ballot", survey_id=None,
                 checks=None, revote=False):
    """Returns (text, html) for a finished vote. revote: it is the revote (status_line)."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        names, ballots, left_out = tally.read_qualtrics_full(fh, quiet=True)
    a = tally.analyze(names, ballots)
    checks = checks if checks is not None else check_export(path, eligible)
    when = datetime.datetime.now().strftime("%d %B %Y, %H:%M")
    q, key, P = a["qualified"], a["key"], a["pairwise"]
    order = a["order"]
    pairs = [(x, y) for i, x in enumerate(names) for y in names[i + 1:]]

    L = []
    L.append(title)
    L.append(f"Counted {when}" + (f"   ·   survey {survey_id}" if survey_id else ""))
    L.append("")
    L.append(f"Ballots received: {len(ballots)}" +
             (f" of {eligible} eligible faculty (quorum {-(-eligible // 2)})" if eligible else ""))
    if left_out:
        L.append("Not counted: " + left_out_text(left_out))
    L.append("")
    L.append("Support for an offer")
    L.append(f"  {'candidate'.ljust(28)}{'yes':>5}{'no':>5}{'abstain':>9}   outcome")
    for n in names:
        ab = len(ballots) - a["yes"][n] - a["no"][n]
        mark = "QUALIFIES" if n in q else "does not qualify — not ranked"
        L.append(f"  {n.ljust(28)}{a['yes'][n]:>5}{a['no'][n]:>5}{ab:>9}   {mark}")
    L.append("")
    L.append("Head-to-head counts")
    for x, y in pairs:
        used = "" if (x in q and y in q) else "   (not counted — a candidate here did not qualify)"
        L.append(f"  {x} {P[(x, y)]} — {P[(y, x)]} {y}{used}")
    L.append("")
    if q:
        L.append("Ranking of qualifying candidates")
        L.append(f"  {'#':<4}{'candidate'.ljust(28)}{'h2h wins':>10}{'h2h votes':>11}{'yes':>6}")
        for i, n in enumerate(order, 1):
            w = key[n][0]
            L.append(f"  {i:<4}{n.ljust(28)}{float(w):>10.1f}{key[n][1]:>11}{key[n][2]:>6}")
        for x, y in zip(order, order[1:]):
            L.append(f"  {x} placed above {y} by: {_decided_by(key, x, y)}")
        if a["condorcet"]:
            L.append(f"  {a['condorcet'][0]} beats every other qualifying candidate head-to-head.")
    L.append("")
    L.append("RESULT: " + status_line(a, revote))
    L.append("")
    L.append("Checks on the data")
    for level, msg in checks:
        L.append(f"  [{level}] {msg}")
    L.append("")
    L.append("Rule applied: " + RULE)
    text = "\n".join(L)

    e = html.escape
    OUT = " class='out' style='color:#888;text-decoration:line-through'"
    rows_a = "".join(
        f"<tr{'' if n in q else OUT}><td>{e(n)}</td><td>{a['yes'][n]}</td>"
        f"<td>{a['no'][n]}</td><td>{len(ballots) - a['yes'][n] - a['no'][n]}</td>"
        f"<td>{'QUALIFIES' if n in q else 'does not qualify'}</td></tr>" for n in names)
    rows_p = "".join(
        f"<tr{'' if (x in q and y in q) else OUT}><td>{e(x)} vs {e(y)}</td>"
        f"<td>{P[(x, y)]}</td><td>{P[(y, x)]}</td>"
        f"<td>{e(x) if P[(x, y)] > P[(y, x)] else (e(y) if P[(y, x)] > P[(x, y)] else 'tied')}</td>"
        f"<td>{'counted' if (x in q and y in q) else 'not counted'}</td></tr>" for x, y in pairs)
    rows_r = "".join(
        f"<tr><td>{i}</td><td>{e(n)}</td><td>{float(key[n][0]):.1f}</td><td>{key[n][1]}</td>"
        f"<td>{key[n][2]}</td></tr>" for i, n in enumerate(order, 1))
    steps = "".join(f"<li>{e(x)} placed above {e(y)} by <b>{_decided_by(key, x, y)}</b></li>"
                    for x, y in zip(order, order[1:]))
    chk = "".join(f"<li class='{'bad' if l == 'PROBLEM' else ('note' if l == 'note' else '')}'>"
                  f"<b>{l}</b> — {e(m)}</li>" for l, m in checks)
    bad = any(l == "PROBLEM" for l, _ in checks)
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(title)}</title><style>
 body{{font:15px/1.5 -apple-system,Segoe UI,Arial,sans-serif;max-width:50em;margin:2.5em auto;padding:0 1.5em;color:#222}}
 h1{{font-size:1.6em;color:#1f3864;margin-bottom:.1em}} h2{{font-size:1.1em;color:#1f3864;margin-top:1.8em}}
 .sub{{color:#666;margin-top:0}} table{{border-collapse:collapse;width:100%;margin:.4em 0}}
 th,td{{border:1px solid #bbb;padding:5px 9px;text-align:left}} th{{background:#d9e2f3}}
 td:nth-child(n+2){{text-align:right}} th:nth-child(n+2){{text-align:right}}
 tr.out td{{color:#888;text-decoration:line-through}}
 .result{{background:#edf1f8;border:1px solid #1f3864;padding:.8em 1em;font-weight:bold;margin:1em 0}}
 .warn{{background:#fff2cc;border:1px solid #bf9000;padding:.8em 1em;margin:1em 0}}
 li.bad{{color:#c00000}} li.note{{color:#8a6d00}} footer{{color:#666;font-size:.9em;margin-top:2em}}
</style></head><body>
<h1>{e(title)}</h1><p class="sub">Counted {when}{f" &middot; survey {e(survey_id)}" if survey_id else ""}</p>
{"<div class='warn'>Some checks reported a problem — see the bottom of this page before relying on the result.</div>" if bad else ""}
<p><b>Ballots received:</b> {len(ballots)}{f" of {eligible} eligible faculty (quorum {-(-eligible // 2)})" if eligible else ""}</p>
{f"<p><b>Not counted:</b> {e(left_out_text(left_out))}</p>" if left_out else ""}
<h2>Support for an offer</h2><table><tr><th>Candidate</th><th>Yes</th><th>No</th><th>Abstain</th><th>Outcome</th></tr>{rows_a}</table>
<h2>Head-to-head counts</h2><table><tr><th>Pair</th><th>First</th><th>Second</th><th>Winner</th><th>Counted?</th></tr>{rows_p}</table>
{"<h2>Ranking of qualifying candidates</h2><table><tr><th>#</th><th>Candidate</th><th>H2H wins</th><th>H2H votes</th><th>Yes</th></tr>" + rows_r + "</table><ul>" + steps + "</ul>" if q else ""}
<div class="result">{e(status_line(a, revote))}</div>
<h2>Checks on the data</h2><ul>{chk}</ul>
<footer>{e(RULE)}</footer></body></html>"""
    return text, doc


def write_report(path, outdir, **kw):
    os.makedirs(outdir, exist_ok=True)
    text, doc = build_report(path, **kw)
    t = os.path.join(outdir, "result.txt")
    h = os.path.join(outdir, "result.html")
    open(t, "w", encoding="utf-8").write(text)
    open(h, "w", encoding="utf-8").write(doc)
    return t, h, text
