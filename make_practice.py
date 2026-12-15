#!/usr/bin/env python3
"""
make_practice.py — build the dry-run practice materials.

Writes into ./practice:
  voters_practice.csv              25 fictional voters (example.edu addresses)
  voters_practice_rank_vote.csv    the first 15 of them, for the senior-rank vote
  export_<scenario>.csv            simulated Qualtrics exports, in the real export layout:
                                   a question per place in the ranking (since 14 Dec 2026)
  export_1_clear_winner_rank_order.csv   scenario 1 in the older layout (one Rank Order
                                   question), so the tests prove older records still count
  tallypy_<scenario>.csv           the same ballots in tally.py's simpler format
Everything is deterministic: rerunning it reproduces the same files byte for byte.
"""
import csv, os, random, datetime

OUT = "practice"
os.makedirs(OUT, exist_ok=True)
NAMES = ["Ana Rivera", "Ben Osei", "Chen Wu"]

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
              "No one.")


def ordinal(k):
    return f"{k}{'th' if 10 <= k % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(k % 10, 'th')}"


def export_rows(cands, ballots, seed, form="places"):
    """Build a Qualtrics-style export: 3 header rows then one row per ballot. form="places"
    is the ballot since 14 December 2026, a question per place in the ranking, each holding
    the candidate chosen there (or No one, or blank); "rank_order" is the older ballot, one
    Rank Order question with a column per candidate holding its rank."""
    rng = random.Random(seed)
    n = len(cands)
    if form == "places":
        qcols = [f"OFFER{i + 1}" for i in range(n)] + [f"PLACE{k}" for k in range(1, n + 1)]
        qtext = ([f"Do you support extending an offer to {c}?" for c in cands] +
                 [(f"{RANK_INTRO}<br><br>" if k == 1 else "") + f"Your {ordinal(k)} choice"
                  for k in range(1, n + 1)])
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
            ranking = [at.get(k, "") for k in range(1, n + 1)]
            if i % 2 and "" in ranking:
                ranking[ranking.index("")] = "No one"
        else:
            ranking = [rank.get(c, "") for c in cands]
        rows.append(meta + [yes.get(c, "") for c in cands] + ranking)
    return rows


def write_scenario(tag, cands, ballots, seed=1):
    with open(f"{OUT}/export_{tag}.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(export_rows(cands, ballots, seed))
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

# 4. the revote that follows scenario 3: two candidates only
b4 = [({A: "Yes", B: "Yes"}, rk(A, B))] * 13 + \
     [({A: "Yes", B: "Yes"}, rk(B, A))] * 9 + \
     [({A: "No", B: "Yes"}, rk(B, A))] * 2
write_scenario("4_revote_two_candidates", [A, B], b4, seed=44)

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

write_voters()
