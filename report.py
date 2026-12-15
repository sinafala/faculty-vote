#!/usr/bin/env python3
"""
report.py — checks on an export, and the written result of a vote.

check_export(path)        -> list of (level, message); level is "ok", "note" or "PROBLEM"
build_report(...)         -> (plain text, html): one ballot's result, the result first
final_ranking(...)        -> the complete ranking once every revote and the chair have decided
final_text, final_html    -> the whole vote's result where a revote or the chair settled a
                             position: the final result first, then every step in full

Every page says what was decided before anything else (Sam, 15 December 2026: "in all
circumstances the final result needs to be clearly summarized at the top of the report"):
the order; or that there is none, and why; or that a revote is needed, and between whom.

The counting itself lives in tally.py; this module only inspects and presents it.
"""
import csv, datetime, html, os
from fractions import Fraction

import tally

IDENTIFIER_COLUMNS = ["RecipientEmail", "RecipientFirstName", "RecipientLastName",
                      "IPAddress", "ExternalReference", "LocationLatitude", "LocationLongitude"]
RULE = ("A candidate qualifies when more than half of the Yes + No votes cast on them are Yes; "
        "abstentions are not votes. Qualifying candidates are ordered by head-to-head wins "
        "against the other qualifying candidates (a tied pair counting one half to each), then "
        "by total head-to-head votes received, then by Yes votes. Every group still level goes "
        "to a revote among those candidates, which asks for the ranking only: who qualifies "
        "was settled by the first vote. Candidates a revote leaves level are placed by the "
        "chair, who explains the reasons in writing. Below quorum (half the eligible faculty, "
        "rounded up) a ballot decides nothing, and the vote is held again.")

#: How the final ranking names what placed one candidate above the next.
BY_REVOTE = "the revote"
BY_CHAIR = "the chair"
NEEDS_REVOTE = "not yet decided: a revote is needed"
NEEDS_CHAIR = "not yet decided: the chair decides"

#: One stylesheet for a ballot's result and for the whole vote's, which holds ballots' results.
STYLE = """
 body{font:15px/1.5 -apple-system,Segoe UI,Arial,sans-serif;max-width:50em;margin:2.5em auto;padding:0 1.5em;color:#222}
 h1{font-size:1.6em;color:#1f3864;margin-bottom:.1em} h2{font-size:1.1em;color:#1f3864;margin-top:1.8em}
 .sub{color:#666;margin-top:0} table{border-collapse:collapse;width:100%;margin:.4em 0}
 th,td{border:1px solid #bbb;padding:5px 9px;text-align:left} th{background:#d9e2f3}
 td:nth-child(n+2){text-align:right} th:nth-child(n+2){text-align:right}
 tr.out td{color:#888;text-decoration:line-through}
 .result{background:#edf1f8;border:2px solid #1f3864;padding:.8em 1em;margin:1em 0}
 .result .status{font-weight:bold;font-size:1.1em;margin:0}
 .result table{width:auto;margin:.6em 0 0}
 .result td,.result td:nth-child(n+2){border:0;padding:2px 1.4em 2px 0;text-align:left;vertical-align:top}
 .result td.pl{font-weight:bold;white-space:nowrap} .result td.how,.result .lvl{color:#555}
 .result p.nq{margin:.6em 0 0}
 .warn{background:#fff2cc;border:1px solid #bf9000;padding:.8em 1em;margin:1em 0}
 li.bad{color:#c00000} li.note{color:#8a6d00} footer{color:#666;font-size:.9em;margin-top:2em}
 .step{border-top:3px solid #1f3864;margin-top:2.5em;padding-top:.2em}
 .step .n{font-size:1.25em;font-weight:bold;color:#1f3864;margin:.5em 0 .2em}
 .step h1{font-size:1.15em} .step .result{border-width:1px}
"""


def quorum_met(ballots, eligible):
    """Whether this many ballots reach the quorum (always, if eligible is not given)."""
    return not eligible or int(ballots) >= tally.quorum(eligible)


