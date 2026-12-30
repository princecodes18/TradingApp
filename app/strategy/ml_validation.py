"""Expanding monthly walk-forward and frozen evaluation, with independent account ledgers."""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from itertools import chain

from app.strategy.ml_signals import ACCOUNTS, FEATURES

METHODS = ("ML", "Momentum", "No trade")
MODEL = dict(
    max_iter=60,
    learning_rate=0.06,
    max_leaf_nodes=12,
    min_samples_leaf=10,
    l2_regularization=1.0,
    early_stopping=False,
    random_state=42,
)


def candidates(days):
    for day in days:
        yield from chain.from_iterable(day.events.values())


def models(days, *, options_only=False):
    from sklearn.ensemble import HistGradientBoostingRegressor

    fitted = {}
    for future in (False,) if options_only else (True, False):
        rows = [
            c for c in candidates(days) if (c.category == "Futures") == future and c.out is not None
        ]
        if len(rows) < 20:
            name = "futures" if future else "options"
            raise ValueError(
                f"Need at least 20 eligible {name} training trades. Found {len(rows)}."
            )
        model = HistGradientBoostingRegressor(**MODEL)
        model.fit([c.x for c in rows], [c.out["net"] for c in rows])
        fitted[future] = (model, len(rows))
    return fitted


def scores(days, fitted):
    predictions = {}
    for future, (model, _) in fitted.items():
        rows = [c for c in candidates(days) if (c.category == "Futures") == future]
        if rows:
            predictions.update(
                {
                    id(c): float(v) - c.extra_slip
                    for c, v in zip(rows, model.predict([c.x for c in rows]), strict=True)
                }
            )
    return predictions


def account_day(day, account, method, predictions, cfg, equity):
    ledger = []
    if method == "No trade":
        return ledger
    blocked_until = -1
    pnl = 0
    for minute, rows in sorted(day.events.items()):
        if minute + 1 <= blocked_until or pnl <= -cfg.daily:
            continue
        budget = min(cfg.risk, cfg.daily + pnl, equity + pnl)
        eligible = []
        for c in rows:
            if account == "Options":
                if c.category == "Futures":
                    continue
                if method == "Momentum" and c.category != (
                    "ATM CE" if c.direction > 0 else "ATM PE"
                ):
                    continue
            elif account != c.category:
                continue
            if c.risk > budget or c.premium_cost > equity + pnl:
                continue
            prediction = predictions[id(c)] if method == "ML" else None
            if prediction is not None and (not math.isfinite(prediction) or prediction <= 0):
                continue
            eligible.append((prediction, c))
        if not eligible:
            continue
        # Rank only information at the decision. Never substitute another contract on a bad fill.
        pred, chosen = max(eligible, key=lambda pair: pair[0] or 0)
        trade = chosen.out
        if not trade or trade["risk"] > budget:
            continue
        if (
            chosen.category != "Futures"
            and trade["entry"] * trade["lot"] + trade["charges"] > equity + pnl
        ):
            continue
        pnl = round(pnl + trade["net"], 2)
        blocked_until = trade["last"]
        record = {**trade, "category": chosen.category, "predicted_net": pred, "day_net": pnl}
        if pnl <= -cfg.daily:
            record["exit_trigger"] = record["reason"]
            record["reason"] = "Daily loss limit"
        ledger.append(record)
    return ledger


def metrics(dates, trades, initial):
    daily = Counter()
    equity = peak = initial
    drawdown = 0
    gains = losses = 0
    for row in trades:
        net = row["net"]
        daily[row["date"]] += net
        equity += net
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        gains += max(0, net)
        losses += max(0, -net)
    returns = []
    balance = initial
    for day in dates:
        if balance <= 0:
            returns = []
            break
        returns.append(daily[day] / balance)
        balance += daily[day]
    sd = statistics.stdev(returns) if len(returns) > 1 else 0
    n = len(trades)
    return dict(
        sessions=len(dates),
        trades=n,
        net=round(gains - losses, 2),
        gross=round(sum(t["gross"] for t in trades), 2),
        costs=round(sum(t["costs"] for t in trades), 2),
        drawdown=round(drawdown, 2),
        sharpe=round(statistics.mean(returns) / sd * math.sqrt(252), 3) if sd else None,
        win_rate=round(100 * sum(t["net"] > 0 for t in trades) / n, 2) if n else None,
        profit_factor=round(gains / losses, 3) if losses else None,
        expectancy=round((gains - losses) / n, 2) if n else None,
    )


