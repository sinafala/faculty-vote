#!/usr/bin/env python3
"""
make_practice.py — build the dry-run practice materials.

Writes into ./practice:
  voters_practice.csv              25 fictional voters (example.edu addresses)
  voters_practice_rank_vote.csv    the first 15 of them, for the senior-rank vote
  export_<scenario>.csv            simulated Qualtrics exports, in the real export layout:
                                   the offer questions as the procedure words them (since
                                   15 Dec 2026) and a question per place in the ranking; a
                                   revote's has the ranking only, and a vote on one candidate
                                   the offer question only
  export_1_clear_winner_rank_order.csv   scenario 1 in the older layout (one Rank Order
                                   question) and the older wording of the offer question, so
                                   the tests prove older records still count
  tallypy_<scenario>.csv           the same ballots in tally.py's simpler format
Everything is deterministic: rerunning it reproduces the same files byte for byte.
"""
import csv, os, random, datetime

OUT = "practice"
os.makedirs(OUT, exist_ok=True)
NAMES = ["Ana Rivera", "Ben Osei", "Chen Wu"]
DEE = "Dee Park"                    # a fourth candidate, for the vote with two ties

VOTERS = [
    ("Priya", "Anand"), ("Marcus", "Bell"), ("Dana", "Cho"), ("Omar", "Darwish"),
    ("Elena", "Ferraro"), ("Grace", "Han"), ("Tomas", "Iglesias"), ("Nia", "Jackson"),
    ("Ravi", "Kumar"), ("Hanna", "Lindqvist"), ("Diego", "Morales"), ("Yuki", "Nakamura"),
    ("Chidi", "Okonkwo"), ("Sofia", "Petrova"), ("Liam", "Quinn"), ("Aisha", "Rahman"),
    ("Jonas", "Svensson"), ("Mei", "Tan"), ("Ivan", "Ustinov"), ("Clara", "Vogel"),
    ("Noah", "Weiss"), ("Leila", "Yousfi"), ("Peter", "Zajac"), ("Rosa", "Alvarez"), ("Tao", "Bergstrom"),
]


def write_voters():
    for fn, rows in (("voters_practice.csv", VOTERS),
                     ("voters_practice_rank_vote.csv", VOTERS[:15])):
        with open(f"{OUT}/{fn}", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["email", "firstName", "lastName"])
            for first, last in rows:
                w.writerow([f"{first.lower()}.{last.lower()}@example.edu", first, last])
    print(f"voters_practice.csv ({len(VOTERS)}), voters_practice_rank_vote.csv ({len(VOTERS[:15])})")


META = ["StartDate", "EndDate", "Status", "Progress", "Duration (in seconds)", "Finished",
        "RecordedDate", "ResponseId", "DistributionChannel", "UserLanguage"]
META_TEXT = ["Start Date", "End Date", "Response Type", "Progress", "Duration (in seconds)",
             "Finished", "Recorded Date", "Response ID", "Distribution Channel", "User Language"]


RANK_INTRO = ("Rank the candidates in order of preference, one place per page, starting "
              "with your first choice. Each later page lists only the candidates you have "
              "not yet ranked. To rank fewer, leave the remaining places empty, or choose "
              "No one. A candidate you do not rank counts below every candidate you rank.")


def ordinal(k):
    return f"{k}{'th' if 10 <= k % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(k % 10, 'th')}"


def export_rows(cands, ballots, seed, form="places", offer=True):
    """Build a Qualtrics-style export: 3 header rows then one row per ballot. form="places"
    is the ballot since 14 December 2026, a question per place in the ranking, each holding
    the candidate chosen there (or No one, or blank); "rank_order" is the older ballot, one
    Rank Order question with a column per candidate holding its rank. offer=False is a
    revote's export: the ranking only. One candidate: the offer question only."""
    rng = random.Random(seed)
    n = len(cands)
    places = range(1, n + 1) if n > 1 else []
    if form == "places":
        qcols = ([f"OFFER{i + 1}" for i in range(n)] if offer else []) \
            + [f"PLACE{k}" for k in places]
        qtext = ([f"Does {c} meet the basic requirements of the search?" for c in cands]
                 if offer else []) + \
                [(f"{RANK_INTRO}<br><br>" if k == 1 else "") + f"Your {ordinal(k)} choice"
                 for k in places]
    else:
        qcols = [f"Q{i + 1}" for i in range(n)] + [f"Q{n + 1}_{i + 1}" for i in range(n)]
        qtext = ([f"Do you support extending an offer to {c}?" for c in cands] +
                 [f"Rank the candidates in order of preference (1 = most preferred). "
                  f"You may leave a candidate unranked. - {c}" for c in cands])
    rows = [META + qcols, META_TEXT + qtext,
            [f'{{"ImportId":"{c.lower()}"}}' for c in META] +
            [f'{{"ImportId":"{c}"}}' for c in qcols]]
    t = datetime.datetime(2027, 2, 11, 15, 32, 0)
    for i, (yes, rank) in enumerate(ballots):
        dur = rng.randint(38, 190)
        start = t + datetime.timedelta(seconds=rng.randint(0, 240))
        end = start + datetime.timedelta(seconds=dur)
        fmt = "%Y-%m-%d %H:%M:%S"
        meta = [start.strftime(fmt), end.strftime(fmt), "IP Address", 100, dur, "True",
                end.strftime(fmt), f"R_practice{i:04d}", "email", "EN"]
        if form == "places":
            # An empty place is blank, but on odd rows the first empty one is No one: both
            # mean nobody. No one can be chosen once only, as later places no longer offer it.
            at = {k: c for c, k in rank.items()}
            ranking = [at.get(k, "") for k in places]
            if i % 2 and "" in ranking:
                ranking[ranking.index("")] = "No one"
        else:
            ranking = [rank.get(c, "") for c in cands]
        rows.append(meta + ([yes.get(c, "") for c in cands] if offer else []) + ranking)
    return rows


