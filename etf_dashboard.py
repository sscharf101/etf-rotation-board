#!/usr/bin/env python3
"""
etf_dashboard.py  --  Daily ETF rotation glance-board with intraday sparklines.

Each tile draws the ETF's INTRADAY PRICE PATH as a little line (SVG sparkline)
with a dashed baseline at the prior close -- so at a glance you can see the
*shape*: which names are climbing while others roll over, and when. Plus the
day's % change and last price.

Two batched yfinance calls per refresh (intraday 5-min path + prior close), then
a self-contained, auto-refreshing HTML page is written. Open the HTML once and
leave it up as a "popup sheet" -- it reloads itself every REFRESH_SECONDS.

Quotes are Yahoo Finance (~15 min delayed). Glance / rotation reading, not live
trading.

Usage:
    python etf_dashboard.py              # loop, rewrite every 60s
    python etf_dashboard.py --once       # write once and exit
    python etf_dashboard.py --interval 30
    python etf_dashboard.py --open       # open the HTML in your browser
"""

import os
import sys
import csv
import time
import atexit
import argparse
import webbrowser
from datetime import datetime

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # noqa: BLE001
    ET = None

import yfinance as yf

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_HTML = os.path.join(HERE, "etf_dashboard.html")
STOP_FILE = os.path.join(HERE, "etf_dashboard.stop")  # stop_dashboard asks us to quit by creating this
PID_FILE = os.path.join(HERE, "etf_dashboard.pid")    # our pid, so the stopper can confirm/force exit
ROTATION_CSV = os.path.join(HERE, "rotation_history.csv")  # daily closing reads (spreads + labels only)
ROTATION_FIELDS = ["date", "pair", "leg_a", "leg_b", "spread", "lead", "captured_at", "source"]
REFRESH_SECONDS = 60
INTRADAY_INTERVAL = "5m"   # sparkline resolution: "1m","2m","5m"...
ROTATION_FLAT_THRESHOLD = 0.10  # |A% - B%| below this reads "flat", not a signal

# NYSE full-day market holidays (YYYY-MM-DD, observed). Update as years roll on.
US_MARKET_HOLIDAYS = {
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}

# Days NYSE closes at 1:00 PM ET.
US_MARKET_EARLY_CLOSES = {"2026-11-27", "2026-12-24", "2027-11-26"}

# ---------------------------------------------------------------------------
# EDIT ME: your ETF panel. (SYMBOL, "label"). Group keys are section headers.
# ---------------------------------------------------------------------------
GROUPS = {
    "Broad & Size": [
        ("SPY", "S&P 500"), ("QQQ", "Nasdaq 100"), ("DIA", "Dow 30"),
        ("IWM", "Russell 2000"), ("RSP", "S&P Equal-Wt"), ("IJH", "Mid Cap"),
        ("IJR", "Small Cap"), ("MAGS", "Mag 7"), ("IDEV", "Dev ex-US"),
    ],
    "Sectors": [
        ("XLK", "Tech"), ("XLF", "Financials"), ("XLE", "Energy"),
        ("XLV", "Health"), ("XLY", "Cons Disc"), ("XLP", "Cons Stpl"),
        ("XLI", "Industrials"), ("XLU", "Utilities"), ("XLRE", "Real Estate"),
    ],
    "Banks & Insurance": [
        ("KRE", "Reg Banks"), ("KBWB", "Big Banks"), ("KIE", "Insurance"),
    ],
    "Tech & Growth themes": [
        ("SMH", "Semis (VanEck)"), ("SOXX", "Semis (iShares)"), ("IGV", "Software"),
        ("SKYY", "Cloud"), ("CIBR", "Cybersecurity"), ("ARKK", "ARK Innov"),
        ("SPRX", "Spear Alpha"),
    ],
    "Energy, Metals & Miners": [
        ("XOP", "Oil & Gas E&P"), ("GDX", "Gold Miners"), ("XME", "Metals & Mining"),
        ("REMX", "Rare Earth"),
    ],
    "Clean energy": [
        ("ICLN", "Clean Energy"), ("TAN", "Solar"),
    ],
    "Health & Biotech": [
        ("XBI", "Biotech"), ("IHI", "Medical Devices"),
    ],
    "Consumer, Aero, Travel & Space": [
        ("XRT", "Retail"), ("ITA", "Aero & Defense"), ("JETS", "Airlines"),
        ("NASA", "Space"),
    ],
    "Crypto & Cannabis": [
        ("IBIT", "Bitcoin"), ("MSOS", "US Cannabis"),
    ],
}