def _quorum_check(n, eligible):
    quorum = tally.quorum(eligible)
    if n < quorum:
        return ("PROBLEM", f"Below quorum: {n} ballots against a quorum of {quorum} (half of "
                           f"{eligible}). The ballot decides nothing, and the vote is held "
                           f"again.")
    return ("ok", f"Quorum met: {n} ballots against a quorum of {quorum}.")


def check_export(path, eligible=None, names=None):
    """Look over an export before it is counted. Returns a list of (level, message).
    names: the candidates of a revote, whose export has the ranking only."""
    out = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    if len(rows) < 4:
        return [("PROBLEM", "This file has no ballots in it.")] + (
            [_quorum_check(0, eligible)] if eligible and len(rows) == 3 else [])
    header = rows[0]
    found = [c for c in IDENTIFIER_COLUMNS if c in header]
    if found:
        out.append(("PROBLEM", "The export carries voter identifiers (" + ", ".join(found) +
                    "). Anonymize responses was not switched on when these ballots were cast, "
                    "so the ballot was not secret."))
    else:
        out.append(("ok", "No voter identifiers in the export — the ballot was anonymous."))

    rank_only = names is not None
    with open(path, newline="", encoding="utf-8-sig") as fh:
        names, ballots, left_out = tally.read_qualtrics_full(fh, quiet=True, names=names)
    if rank_only:
        out.append(("ok", f"{len(names)} candidates in this revote: " + ", ".join(names)))
    else:
        out.append(("ok", f"{len(names)} candidate{'' if len(names) == 1 else 's'} detected: "
                          + ", ".join(names)))
    out.append(("ok", f"{len(ballots)} ballots in the file."))
    if left_out:
        out.append(("note", left_out_text(left_out)))

    a = tally.analyze(names, ballots, rank_only=rank_only)
    if a["spoiled"]:
        out.append(("note", f"{a['spoiled']} ballot(s) had a ranking that cannot be read as an "
                            "order (the same candidate named in two places, or, in the older "
                            "form, two candidates given the same rank). "
                            + ("Their rankings do not count." if rank_only else
                               "Their offer votes still count; their rankings do not.")))
    if not rank_only:
        blank = sum(1 for b in ballots
                    if not any((b.get(f"yes_{n}") or "").strip() for n in names))
        if blank:
            out.append(("note", f"{blank} ballot(s) gave no Yes or No on any candidate "
                                "(each answer was Abstain, or left blank)."))
    if len(names) > 1:
        unranked = sum(1 for b in ballots
                       if not any((b.get(f"rank_{n}") or "").strip() for n in names))
        if unranked:
            out.append(("note", f"{unranked} ballot(s) ranked nobody. That is allowed"
                                + ("." if rank_only else
                                   "; those ballots count towards the offer votes only.")))
    if eligible:
        if len(ballots) > eligible:
            out.append(("PROBLEM", f"There are more ballots ({len(ballots)}) than eligible "
                                   f"faculty ({eligible})."))
        out.append(_quorum_check(len(ballots), eligible))
    return out


def _decided_by(key, a, b):
    """The test that placed a above b, or None if every test leaves them level."""
    for i, label in enumerate(tally.TESTS):
        if key[a][i] != key[b][i]:
            return label
    return None


def _placing(key, a, b, rank_only=False):
    """One sentence on two neighbours in the order: what placed a above b, or that they are
    level, and so have no order between them (the listing order is the ballot's, no more)."""
    how = _decided_by(key, a, b)
    if how:
        return f"{a} placed above {b} by: {how}"
    tests = "both tests (a revote has no Yes votes)" if rank_only else "all three tests"
    return (f"{a} and {b} are level on {tests}: there is no order between them until "
            + ("the chair gives one" if rank_only else "a revote or the chair gives one"))


def _between(groups):
    return "; and between ".join(" and ".join(g) for g in groups)


