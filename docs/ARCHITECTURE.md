# Architecture and data lifecycle

[Overview](../README.md) · [Model rules](MODELS.md) · [Phone operations](PHONE.md)

## Process boundaries

[phone.py](../phone.py) is the supported full-app entry point. It creates the Flask application, loads private state separately, attaches the phone-specific quote and exit controllers and starts the risk monitor, Dhan feed and scanner. A process lock protects the phone instance. Waitress serves the browser on a loopback socket. The demo starts a separate temporary instance on port 5051 with offline inputs, a limited set of routes and no background provider workers.

The original package contains additional research modules, strategy simulators, templates and scripts inherited from the desktop codebase. File presence does not imply an exposed feature. [The Flask factory](../app/__init__.py) registers the phone routes. The old `/lab` link redirects to the scanner. The desktop backtest and experimental ML interfaces are not mounted. Running the generic Flask factory directly bypasses the phone wrapper and its access policy.

## A candle's path

1. **Acquire** — [oppo_charts.py](../oppo_charts.py) maps each symbol to the provider instrument. It fetches session history and minute snapshots. The scanner and chart share the provider configuration. The chart may also draw an in-progress bar.
2. **Validate** — [scan_worker.py](../scan_worker.py) processes each symbol independently. It checks timestamps against the session open, validates five earlier sessions and compares newly acquired history to previously saved minutes. A delayed response or revision pauses that symbol rather than silently rewriting its evidence.
3. **Evaluate** — [scan_rules.py](../scan_rules.py) projects closed bars through the chart's Episode 3 detector. On a catch-up it evaluates successive five-minute cutoffs. [context_service.py](../context_service.py) reads the validated minutes, fetches previous daily data when needed and runs [context_engine.py](../context_engine.py) in a separate thread.
4. **Persist** — [scan_store.py](../scan_store.py) keeps minutes and the first observation of each stage in SQLite. Context commits its new events and session snapshot together. The two models use separate event tables and case identifiers.
5. **Present** — [scanner.py](../scanner.py) combines summaries for the chosen date. [scanner.js](../app/static/scanner.js) filters them on the client. [scanner-notice.js](../app/static/scanner-notice.js) polls for fresh confirmations while visible and uses independent notification cursors for the models.
6. **Review** — A case opens at confirmation or the point where a failed setup became known. The review route limits the candle set to that cutoff. Only after a recorded judgment can the user request later bars. The ordinary detail view and chart can show the rest of the session, so the separate blind review is important.

### Time and freshness

The scanner uses IST wall-clock labels. Stored minute timestamps denote the beginning of each bar. Five-minute buckets are anchored to 09:15. The chart encodes local wall time on a UTC-style numeric axis so the browser can present the same IST labels across time zones. Do not apply a second timezone conversion to those chart numbers.

A fresh alert must meet the model's recency checks. Context requires an uninterrupted update from the prior five-minute close, a current feed and observation no more than 60 seconds after the close. A stale response, warm-up, restart or batch catch-up cannot become a new Context alert. Each index can recover a saved complete close from local storage. Incomplete sessions remain unavailable.

## Main browser routes

All full-app requests pass through the phone access wrapper. State-changing requests use the Flask session's CSRF token. These paths document browser behaviour. They are not a public service API.

| Browser path or endpoint | Purpose |
| --- | --- |
| `/`, `/login` | Account overview, sign-in and dashboard. |
| `/markets`, `/api/markets/sector`, `/api/markets/movers`, `/api/markets/since-open` | Sector detail, movers and intraday comparisons. |
| `/research`, `/api/research/search`, `/api/research/<symbol>` | Company lookup, filing-based comparisons and plain-language notes. |
| `/api/markets/news`, `/api/news/explain` | Cached headlines and rule-based explanations. |
| `/chart`, `/chart/source`, `/api/ict/chart`, `/api/ict/latest` | Chart workspace, provider selection, overlays and snapshot refresh. |
| `/scanner`, `/api/scanner`, `/api/scanner/alerts` | Model selector, daily summary, saved history and recent alert notices. |
| `/api/scanner/plan` | Retrieve or save per-date, per-index context before the open. |
| `/api/scanner/<key>/detail`, `/chart` or `/review` appended to the same case prefix | Timeline, full chart and blind review. |
| `/api/scanner/journal` | Recorded scanner evaluations. |
| `/api/discipline`, `/api/discipline/plan` | Trading rules, ledger and planner. |
| `/api/journal`, `/api/journal/import`, `/api/journal/analytics` | Trade records, import and historical diagnostics. |
| `/api/feed/status`, `/api/risk/status` | Independent feed and guard status. |

## Local state

The full phone server keeps the app under `/opt/algo` and persistent files under `/root/a57-state` inside Ubuntu. The repository and generated kit contain neither the state directory nor installer backups.

| Location | What it contains |
| --- | --- |
| `phone.key`, `session.key` | Random HTTP password and Flask signing material. |
| `chart-source.key`, `dhan_token.json` | Private provider selection and account session data when configured. |
| `scanner-v1.sqlite3` | Session minutes, Episode 3 events, reviews and timings. Additional Context tables hold plans, daily snapshots and events. The database filename remains stable across scanner versions. |
| Cache, journal and guard files | Local market snapshots, account-derived journal records and opt-in state. |
| Browser local storage | Per-symbol drawings, display preferences and notification cursors. |

Treat the entire state directory as private. The application uses local file permissions. It does not provide encrypted backup or multi-user isolation. The demo discards its temporary server directory on normal shutdown.

## Verification

- [Context tests](../tests/test_context.py) exercise mirrored directions, wick-only breaks, failed gates, lower-timeframe fallback, old imbalances, data errors, plan locks, historical cutoffs and alert suppression.
- [Distribution tests](../tests/test_portfolio.py) build the phone kit twice and verify the contents, browser authentication, demo isolation, chart data and hidden future candles.
- [Scanner smoke checks](../tests/smoke.py) exercise startup, saved-close recovery and the prohibition on new order entry.
- [Guard smoke checks](../tests/guardsmoke.py) use a fake transport and simulated P&L. No live account is used.
- [CI](../.github/workflows/offline.yml) runs the checks on Python 3.12, builds the kit, and checks Bash and JavaScript syntax. Package installation needs network access. The tests themselves do not require credentials.
