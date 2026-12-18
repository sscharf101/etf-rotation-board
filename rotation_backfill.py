#!/usr/bin/env python3
"""rotation_backfill.py  --  reconstruct past daily closing rotation reads.

Pulls ~3 years of Yahoo DAILY closes for the rotation legs, computes each day's
close-to-close % move, then each pair's spread (A% - B%) and leader using the
SAME 0.10 flat threshold as the live board. Writes one row per pair per trading
day to a SEPARATE, gitignored CSV (default rotation_backfill.csv).

Only spreads and leader labels are saved -- NO price data is written to disk.

    python rotation_backfill.py
    python rotation_backfill.py --years 3 --out rotation_backfill.csv
"""

import os
import csv
import argparse
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

import etf_dashboard as d  # reuse SPREADS, flat threshold, and the spread->lead logic

FIELDS = ["date", "pair", "leg_a", "leg_b", "spread", "lead"]
DEFAULT_OUT = os.path.join(d.HERE, "rotation_backfill.csv")


def main():
    ap = argparse.ArgumentParser(description="Backfill daily closing rotation reads from Yahoo")
    ap.add_argument("--years", type=int, default=3, help="years of history (default 3)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="output CSV (gitignored)")
    args = ap.parse_args()

    tickers = sorted({t for _, a, b, _, _ in d.SPREADS for t in (a, b)})
    start = (date.today() - timedelta(days=365 * args.years + 10)).isoformat()
    print(f"fetching {args.years}y daily closes for {len(tickers)} tickers ...")
    data = yf.download(tickers, start=start, interval="1d", group_by="ticker",
                       auto_adjust=True, progress=False, threads=True)

    closes = {}
    for t in tickers:
        try:
            s = data[t]["Close"].dropna()
            if not s.empty:
                closes[t] = s
        except Exception:  # noqa: BLE001
            print(f"  ! no data for {t}")
    if not closes:
        print("no price data returned; aborting.")
        return

    # close-to-close % move per ticker; spreads are differences of these moves
    pct = pd.DataFrame(closes).sort_index().pct_change() * 100.0

    rows = []
    days = 0
    for ts, prow in pct.iterrows():
        if prow.isna().all():       # first row has no prior close
            continue
        day = ts.strftime("%Y-%m-%d")
        pct_by = {t: (None if pd.isna(prow.get(t)) else float(prow.get(t))) for t in tickers}
        day_rows = d._spread_rows_from_pct(pct_by)
        if not day_rows:
            continue
        days += 1
        for r in day_rows:
            rows.append({"date": day, "pair": r["label"], "leg_a": r["a"],
                         "leg_b": r["b"], "spread": f'{r["spread"]:.4f}', "lead": r["lead"]})

    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    print(f"wrote {len(rows)} rows across {days} trading days -> {args.out}")
    print("(spreads + leader labels only; no price data saved)")


if __name__ == "__main__":
    main()
