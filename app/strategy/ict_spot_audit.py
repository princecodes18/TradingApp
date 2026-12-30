"""Closed-bar audit of available spot sessions. No historical chain quotes synthesized."""

import json
from collections import Counter, defaultdict
from datetime import date, datetime, time
from pathlib import Path

from app.market.calendar import session_rules
from app.strategy.data import MarketData
from app.strategy.ict_options import INDICES, Policy, frame, scan
from app.strategy.ict_transfer.run import mpc_days

HISTORY = json.loads(Path(__file__).with_name("ict_options_history.json").read_text())


def replay(root, symbol, execution, model="gap"):
    days = defaultdict(list)
    sid = INDICES[symbol][0]
    for f in sorted((root / "cache" / f"IDX_I-{sid}").glob("2026-??.csv")):
        if f.stem < "2026-03" or f.stem > "2026-11":
            continue
        for b in MarketData._read(f):
            if time(9, 15) <= b.t.time() < time(15, 30):
                days[b.t.date()].append(b)
    policy = Policy(execution=execution, model=model)
    mpc = mpc_days()[0]
    rows = []
    dates = sorted(days)
    for prev, day in zip(dates[:-1], dates[1:], strict=True):
        if day < date(2026, 4, 1) or session_rules(day)["special"]:
            continue
        if len(days[prev]) < 350:
            continue
        try:
            df = frame(days[day], day, datetime.combine(day, time(11, 30)))
        except ValueError:
            continue
        high = max(b.h for b in days[prev])
        low = min(b.l for b in days[prev])
        view = scan(df, high, low, policy, mpc=str(day) in mpc)
        for setup in view["setups"]:
            if "trigger" not in setup:
                continue
            cutoff = datetime.fromisoformat(f"{day}T{setup['trigger']}")
            rerun = scan(df[df.index < cutoff], high, low, policy, mpc=str(day) in mpc)
            if not rerun.get("signal"):
                continue
            assert rerun["signal"] == {**setup, "state": "Ready"}
            attach(root, symbol, rerun, days)
            rows.append(rerun)
    return rows


def attach(root, symbol, item, dates):
    """2026 replay extension. Historical depth unavailable, so no fill or P&L claimed."""
    import gzip
    from datetime import timedelta

    from app.dhan.auth import IST
    from app.strategy.ict_options import rank
    from app.strategy.options import bs_delta, years_to_expiry

    signal = item["signal"]
    kind = signal["kind"]
    moment = datetime.fromisoformat(item["day"] + "T" + item["asof"])
    day = moment.date()
    epoch = int((moment - timedelta(minutes=1)).replace(tzinfo=IST).timestamp())
    # April-November 2026 only. Dated metadata assumption checked against volume.
    if not HISTORY["from"] <= str(day) <= HISTORY["through"]:
        raise ValueError("Missing dated option metadata.")
    meta = HISTORY[symbol]
    weekday = meta["weekday"]
    expiry = day + timedelta(days=(weekday - day.weekday()) % 7)
    while expiry not in dates and expiry <= date(2026, 11, 30) and expiry >= day:
        expiry -= timedelta(days=1)
    if expiry < day:
        expiry = day + timedelta(days=(weekday - day.weekday()) % 7 + 7)
        while expiry not in dates and expiry <= date(2026, 11, 30) and expiry >= day:
            expiry -= timedelta(days=1)
    if expiry < day:
        raise ValueError("Missing expiry calendar.")
    lot, step = meta["lot"], meta["step"]
    center = round(item["spot"] / step) * step
    contracts = [
        dict(
            kind=kind,
            strike=center + k * step,
            lot=lot,
            tick=meta["tick"],
            symbol=symbol,
            expiry=str(expiry),
        )
        for k in range(-2, 3)
    ]
    oc = {}
    for p in (root / "ict_options" / "prices").glob(f"{symbol}_{day}_{kind}_*.json.gz"):
        with gzip.open(p) as f:
            data = json.load(f)
        if epoch not in data["timestamp"]:
            continue
        idx = data["timestamp"].index(epoch)
        strike = data["strike"][idx]
        iv = data["iv"][idx]
        if not iv or not strike or data["volume"][idx] % lot:
            continue
        delta = bs_delta(
            kind,
            item["spot"],
            strike,
            years_to_expiry(moment, expiry),
            iv / 100,
            HISTORY["risk_free_proxy"],
        )
        oc[strike] = {
            kind.lower(): dict(
                close=data["close"][idx],
                oi=data["oi"][idx],
                volume=data["volume"][idx],
                greeks=dict(delta=delta),
            )
        }
    cfg = Policy()
    item.update(
        rank(
            symbol,
            day,
            signal,
            dict(last_price=item["spot"], oc=oc),
            contracts,
            cfg,
            cfg.risk,
            cfg.capital,
            historical=True,
        )
    )
    item["historical"] = True


if __name__ == "__main__":
    root = Path("data")
    for symbol in INDICES:
        for execution, model in [(1, "block"), (5, "block"), (1, "gap"), (5, "gap")]:
            results = replay(root, symbol, execution, model)
            print(
                symbol,
                execution,
                model,
                len(results),
                Counter(s["signal"]["kind"] for s in results),
                flush=True,
            )
            dest = root / "ict_options" / "examples"
            dest.mkdir(parents=True, exist_ok=True)
            suffix = "-block" if model == "block" else ""
            (dest / f"{symbol}-{execution}{suffix}.json").write_text(json.dumps(results))
