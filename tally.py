#!/usr/bin/env python3
"""
tally.py — count a faculty-candidate ballot under the recommended one-ballot procedure.

Input: a CSV with one row per ballot and, for each candidate NAME, two columns:
    yes_NAME   Y / N / blank   (also accepts Yes/No/1/0; blank, A, Abstain = abstention)
    rank_NAME  1, 2, 3, ...    (blank = not ranked; unranked candidates count as below
                                every ranked candidate and tied with each other)
Any other columns (e.g. a response ID) are ignored.

Rule (see replacement_language.md, section 2):
  1. A candidate qualifies if yes votes are more than half of the yes + no votes cast for them.
  2. Qualified candidates are ordered by
       (i)   head-to-head wins against other qualified candidates (a tie counts 1/2),
       (ii)  total head-to-head votes received against other qualified candidates,
       (iii) yes votes from part (a);
     anything still tied goes to one revote among the tied candidates, then the chair.
  A ballot whose ranking repeats a number counts for part (a) only.

It also reads a raw Qualtrics export directly:

    python3 tally.py --qualtrics export.csv --eligible 24

In that mode the candidate names and the columns are worked out from the question text in
row 2 of the export (the offer questions contain "extending an offer to <name>"; the rank
question repeats the candidate after " - ").

Usage:
    python3 tally.py ballots.csv --eligible 24
    python3 tally.py --qualtrics export.csv --eligible 24
    python3 tally.py --demo            # runs a built-in example (a three-way cycle)
"""
import argparse, csv, io, sys
from fractions import Fraction

YES = {"y", "yes", "1", "true"}
NO = {"n", "no", "0", "false"}


def read_ballots(fh):
    rows = list(csv.DictReader(fh))
    if not rows:
        sys.exit("No ballots found.")
    names = [c[4:] for c in rows[0] if c.lower().startswith("yes_")]
    for n in names:
        if f"rank_{n}" not in rows[0]:
            sys.exit(f"Missing column rank_{n}")
    return names, rows


def analyze(names, rows):
    """Count the ballots. Returns a dict the report and other tools can both use."""
    yes = {n: 0 for n in names}
    no = {n: 0 for n in names}
    P = {(a, b): 0 for a in names for b in names if a != b}
    spoiled = 0
    for r in rows:
        for n in names:
            v = (r.get(f"yes_{n}") or "").strip().lower()
            if v in YES:
                yes[n] += 1
            elif v in NO:
                no[n] += 1
        ranks = {}
        for n in names:
            v = (r.get(f"rank_{n}") or "").strip()
            if v:
                ranks[n] = int(v)
        if len(set(ranks.values())) != len(ranks):
            spoiled += 1
            continue
        for a in names:
            for b in names:
                if a == b or a not in ranks:
                    continue
                if b not in ranks or ranks[a] < ranks[b]:
                    P[(a, b)] += 1

    q = [n for n in names if 2 * yes[n] > yes[n] + no[n]]
    wins = {n: Fraction(0) for n in q}
    h2h = {n: 0 for n in q}
    for a in q:
        for b in q:
            if a == b:
                continue
            h2h[a] += P[(a, b)]
            if P[(a, b)] > P[(b, a)]:
                wins[a] += 1
            elif P[(a, b)] == P[(b, a)]:
                wins[a] += Fraction(1, 2)
    key = {n: (wins[n], h2h[n], yes[n]) for n in q}
    order = sorted(q, key=lambda n: key[n], reverse=True)
    groups, cur = [], []
    for n in order:
        if cur and key[n] != key[cur[-1]]:
            groups.append(cur); cur = []
        cur.append(n)
    if cur:
        groups.append(cur)
    tied = [g for g in groups if len(g) > 1]
    condorcet = [a for a in q if all(P[(a, b)] > P[(b, a)] for b in q if b != a)]
    return dict(names=names, ballots=len(rows), spoiled=spoiled, yes=yes, no=no, pairwise=P,
                qualified=q, wins=wins, h2h=h2h, key=key, order=order, groups=groups,
                tied=tied, condorcet=condorcet)


