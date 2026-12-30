# Scanner rules and research notes

[Overview](../README.md) · [Architecture](ARCHITECTURE.md)

The two detectors evaluate independent hypotheses using completed index bars. The checks below describe this implementation. The educational references are pointers to the ICT 2022 mentorship. No lecture files are bundled.

## Episode 3

The baseline looks for a trade through an eligible prior-day, opening-range, equal or major swing level. A cross of the opposing short-term swing can qualify within ten bars of the raid. The shift bar must be the middle of a three-candle gap. A wick can satisfy the structure condition. Confirmation waits for candle three to close.

For a bullish gap, the third low is above the first high. For a bearish gap, the third high is below the first low. The model uses the opening price of the opposite-colour candle sequence at the extreme, with the model buffer constrained to the gap, or the gap edge if no sequence qualifies. Targets come from opposing resting levels. A target reached first or a close beyond the extreme invalidates a pending setup. The chart's experimental Episode 3 beta is a distinct optional overlay.

See [the baseline implementation](../app/ict_engine.py) and [scanner projection](../scan_rules.py).

## Context 1.0

The second detector also asks whether price still has a reason to move in that direction and enough room to reach an objective. It records a decision trace with required checks and informational observations. Optional pre-session input can override automatic direction or veto an index for the day. Times are IST. The bundled policy calendar covers April 2026 through March 2027. Add relevant events manually. Outside the bundled coverage a manual calendar review is required.

### How Context decides

The numeric thresholds and local market adaptations are engineering choices. They make the interpretation testable and are open to revision after independent evaluation.

| Decision | What Context actually checks | Lecture anchors |
|---|---|---|
| Daily bias | On completed daily and weekly candles, evaluate a close outside the prior range, a swept level reclaimed or rejected, then a confirmed three-candle swing. An outside bar that takes both sides and closes inside is neutral. Stand aside if daily bias is unclear or the week disagrees. A neutral week permits a clear day. A saved manual plan takes priority. | Ep 2 slides 16–19, Ep 7 slides 25–28, Ep 40 slides 19–22 |
| Draw on liquidity | Pick the nearest untouched objective ahead of the previous close from the prior day, prior week, a confirmed daily swing or the near edge of an opposing daily or weekly fair value gap. The fixed draw can be overridden before the session. No new setup after price reaches it. | Ep 3 slide 52, Ep 19 slides 22 and 35–36, Ep 39 slides 4–9 |
| Timing and events | Work in two local windows, 09:30–11:30 and 13:30–15:00 IST. No new confirmation at a window’s end. Block bars overlapping 15 minutes either side of scheduled times. An untested setup expires when its window closes or a blackout begins. | Ep 3 slide 46, Ep 37 slides 3 and 5, Ep 40 slides 19–22, Ep 41 slides 17–21 |
| Trigger A | A bullish case sweeps an eligible low. A bearish case sweeps an eligible high. Levels include the prior day, first 15 minutes, equal or major five-minute swings and confirmed 15-minute or hourly pivots. A two-sided raid is ambiguous. | Ep 3, Ep 4, Ep 24 slides 39–41 |
| Trigger B | With no simultaneous raid, accept a first test of a fresh, directionally aligned 15-minute, hourly or daily imbalance. A close through the far edge disqualifies it. The same shift and entry checks still follow. | Ep 24 slides 39–41 |
| Displacement and market structure shift | Require a five-minute close through the opposing swing and a reclaim of the trigger level within ten bars. Directional body must exceed the median absolute body of the preceding five and be at least 65% of the current range. A wick alone fails. | Ep 6 slides 24 and 35, Ep 41 slide 15 |
| FVG, block and location | Search complete three-candle gaps from 5 to 4, 3, 2 and 1 minute. Candle two must start in the shift and trade through the gap. Skip previously touched gaps and continue down if the reference is on the wrong half. Use the opening price of the opposite-colour candle run at the extreme if inside the gap, otherwise the gap midpoint. Require a bullish reference below the wick-to-wick displacement midpoint or a bearish one above it. | Ep 3 slides 17–18 and 29–32, Ep 10 slides 57–59, Ep 12 slides 34–35, Ep 25 slides 33–38 |
| Stop and reward | Place a study boundary 0.05 index points beyond the extreme. Use the nearest eligible opposing objective beyond the impulse, capped at the higher-timeframe draw. Require at least 1R of room. R is the price distance from reference to stop. These are spot-index measurements. | Ep 2 slides 42–43, Ep 6 slides 77–80, Ep 41 slides 18 and 32 |
| Return and outcome | After confirmation check each subsequent closed one-minute bar. Report target first, verified touch, stop, target after touch, unverified gap-through, expiry or conflicting levels in one minute. Do not infer ordering inside an ambiguous minute. Track one active case per index. A stopped example halves the displayed study risk factor for that index. Two stop further setups that day. | Ep 3 slide 52, Ep 41 slides 31–32 |