# ---------------------------------------------------------------------------
# Rotation-read spreads: (label, LEG_A, LEG_B, "A-leading text", "B-leading text").
# Rendered only when BOTH legs are present. Reads A% - B%.
# ---------------------------------------------------------------------------
SPREADS = [
    ("Cap rotation", "IWM", "SPY", "small-cap leading", "large-cap leading"),
    ("Breadth", "RSP", "SPY", "broad (equal-wt ahead)", "narrow (mega-cap ahead)"),
    ("Mag-7 concentration", "MAGS", "RSP", "mega-cap crowding in", "money spreading out"),
    ("Cyclical vs Defensive", "XLY", "XLP", "cyclicals leading", "defensives leading"),
    ("Semis leadership", "SMH", "SPY", "semis leading tape", "semis lagging tape"),
    ("Software vs Semis", "IGV", "SMH", "software leading chips", "chips leading software"),
    ("Regional banks", "KRE", "XLF", "regionals leading financials", "regionals lagging financials"),
]


def all_symbols():
    seen, out = set(), []
    for rows in GROUPS.values():
        for sym, _ in rows:
            if sym not in seen:
                seen.add(sym)
                out.append(sym)
    return out


def _series(df, sym):
    try:
        return [float(x) for x in df[sym]["Close"].dropna().tolist()]
    except Exception:  # noqa: BLE001
        return []


def _session_date(intr, sym):
    """New York date of the session being shown (the latest intraday bar).

    On weekends, holidays and before the open this is the last trading day,
    not today."""
    try:
        ts = intr[sym]["Close"].dropna().index[-1]
    except Exception:  # noqa: BLE001
        return None
    if ET and ts.tzinfo is not None:
        ts = ts.tz_convert(ET)
    return ts.date()


def _prev_close(daily, sym, session):
    """Close of the last daily bar BEFORE the session being shown.

    If there is no intraday data, treat the newest daily bar as the session."""
    if daily is None:
        return None
    try:
        closes = daily[sym]["Close"].dropna()
    except Exception:  # noqa: BLE001
        return None
    if closes.empty:
        return None
    if session is None:
        session = closes.index[-1].date()
    earlier = closes[[ts.date() < session for ts in closes.index]]
    return float(earlier.iloc[-1]) if not earlier.empty else None


def fetch_quotes(symbols):
    """Two batched downloads -> {sym: {'last','prev','pct','series'}}.

    intraday 5-min closes give the sparkline path; the daily pull gives the
    prior-session close. A failed download degrades to empty data rather than
    raising, so the page still renders.
    """
    try:
        intr = yf.download(symbols, period="1d", interval=INTRADAY_INTERVAL,
                           group_by="ticker", threads=True, progress=False, auto_adjust=False)
    except Exception as e:  # noqa: BLE001
        print(f"  ! intraday download failed: {e}")
        intr = None
    try:
        daily = yf.download(symbols, period="5d", interval="1d",
                            group_by="ticker", threads=True, progress=False, auto_adjust=False)
    except Exception as e:  # noqa: BLE001
        print(f"  ! daily download failed: {e}")
        daily = None
    out = {}
    for s in symbols:
        rec = {"last": None, "prev": None, "pct": None, "series": []}
        rec["prev"] = _prev_close(daily, s, _session_date(intr, s))
        dc = _series(daily, s) if daily is not None else []
        if dc:
            rec["last"] = dc[-1]
        path = _series(intr, s) if intr is not None else []
        rec["series"] = path
        if path:
            rec["last"] = path[-1]  # freshest intraday print
        if rec["last"] is not None and rec["prev"]:
            rec["pct"] = (rec["last"] / rec["prev"] - 1.0) * 100.0
        out[s] = rec
    return out


# ------------------------------------------------------------- Sparkline -----
SPARK_W, SPARK_H, PAD = 132, 40, 4


