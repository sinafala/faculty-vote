#!/usr/bin/env python3
"""
tally.py — count a faculty-candidate ballot under the recommended one-ballot procedure.

Input: a CSV with one row per ballot and, for each candidate NAME, two columns:
    yes_NAME   Y / N / blank   (also accepts Yes/No/1/0; blank, A, Abstain = abstention)
    rank_NAME  1, 2, 3, ...    (blank = not ranked; unranked candidates count as below
                                every ranked candidate and tied with each other)
Any other columns (e.g. a response ID) are ignored.

Rule (the department's Faculty Candidate Voting Procedure, 14 December 2026):
  1. A candidate qualifies if yes votes are more than half of the yes + no votes cast for them.
  2. Qualified candidates are ordered by
       (i)   head-to-head wins against other qualified candidates (a tie counts 1/2),
       (ii)  total head-to-head votes received against other qualified candidates,
       (iii) yes votes from part (a);
  3. every group still level goes to a revote among those candidates, which asks for the
     ranking only (who qualifies was settled by the first vote); candidates the revote
     leaves level are placed by the chair, who explains the reasons in writing.
  Below quorum (half the eligible faculty, rounded up) a ballot decides nothing.
  A ballot whose ranking cannot be read as an order counts for part (a) only: one that
  names a candidate in two places, or (in the older form) gives two candidates one rank.
  A vote on one candidate has part (a) only: there is nothing to rank.

It also reads a raw Qualtrics export directly:

    python3 tally.py --qualtrics export.csv --eligible 24

In that mode the candidate names and the columns are worked out from the question text in
row 2 of the export. The offer questions read "Does <name> meet the basic requirements of
the search?" (ballots built before 15 December 2026: "Do you support extending an offer to
<name>?"; both are read). The
ranking is one question per place, whose text ends "Your 1st choice", "Your 2nd choice"
and so on, and whose answer is a candidate's name, "No one" or blank. (On the ballot each
place has a page of its own, listing only the candidates not yet ranked, so a voter cannot
name anyone twice; should a download still do so, that ballot's ranking is set aside, as
for a repeated rank in the older form.) Exports of ballots
built before 14 December 2026 have one Rank Order question instead, with a column per
candidate headed "<question> - <name>" holding its rank; both forms are read.

A revote's export has the ranking only, so its candidates are named on the command line:

    python3 tally.py --qualtrics revote.csv --eligible 24 --revote "Ana Rivera" "Ben Osei"

Usage:
    python3 tally.py ballots.csv --eligible 24
    python3 tally.py --qualtrics export.csv --eligible 24
    python3 tally.py --demo            # runs a built-in example (a three-way cycle)
"""
import argparse, csv, io, re, sys
from fractions import Fraction

YES = {"y", "yes", "1", "true"}
NO = {"n", "no", "0", "false"}


class CountError(Exception):
    """The ballots cannot be read or counted as given. Its text says why, in plain words.
    (Raised, never sys.exit: the windows count on a worker thread, where an exit would kill
    the thread without a word and leave the window waiting for good.)"""


def quorum(eligible):
    """Half the eligible faculty, rounded up."""
    return -(-int(eligible) // 2)


def read_ballots(fh):
    rows = list(csv.DictReader(fh))
    if not rows:
        raise CountError("No ballots found.")
    names = [c[4:] for c in rows[0] if c.lower().startswith("yes_")]
    for n in names:
        if f"rank_{n}" not in rows[0]:
            raise CountError(f"Missing column rank_{n}")
    return names, rows


def analyze(names, rows, rank_only=False):
    """Count the ballots. Returns a dict the report and other tools can both use.

    rank_only: a revote, which asks for the ranking only. Every candidate in it qualified in
    the first vote, and that is not reopened: all of them are ordered, by head-to-head wins
    and then total head-to-head votes (their Yes votes were level, or there would be no
    revote)."""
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
                try:
                    ranks[n] = int(v)
                except ValueError:
                    raise CountError(f"A ballot gives {n} the rank {v!r}, which is not a "
                                     f"whole number.") from None
        if r.get(UNUSABLE) or len(set(ranks.values())) != len(ranks):
            spoiled += 1
            continue
        for a in names:
            for b in names:
                if a == b or a not in ranks:
                    continue
                if b not in ranks or ranks[a] < ranks[b]:
                    P[(a, b)] += 1

    q = list(names) if rank_only else [n for n in names if 2 * yes[n] > yes[n] + no[n]]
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
                tied=tied, condorcet=condorcet, rank_only=bool(rank_only))