**Additional context** — The session open and opposing leg, inter-index divergence (SMT), order-block range and midpoint, and body-based retracement are evidence for review. SMT compares up to six preceding five-minute bars at matching timestamps. A missing peer is marked unavailable. The retracement readout distinguishes the 62–70% overlap and the wider 62–79% optimal trade entry zone described in Episodes 22, 38 and 41. None of these observations can override a failed check.

**Example** — With bullish bias and an untouched draw at 1,100, price sweeps 1,000 to 995 and closes through a 1,016 swing with displacement. A gap spans 1,006–1,009. Its midpoint of 1,007.50 is below the impulse midpoint of 1,015. With no block open inside that gap and no nearer objective, the boundary is 994.95, the distance is 12.55 points and available room is 7.37R. The case becomes Confirmed. If price reaches 1,100 before returning, the outcome is Target first. These numbers come from a synthetic test.

## What stays discretionary

The course includes different examples for weak or absent bias, countertrend moves, changing objectives, event days, entry depth, scaling and risk recovery. Context 1.0 uses one consistent interpretation. It does not reproduce discretionary macro analysis, choose among alternative narratives, transfer US futures trading hours directly to India, or automate every exception. Use the locked plan for your pre-session view and the journal to compare it with the evidence. Automatic mode remains deliberately selective.

## Offline replay results

The wide check used available 2026 one-minute spot-index files, at least 25 prior sessions of warm-up and up to 100 prior daily bars derived from the cache. It used automatic bias and the packaged calendar. Peer evidence was omitted for this run. The sample dates differ by index.

| Index | First and last eligible dates | Index sessions | Confirmed | Later touch | Boundary after touch | Target after touch |
|---|---|---:|---:|---:|---:|---:|
| NIFTY | Apr 1 – Nov 27 | 138 | 6 | 3 | 3 | 0 |
| BANKNIFTY | Sep 10 – Oct 30 | 34 | 2 | 0 | 0 | 0 |
| SENSEX | Apr 1 – Nov 30 | 139 | 5 | 1 | 1 | 0 |
| Total | Available dates only | 311 | 13 | 4 | 4 | 0 |

Four more cases reached their target before a return and five expired. All 13 decisions were reproduced with candles truncated to the confirmation time. Several cases occurred on the same day across related indices, so the observations are dependent.

For a direct model comparison, the scanner also replayed the same 20 October dates per index with August and September warm-up. Episode 3 produced 23 NIFTY, 24 BANKNIFTY and 25 SENSEX confirmations, 72 total. Context produced zero. Frequent rejection reasons were daily and weekly disagreement and a draw already reached. Those 60 index sessions overlap the wider sample. They should not be added to it.

These tests measure signal frequency and subsequent price paths. They do not model order placement, option premiums, spreads, fees, slippage or profitability. The phone uses completed Upstox daily candles over a 155-calendar-day request and five prior intraday sessions. Historical daily OHLC derived from the cached minutes can differ from provider daily candles. Earlier Episode 3 archives remain available. Context records start when v4 processes a session with the required history.

## Reproduce the offline study

The [replay tool](../tools/replay_cache.py) reads local 2026 monthly CSVs. Provide a directory containing `IDX_I-13` for NIFTY, `IDX_I-25` for BANKNIFTY and `IDX_I-51` for SENSEX. Each subfolder holds files named `2026-MM.csv`. Each row has a timezone-naive ISO timestamp in IST, open, high, low and close, with no header. An invented row looks like this.

```csv
2026-10-14T09:15:00,1000.00,1002.00,999.00,1001.50
```

Run from the repository root with the environment active. Substitute a local, authorised dataset for `PATH_TO_CACHE`.

```bash
python tools/replay_cache.py PATH_TO_CACHE --prefix
python tools/replay_cache.py PATH_TO_CACHE --october --ep3
```

The first command checks that each confirmed decision matches the result obtained with the input truncated to that instant. The second compares both models over common October dates. The original input files remain private, so different coverage can produce different counts. The demo is a synthetic exercise and does not reproduce the measured sample.

A useful next experiment would freeze the two rule sets before collecting new dates, compare matched index sessions and remove one filter at a time. Report signal counts, returns to the reference and stop-first outcomes separately. Group related observations by trading date.
