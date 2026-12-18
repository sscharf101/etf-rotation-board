#!/usr/bin/env python3
"""rotation_persistence.py  --  does today's rotation leader still lead tomorrow?

Reads rotation_history.csv (written by etf_dashboard.py: one row per pair per
trading day, columns date,pair,leg_a,leg_b,spread,lead). For each pair it walks
consecutive recorded trading days and asks: when a side led on day N (not flat),
did the SAME side still lead on the next recorded day? Prints the hit rate and
the sample size.

Flat days (no clear leader) are not counted, on either end of a transition.

    python rotation_persistence.py            # read ./rotation_history.csv
    python rotation_persistence.py --csv PATH
    python rotation_persistence.py --min-n 40 # transitions needed to trust a pair
"""

import os
import csv
import math
import argparse
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CSV = os.path.join(HERE, "rotation_history.csv")


def load(path):
    """pair -> [(date, lead), ...] sorted by date."""
    by_pair = defaultdict(list)
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("pair") and row.get("date"):
                by_pair[row["pair"]].append((row["date"], row.get("lead", "")))
    for pair in by_pair:
        by_pair[pair].sort(key=lambda t: t[0])
    return by_pair


def analyze(seq):
    """seq=[(date,lead),...] -> (hits, transitions, days, flats)."""
    days = len(seq)
    flats = sum(1 for _, lead in seq if lead == "flat")
    hits = trans = 0
    for (_, l0), (_, l1) in zip(seq, seq[1:]):
        if l0 == "flat" or l1 == "flat" or not l0 or not l1:
            continue
        trans += 1
        if l0 == l1:
            hits += 1
    return hits, trans, days, flats


def wald_ci(hits, n):
    """95% confidence interval for a proportion (rough; Wald)."""
    if n == 0:
        return (None, None)
    p = hits / n
    half = 1.96 * math.sqrt(p * (1 - p) / n)
    return (max(0.0, p - half), min(1.0, p + half))


def main():
    ap = argparse.ArgumentParser(description="Day-to-day rotation leadership persistence")
    ap.add_argument("--csv", default=DEFAULT_CSV, help="path to rotation_history.csv")
    ap.add_argument("--min-n", type=int, default=30,
                    help="non-flat transitions needed before a pair is worth trusting (default 30)")
    args = ap.parse_args()

    if not os.path.exists(args.csv):
        print(f"No data yet at {args.csv}.")
        print("Run the dashboard on a few trading days first -- it appends one row per pair per day.")
        return
    by_pair = load(args.csv)
    if not by_pair:
        print("rotation_history.csv has no rows yet.")
        return

    print(f"{'Pair':24}{'hit rate':>9}{'n':>5}{'days':>6}{'flat':>6}   {'95% CI':>12}   verdict")
    print("-" * 92)
    tot_hits = tot_trans = 0
    for pair in sorted(by_pair):
        hits, trans, days, flats = analyze(by_pair[pair])
        tot_hits += hits
        tot_trans += trans
        if trans == 0:
            print(f"{pair:24}{'--':>9}{trans:5}{days:6}{flats:6}   {'--':>12}   no non-flat transitions yet")
            continue
        rate = hits / trans
        lo, hi = wald_ci(hits, trans)
        if trans < args.min_n:
            verdict = f"too few (need ~{args.min_n}+)"
        elif lo > 0.5:
            verdict = "persists > 50% (95%)"
        elif hi < 0.5:
            verdict = "flips < 50% (95%)"
        else:
            verdict = "indistinguishable from 50%"
        ci = f"[{lo*100:3.0f},{hi*100:3.0f}]%"
        print(f"{pair:24}{rate*100:8.1f}%{trans:5}{days:6}{flats:6}   {ci:>12}   {verdict}")

    print("-" * 92)
    if tot_trans:
        print(f"{'ALL PAIRS (pooled)':24}{tot_hits/tot_trans*100:8.1f}%{tot_trans:5}"
              f"   -- pairs aren't independent; a rough guide only")

    maxdays = max(len(v) for v in by_pair.values())
    print()
    print("How many days before this means anything")
    print("  Null = a coin flip (50% -> leadership has no day-to-day memory). The 95%")
    print("  margin on a hit rate is about 1/sqrt(n) over n non-flat transitions:")
    print("     n= 30 -> +-18pp    n= 50 -> +-14pp    n=100 -> +-10pp    n=400 -> +-5pp")
    print("  So ~30 transitions (about 6 weeks of trading days) is the minimum worth a")
    print("  glance; ~100 (about 5 months) gives a usable +-10pp estimate. Flat days")
    print("  don't count, so you'll need somewhat more calendar days than that. And with")
    print("  7 pairs tested at once, one will clear 50% by chance -- trust a result only")
    print("  once it holds as more data comes in, not the first pair that crosses the line.")
    print(f"  You currently have up to {maxdays} recorded day(s) per pair.")


if __name__ == "__main__":
    main()