def status_line(a, revote=False, eligible=None):
    """One sentence saying what the ballot decided.

    eligible: the number of eligible faculty. Below quorum the ballot decides nothing,
    whatever the counts show, and that comes before everything else.
    revote: this is a revote. Candidates it leaves level are placed by the chair."""
    if not quorum_met(a["ballots"], eligible):
        n = a["ballots"]
        return (f"NO DECISION: quorum not met. {n} ballot{' was' if n == 1 else 's were'} "
                f"received against a quorum of {tally.quorum(eligible)} (half of the {eligible} "
                f"eligible faculty, rounded up). The ballot decides nothing, whatever the "
                f"counts show, and the vote is held again.")
    one = a["names"][0] if len(a["names"]) == 1 else None
    if not a["qualified"]:
        return ((f"{one} does not qualify." if one else "No candidate qualifies.")
                + " The recommendation is that no offer be made; the chair consults the dean "
                  "on whether the search continues.")
    if one:
        return f"{one} qualifies: more than half of the Yes and No votes cast were Yes."
    if len(a["qualified"]) == 1:
        return (f"{a['qualified'][0]} is the only candidate who qualifies, so there is no "
                f"order to decide and no revote.")
    if a["tied"] and revote:
        return ("STILL LEVEL AFTER THE REVOTE: "
                + "; and ".join(" and ".join(g) for g in a["tied"])
                + ". The chair decides their order, and explains the reasons in writing.")
    if revote and a.get("rank_only"):
        return "Revote decided: " + ", then ".join(a["order"]) + "."
    if a["tied"]:
        g = a["tied"][0]
        top = a["order"][:len(g)] == g
        if len(a["tied"]) == 1 and top:
            return ("REVOTE REQUIRED between " + " and ".join(g) + ": they are tied on "
                    "head-to-head wins, total head-to-head votes and Yes votes.")
        if len(a["tied"]) == 1:
            return ("Top candidate decided. REVOTE REQUIRED between " + " and ".join(g) +
                    ": tied on all three tests.")
        return (("" if top else "Top candidate decided. ") + "REVOTE REQUIRED between "
                + _between(a["tied"]) + ": each group is tied on all three tests, and every "
                "tie is broken, wherever it sits.")
    return "Order decided; no revote needed."


def status_line_3_1(a, revote=False):
    """The result's sentence as versions before 3.2.0 wrote it (no quorum, one tied group
    named, a revote counted like a first vote). Kept so the verifier still passes a record
    those versions made; nothing new is written with it."""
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
    def rows_of(some):
        return ", ".join(str(n) for n, _ in some[:12]) + (" …" if len(some) > 12 else "")
    never = [x for x in left_out if x[1] == tally.UNFINISHED]
    other = [x for x in left_out if x[1] != tally.UNFINISHED]
    out = []
    if other:
        kinds = sorted({s for _, s in other})
        out.append(
            f"{len(other)} response(s) in the file are not ballots from voters (Qualtrics "
            f"marks them {', '.join(repr(k) for k in kinds)}; rows {rows_of(other)}) and are "
            f"not counted. A preview of the survey, or a test response, is kept by Qualtrics "
            f"like a ballot.")
    if never:
        out.append(
            f"{len(never)} response(s) in the file were never submitted (Qualtrics marks them "
            f"unfinished; rows {rows_of(never)}) and are not counted: a ballot that was never "
            f"submitted does not exist.")
    return " ".join(out)


def placed(order, groups=()):
    """The order as (place, names) rows: one candidate in a place, or the candidates level
    in it, whose place is marked "=" as tally.places marks it."""
    rows, i = [], 0
    while i < len(order):
        g = next((g for g in groups or [] if order[i] in g), None)
        n = len(g) if g else 1
        rows.append((f"{i + 1}=" if g else f"{i + 1}.", list(order[i:i + n])))
        i += n
    return rows


