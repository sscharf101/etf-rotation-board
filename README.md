# ETF Rotation Board

A glance-board of 42 ETFs where **each tile draws the ETF's intraday price path**
as a little line (sparkline), with a dashed baseline at the prior close. So in
one moment you can see the *shape* — which names are climbing while others roll
over, and when. Tiles show the day's % change and last price too, and are grouped
(Broad & Size, Sectors, Banks, Tech/Growth themes, Energy/Metals/Miners, Clean
energy, Health/Biotech, Consumer/Aero/Travel/Space, Crypto/Cannabis).

Up top, an auto-computed **Rotation read** strip turns the panel into one-liners —
e.g. "small-cap leading", "cyclicals leading", "chips leading software".

Data is Yahoo Finance via `yfinance` (~15 min delayed; intraday 5-min bars for the
sparklines). Built for glance / rotation review, **not** live trading.

![ETF Rotation Board with sample data](screenshot.png)

*Sample data, not real prices.*

## Run it

Double-click **`run_dashboard.bat`**, or:

```bash
cd etf-rotation-board
pip install yfinance
python etf_dashboard.py --open      # loop every 60s, open browser once
```

The script rewrites `etf_dashboard.html` every 60 seconds; the page reloads
itself on the same cadence (`<meta refresh>`), so leave the tab up as your popup
sheet. Close the console window (or Ctrl-C) to stop.

Flags:

| Flag | Effect |
|------|--------|
| `--once` | write the HTML once and exit |
| `--interval 30` | change refresh cadence (seconds; min 10) |
| `--open` | open the HTML in your browser after the first write |

## Optional: auto-start at login (Windows)

This repo does **not** install anything automatically. If you want the board to
launch itself after you log in, create a Task Scheduler task yourself (no admin
needed, runs only while you're logged in) — point it at your copy's path:

```bat
schtasks /Create /TN "ETF Rotation Board" /SC ONLOGON /DELAY 0000:30 ^
  /TR "pythonw C:\path\to\etf-rotation-board\etf_dashboard.py --open" /F
```

Once created, you can manage it:

| To... | Do this |
|-------|---------|
| Stop the refresher now | double-click `stop_dashboard.bat` |
| Turn auto-start off | `schtasks /Change /TN "ETF Rotation Board" /DISABLE` |
| Turn auto-start back on | `schtasks /Change /TN "ETF Rotation Board" /ENABLE` |
| Run it right now | `schtasks /Run /TN "ETF Rotation Board"` |
| Remove it entirely | `schtasks /Delete /TN "ETF Rotation Board" /F` |

Don't want a browser tab opening every login? Drop the `--open` flag from the
task's action (it'll still refresh `etf_dashboard.html` silently).

## Make it yours

Edit the **`GROUPS`** dict at the top of `etf_dashboard.py` — each entry is
`("SYMBOL", "Short label")`. Reorder, rename, add/remove; the layout and the
per-group sections follow the dict.

The **Rotation read** spreads live in the `SPREADS` list. Each is
`(label, LEG_A, LEG_B, "A-leading text", "B-leading text")` and renders only when
both legs are in your panel, reading `A% − B%`. Add your own pairs there.

## Does leadership persist?

I tested whether the side leading each pair today still leads the next trading
day, using three years of daily closes (Dec 2023 to Dec 2026, about 500–680 days
per pair after excluding flat days). All seven pairs landed between 46% and 51%,
which is no better than a coin flip. One pair, software vs. semis, came in at
46%, but with seven pairs tested at once that's likely chance, and it went back
to 51% in the most recent year. Pairs that share SPY or SMH aren't independent
tests.

Conclusion: at a one-day horizon, today's leader says almost nothing about
tomorrow's. The board describes the day; it doesn't predict the next one.

To rerun: `python rotation_backfill.py`, then `python rotation_persistence.py`.

## Notes / limits

- **~15-min delayed.** % = latest intraday print vs the prior daily close. On
  weekends, holidays and before the open, the board shows the last session. The
  sparkline is today's intraday path (5-min bars); the dashed line is the prior
  close. Change `INTRADAY_INTERVAL` (e.g. `"1m"`, `"2m"`) for finer/coarser lines.
- **Two batched calls** (intraday path + prior close) fetch all 42 tickers in
  ~5s, so the 60s loop is light on Yahoo. If you ever get throttled, raise
  `--interval`.
- **Real-time later:** the fetch is isolated in `fetch_quotes()`. Swapping in
  Interactive Brokers (TWS/IB Gateway + `ib_insync`) later means replacing just
  that one function — the HTML/layout stays the same.
- Requires `pip install yfinance`.