def build_sparkline(series, prev, pct):
    up = pct is None or pct >= 0
    line = "#22c55e" if up else "#ef4444"
    fill = "rgba(34,197,94,0.18)" if up else "rgba(239,68,68,0.16)"

    if not series:
        return (f'<svg class="spark" viewBox="0 0 {SPARK_W} {SPARK_H}">'
                f'<text x="{SPARK_W/2}" y="{SPARK_H/2+4}" text-anchor="middle" '
                f'fill="#9ca3af" font-size="10">no intraday</text></svg>')

    base = prev if prev else series[0]
    vals = series + [base]
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1.0
    innerW, innerH = SPARK_W - 2 * PAD, SPARK_H - 2 * PAD
    n = len(series)

    def X(i):
        return PAD + (innerW * (i / (n - 1)) if n > 1 else innerW / 2)

    def Y(v):
        return PAD + innerH * (1 - (v - lo) / rng)

    pts = [(X(i), Y(v)) for i, v in enumerate(series)]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    # area fill down to prior-close baseline
    by = Y(base)
    area = (f"{pts[0][0]:.1f},{by:.1f} " + poly + f" {pts[-1][0]:.1f},{by:.1f}")

    return (
        f'<svg class="spark" viewBox="0 0 {SPARK_W} {SPARK_H}" preserveAspectRatio="none">'
        f'<polygon points="{area}" fill="{fill}" stroke="none"/>'
        f'<line x1="{PAD}" y1="{by:.1f}" x2="{SPARK_W-PAD}" y2="{by:.1f}" '
        f'stroke="#94a3b8" stroke-width="0.7" stroke-dasharray="3 3" opacity="0.7"/>'
        f'<polyline points="{poly}" fill="none" stroke="{line}" stroke-width="1.6" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
        f'<circle cx="{pts[-1][0]:.1f}" cy="{pts[-1][1]:.1f}" r="1.9" fill="{line}"/>'
        f'</svg>'
    )


def fmt_pct(pct):
    return "n/a" if pct is None else f"{pct:+.2f}%"


def fmt_price(p):
    return "--" if p is None else f"{p:,.2f}"


def _lead_for(spread, a, b):
    """Leading ticker for a spread (A% - B%), or 'flat' inside the dead-zone."""
    if abs(spread) < ROTATION_FLAT_THRESHOLD:
        return "flat"
    return a if spread >= 0 else b


def _close_minute(day):
    """Minute-of-day the NYSE regular session ends on `day` (YYYY-MM-DD)."""
    return 13 * 60 if day in US_MARKET_EARLY_CLOSES else 16 * 60


def _spread_rows_from_pct(pct_by_ticker):
    """Rotation rows from a {ticker: day-%-change} map (used for daily-close
    reconcile and the backfill). Same pairs and flat threshold as the live read."""
    rows = []
    for label, a, b, _a_text, _b_text in SPREADS:
        pa, pb = pct_by_ticker.get(a), pct_by_ticker.get(b)
        if pa is None or pb is None:
            continue
        spread = pa - pb
        rows.append({"label": label, "a": a, "b": b,
                     "spread": spread, "lead": _lead_for(spread, a, b)})
    return rows


def rotation_rows(q):
    """Structured closing-read rows -- one per spread that has data.

    Stores only the SPREAD (A% - B%) and the leader, never the raw per-leg
    prices/percentages. 'lead' is the leading ticker, or 'flat'.
    """
    rows = []
    for label, a, b, a_text, b_text in SPREADS:
        qa, qb = q.get(a), q.get(b)
        if not qa or not qb or qa["pct"] is None or qb["pct"] is None:
            continue
        spread = qa["pct"] - qb["pct"]
        lead = _lead_for(spread, a, b)
        if lead == "flat":
            cls, text = "flat", "flat"
        elif lead == a:
            cls, text = "up", a_text
        else:
            cls, text = "down", b_text
        rows.append({"label": label, "a": a, "b": b, "spread": spread,
                     "lead": lead, "cls": cls, "text": text})
    return rows


def build_rotation_read(q):
    items = []
    for r in rotation_rows(q):
        qa, qb = q[r["a"]], q[r["b"]]
        items.append(
            f'<div class="spread"><span class="sp-label">{r["label"]}</span>'
            f'<span class="sp-read {r["cls"]}">{r["text"]}</span>'
            f'<span class="sp-num">{r["a"]} {fmt_pct(qa["pct"])} &nbsp;vs&nbsp; '
            f'{r["b"]} {fmt_pct(qb["pct"])} &nbsp;<b>({r["spread"]:+.2f})</b></span></div>'
        )
    if not items:
        return ""
    return '<div class="rotation"><h2>Rotation read</h2>' + "".join(items) + "</div>"


def _is_trading_day(now):
    return now.weekday() < 5 and now.strftime("%Y-%m-%d") not in US_MARKET_HOLIDAYS