def result_at_top(a, status, revote=False, short=False):
    """What a ballot's result says before anything else: the sentence saying what it
    decided, and under it the order it gave, where it gave one. Below quorum, with no
    candidate qualifying, or with one candidate on the ballot, the sentence is the whole of
    it. Candidates left level are shown level, with who decides between them: a revote, or
    after a revote the chair. Returns (lines of text, html)."""
    e = html.escape
    names, q, order, tied = a["names"], a["qualified"], a["order"], a["tied"]
    L = ["RESULT: " + status]
    H = [f"<p class='status'>{e(status)}</p>"]
    if not short and q and len(names) > 1:
        who = "the chair decides their order" if revote else "a revote decides their order"
        L.append("  The order so far:" if tied else "  The order:")
        H.append("<table>")
        for place, group in placed(order, tied):
            level = f"level: {who}" if len(group) > 1 else ""
            L.append(f"    {place:<4}{' and '.join(group)}" + (f"   ({level})" if level else ""))
            H.append(f"<tr><td class='pl'>{place.rstrip('.')}</td><td>{e(' and '.join(group))}"
                     + (f" <span class='lvl'>({level})</span>" if level else "") + "</td></tr>")
        H.append("</table>")
        out = [n for n in names if n not in q]
        if out:
            L.append("  Does not qualify: " + ", ".join(out))
            H.append(f"<p class='nq'>Does not qualify: {e(', '.join(out))}</p>")
    return L, "<div class='result'>" + "".join(H) + "</div>"


