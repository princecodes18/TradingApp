# TradingApp | A web trading terminal designed to manage risk and identify live signals in the indian market.

A Python research dashboard for Indian equity markets that runs on an spared phone(OPPO A57 for now). The server lives on the phone. A browser displays market breadth, annotated charts, two rules-based scanners and a journal.

**Start with a question.** A five-minute candle closed above a swing on SENSEX. Did the move also fit the higher-timeframe direction? Was the target still open? Could price have returned to the proposed entry? The scanner records those decisions so you can inspect them later without revealing the next candle.

[Run the demo](#run-the-demo) · [Explore the screens](#explore-the-screens) · [Model comparison](#two-models-one-candle-stream) · [Engineering guide](docs/ARCHITECTURE.md) · [OPPO setup](docs/PHONE.md)

![Three-minute SENSEX chart showing Episode 3 reference levels, one stopped case, a target hit, a pending setup and shaded imbalances](docs/images/sensex-chart.png)

*The chart in a browser. The boxes describe hypothetical price paths. A chart annotation cannot establish that an order was filled.*

> **Account boundary**  
> The offline demo uses artificial candles and disables broker routes. The full phone app blocks new order entry. Its separate, optional Dhan protection controls can close real positions, cancel remaining orders and activate a broker trading lock. Review [the operating notes](docs/PHONE.md#account-controls) before connecting any account.

## Run the demo

Use Python 3.12 in a clean virtual environment. The demo needs no account, API key, phone, market-data download or JavaScript build. Internet access is needed to install the Python packages.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py
```

**Linux or macOS**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
```

Wait for the terminal to print a password. Open [127.0.0.1:5051/scanner](http://127.0.0.1:5051/scanner) and enter the username `research` and that password. It changes on every run. If your browser remembers an old password, use a private window.

### A two-minute walkthrough

1. In **Today**, select **Context** and **All confirmations**. Pick NIFTY. Follow the timeline from the initial level crossing to the return and the target.
2. Open **ICT chart** from that case. Compare the entry reference, invalidation boundary and target. Switch instruments to see the BANKNIFTY example that reaches the boundary first.
3. Return to **Scanner**. Clear the stage filter and select SENSEX. Its synthetic plan says to stand aside. Read the failed check, then switch to **Both models** to see why a pattern may still appear in Episode 3.
4. Try **Blind replay**. Record a verdict and your reasons before revealing the later candles. Find the saved decision in **Review journal**.

The demo replays **14 October 2026** with invented prices chosen to exercise different outcomes. It uses the real detector, archive and chart renderer. **Markets** and **Research** show the supplied phone screenshots. Account settings and the live dashboard are unavailable. Stop with Ctrl+C to discard the temporary server data. Browser drawings and theme preferences can persist locally.

## Explore the screens

### Scanner | Trace a decision

| View | What to inspect |
| --- | --- |
| Today | NIFTY, BANKNIFTY and SENSEX status cards, last complete bar, scan time, data warnings, price trend and model counts. Filter by model, index, direction or stage. |
| Pre-session plan | Save a bias, optional objective, additional event times and reasoning per index. Plans lock at 09:15 IST. |
| History | Reopen a saved day, compare models and follow a case from the activity list to its archived chart. |
| Blind replay | Examine the information available at a decision, classify the evidence and commit a verdict before seeing later prices. |
| Review journal | Revisit saved judgments, model reasons and comparisons. This journal is separate from the dashboard's trade records. |
| Session diagnostics | Inspect data arrival, scan time and available process memory measurements. |

![Scanner showing a rejected bullish SENSEX case, the candle that raided a level and failed direction and target checks](docs/images/scanner.png)

*The scanner is paused in this capture. The stored SENSEX case is still available. A raid alone did not qualify because the daily bias was unclear and there was no active objective.*

### Markets | Move from the index to the stock

Start with index changes, India VIX and market breadth. Select a sector to compare its performance with NIFTY and inspect each constituent's move since the open, daily range, traded value and distance from its 52-week high. The page also shows intraday paths, F&O movers relative to normal daily volatility, sector news and market headlines.

![Markets showing Nifty IT versus NIFTY, breadth, constituent prices and intraday ranges](docs/images/markets.png)

*The selected IT sector is positive while the broad index is down. The constituent view distinguishes a broad sector move from a move concentrated in a few stocks.*

### ICT chart | Inspect the evidence

- Search the five built-in indices or supported NSE equities. Switch between 1m, 2m, 3m, 5m, 15m, 1h, 4h, 1D and 1W. Use **Latest** or choose an end date and session count in **History**.
- Toggle session boundaries, previous highs and lows, opening gaps, pivot ranges, liquidity pools, sweeps, breaks of structure and displacement.
- Examine fair value gaps, inversions, order blocks, breakers, rejection blocks, balanced price ranges, volume imbalances and higher-timeframe levels. Model overlays include Episode 3, its experimental beta, Obsidian, market maker models and Power of 3.
- Draw lines and rectangles, measure price and time, use magnet snapping, change themes, enter fullscreen or save a chart image. Drawings are stored per symbol in the browser.
- **Data** selects saved candles, Dhan or Upstox in the phone build. A separate Pine indicator covers a subset of the chart tools. See the [source](app/static/pine/ict_skill_levels.pine).

The [chart at the top](docs/images/sensex-chart.png) uses three-minute bars. The scanner makes its decisions at five-minute closes regardless of the chart timeframe.

### Research | Read a company alongside its peers

Search by company or symbol. The page combines valuation, delivery, daily volatility and 52-week range with up to eight quarters of published results. It calculates margins and year-over-year comparisons, lists strengths and watch points, explains industry drivers and links to peers, background material and headlines.

![Reliance Industries research page with quarterly financials, margins, reported strengths, business drivers and peers](docs/images/research.png)

*The research page connects each observation to a figure or source. The headline explainer uses keyword rules, market moves and a glossary. It cannot establish that a headline caused a price change.*

### Dashboard | Review exposure and trading behaviour

The account dashboard is deliberately omitted from the screenshots. Its [template](app/templates/dashboard.html) and [routes](app/routes.py) are included.

- **Account overview** shows profile, funds, holdings, positions and realised and unrealised P&L.
- **Discipline and planning** records a setup, proposed stop and target, sizing inputs, cooldowns, quantity limits and rule flags. A trade runs from a flat position back to flat.
- **Trade journal** supports importing eligible Dhan trades, reviewing closed trades, recording context, execution, checklists, notes and screenshots, and estimating charges.
- **Analytics** uses journalled net P&L for the cumulative curve, drawdown, streaks, profit factor and daily risk statistics. A missing journal day is excluded. Daily Sharpe and historical VaR require at least five recorded days.
- **Market context** combines sector breadth, volatility, trend, event dates and a trading calendar.
- **Risk controls** expose the daily opt-in loss guard, status and event log, plus a manually confirmed emergency stop. The guard operates separately from the research models.

## Two models, one candle stream

| Decision | Episode 3 | Context 1.0 |
| --- | --- | --- |
| Starting point | A resting high or low is crossed. | Establish daily direction, weekly agreement and an untouched objective. |
| Trigger | Prior-day, opening-range, equal or swing level. | An eligible raid or a first test of an older imbalance in the planned direction. |
| Structure | Trading through the opposing swing can qualify. | A directional close through the swing, a reclaim and a displacement check are required. |
| Gap | Three five-minute candles with the shift in the middle. | Check 5, 4, 3, 2 and 1 minute gaps within the same impulse. Require the reference on the eligible half of the move. |
| Outcome | Track the proposed reference, target and invalidation. | Also enforce session, event, remaining reward and stopped-case limits. Track later one-minute observations. |

Both models run independently. The selector changes the display. A **confirmation** records a rule match. A **retest** means a later bar reached the reference. The archive distinguishes target-first cases, expiry, boundary hits and ambiguous price paths. The scanner submits no orders.

[Read the model rules and replay results](docs/MODELS.md) · [Inspect the Context engine](context_engine.py) · [Inspect the Episode 3 adapter](scan_rules.py)

## How the app works

```mermaid
flowchart TD
    U["Upstox minutes"] --> W["Validate and close bars"]
    W --> A["Episode 3"]
    W --> C["Context"]
    D["Prior days and locked plan"] --> C
    A --> S["SQLite archive"]
    C --> S
    S --> V["Scanner and blind replay"]
    S --> H["Archived chart"]
    M["NSE, filings and headlines"] --> R["Markets and Research"]
    B["Dhan session"] --> P["Dashboard and journal"]
    B --> G["Separate exit-only guard"]
```

Flask serves the UI and JSON endpoints. Waitress runs a single local process on the phone inside Ubuntu under Termux. Python, pandas and NumPy handle the candle transforms. Browser JavaScript renders the chart using [TradingView Lightweight Charts™](https://www.tradingview.com/lightweight-charts/). The phone saves keys and account state outside the source tree.

**Where to start reading the code**

| Area | Files |
| --- | --- |
| Phone entry point and access checks | [phone.py](phone.py), [application factory](app/__init__.py) |
| Provider selection and chart overlays | [oppo_charts.py](oppo_charts.py), [chart payload](app/ict_chart.py), [detectors](app/ict_engine.py) |
| Scan and archive | [worker](scan_worker.py), [Context service](context_service.py), [storage](scan_store.py), [HTTP routes](scanner.py) |
| Trading discipline and journal | [planner](app/discipline.py), [trade import](app/journal_import.py), [statistics](app/analytics.py) |
| Dhan protection | [exit-only controls](protection.py), [monitor](app/risk_guard.py) |
| Market data and fundamentals | [markets](app/market/markets.py), [company research](app/market/research.py), [headline explanations](app/market/explain.py) |

## Verify the project

With the virtual environment active, run the following from the repository root. In PowerShell, substitute `.\.venv\Scripts\python.exe` for `python` if the environment is inactive.

```bash
python -m unittest discover -s tests -v
python -m tests.smoke
python -m tests.guardsmoke
python tools/build_phone.py
```

The tests use temporary storage and simulated broker responses. The build command produces a **fresh-install** Termux kit in `dist/A57App`. It refuses to overwrite an existing kit. Do not use this installer to update an existing phone.

- [Deployment, data sources and safety](docs/PHONE.md)
- [Architecture, routes and data lifecycle](docs/ARCHITECTURE.md)
- [Model definitions, observed limitations and reproduction](docs/MODELS.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)

## Scope

This is the distribution of **Trade with Discipline**, a personal project by **Prince Kapoor** packaged for TradinApp. The code is reconstructed from the original installer and verified guard and scanner v4 updates. The repository adds a credential-free research demo, packaging tools, tests and documentation. Personal account state, broker credentials, historical price dumps, laptop pairing keys and private journals are excluded.

The interface screenshots are captures from 30 December 2026. Values and connection messages reflect that moment. The project is for research and review. The historical observations do not establish a profitable strategy.