def _write_rotation(updates):
    """Upsert rows into ROTATION_CSV keyed by (date, pair). `updates` maps
    (date, pair) -> row dict. Existing rows for those keys are replaced; all
    other rows are kept. Written atomically."""
    kept = []
    if os.path.exists(ROTATION_CSV):
        try:
            with open(ROTATION_CSV, newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    if (row.get("date"), row.get("pair")) not in updates:
                        kept.append(row)
        except Exception:  # noqa: BLE001
            kept = []
    kept.extend(updates.values())
    tmp = ROTATION_CSV + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=ROTATION_FIELDS)
        w.writeheader()
        for row in kept:
            w.writerow({k: row.get(k, "") for k in ROTATION_FIELDS})
    os.replace(tmp, ROTATION_CSV)


def record_rotation_history(q):
    """Upsert today's rotation reads into ROTATION_CSV: one row per pair per
    trading day, stamped with capture time. A row only counts as THE CLOSE when
    captured at/after the session close (1 PM on early-close days) -- marked
    source='live@close'; earlier captures are 'live@intraday' and get replaced
    by the real close once it's captured (or filled from daily data on startup).
    Stores only spreads and leader labels -- never Yahoo price data."""
    now = datetime.now(ET) if ET else datetime.now()
    if not _is_trading_day(now):
        return
    rows = rotation_rows(q)
    if not rows:
        return
    day = now.strftime("%Y-%m-%d")
    mins = now.hour * 60 + now.minute
    source = "live@close" if mins >= _close_minute(day) else "live@intraday"
    captured = now.strftime("%Y-%m-%d %H:%M")
    updates = {
        (day, r["label"]): {
            "date": day, "pair": r["label"], "leg_a": r["a"], "leg_b": r["b"],
            "spread": f'{r["spread"]:.4f}', "lead": r["lead"],
            "captured_at": captured, "source": source,
        }
        for r in rows
    }
    _write_rotation(updates)


def reconcile_rotation_from_daily(lookback_days=14):
    """Fill the real close for recent PAST trading days that never got a
    post-close live capture, using Yahoo daily closes. Leaves 'live@close' rows
    untouched; fills the rest as 'daily@close'. Stores only spreads + leads."""
    now = datetime.now(ET) if ET else datetime.now()
    today = now.strftime("%Y-%m-%d")
    tickers = sorted({t for _, a, b, _, _ in SPREADS for t in (a, b)})
    try:
        import pandas as pd
        data = yf.download(tickers, period="2mo", interval="1d",
                           group_by="ticker", progress=False, auto_adjust=False)
    except Exception as e:  # noqa: BLE001
        print(f"  ! rotation reconcile skipped: {e}")
        return
    closes = {}
    for t in tickers:
        try:
            s = data[t]["Close"].dropna()
            if not s.empty:
                closes[t] = s
        except Exception:  # noqa: BLE001
            pass
    if not closes:
        return
    pct = pd.DataFrame(closes).sort_index().pct_change() * 100.0
    protected = set()
    if os.path.exists(ROTATION_CSV):
        try:
            with open(ROTATION_CSV, newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    if row.get("source") == "live@close":
                        protected.add((row.get("date"), row.get("pair")))
        except Exception:  # noqa: BLE001
            pass
    updates = {}
    for ts in list(pct.index)[-lookback_days:]:
        day = ts.strftime("%Y-%m-%d")
        if day >= today:            # today isn't closed yet; leave it to the live path
            continue
        prow = pct.loc[ts]
        pct_by = {t: (None if pd.isna(prow.get(t)) else float(prow.get(t))) for t in tickers}
        for r in _spread_rows_from_pct(pct_by):
            key = (day, r["label"])
            if key in protected:
                continue
            updates[key] = {
                "date": day, "pair": r["label"], "leg_a": r["a"], "leg_b": r["b"],
                "spread": f'{r["spread"]:.4f}', "lead": r["lead"],
                "captured_at": "", "source": "daily@close",
            }
    if updates:
        _write_rotation(updates)
        print(f"  rotation: filled {len(updates)} daily-close row(s) for unsettled days")


def build_tile(sym, label, rec):
    pct = rec.get("pct")
    cls = "up" if (pct is not None and pct >= 0) else ("down" if pct is not None else "na")
    spark = build_sparkline(rec.get("series", []), rec.get("prev"), pct)
    return (
        f'<div class="tile {cls}">'
        f'<div class="thead"><span class="sym">{sym}</span>'
        f'<span class="pct">{fmt_pct(pct)}</span></div>'
        f'<div class="lbl">{label}</div>'
        f'{spark}'
        f'<div class="price">{fmt_price(rec.get("last"))}</div>'
        f'</div>'
    )


def build_html(q):
    now = datetime.now(ET) if ET else datetime.now()
    stamp = now.strftime("%a %b %d, %I:%M:%S %p ET") if ET else now.strftime("%a %b %d, %I:%M:%S %p")

    open_now = False
    if ET:
        wd = now.weekday()
        mins = now.hour * 60 + now.minute
        day = now.strftime("%Y-%m-%d")
        close = 13 * 60 if day in US_MARKET_EARLY_CLOSES else 16 * 60
        open_now = wd < 5 and day not in US_MARKET_HOLIDAYS and (9 * 60 + 30) <= mins < close
    dot = ("#16a34a", "OPEN") if open_now else ("#9ca3af", "CLOSED")

    sections = []
    for title, rows in GROUPS.items():
        tiles = "".join(build_tile(sym, lbl, q.get(sym, {})) for sym, lbl in rows)
        sections.append(f'<section><h3>{title}</h3><div class="grid">{tiles}</div></section>')

    rotation = build_rotation_read(q)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH_SECONDS}">