def build_report(path, eligible=None, title="Faculty candidate ballot", survey_id=None,
                 checks=None, revote=False, names=None):
    """Returns (text, html) for a counted ballot. revote: it is a revote (status_line).
    names: the candidates of a revote that asked for the ranking only."""
    rank_only = names is not None
    with open(path, newline="", encoding="utf-8-sig") as fh:
        names, ballots, left_out = tally.read_qualtrics_full(fh, quiet=True, names=names)
    a = tally.analyze(names, ballots, rank_only=rank_only)
    checks = checks if checks is not None else check_export(
        path, eligible, names=names if rank_only else None)
    when = datetime.datetime.now().strftime("%d %B %Y, %H:%M")
    q, key, P = a["qualified"], a["key"], a["pairwise"]
    order = a["order"]
    pairs = [(x, y) for i, x in enumerate(names) for y in names[i + 1:]]
    status = status_line(a, revote, eligible)
    short = not quorum_met(len(ballots), eligible)
    for_record = "  (for the record only: quorum was not met)" if short else ""
    of = (f" of {eligible} eligible faculty (quorum {tally.quorum(eligible)})"
          if eligible else "")
    only = (f"{order[0]} is the only candidate who qualifies."
            if len(q) == 1 and len(names) > 1 else "")
    beats = (f"{a['condorcet'][0]} beats every other "
             f"{'candidate' if rank_only else 'qualifying candidate'} head-to-head."
             if a["condorcet"] and len(q) > 1 else "")
    asked = ("This revote asked for the ranking only. Who qualifies was settled by the first "
             "vote, and is not reopened.")
    ranking = "Ranking of the candidates" if rank_only else "Ranking of qualifying candidates"
    ranked = bool(q) and len(names) > 1

    top_text, top_html = result_at_top(a, status, revote, short)

    L = []
    L.append(title)
    L.append(f"Counted {when}" + (f"   ·   survey {survey_id}" if survey_id else ""))
    L.append("")
    L += top_text                              # the result first; how it was reached, below
    L.append("")
    L.append(f"Ballots received: {len(ballots)}{of}")
    if short:
        L.append("QUORUM NOT MET: this ballot decides nothing, whatever the counts below show.")
    if left_out:
        L.append("Not counted: " + left_out_text(left_out))
    L.append("")
    if rank_only:
        L.append(asked)
    else:
        L.append("Support for an offer" + for_record)
        L.append(f"  {'candidate'.ljust(28)}{'yes':>5}{'no':>5}{'abstain':>9}   outcome")
        for n in names:
            ab = len(ballots) - a["yes"][n] - a["no"][n]
            mark = "QUALIFIES" if n in q else ("does not qualify — not ranked"
                                               if len(names) > 1 else "does not qualify")
            L.append(f"  {n.ljust(28)}{a['yes'][n]:>5}{a['no'][n]:>5}{ab:>9}   {mark}")
    L.append("")
    if pairs:
        L.append("Head-to-head counts" + for_record)
        for x, y in pairs:
            used = "" if (x in q and y in q) else \
                "   (not counted — a candidate here did not qualify)"
            L.append(f"  {x} {P[(x, y)]} — {P[(y, x)]} {y}{used}")
        L.append("")
    if ranked:
        L.append(ranking + for_record)
        L.append(f"  {'#':<4}{'candidate'.ljust(28)}{'h2h wins':>10}{'h2h votes':>11}"
                 + ("" if rank_only else f"{'yes':>6}"))
        for i, n in zip(tally.places(order, a["tied"]), order):
            L.append(f"  {i:<4}{n.ljust(28)}{float(key[n][0]):>10.1f}{key[n][1]:>11}"
                     + ("" if rank_only else f"{key[n][2]:>6}"))
        for x, y in zip(order, order[1:]):
            L.append("  " + _placing(key, x, y, rank_only))
        if only or beats:
            L.append("  " + (only or beats))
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
        + ("" if rank_only else f"<td>{key[n][2]}</td>") + "</tr>"
        for i, n in zip(tally.places(order, a["tied"]), order))
    steps = "".join(f"<li>{e(_placing(key, x, y, rank_only))}</li>"
                    for x, y in zip(order, order[1:]))
    if only or beats:
        steps += f"<li>{e(only or beats)}</li>"
    chk = "".join(f"<li class='{'bad' if l == 'PROBLEM' else ('note' if l == 'note' else '')}'>"
                  f"<b>{l}</b> — {e(m)}</li>" for l, m in checks)
    bad = any(l == "PROBLEM" for l, _ in checks)
    note = e(for_record.strip())
    part_a = (f"<p>{e(asked)}</p>" if rank_only else
              f"<h2>Support for an offer {note}</h2><table><tr><th>Candidate</th><th>Yes</th>"
              f"<th>No</th><th>Abstain</th><th>Outcome</th></tr>{rows_a}</table>")
    part_p = (f"<h2>Head-to-head counts {note}</h2><table><tr><th>Pair</th><th>First</th>"
              f"<th>Second</th><th>Winner</th><th>Counted?</th></tr>{rows_p}</table>"
              if pairs else "")
    part_r = (f"<h2>{ranking} {note}</h2><table><tr><th>#</th><th>Candidate</th>"
              f"<th>H2H wins</th><th>H2H votes</th>{'' if rank_only else '<th>Yes</th>'}</tr>"
              f"{rows_r}</table><ul>{steps}</ul>" if ranked else "")
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(title)}</title><style>{STYLE}</style></head><body>
<h1>{e(title)}</h1><p class="sub">Counted {when}{f" &middot; survey {e(survey_id)}" if survey_id else ""}</p>
{top_html}
{"<div class='warn'><b>Quorum not met.</b> This ballot decides nothing, whatever the counts below show, and the vote is held again.</div>" if short else ""}
{"<div class='warn'>Some checks reported a problem — see the bottom of this page before relying on the result.</div>" if bad else ""}
<p><b>Ballots received:</b> {len(ballots)}{e(of)}</p>
{f"<p><b>Not counted:</b> {e(left_out_text(left_out))}</p>" if left_out else ""}
{part_a}
{part_p}
{part_r}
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


# ------------------------------------------------------------- the final ranking
def decided_between(res):
    """For a stored result (session.json's "result"), the test that placed each candidate in
    its order above the next: one of tally.TESTS, or "level"."""
    q = list(res.get("qualified") or [])
    P = {tuple(k.split("|", 1)): int(v) for k, v in (res.get("pairwise") or {}).items()}
    key = {}
    for x in q:
        wins, votes = Fraction(0), 0
        for y in q:
            if x == y:
                continue
            mine, theirs = P.get((x, y), 0), P.get((y, x), 0)
            votes += mine
            wins += 1 if mine > theirs else (Fraction(1, 2) if mine == theirs else 0)
        key[x] = (wins, votes, int((res.get("yes") or {}).get(x, 0)))
    order = list(res.get("order") or [])
    return [next((t for i, t in enumerate(tally.TESTS) if key[x][i] != key[y][i]), "level")
            for x, y in zip(order, order[1:])]


