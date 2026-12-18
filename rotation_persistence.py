#!/usr/bin/env python3
"""rotation_persistence.py  --  does today's rotation leader still lead tomorrow?

Reads a rotation CSV (rotation_history.csv from the live board, or
rotation_backfill.csv from rotation_backfill.py; columns date,pair,leg_a,leg_b,
spread,lead[,captured_at,source]). For each pair it asks: when a side led on a
trading day (not flat), did the SAME side still lead the NEXT trading day?

Only consecutive trading days count -- a jump of more than a long weekend
(> MAX_GAP_DAYS calendar days) is treated as a gap and skipped, so missed days
don't create fake day-to-day pairs. Flat days don't count on either end. Rows
still marked 'live@intraday' (captured before the close) are ignored.

Prints two tables -- all data, and the most recent 12 months -- each with the
hit rate, sample size, a rough 95% CI, and a verdict vs a 50% coin flip.

    python rotation_persistence.py                      # ./rotation_history.csv
    python rotation_persistence.py --csv rotation_backfill.csv
    python rotation_persistence.py --csv rotation_backfill.csv --min-n 100
"""

import os
import csv
import math
import argparse
from datetime import date, timedelta
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CSV = os.path.join(HERE, "rotation_history.csv")
MAX_GAP_DAYS = 4   # Fri->Tue over a Monday holiday is 4; anything longer is a real gap


def load(path):
    """Return (by_pair, legs). by_pair: pair -> [(date, lead)] sorted by date,
    excluding provisional intraday rows. legs: pair -> set of tickers."""
    by_pair = defaultdict(list)
    legs = defaultdict(set)
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not row.get("pair") or not row.get("date"):
                continue
            if row.get("source") == "live@intraday":   # not a settled close
                continue
            by_pair[row["pair"]].append((row["date"], row.get("lead", "")))
            for k in ("leg_a", "leg_b"):
                if row.get(k):
                    legs[row["pair"]].add(row[k])
    for pair in by_pair:
        by_pair[pair].sort(key=lambda t: t[0])
    return by_pair, legs


def transitions(seq):
    """seq=[(date,lead)] sorted -> (hits, n, gaps_skipped). Consecutive trading
    days only; flat days excluded."""
    hits = n = gaps = 0
    for (d0, l0), (d1, l1) in zip(seq, seq[1:]):
        delta = (date.fromisoformat(d1) - date.fromisoformat(d0)).days
        if delta <= 0:
            continue
        if delta > MAX_GAP_DAYS:    # a trading day (or more) is missing between them
            gaps += 1
            continue
        if l0 == "flat" or l1 == "flat" or not l0 or not l1:
            continue
        n += 1
        if l0 == l1:
            hits += 1
    return hits, n, gaps


def wald_ci(hits, n):
    if n == 0:
        return (None, None)
    p = hits / n
    half = 1.96 * math.sqrt(p * (1 - p) / n)
    return (max(0.0, p - half), min(1.0, p + half))


def print_table(by_pair, title, min_n):
    print(f"\n{title}")
    print(f"{'Pair':24}{'hit%':>7}{'n':>5}{'days':>6}{'flat':>5}{'gap':>5}   {'95% CI':>11}  verdict")
    print("-" * 94)
    th = tt = 0
    for pair in sorted(by_pair):
        seq = by_pair[pair]
        days = len(seq)
        flats = sum(1 for _, l in seq if l == "flat")
        hits, n, gaps = transitions(seq)
        th += hits
        tt += n
        if n == 0:
            print(f"{pair:24}{'--':>7}{0:5}{days:6}{flats:5}{gaps:5}   {'--':>11}  not enough data")
            continue
        rate = hits / n
        lo, hi = wald_ci(hits, n)
        if n < min_n:
            verdict = f"too few (need ~{min_n}+)"
        elif lo > 0.5:
            verdict = "persists > 50% (95%)"
        elif hi < 0.5:
            verdict = "flips < 50% (95%)"
        else:
            verdict = "~50% (no signal)"
        print(f"{pair:24}{rate*100:6.1f}%{n:5}{days:6}{flats:5}{gaps:5}   "
              f"[{lo*100:3.0f},{hi*100:3.0f}]%  {verdict}")
    print("-" * 94)
    if tt:
        print(f"{'ALL PAIRS (pooled)':24}{th/tt*100:6.1f}%{tt:5}   -- pairs aren't independent (see note)")


def main():
    ap = argparse.ArgumentParser(description="Day-to-day rotation leadership persistence")
    ap.add_argument("--csv", default=DEFAULT_CSV, help="rotation CSV to analyze")
    ap.add_argument("--min-n", type=int, default=30,
                    help="non-flat transitions needed before a pair is trustworthy (default 30)")
    args = ap.parse_args()

    if not os.path.exists(args.csv):
        print(f"No data at {args.csv}.")
        print("Run rotation_backfill.py (history) or the dashboard for a few trading days first.")
        return
    by_pair, legs = load(args.csv)
    if not by_pair:
        print(f"{args.csv} has no usable (settled) rows yet.")
        return

    all_dates = sorted(d for seq in by_pair.values() for d, _ in seq)
    span = f"{all_dates[0]} .. {all_dates[-1]}" if all_dates else "(empty)"
    print(f"Source: {os.path.basename(args.csv)}   span: {span}")

    print_table(by_pair, f"ALL DATA  ({span})", args.min_n)

    cutoff = (date.today() - timedelta(days=365)).isoformat()
    recent = {p: [(d, l) for (d, l) in seq if d >= cutoff] for p, seq in by_pair.items()}
    recent = {p: s for p, s in recent.items() if s}
    print_table(recent, f"MOST RECENT 12 MONTHS  (since {cutoff})", args.min_n)

    spy_pairs = sorted(p for p, lg in legs.items() if "SPY" in lg)
    print("\nNotes")
    if spy_pairs:
        print("  * Not independent: these pairs all use SPY as a leg, so they move together")
        print("    and shouldn't be counted as separate confirmations --")
        print("      " + ", ".join(spy_pairs))
    print("  * Null is a coin flip (50% = no day-to-day memory). 95% margin ~= 1/sqrt(n):")
    print("      n=30 -> +-18pp   n=50 -> +-14pp   n=100 -> +-10pp   n=400 -> +-5pp.")
    print("    ~30 transitions (~6 weeks) is the minimum to glance at; ~100 (~5 months)")
    print("    for a usable +-10pp read. With 7 pairs, one will cross 50% by chance --")
    print("    trust a result only once it holds as more data arrives.")


if __name__ == "__main__":
    main()