def tally(names, rows, eligible=None):
    a = analyze(names, rows)
    yes, no, P, q = a["yes"], a["no"], a["pairwise"], a["qualified"]
    wins, h2h, key, order, groups, spoiled = (a["wins"], a["h2h"], a["key"], a["order"],
                                              a["groups"], a["spoiled"])
    cw = a["condorcet"]

    def decided_by(x, y):
        for i, label in enumerate(("head-to-head wins", "total head-to-head votes", "yes votes")):
            if key[x][i] != key[y][i]:
                return label
        return "TIED"

    out = io.StringIO()
    w = out.write
    w(f"Ballots received: {len(rows)}   (rankings unusable on {spoiled})\n")
    if eligible:
        need = -(-eligible // 2)
        w(f"Eligible faculty (not on leave, not recused): {eligible};  quorum (50%) = {need}.\n"
          f"  Ballots received {'>=' if len(rows) >= need else '<'} quorum"
          f"{'' if len(rows) >= need else ' - check attendance: quorum is set by who attended, not ballots'}\n")
    w("\nPart (a): offer votes (abstentions are not votes)\n")
    w(f"  {'candidate':<14}{'yes':>5}{'no':>5}{'abst':>6}   qualifies?\n")
    for n in names:
        ab = len(rows) - yes[n] - no[n]
        w(f"  {n:<14}{yes[n]:>5}{no[n]:>5}{ab:>6}   {'YES' if n in q else 'no'}\n")
    w("\nHead-to-head counts (row ranked above column), all candidates\n")
    w("  " + " " * 14 + "".join(f"{b:>10}" for b in names) + "\n")
    for a in names:
        w(f"  {a:<14}" + "".join(f"{('-' if a == b else P[(a, b)]):>10}" for b in names) + "\n")
    if not q:
        w("\nRESULT: no candidate qualifies - no offer is recommended.\n")
        return out.getvalue()
    w("\nQualified candidates, ordered\n")
    w(f"  {'rank':<6}{'candidate':<14}{'h2h wins':>9}{'h2h votes':>11}{'yes':>6}\n")
    for i, n in enumerate(order, 1):
        w(f"  {i:<6}{n:<14}{float(key[n][0]):>9.1f}{key[n][1]:>11}{key[n][2]:>6}\n")
    if cw:
        w(f"\n{cw[0]} beats every other qualified candidate head-to-head.\n")
    elif len(q) >= 2:
        w("\nNo candidate beats every other qualified candidate head-to-head; tie-breaks applied.\n")
    for a, b in zip(order, order[1:]):
        d = decided_by(a, b)
        w(f"  {a} vs {b}: TIED on all three tests\n" if d.startswith("TIED") else f"  {a} over {b}: decided by {d}\n")
    ties = [g for g in groups if len(g) > 1]
    if ties:
        for g in ties:
            w(f"\nREVOTE REQUIRED among: {', '.join(g)}  (a single ballot on these candidates only;"
              f" if still tied, the chair decides)\n")
    else:
        w(f"\nRESULT: recommended order {' > '.join(order)}\n")
    return out.getvalue()


OFFER_MARK = "extending an offer to"
RANK_MARK = "Rank the candidates"


#: The Status Qualtrics gives a response from a respondent, as a label or as a code. Every
#: other status is not a voter's ballot: "Survey Preview" (someone previewing the survey,
#: perhaps the operator), "Survey Test" (generated test responses), "Imported", "Spam" and so
#: on. Those are left out of the count, and every reader of the export (the count, the check
#: before it, the written result and the verifier's recount) leaves out the same ones.
BALLOT_STATUS = ("ip address", "0")


def read_qualtrics(fh, quiet=False):
    """Parse a raw Qualtrics CSV export: 3 header rows, then one row per ballot. Responses
    that are not voters' ballots (see BALLOT_STATUS) are left out."""
    names, out, _ = read_qualtrics_full(fh, quiet=quiet)
    return names, out


def read_qualtrics_full(fh, quiet=False, include_all=False):
    """As read_qualtrics, and also the responses left out: (names, ballots, left_out), where
    left_out lists (row number in the file, its Status) for each. include_all counts them
    too; only tools/live_dry_run.py does that, for ballots it recorded through the API."""
    rows = list(csv.reader(fh))
    if len(rows) < 3:
        sys.exit("That does not look like a Qualtrics export (fewer than 3 header rows).")
    short, text = rows[0], rows[1]
    offer, rank = {}, {}
    for i, t in enumerate(text):
        if OFFER_MARK in t:
            name = t.split(OFFER_MARK, 1)[1].strip().rstrip("?").strip()
            if name:
                offer[name] = i
        elif RANK_MARK in t and " - " in t:
            rank[t.rsplit(" - ", 1)[1].strip()] = i
    if not offer:
        sys.exit("Could not find the offer questions. Expected their text to contain "
                 f"{OFFER_MARK!r} — check row 2 of the export, or rename the columns and use "
                 "the yes_<name> / rank_<name> format instead.")
    names = list(offer)
    missing = [n for n in names if n not in rank]
    if missing:
        sys.exit("Found offer questions but no rank column for: " + ", ".join(missing))
    if not quiet:
        print("Detected candidates: " + ", ".join(f"{n} ({short[offer[n]]} / {short[rank[n]]})"
                                                  for n in names) + "\n")
    status_col = short.index("Status") if "Status" in short else None
    out, left_out = [], []
    for line, r in enumerate(rows[3:], start=4):
        if not any(x.strip() for x in r):
            continue
        status = r[status_col].strip() if status_col is not None and status_col < len(r) else ""
        if status and status.lower() not in BALLOT_STATUS:
            left_out.append((line, status))
            if not include_all:
                continue
        row = {}
        for n in names:
            v = r[offer[n]].strip() if offer[n] < len(r) else ""
            row[f"yes_{n}"] = {"yes": "Y", "no": "N"}.get(v.lower(), "")
            row[f"rank_{n}"] = r[rank[n]].strip() if rank[n] < len(r) else ""
        out.append(row)
    return names, out, left_out


DEMO = """id,yes_Ana,rank_Ana,yes_Ben,rank_Ben,yes_Cruz,rank_Cruz
""" + "".join(f"v{i},Y,1,Y,2,Y,3\n" for i in range(9)) \
    + "".join(f"v{9+i},Y,3,Y,1,Y,2\n" for i in range(8)) \
    + "".join(f"v{17+i},Y,2,Y,3,Y,1\n" for i in range(8))

if __name__ == "__main__":
    import textout
    textout.utf8()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="?", help="ballot CSV")
    ap.add_argument("--eligible", type=int, help="number of eligible faculty not on leave or recused")
    ap.add_argument("--qualtrics", metavar="FILE", help="read a raw Qualtrics CSV export instead")
    ap.add_argument("--demo", action="store_true", help="run a built-in three-way-cycle example")
    a = ap.parse_args()
    if a.qualtrics:
        with open(a.qualtrics, newline="", encoding="utf-8-sig") as fh:
            names, rows = read_qualtrics(fh)
        print(tally(names, rows, a.eligible))
    elif a.demo:
        names, rows = read_ballots(io.StringIO(DEMO))
        print(tally(names, rows, eligible=26))
    elif a.csv:
        with open(a.csv, newline="", encoding="utf-8-sig") as fh:
            names, rows = read_ballots(fh)
        print(tally(names, rows, a.eligible))
    else:
        ap.print_help()