TESTS = ("head-to-head wins", "total head-to-head votes", "Yes votes")


def decided_by(a):
    """For each candidate in the order but the last, the test that placed them above the
    next: one of TESTS, or "level" where all three leave the two level."""
    key, out = a["key"], []
    for x, y in zip(a["order"], a["order"][1:]):
        out.append(next((t for i, t in enumerate(TESTS) if key[x][i] != key[y][i]), "level"))
    return out


def tally(names, rows, eligible=None, rank_only=False):
    a = analyze(names, rows, rank_only=rank_only)
    yes, no, P, q = a["yes"], a["no"], a["pairwise"], a["qualified"]
    wins, h2h, key, order, groups, spoiled = (a["wins"], a["h2h"], a["key"], a["order"],
                                              a["groups"], a["spoiled"])
    cw, tied = a["condorcet"], a["tied"]

    def decided_by(x, y):
        for i, label in enumerate(("head-to-head wins", "total head-to-head votes", "yes votes")):
            if key[x][i] != key[y][i]:
                return label
        return "TIED"

    out = io.StringIO()
    w = out.write
    w(f"Ballots received: {len(rows)}   (rankings unusable on {spoiled})\n")
    short = False
    if eligible:
        need = quorum(eligible)
        short = len(rows) < need
        w(f"Eligible faculty (not on leave, not recused): {eligible};  quorum (50%) = {need}.\n"
          f"  Ballots received {'<' if short else '>='} quorum"
          f"{' - quorum not met: no decision can be made' if short else ''}\n")
    else:
        w("QUORUM NOT CHECKED: give --eligible N. Below quorum a ballot decides nothing, so "
          "what follows is a result only if quorum was met.\n")
    if rank_only:
        w("\nA revote: the ranking only. Who qualifies was settled by the first vote.\n")
    else:
        w("\nPart (a): offer votes (abstentions are not votes)\n")
        w(f"  {'candidate':<14}{'yes':>5}{'no':>5}{'abst':>6}   qualifies?\n")
        for n in names:
            ab = len(rows) - yes[n] - no[n]
            w(f"  {n:<14}{yes[n]:>5}{no[n]:>5}{ab:>6}   {'YES' if n in q else 'no'}\n")
    if len(names) > 1:
        w("\nHead-to-head counts (row ranked above column), all candidates\n")
        w("  " + " " * 14 + "".join(f"{b:>10}" for b in names) + "\n")
        for a in names:
            w(f"  {a:<14}" + "".join(f"{('-' if a == b else P[(a, b)]):>10}" for b in names)
              + "\n")
    if short:
        w("\nRESULT: NO DECISION - quorum not met. The ballot decides nothing, whatever the "
          "counts show, and the vote is held again.\n")
        return out.getvalue()
    if not q:
        w("\nRESULT: no candidate qualifies - no offer is recommended.\n")
        return out.getvalue()
    if len(names) == 1:
        w(f"\nRESULT: {names[0]} qualifies.\n")
        return out.getvalue()
    w("\nQualified candidates, ordered (candidates marked = are level: they have no order "
      "between them)\n" if any(len(g) > 1 for g in groups) else
      "\nQualified candidates, ordered\n")
    w(f"  {'rank':<6}{'candidate':<14}{'h2h wins':>9}{'h2h votes':>11}{'yes':>6}\n")
    for i, n in zip(places(order, tied), order):
        w(f"  {i:<6}{n:<14}{float(key[n][0]):>9.1f}{key[n][1]:>11}{key[n][2]:>6}\n")
    if cw and len(q) == 1:
        w(f"\n{cw[0]} is the only candidate who qualifies.\n")
    elif cw:
        w(f"\n{cw[0]} beats every other qualified candidate head-to-head.\n")
    elif len(q) >= 2:
        w("\nNo candidate beats every other qualified candidate head-to-head; tie-breaks applied.\n")
    for a, b in zip(order, order[1:]):
        d = decided_by(a, b)
        w(f"  {a} and {b}: level on every test\n" if d.startswith("TIED")
          else f"  {a} over {b}: decided by {d}\n")
    ties = [g for g in groups if len(g) > 1]
    if ties:
        for g in ties:
            if rank_only:
                w(f"\nSTILL LEVEL AFTER THE REVOTE: {', '.join(g)}  (the chair decides their "
                  f"order, and explains the reasons in writing)\n")
            else:
                w(f"\nREVOTE REQUIRED among: {', '.join(g)}  (a ballot on these candidates "
                  f"only, asking for the ranking only; if still level, the chair decides)\n")
    else:
        w(f"\nRESULT: recommended order {' > '.join(order)}\n")
    return out.getvalue()