def breakdown(days, account, ledger, initial):
    groups = defaultdict(list)
    expiry_key = "Futures" if account == "Futures" else "Options"
    by_day = defaultdict(list)
    for trade in ledger:
        by_day[trade["date"]].append(trade)
    for s in days:
        d = s.day
        split = "Expiry day" if d == s.expiries[expiry_key] else "Non-expiry day"
        for name in ("All", d.strftime("%G-W%V"), d.strftime("%Y-%m"), split):
            groups[name].append(str(d))
    groups.setdefault("Expiry day", [])
    groups.setdefault("Non-expiry day", [])
    return {
        name: metrics(dates, [r for d in dates for r in by_day[d]], initial)
        for name, dates in groups.items()
    }


def evaluate(months, cfg, final=False, *, options_only=False):
    """Input is an ordered list of (month, {1: [Examples], 2: [Examples]})."""
    import sklearn.ensemble  # noqa: F401 - load the native runtime before limiting threads
    from threadpoolctl import threadpool_limits

    if len(months) != (24 if final else 21):
        raise ValueError("Incomplete monthly sequence.")
    boundary = 21 if final else 12
    train = list(chain.from_iterable(pair[1] for _, pair in months[:boundary]))
    ledgers = defaultdict(list)
    test_days = defaultdict(list)
    equity = {}
    folds = []
    forecast = []
    fitted = None
    with threadpool_limits(limits=1):
        for month, pair in months[boundary:]:
            if not final or fitted is None:
                fitted = models(train, options_only=options_only)
            folds.append(
                dict(
                    month=month,
                    trained_through=str(train[-1].day),
                    futures=0 if options_only else fitted[True][1],
                    options=fitted[False][1],
                )
            )
            for mult in (1, 2):
                days = pair[mult]
                test_days[mult].extend(days)
                predictions = scores(days, fitted)
                for day in days:
                    for c in candidates([day]):
                        forecast.append(
                            dict(
                                date=str(day.day),
                                minute=c.i,
                                direction=c.direction,
                                category=c.category,
                                expiry=str(c.contract.expiry),
                                strike=c.contract.strike,
                                multiple=mult,
                                expected_net=predictions[id(c)],
                                planned_risk=c.risk,
                            )
                        )
                    for account in ACCOUNTS[1:] if options_only else ACCOUNTS:
                        for method in METHODS:
                            key = (mult, account, method)
                            balance = equity.setdefault(
                                key,
                                cfg.futures_capital
                                if account == "Futures"
                                else cfg.options_capital,
                            )
                            trades = account_day(day, account, method, predictions, cfg, balance)
                            ledgers[key].extend(trades)
                            equity[key] += sum(t["net"] for t in trades)
            if not final:
                train.extend(pair[1])
    results = []
    for (mult, account, method), ledger in ledgers.items():
        capital = cfg.futures_capital if account == "Futures" else cfg.options_capital
        results.append(
            dict(
                multiple=mult,
                account=account,
                method=method,
                capital=capital,
                periods=breakdown(test_days[mult], account, ledger, capital),
                trades=ledger,
            )
        )
    return dict(
        folds=folds,
        results=results,
        forecasts=forecast,
        features=FEATURES,
        model=MODEL,
        skipped={str(k): dict(sum((d.skipped for d in test_days[k]), Counter())) for k in (1, 2)},
    )