<title>ETF Rotation Board</title>
<style>
  :root {{ color-scheme: dark light; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; font-family:-apple-system,"Segoe UI",Roboto,sans-serif;
         background:#0b0f17; color:#e5e7eb; padding:16px 20px 40px; }}
  header {{ display:flex; align-items:baseline; gap:16px; flex-wrap:wrap;
           border-bottom:1px solid #1f2937; padding-bottom:10px; margin-bottom:14px; }}
  header h1 {{ font-size:18px; margin:0; letter-spacing:.3px; }}
  .stamp {{ color:#9ca3af; font-size:13px; }}
  .status {{ font-size:12px; color:#9ca3af; display:flex; align-items:center; gap:6px; }}
  .status .dot {{ width:9px; height:9px; border-radius:50%; background:{dot[0]}; display:inline-block; }}
  .rotation {{ background:#111827; border:1px solid #1f2937; border-radius:10px;
              padding:12px 14px; margin-bottom:18px; }}
  .rotation h2 {{ font-size:13px; text-transform:uppercase; letter-spacing:1px;
                 color:#9ca3af; margin:0 0 8px; }}
  .spread {{ display:flex; align-items:center; gap:12px; padding:3px 0; font-size:14px; flex-wrap:wrap; }}
  .sp-label {{ width:190px; color:#cbd5e1; font-weight:600; }}
  .sp-read {{ width:230px; font-weight:700; }}
  .sp-read.up {{ color:#4ade80; }} .sp-read.down {{ color:#f87171; }} .sp-read.flat {{ color:#9ca3af; }}
  .sp-num {{ color:#9ca3af; font-size:13px; font-variant-numeric:tabular-nums; }}
  section {{ margin-bottom:16px; }}
  section h3 {{ font-size:12px; text-transform:uppercase; letter-spacing:1px;
               color:#94a3b8; margin:0 0 7px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(150px,1fr)); gap:8px; }}
  .tile {{ border:1px solid rgba(255,255,255,.09); border-radius:8px; padding:8px 9px 7px;
          background:#0f1522; display:flex; flex-direction:column; }}
  .tile.up {{ border-left:3px solid #22c55e; }}
  .tile.down {{ border-left:3px solid #ef4444; }}
  .tile.na {{ opacity:.6; }}
  .thead {{ display:flex; justify-content:space-between; align-items:baseline; }}
  .tile .sym {{ font-weight:800; font-size:15px; letter-spacing:.3px; }}
  .tile .pct {{ font-size:14px; font-weight:800; font-variant-numeric:tabular-nums; }}
  .tile.up .pct {{ color:#4ade80; }} .tile.down .pct {{ color:#f87171; }}
  .tile .lbl {{ font-size:10.5px; color:#9ca3af; margin:1px 0 4px;
               white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .spark {{ width:100%; height:40px; display:block; }}
  .tile .price {{ font-size:11px; color:#94a3b8; margin-top:3px; font-variant-numeric:tabular-nums; }}
  footer {{ margin-top:22px; color:#6b7280; font-size:11px; }}
  @media (prefers-color-scheme: light) {{
    body {{ background:#f8fafc; color:#0f172a; }}
    header {{ border-color:#e2e8f0; }}
    .stamp, .status {{ color:#475569; }}
    .rotation {{ background:#fff; border-color:#e2e8f0; }}
    .rotation h2 {{ color:#475569; }}
    .sp-label {{ color:#1e293b; }}
    .sp-num {{ color:#475569; }}
    .sp-read.up {{ color:#15803d; }} .sp-read.down {{ color:#b91c1c; }} .sp-read.flat {{ color:#475569; }}
    section h3 {{ color:#475569; }}
    .tile {{ background:#fff; border-color:#e2e8f0; }}
    .tile .sym {{ color:#0f172a; }}
    .tile.up .pct {{ color:#15803d; }} .tile.down .pct {{ color:#b91c1c; }}
    .tile .lbl, .tile .price {{ color:#475569; }}
    footer {{ color:#64748b; }}
  }}
</style>
</head>
<body>
  <header>
    <h1>ETF Rotation Board</h1>
    <span class="stamp">Updated {stamp}</span>
    <span class="status"><span class="dot"></span>Market {dot[1]} &middot; auto-refresh {REFRESH_SECONDS}s &middot; intraday {INTRADAY_INTERVAL}, ~15-min delayed</span>
  </header>
  {rotation}
  {''.join(sections)}
  <footer>Sparkline = today's intraday path; dashed line = prior close. Yahoo Finance via yfinance, ~15 min delayed. Not investment advice.</footer>
</body>
</html>
"""


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def refresh_once(symbols):
    q = fetch_quotes(symbols)
    got = sum(1 for s in symbols if q.get(s, {}).get("pct") is not None)
    if not got and os.path.exists(OUT_HTML):
        print("  ! no quotes returned; keeping the last good page")
        return
    write_atomic(OUT_HTML, build_html(q))
    if got:
        try:
            record_rotation_history(q)
        except Exception as e:  # noqa: BLE001
            print(f"  ! rotation history not saved: {e}")
    spk = sum(1 for s in symbols if q.get(s, {}).get("series"))
    stamp = datetime.now(ET).strftime("%H:%M:%S") if ET else datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] wrote {OUT_HTML}  ({got}/{len(symbols)} quotes, {spk} sparklines)")


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _cleanup_runtime_files():
    _remove_quietly(PID_FILE)
    _remove_quietly(STOP_FILE)


def _interruptible_wait(seconds):
    """Sleep in 1s steps, returning True early if a stop was requested."""
    for _ in range(max(1, int(seconds))):
        if os.path.exists(STOP_FILE):
            return True
        time.sleep(1)
    return os.path.exists(STOP_FILE)


def main():
    global REFRESH_SECONDS
    ap = argparse.ArgumentParser(description="Daily ETF rotation dashboard")
    ap.add_argument("--once", action="store_true", help="write once and exit")
    ap.add_argument("--interval", type=int, default=REFRESH_SECONDS,
                    help="refresh interval seconds (default 60)")
    ap.add_argument("--open", action="store_true", help="open the HTML in browser after first write")
    args = ap.parse_args()
    REFRESH_SECONDS = max(10, args.interval)

    symbols = all_symbols()
    print(f"ETF dashboard: {len(symbols)} tickers, refresh {REFRESH_SECONDS}s -> {OUT_HTML}")

    # Daemon mode: clear any stale stop request so a fresh start isn't killed by
    # a leftover file, then record our pid so stop_dashboard can confirm/force.
    if not args.once:
        _remove_quietly(STOP_FILE)
        try:
            with open(PID_FILE, "w") as fh:
                fh.write(str(os.getpid()))
        except OSError:
            pass
        atexit.register(_cleanup_runtime_files)
        # Fill the true close for any recent day we missed at the bell.
        try:
            reconcile_rotation_from_daily()
        except Exception as e:  # noqa: BLE001
            print(f"  ! rotation reconcile skipped: {e}")

    try:
        refresh_once(symbols)
    except Exception as e:  # noqa: BLE001
        print(f"  ! initial refresh failed: {e}")
    if args.open:
        webbrowser.open("file:///" + OUT_HTML.replace("\\", "/"))
    if args.once:
        return

    # A stop request exits within ~1s between refreshes (and after the current
    # refresh finishes mid-cycle), letting yfinance close its cache cleanly --
    # a force-kill mid-write can corrupt that cache.
    try:
        while True:
            if _interruptible_wait(REFRESH_SECONDS):
                break
            try:
                refresh_once(symbols)
            except Exception as e:  # noqa: BLE001
                print(f"  ! refresh failed: {e}")
        print("\nstop requested -- exiting cleanly.")
    except KeyboardInterrupt:
        print("\nstopped.")


if __name__ == "__main__":
    main()