def write_scenario(tag, cands, ballots, seed=1, offer=True):
    with open(f"{OUT}/export_{tag}.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(export_rows(cands, ballots, seed, offer=offer))
    if not offer:
        print(f"export_{tag}.csv  ({len(ballots)} ballots, the ranking only)")
        return
    if tag == "1_clear_winner":
        with open(f"{OUT}/export_{tag}_rank_order.csv", "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(export_rows(cands, ballots, seed, form="rank_order"))
    with open(f"{OUT}/tallypy_{tag}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([f"{p}_{c.split()[0]}" for c in cands for p in ("yes", "rank")])
        for yes, rank in ballots:
            row = []
            for c in cands:
                v = yes.get(c, "")
                row += ["Y" if v == "Yes" else ("N" if v == "No" else ""), rank.get(c, "")]
            w.writerow(row)
    print(f"export_{tag}.csv / tallypy_{tag}.csv  ({len(ballots)} ballots)")


A, B, C = NAMES
YES3 = {A: "Yes", B: "Yes", C: "Yes"}


def rk(*order):
    return {c: i + 1 for i, c in enumerate(order)}


# 1. clear winner: A and B qualify, C does not; A beats B head-to-head
b1 = []
b1 += [({A: "Yes", B: "Yes", C: "No"}, rk(A, B, C))] * 13
b1 += [({A: "Yes", B: "Yes", C: "Yes"}, rk(B, A, C))] * 6
b1 += [({A: "Yes", B: "No", C: "Yes"}, rk(A, C, B))] * 4
b1 += [({A: "No", B: "Yes", C: "Abstain"}, rk(B, A))] * 2
write_scenario("1_clear_winner", NAMES, b1, seed=11)

# 2. three-way cycle: nobody beats everyone; total head-to-head votes decides
b2 = [(YES3, rk(A, B, C))] * 9 + [(YES3, rk(B, C, A))] * 8 + [(YES3, rk(C, A, B))] * 8
write_scenario("2_cycle", NAMES, b2, seed=22)

# 3. exact tie between A and B on all three tests -> revote required
b3 = [({A: "Yes", B: "Yes", C: "No"}, rk(A, B, C))] * 12 + \
     [({A: "Yes", B: "Yes", C: "No"}, rk(B, A, C))] * 12
write_scenario("3_tie_revote_needed", NAMES, b3, seed=33)

# 4. the revote that follows scenario 3: the two tied candidates, the ranking only
b4 = [({}, rk(A, B))] * 13 + [({}, rk(B, A))] * 11
write_scenario("4_revote_two_candidates", [A, B], b4, seed=44, offer=False)

# 5. abstentions, partial rankings, one voter who ranks nobody
b5 = []
b5 += [({A: "Yes", B: "Yes", C: "Abstain"}, rk(A, B))] * 9
b5 += [({A: "Yes", B: "Abstain", C: "Yes"}, rk(C, A))] * 6
b5 += [({A: "Abstain", B: "Yes", C: "Yes"}, rk(B, C, A))] * 5
b5 += [({A: "Yes", B: "No", C: "No"}, {A: 1})] * 2
b5 += [({A: "Abstain", B: "Abstain", C: "Abstain"}, {})] * 1
write_scenario("5_abstentions_partial", NAMES, b5, seed=55)

# 6. nobody reaches a majority
b6 = []
b6 += [({A: "No", B: "No", C: "Yes"}, rk(C, A, B))] * 8
b6 += [({A: "Yes", B: "No", C: "No"}, rk(A, B, C))] * 8
b6 += [({A: "No", B: "Yes", C: "No"}, rk(B, C, A))] * 7
write_scenario("6_no_qualifier", NAMES, b6, seed=66)

# 7. two ties: A and B level for first, C and D level for third. Both are revoted.
D = DEE
YES4 = {A: "Yes", B: "Yes", C: "Yes", D: "Yes"}
b7 = [(YES4, rk(A, B, C, D))] * 7 + [(YES4, rk(B, A, D, C))] * 7
write_scenario("7_two_ties", [A, B, C, D], b7, seed=77)

# 8. one candidate: the offer question only, nothing to rank
b8 = [({A: "Yes"}, {})] * 15 + [({A: "No"}, {})] * 6 + [({A: "Abstain"}, {})] * 3
write_scenario("8_one_candidate", [A], b8, seed=88)

# 9. a revote that leaves A and B level again: the chair decides
b9 = [({}, rk(A, B))] * 12 + [({}, rk(B, A))] * 12
write_scenario("9_revote_still_level", [A, B], b9, seed=99, offer=False)

# 10. the revote for the lower tie of scenario 7: C and D
b10 = [({}, rk(D, C))] * 14 + [({}, rk(C, D))] * 10
write_scenario("10_revote_lower_pair", [C, D], b10, seed=110, offer=False)

write_voters()