def places(order, tied=()):
    """Each candidate's place in the order, as it is written: "1", "2", …, and for candidates
    level with each other the place they share, marked "=" ("2=", "2="). Level candidates
    have no order between them until a revote or the chair gives one; the order they are
    listed in is only the order the ballot happened to list them in."""
    out, i = [], 0
    while i < len(order):
        g = next((g for g in tied or [] if order[i] in g), None)
        n = len(g) if g else 1
        out += [f"{i + 1}=" if g else str(i + 1)] * n
        i += n
    return out


def order_text(order, tied=(), sep=" > ", esc=str):
    """The order on one line, level candidates joined by "=": Ana > Ben = Chen."""
    out, i = [], 0
    while i < len(order):
        g = next((g for g in tied or [] if order[i] in g), None)
        n = len(g) if g else 1
        out.append(" = ".join(esc(x) for x in order[i:i + n]))
        i += n
    return sep.join(out)


#: The offer question, as the ballot asks it (the procedure's wording), and as ballots built
#: before 15 December 2026 asked it. Both are read, so older records still count.
OFFER_RE = re.compile(r"^Does (.+) meet the basic requirements of the search\?$")
OFFER_MARK = "extending an offer to"
RANK_MARK = "Rank the candidates"


def offer_name(text):
    """The candidate an offer question is about, or None if the text is not one."""
    t = (text or "").strip()
    m = OFFER_RE.match(t)
    if m:
        return m.group(1).strip() or None
    if OFFER_MARK in t:
        return t.split(OFFER_MARK, 1)[1].strip().rstrip("?").strip() or None
    return None


#: As qualtrics.PLACE_RE and qualtrics.NO_ONE (tally.py stands alone, so they are repeated).
PLACE_RE = re.compile(r"Your (\d+)(?:st|nd|rd|th) choice\s*$")
NO_ONE = "No one"
#: Set on a ballot whose ranking names a candidate in two places: its ranking is not used.
UNUSABLE = "ranking_unusable"


#: The Status Qualtrics gives a response from a respondent, as a label or as a code. Every
#: other status is not a voter's ballot: "Survey Preview" (someone previewing the survey,
#: perhaps the operator), "Survey Test" (generated test responses), "Imported", "Spam" and so
#: on. Those are left out of the count, and every reader of the export (the count, the check
#: before it, the written result and the verifier's recount) leaves out the same ones.
BALLOT_STATUS = ("ip address", "0")
#: How a response that was never submitted is listed among those left out. Qualtrics can
#: record one as a partial response (Finished False); the procedure says it does not exist.
UNFINISHED = "not submitted"


def read_qualtrics(fh, quiet=False, names=None):
    """Parse a raw Qualtrics CSV export: 3 header rows, then one row per ballot. Responses
    that are not voters' ballots (see BALLOT_STATUS) are left out. names: see
    read_qualtrics_full."""
    names, out, _ = read_qualtrics_full(fh, quiet=quiet, names=names)
    return names, out


