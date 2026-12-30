"""Research journal: run a lab strategy on saved bars, split it in time, log it, keep every run.

Nothing is overwritten or deleted, so the count of runs per strategy is the count of variants
tried (quantitative-research-layer rule 5). Stored under <DATA_DIR>/research_journal/<id>.json,
apart from the manual diary (app/journal.py). Research only: no broker call, no orders.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from app.strategy import lab, option_replay

SPLIT = 0.7  # first 70% of the calendar range is in-sample, the rest out-of-sample
ID = re.compile(r"^[0-9a-f]{12}$")
STATUS = "Research only. Not approved. A past run is not evidence of a future edge."


def summarise(trades: list[dict], fee: float | None) -> dict:
    """Gross is net plus the flat per-trade fee. ``fee`` None means gross is unknown."""
    nets = [t["net"] for t in trades]
    priced = bool(trades) and all("gross" in t for t in trades)  # option runs carry their own costs
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    peak = run = dd = 0.0
    for n in nets:
        run += n
        peak = max(peak, run)
        dd = max(dd, peak - run)
    n = len(nets)
    net = round(sum(nets), 4)
    return dict(
        trades=n,
        wins=len(wins),
        win_rate=round(len(wins) / n, 4) if n else None,
        net=net,
        gross=round(sum(t["gross"] for t in trades), 4)
        if priced
        else (None if fee is None else round(net + fee * n, 4)),
        fees=round(sum(t["fees"] for t in trades), 4)
        if priced
        else (None if fee is None else round(fee * n, 4)),
        expectancy=round(net / n, 4) if n else None,
        profit_factor=round(sum(wins) / -sum(losses), 3) if losses else None,
        max_drawdown=round(dd, 4),
        small_sample=n < 30,
    )


def run(folder: Path, cfg: dict, start: date, end: date, option_qty: int | None = None) -> dict:
    """Backtest, split, summarise and save. ``option_qty`` re-prices the trades as ATM options."""
    result = lab.backtest(folder, cfg, start, end)
    cut = start + timedelta(days=int((end - start).days * SPLIT))
    fee = None if cfg["strategy"] == "transfer" else cfg["fee"]
    trades = sorted(result["trades"], key=lambda t: t["opened"])
    unit, option = result["unit"], None
    if option_qty:
        trades, option = option_replay.reprice(
            folder, cfg["symbol"], trades, option_qty, rupees=result["unit"] == "₹"
        )
        unit, fee = "₹", None
    early = [t for t in trades if t["opened"][:10] < cut.isoformat()]
    late = trades[len(early) :]
    prior = [
        r for r in runs(folder) if (r["strategy"], r["symbol"]) == (cfg["strategy"], cfg["symbol"])
    ]
    record = dict(
        id=secrets.token_hex(6),
        created=datetime.now().isoformat(timespec="seconds"),
        config=cfg,
        start=start.isoformat(),
        end=end.isoformat(),
        split=cut.isoformat(),
        unit=unit,
        option=option,
        sessions=result["sessions"],
        reasons=result["reasons"],
        variants=len(prior) + 1,
        all=summarise(trades, fee),
        insample=summarise(early, fee),
        outsample=summarise(late, fee),
        trades=trades,
        status=STATUS,
    )
    path = folder / "research_journal" / f"{record['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record), "utf-8")
    tmp.replace(path)
    return record


def load(folder: Path, run_id: str) -> dict:
    if not isinstance(run_id, str) or not ID.match(run_id):
        raise ValueError("Unknown run.")
    path = folder / "research_journal" / f"{run_id}.json"
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise ValueError("Unknown run.") from None


def runs(folder: Path) -> list[dict]:
    """Newest first, headers only."""
    out = []
    for path in (folder / "research_journal").glob("*.json"):
        try:
            r = json.loads(path.read_text("utf-8"))
            out.append(
                dict(
                    id=r["id"],
                    created=r["created"],
                    strategy=r["config"]["strategy"],
                    symbol=r["config"]["symbol"],
                    start=r["start"],
                    end=r["end"],
                    unit=r["unit"],
                    trades=r["all"]["trades"],
                    net=r["all"]["net"],
                    oos_net=r["outsample"]["net"],
                    variants=r["variants"],
                )
            )
        except (OSError, ValueError, KeyError):
            continue  # a damaged file must not hide the rest
    return sorted(out, key=lambda r: r["created"], reverse=True)