def final_ranking(result, settled=None, chair=None):
    """The complete ranking of the qualifying candidates, with what decided each position.

    result: the first vote's stored result. settled: the stored result of each revote that
    has decided (it reached quorum and is sealed), keyed by the frozenset of its candidates.
    chair: the chair's decisions, each {"candidates": [...], "order": [...], ...}.

    Returns {"order": [...], "decided_by": [...], "complete": bool,
             "needs_revote": [groups], "needs_chair": [groups]}: decided_by[i] is what placed
    order[i] above order[i + 1] (one of the three tests; the revote, with its test; the
    chair). A group not yet decided stays in the first vote's order, and is listed."""
    settled = settled or {}
    chair = {frozenset(c["candidates"]): c for c in (chair or [])}
    base = list(result.get("order") or [])
    labels = decided_between(result)
    tied = [list(g) for g in result.get("tied") or []]
    order, dec, needs_revote, needs_chair = [], [], [], []
    i = 0
    while i < len(base):
        g = next((g for g in tied if g[0] == base[i]), None)
        if order:
            dec.append(labels[i - 1])
        if g is None:
            order.append(base[i])
            i += 1
            continue
        r = settled.get(frozenset(g))
        if r is None:
            needs_revote.append(g)
            order += g
            dec += [NEEDS_REVOTE] * (len(g) - 1)
        else:
            r_order, r_labels = list(r.get("order") or []), decided_between(r)
            r_tied = [list(t) for t in r.get("tied") or []]
            j = 0
            while j < len(r_order):
                if j:
                    dec.append(f"{BY_REVOTE}: {r_labels[j - 1]}")
                t = next((t for t in r_tied if t[0] == r_order[j]), None)
                if t is None:
                    order.append(r_order[j])
                    j += 1
                    continue
                c = chair.get(frozenset(t))
                if c:
                    order += list(c["order"])
                    dec += [BY_CHAIR] * (len(t) - 1)
                else:
                    needs_chair.append(t)
                    order += t
                    dec += [NEEDS_CHAIR] * (len(t) - 1)
                j += len(t)
        i += len(g)
    return {"order": order, "decided_by": dec,
            "complete": not needs_revote and not needs_chair,
            "needs_revote": needs_revote, "needs_chair": needs_chair}


def page_body(page):
    """What lies between <body> and </body> in one of this program's pages, or None."""
    low = page.lower()
    i, j = low.find("<body"), low.rfind("</body>")
    if i < 0 or j < i:
        return None
    return page[low.index(">", i) + 1:j].strip()


def final_sentence(final):
    """One sentence saying whether the vote's order is decided, and if not, what it waits
    for."""
    if final["complete"]:
        return ("The order is decided." if len(final["order"]) > 1 else
                "One candidate qualifies, so there is no order to decide.")
    waits = ([f"a revote is needed between {' and '.join(g)}" for g in final["needs_revote"]]
             + [f"the chair has still to decide between {' and '.join(g)}"
                for g in final["needs_chair"]])
    return "The order is NOT yet decided: " + "; and ".join(waits) + "."


def _final_rows(final):
    """(place, names, what placed them above the next place) for the final ranking.
    Candidates whose order is not yet decided share a place."""
    order, dec = final["order"], final["decided_by"]
    rows, at = [], 0
    for place, group in placed(order, final["needs_revote"] + final["needs_chair"]):
        at += len(group)
        how = ""
        if len(group) > 1:
            how = dec[at - 2]                    # "not yet decided: …", between these
        if at < len(order):
            how += ("; " if how else "") + f"placed above {order[at]} by: {dec[at - 1]}"
        rows.append((place, group, how))
    return rows


