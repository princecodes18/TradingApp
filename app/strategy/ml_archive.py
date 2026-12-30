"""Monthly NIFTY tape, deterministic validation receipts and one-time holdout release."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from app.strategy.ml_signals import Contract, Price, Session, examples
from app.strategy.ml_validation import evaluate

HEADER = [
    "timestamp",
    "kind",
    "expiry",
    "strike",
    "lot",
    "tick",
    "open",
    "high",
    "low",
    "close",
    "oi",
]


def sequence(first):
    try:
        start = datetime.strptime(first, "%Y-%m")
    except (ValueError, TypeError):
        raise ValueError("Choose a starting month.") from None
    return [
        f"{start.year + (start.month - 1 + i) // 12:04d}-{(start.month - 1 + i) % 12 + 1:02d}"
        for i in range(24)
    ]


def read_sessions(path):
    """One opening listing per day. Blank quote fields preserve a listed but unpriced strike."""
    current = None
    contracts = {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = csv.DictReader(fh)
        if rows.fieldnames != HEADER:
            raise ValueError(f"{path.name} needs the documented CSV header.")
        for line, row in enumerate(rows, 2):
            try:
                ts = datetime.fromisoformat(row["timestamp"])
                minute = ts.hour * 60 + ts.minute - 555
                if (
                    ts.tzinfo
                    or ts.second
                    or ts.microsecond
                    or not 0 <= minute < 375
                    or ts.strftime("%Y-%m") != path.stem
                ):
                    raise ValueError
                if current is None or ts.date() != current.day:
                    if current:
                        if ts.date() < current.day:
                            raise ValueError
                        yield current
                    current = Session(ts.date())
                    contracts = {}
                kind = row["kind"]
                if kind == "SPOT":
                    table = current.spot
                else:
                    expiry = date.fromisoformat(row["expiry"])
                    strike = float(row["strike"] or 0)
                    lot = int(row["lot"])
                    tick = float(row["tick"])
                    if (
                        kind not in ("FUT", "CE", "PE")
                        or expiry < current.day
                        or not 1 <= lot <= 100000
                        or not 0 < tick <= 100
                        or not (strike == 0 if kind == "FUT" else 0 < strike < 1e7)
                    ):
                        raise ValueError
                    k = Contract(kind, expiry, strike, lot, tick)
                    key = kind, expiry, strike
                    if (key not in contracts and minute != 0) or contracts.setdefault(key, k) != k:
                        raise ValueError
                    table = current.prices.setdefault(k, {})
                    if all(row[f] == "" for f in HEADER[6:10]):
                        continue
                quote = Price(*(float(row[f]) for f in HEADER[6:10]), float(row["oi"] or "nan"))
                valid_range = (
                    0 < quote.l <= min(quote.o, quote.c) <= max(quote.o, quote.c) <= quote.h < 1e8
                )
                if (
                    not valid_range
                    or not all(math.isfinite(v) for v in (quote.o, quote.c))
                    or (row["oi"] and not 0 <= quote.oi < 1e15)
                ):
                    raise ValueError
                if minute in table and table[minute] != quote:
                    old = table[minute]
                    if not (
                        math.isnan(old.oi)
                        and math.isnan(quote.oi)
                        and (old.o, old.h, old.l, old.c) == (quote.o, quote.h, quote.l, quote.c)
                    ):
                        raise ValueError
                table[minute] = quote
            except (ValueError, KeyError, TypeError, OverflowError):
                raise ValueError(
                    f"Invalid or conflicting quote at {path.name} line {line}."
                ) from None
    if current is not None:
        yield current


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint():
    import numpy
    import sklearn

    base = Path(__file__).parent
    return dict(
        versions=dict(numpy=numpy.__version__, sklearn=sklearn.__version__),
        code={
            f: digest(base / f)
            for f in [
                "ml_signals.py",
                "ml_archive.py",
                "ml_validation.py",
                "options.py",
                "ict_transfer/config.py",
            ]
        },
    )


def coverage(folder, first):
    months = sequence(first)
    return dict(
        months=months,
        present=[m for m in months if (folder / f"{m}.csv").is_file()],
        released=(folder / "runs" / first / "released.json").is_file(),
    )


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, allow_nan=False, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def run(folder, first, cfg, final=False):
    months = sequence(first)
    work = folder / "runs" / months[0]
    walk = work / "walk.json"
    hold = work / "final.json"
    flag = work / "released.json"
    if final and not walk.exists():
        raise ValueError("Complete the walk-forward run first.")
    if flag.exists():
        if final and hold.exists():
            return json.loads(hold.read_text("utf-8"))
        raise ValueError("Final data already released. This window is locked.")
    # Do not allow another start month to silently consume or reuse a holdout.
    for previous in (folder / "runs").glob("????-??/walk.json"):
        if previous.parent == work:
            continue
        old = sequence(previous.parent.name)
        if set(months[21:]) & set(old) or set(old[21:]) & set(months[:21]):
            raise ValueError("That window overlaps a reserved evaluation. Choose disjoint data.")
    selected = months if final else months[:21]
    missing = [m for m in selected if not (folder / f"{m}.csv").is_file()]
    if missing:
        raise ValueError(
            f"Missing {len(missing)} monthly NIFTY contract tapes starting {missing[0]}."
        )
    receipt = dict(
        first=months[0],
        config=asdict(cfg),
        **fingerprint(),
        files={m: digest(folder / f"{m}.csv") for m in months[:21]},
    )
    work.mkdir(parents=True, exist_ok=True)
    if final:
        if receipt != json.loads(walk.read_text("utf-8"))["receipt"]:
            raise ValueError(
                "Development inputs changed. Restore the frozen settings or repeat walk-forward."
            )
        # Reserve before reading any final prices. A failed release must be visible too.
        with flag.open("x", encoding="utf-8") as f:
            json.dump(receipt, f)
        receipt["files"].update({m: digest(folder / f"{m}.csv") for m in months[21:]})
    inputs = []
    for m in selected:
        path = folder / f"{m}.csv"
        pair = {1: [], 2: []}
        for s in read_sessions(path):
            pair[1].append(examples(s, cfg))
            if m >= months[12]:
                pair[2].append(examples(s, cfg, 2))
        if not pair[1]:
            raise ValueError(f"No sessions in {m}.")
        if digest(path) != receipt["files"][m]:
            raise ValueError("Source changed during validation.")
        inputs.append((m, pair))
    report = evaluate(inputs, cfg, final)
    report.update(
        receipt=receipt,
        phase="final" if final else "walk",
        sessions={m: len(pair[1]) for m, pair in inputs},
    )
    write(hold if final else walk, report)
    return report