def read_qualtrics_full(fh, quiet=False, include_all=False, names=None):
    """As read_qualtrics, and also the responses left out: (names, ballots, left_out), where
    left_out lists (row number in the file, its Status) for each. include_all counts them
    too; only tools/live_dry_run.py does that, for ballots it recorded through the API. A
    response that was never submitted (its Finished column says False) is always left out,
    and listed as UNFINISHED: a ballot that was never submitted does not exist.

    names: give the candidates for a revote's export, which has the ranking only and so does
    not name them in its questions. Any offer question in such an export is not read. Without
    names, the candidates are those of the offer questions; a ballot on one candidate has no
    ranking."""
    rows = list(csv.reader(fh))
    if len(rows) < 3:
        raise CountError("That does not look like a Qualtrics export (fewer than 3 header "
                         "rows).")
    short, text = rows[0], rows[1]
    offer, rank, place = {}, {}, {}
    for i, t in enumerate(text):
        m = PLACE_RE.search(t.strip())
        who = offer_name(t)
        if who:
            offer[who] = i
        elif m:
            place[int(m.group(1))] = i
        elif RANK_MARK in t and " - " in t:
            rank[t.rsplit(" - ", 1)[1].strip()] = i
    rank_only = names is not None
    if rank_only:
        names, offer = list(names), {}
        if not place:
            raise CountError("Could not find the ranking. A revote's export should have a "
                             "question for each place (\"Your 1st choice\", and so on).")
    elif not offer:
        raise CountError(
            "Could not find the offer questions. Expected their text to read \"Does <name> "
            "meet the basic requirements of the search?\" — check row 2 of the export, or "
            "rename the columns and use the yes_<name> / rank_<name> format instead.")
    else:
        names = list(offer)
    if place:
        if sorted(place) != list(range(1, len(names) + 1)):
            raise CountError(f"The ranking should have a place for each of the {len(names)} "
                             f"candidates; the export has places {sorted(place)}.")
    elif len(names) > 1:
        missing = [n for n in names if n not in rank]
        if missing:
            raise CountError("Found offer questions but no rank column for: "
                             + ", ".join(missing))
    if not quiet:
        how = (f"ranking in {len(place)} places ({', '.join(short[place[k]] for k in sorted(place))})"
               if place else ("ranking as one Rank Order question" if rank else "no ranking"))
        print("Detected candidates: " + ", ".join(
            f"{n} ({short[offer[n]]})" if n in offer else n for n in names) + f"; {how}\n")
    status_col = short.index("Status") if "Status" in short else None
    done_col = short.index("Finished") if "Finished" in short else None
    out, left_out = [], []
    for line, r in enumerate(rows[3:], start=4):
        if not any(x.strip() for x in r):
            continue
        status = r[status_col].strip() if status_col is not None and status_col < len(r) else ""
        done = r[done_col].strip().lower() if done_col is not None and done_col < len(r) else ""
        if status and status.lower() not in BALLOT_STATUS:
            left_out.append((line, status))
            if not include_all:
                continue
        elif done in ("false", "0"):
            left_out.append((line, UNFINISHED))
            continue
        row = {}
        for n in names:
            v = r[offer[n]].strip() if n in offer and offer[n] < len(r) else ""
            if v.lower() not in ("yes", "no", "abstain", ""):
                # Counting it as an abstention would be a guess, and could change who
                # qualifies: the ballot offers these three answers and no other.
                raise CountError(f"Row {line} of the export answers the question about {n} "
                                 f"with {v!r}, which is not Yes, No or Abstain. Nothing is "
                                 f"counted until that is explained.")
            row[f"yes_{n}"] = {"yes": "Y", "no": "N"}.get(v.lower(), "")
            if not place:
                row[f"rank_{n}"] = (r[rank[n]].strip() if n in rank and rank[n] < len(r)
                                    else "")
        if place:
            row.update(ranks_from_places(names, [r[place[k]].strip() if place[k] < len(r) else ""
                                                 for k in sorted(place)], line))
        out.append(row)
    return names, out, left_out


def ranks_from_places(names, chosen, line=None):
    """A ballot's ranking, from the candidate chosen at each place (1st first; "No one" or
    blank leaves a place empty), as rank_<name> columns. A candidate named in two places
    makes the ranking unusable (UNUSABLE is set): it cannot be read as an order."""
    first, twice = {}, False
    for k, who in enumerate(chosen, start=1):
        if not who or who == NO_ONE:
            continue
        if who not in names:
            raise CountError(f"Row {line} of the export ranks {who!r}, who is not a "
                             f"candidate.")
        if who in first:
            twice = True
        else:
            first[who] = k
    row = {f"rank_{n}": str(first[n]) if n in first else "" for n in names}
    if twice:
        row[UNUSABLE] = "yes"
    return row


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
    ap.add_argument("--revote", nargs="+", metavar="NAME",
                    help="with --qualtrics: the export is a revote's (the ranking only), "
                         "between these candidates")
    a = ap.parse_args()
    try:
        if a.qualtrics:
            with open(a.qualtrics, newline="", encoding="utf-8-sig") as fh:
                names, rows = read_qualtrics(fh, names=a.revote)
            print(tally(names, rows, a.eligible, rank_only=bool(a.revote)))
        elif a.demo:
            names, rows = read_ballots(io.StringIO(DEMO))
            print(tally(names, rows, eligible=26))
        elif a.csv:
            with open(a.csv, newline="", encoding="utf-8-sig") as fh:
                names, rows = read_ballots(fh)
            print(tally(names, rows, a.eligible))
        else:
            ap.print_help()
    except CountError as e:
        sys.exit(str(e))
