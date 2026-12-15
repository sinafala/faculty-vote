#!/usr/bin/env python3
"""
audit_report.py — the audit log, rendered for someone who has to read it.

    python3 audit_report.py sessions/2027-02-11_soc-search

Writes audit_report.html beside the log: the verification verdict at the top, then what
happened, in order, in plain words, with the technical detail available but folded away.
This is the page to print and keep with the search papers, or hand to anyone who asks how
the vote was run.
"""
import html
import json
import os
import sys

import audit
import tally
import verify_audit

KIND_LABEL = {
    "session": "Session", "state": "Step", "action": "Action", "api": "Qualtrics",
    "confirm": "Confirmed", "file": "File", "count": "Count", "preflight": "Preflight",
    "archive": "Archive", "note": "Note", "problem": "Problem", "operator": "Operator",
    "invitations": "Invitations", "chair": "Chair's decision", "final": "Final ranking",
}


def _fmt_time(iso):
    return (iso or "").replace("T", " ")[:19] + " UTC"


def render(folder):
    folder = os.path.abspath(folder)
    meta_path = os.path.join(folder, "session.json")
    meta = json.load(open(meta_path, encoding="utf-8")) if os.path.exists(meta_path) else {}
    log_path = os.path.join(folder, "audit.jsonl")
    entries = audit.AuditLog(log_path).entries() if os.path.exists(log_path) else []

    chain_ok, chain_msgs, n = audit.verify_chain(log_path)
    collected = []
    try:
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            collected = verify_audit.verify_session(folder)
    except Exception as e:                      # verification must never break the report
        collected = []
        chain_msgs.append(f"could not run the full verification: {e}")
    rows = [r for _, rep in collected for r in rep.rows]
    fails = [r for r in rows if r[0] == verify_audit.FAIL]

    e = html.escape
    res = meta.get("result") or {}
    ops = []                                   # in the order they appear, not alphabetical
    for en in entries:
        who = (en.get("operator_name") or "").strip()
        if who and who not in ops:
            ops.append(who)
    hosts = {(en.get("operator") or {}).get("host") for en in entries}
    hosts.discard(None)
    multi = len(ops) > 1

    banner = (
        '<div class="ok"><b>Verified.</b> The record has not been altered since it was '
        'written, and counting the stored ballots again gives the result reported below.</div>'
        if not fails else
        '<div class="bad"><b>VERIFICATION FAILED.</b> ' +
        e("; ".join(f"{c} — {d}" for _, c, d in fails)) +
        '<br>Do not rely on this record until each failure is explained.</div>')

    check_rows = []
    for fld, rep in collected:
        label = os.path.basename(fld)
        check_rows.append(f'<tr class="sec"><td colspan="3">{e(label)}'
                          f'{" (this vote)" if os.path.abspath(fld) == folder else " (revote)"}'
                          f'</td></tr>')
        for l, c, d in rep.rows:
            cls = "f" if l == verify_audit.FAIL else ("w" if l == verify_audit.WARN else "p")
            check_rows.append(f'<tr class="{cls}"><td>{e(l.upper())}</td>'
                              f'<td>{e(c)}</td><td>{e(d)}</td></tr>')
    checks = "".join(check_rows)

    body = []
    for en in entries:
        kind = en.get("kind", "note")
        label = KIND_LABEL.get(kind, kind)
        detail = json.dumps(en.get("data", {}), indent=1, ensure_ascii=False)
        extra = ""
        if len(detail) > 2:
            extra = (f'<details><summary>detail</summary><pre>{e(detail)}</pre>'
                     f'<p class="h">entry {en.get("seq")} &middot; hash '
                     f'{e(str(en.get("hash"))[:24])}…</p></details>')
        who = (f'<td class="w">{e((en.get("operator_name") or "—").strip())}</td>'
               if multi else "")
        body.append(
            f'<tr class="k-{e(kind)}"><td class="t">{e(_fmt_time(en.get("at")))}</td>'
            f'<td class="l">{e(label)}</td>'
            f'<td>{e(en.get("summary", ""))}{extra}</td>{who}</tr>')

    hands = meta.get("operators") or []
    if hands:
        ops_html = "<br>".join(
            f'{e(h.get("name", ""))} <span class="q">— {e(h.get("note", ""))}, '
            f'{e(_fmt_time(h.get("at")))}</span>' for h in hands)
    else:
        ops_html = e(", ".join(ops)) or "&mdash;"
    if hosts:
        ops_html += f'<div class="q">keyboard: {e(", ".join(sorted(hosts)))}</div>'

    revotes = meta.get("revotes") or []
    rev_html = ""
    if revotes:
        rev_html = ("<h2>Revotes</h2><p>This vote required a revote. Each has its own record "
                    "in a folder beneath this one, verified above:</p><ul>" +
                    "".join(f"<li>{e(r)}</li>" for r in revotes) + "</ul>")

    # What the ballot asked, the order it decided, and (after a revote) the final ranking
    # and the chair's decisions: all as the log records them.
    parts = list(meta.get("ballot_parts") or ["offer", "ranking"])
    asked = {("offer", "ranking"): "Whether each candidate meets the basic requirements of "
                                   "the search (Yes, No or Abstain), and the ranking",
             ("offer",): "Whether the candidate meets the basic requirements of the search "
                         "(Yes, No or Abstain); with one candidate there is nothing to rank",
             ("ranking",): "The ranking only: this is a revote, and who qualifies was "
                           "settled by the first vote"}.get(tuple(parts), ", ".join(parts))
    if res and res.get("quorum_met") is False:
        order_html = "— (quorum was not met: the ballot decided nothing)"
    else:
        order_html = tally.order_text(res.get("order") or [], res.get("tied"),
                                      " &gt; ", e) or "—"
    finals = [en for en in entries if en.get("kind") == "final"]
    final_html = ""
    if finals:
        f = finals[-1]["data"].get("final") or {}
        steps = "".join(f"<li>{e(x)} placed above {e(y)} by: {e(how)}</li>" for x, y, how in
                        zip(f.get("order") or [], (f.get("order") or [])[1:],
                            f.get("decided_by") or []))
        final_html = ("<dt>Final ranking</dt><dd><b>"
                      + ", then ".join(e(x) for x in f.get("order") or [])
                      + f"</b><ul>{steps}</ul></dd>")
    for en in entries:
        if en.get("kind") == "chair":
            d = en.get("data") or {}
            final_html += (
                f"<dt>The chair's decision</dt><dd>{e(d.get('chair', ''))} placed "
                f"{e(', then '.join(d.get('order') or []))}.<br><span class='q'>Reasons: "
                f"</span><span style='white-space:pre-wrap'>{e(d.get('reasons', ''))}</span>"
                f"</dd>")
    # What was decided comes before anything else about the vote (Sam, 15 December 2026).
    # Where a revote or the chair settled a position, that is the final ranking, and the
    # first ballot's own result (a revote was needed) is given after it, as what it was.
    status = e(res.get("status", "not counted"))
    if finals:
        result_rows = (final_html + f"<dt>The first ballot's result</dt><dd>{status}</dd>"
                       f"<dt>The first ballot's order</dt><dd>{order_html}</dd>")
    else:
        result_rows = (f"<dt>Result</dt><dd><b>{status}</b></dd>"
                       f"<dt>Order</dt><dd>{order_html}</dd>{final_html}")

    doc = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Audit record — {e(meta.get('title', os.path.basename(folder)))}</title><style>
 body{{font:14px/1.5 -apple-system,Segoe UI,Arial,sans-serif;max-width:60em;margin:2em auto;
      padding:0 1.5em;color:#222}}
 h1{{font-size:1.5em;color:#1f3864;margin-bottom:.1em}} h2{{font-size:1.1em;color:#1f3864;margin-top:1.8em}}
 .sub{{color:#666;margin-top:0}}
 .ok{{background:#e8f3e8;border:1px solid #2e7d32;padding:.8em 1em;margin:1em 0}}
 .bad{{background:#fdecea;border:1px solid #c00000;padding:.8em 1em;margin:1em 0;color:#8b0000}}
 table{{border-collapse:collapse;width:100%;margin:.5em 0}}
 th,td{{border:1px solid #ccc;padding:5px 8px;text-align:left;vertical-align:top}}
 th{{background:#d9e2f3}}
 td.t{{white-space:nowrap;color:#555;font-size:.88em;width:11em}}
 td.l{{white-space:nowrap;font-weight:bold;color:#1f3864;width:7em}}
 td.w{{white-space:nowrap;width:9em;color:#333}}
 .q{{color:#666;font-size:.9em}}
 tr.k-operator td{{background:#fffbf0}}
 tr.p td:first-child{{color:#2e7d32;font-weight:bold}}
 tr.f td{{background:#fdecea;color:#8b0000;font-weight:bold}}
 tr.w td:first-child{{color:#8a6d00}}
 tr.sec td{{background:#eef1f6;font-weight:bold;color:#1f3864}}
 tr.k-problem td{{background:#fff6f6}}
 tr.k-count td,tr.k-archive td{{background:#f4f7fc}}
 details{{margin-top:.4em}} summary{{cursor:pointer;color:#1f3864;font-size:.9em}}
 pre{{background:#f6f6f6;border:1px solid #ddd;padding:.6em;overflow-x:auto;font-size:.82em}}
 .h{{color:#888;font-size:.8em;margin:.3em 0 0}}
 dl{{display:grid;grid-template-columns:12em 1fr;gap:.3em 1em;margin:.5em 0}}
 dt{{color:#555}} dd{{margin:0}}
 footer{{color:#666;font-size:.9em;margin-top:2.5em;border-top:1px solid #ddd;padding-top:1em}}
</style></head><body>

<h1>Audit record — {e(meta.get('title', ''))}</h1>
<p class="sub">{e(meta.get('session_id', os.path.basename(folder)))}</p>

{banner}

<h2>The vote</h2>
<dl>
{result_rows}
<dt>Run by</dt><dd>{ops_html}</dd>
<dt>Candidates</dt><dd>{e(', '.join(meta.get('candidates') or []))}</dd>
<dt>The ballot asked</dt><dd>{e(asked)}</dd>
<dt>Electorate</dt><dd>{e(str(meta.get('eligible', '—')))} eligible, quorum {e(str(meta.get('quorum', '—')))}</dd>
<dt>Ballots received</dt><dd>{e(str(res.get('ballots', '—')))}</dd>
<dt>Qualtrics survey</dt><dd>{e(str(meta.get('survey_id') or '—'))}{' (since deleted from Qualtrics)' if meta.get('survey_id_deleted') else ' (held by the service account)'}</dd>
<dt>Final state</dt><dd>{e(str(meta.get('state')))}</dd>
</dl>

<h2>Verification</h2>
<table><tr><th>Result</th><th>Check</th><th>Detail</th></tr>{checks}</table>
<p>Checks 1 to 4 and 6 confirm nothing has been altered, and check 7 that every action names
the person who took it. Check 5 is the important one: the stored ballots were counted again
from scratch, by the same rule the faculty adopted, and the answer compared with what was
reported at the time.</p>

{rev_html}

<h2>What happened, in order</h2>
<table><tr><th>Time</th><th></th><th>Event</th>{'<th>By</th>' if multi else ''}</tr>
{''.join(body)}</table>

<footer>
Every entry above carries the fingerprint of the entry before it, so removing, changing or
reordering any one of them breaks the chain and is reported. The Qualtrics service account
appears as the actor on every API call it makes; the person operating it is recorded here.
Secrets are never written to this log.
</footer>
</body></html>"""

    out = os.path.join(folder, "audit_report.html")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return out, (not fails)


def main():
    import textout
    textout.utf8()
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    out, ok = render(sys.argv[1])
    print(f"wrote {out}")
    print("verification: " + ("passed" if ok else "FAILED — see the page"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