def final_text(title, final, chair=None, parts=(), not_qualified=()):
    """The whole vote's result as plain text: the final result first, then every step in
    full. parts: (heading, text) for each ballot's own result, in order (the first vote,
    then each revote); the chair's decisions follow them."""
    order, dec = final["order"], final["decided_by"]
    L = [title, "The final result of the vote, and every step that led to it", "",
         "FINAL RESULT: " + final_sentence(final), "",
         "Final ranking of the qualifying candidates"]
    if final["complete"]:
        for i, n in enumerate(order, 1):
            L.append(f"  {i}. {n}")
    else:
        for place, group, _ in _final_rows(final):
            L.append(f"  {place:<4}{' and '.join(group)}"
                     + ("   (not yet decided)" if len(group) > 1 else ""))
    if not_qualified:
        L.append("  Does not qualify: " + ", ".join(not_qualified))
    L.append("")
    for x, y, how in zip(order, order[1:], dec):
        L.append(f"  {x} placed above {y} by: {how}" if not how.startswith("not yet") else
                 f"  {x} and {y}: {how}")
    if not final["complete"]:
        L += ["", "This ranking is not complete: see the positions marked not yet decided."]
    steps = list(parts) + [
        (f"The chair's decision between {' and '.join(c['candidates'])}",
         f"  Order: {', then '.join(c['order'])}\n"
         f"  Decided by: {c.get('chair', '')}\n"
         "  Reasons: " + (c.get("reasons") or "").strip().replace("\n", "\n    "))
        for c in chair or []]
    if steps:
        L += ["", "Every step of this vote, in order, follows."]
    for k, (heading, text) in enumerate(steps, 1):
        L += ["", "=" * 72, f"{k}. {heading}", "=" * 72, text]
    return "\n".join(L) + "\n"


def final_html(title, final, chair=None, steps=(), not_qualified=()):
    """The whole vote's result as a page: the final result first, then every step in full.
    steps: (heading, the body of that ballot's own result page or None, its path from this
    page) for each ballot, in order; the chair's decisions follow them."""
    e = html.escape
    rows = "".join(
        f"<tr><td class='pl'>{place.rstrip('.')}</td><td>{e(' and '.join(group))}</td>"
        f"<td class='how'>{e(how)}</td></tr>" for place, group, how in _final_rows(final))
    nq = (f"<p class='nq'>Does not qualify: {e(', '.join(not_qualified))}</p>"
          if not_qualified else "")
    own_rule = f"<footer>{e(RULE)}</footer>"
    sections = []
    for heading, body, rel in steps:
        if body is None:
            inner = (f"<p>This ballot's result could not be copied into this page. It is in "
                     f"<a href='{e(rel)}'>{e(rel)}</a>.</p>")
        else:
            inner = body.replace(own_rule, "")   # the rule is at the foot of this page
        sections.append((heading, inner))
    for c in chair or []:
        decision = (
            f"<p><b>Order:</b> {e(', then '.join(c['order']))}<br><b>Decided by:</b> "
            f"{e(c.get('chair', ''))}</p><p><b>Reasons:</b></p>"
            f"<p style='white-space:pre-wrap'>{e((c.get('reasons') or '').strip())}</p>")
        sections.append((f"The chair's decision between {' and '.join(c['candidates'])}",
                         decision))
    body = "".join(f"<div class='step'><p class='n'>{k}. {e(heading)}</p>{inner}</div>"
                   for k, (heading, inner) in enumerate(sections, 1))
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(title)}</title><style>{STYLE}</style></head><body>
<h1>{e(title)}</h1><p class="sub">The final result of the vote, and every step that led to it</p>
<div class='result'><p class='status'>FINAL RESULT: {e(final_sentence(final))}</p>
<table>{rows}</table>{nq}</div>
{"<h2>Every step of this vote, in order</h2>" if body else ""}
{body}
{own_rule}</body></html>"""
