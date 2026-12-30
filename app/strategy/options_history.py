"""Resumable, read-only download of expired NIFTY/BANKNIFTY option candles from Dhan.

One file per (window start, side, strike offset) under <DATA_DIR>/options_history/<UNDERLYING>/.
Existing files are never refetched, so an interrupted run continues where it stopped.
Run:  python -m app.strategy.options_history NIFTY 2026-12-01 2026-12-21
No order, funds or account call is made here, and the token is only handed to DhanClient.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from app.config import Config
from app.dhan.auth import IST, TokenManager
from app.dhan.client import DhanAPIError, DhanClient

UNDERLYINGS = {"NIFTY": 13, "BANKNIFTY": 25}
# Dhan answers 1-minute expired-option history for two calendar days at most per call, both
# dates inclusive (3+ days returns DH-905). A window starts on a weekday and covers it and the next.
FIELDS = ("timestamp", "open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot")
NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(CE|PE)_([+-]\d+)\.json\.gz$")
RECENT_DAYS = 3  # Dhan lags a day or two: an empty answer this recent is "not yet", not a holiday
PAUSE = 0.25  # Dhan Data API: 5 requests per second


def strike_name(shift: int) -> str:
    return "ATM" + (f"{shift:+d}" if shift else "")


def windows(start: date, end: date) -> list[tuple[date, date]]:
    out = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            out.append((day, day + timedelta(days=1)))
            day += timedelta(days=2)
        else:
            day += timedelta(days=1)
    return out


def target(folder: Path, underlying: str, day: date, side: str, shift: int) -> Path:
    return folder / "options_history" / underlying / f"{day}_{side}_{shift:+d}.json.gz"


def check(data: dict, until: date) -> dict:
    """Keep a complete, ordered payload up to ``until``. No candles at all marks a holiday."""
    if not data or not data.get("timestamp"):
        return {"timestamp": []}
    n = len(data["timestamp"])
    if any(len(data.get(k) or []) != n for k in FIELDS):
        raise ValueError("ragged arrays")
    if any(b <= a for a, b in zip(data["timestamp"], data["timestamp"][1:], strict=False)):
        raise ValueError("timestamps not increasing")
    keep = [
        i
        for i, ts in enumerate(data["timestamp"])
        if datetime.fromtimestamp(ts, IST).date() <= until
    ]
    return {k: [data[k][i] for i in keep] for k in FIELDS}


def download(
    folder: Path,
    underlying: str,
    start: date,
    end: date,
    shifts=(0, -1, 1),
    client: DhanClient | None = None,
    log=print,
) -> dict:
    """Fetch what is missing. Counts: fetched, skipped, empty, pending (too recent), failed."""
    if underlying not in UNDERLYINGS:
        raise ValueError("Choose NIFTY or BANKNIFTY.")
    if end < start or end >= date.today():
        raise ValueError("Use finished days: the end date must be before today.")
    if client is None:
        session = TokenManager(Config.TOKEN_FILE).load()
        if session is None:
            raise PermissionError("Not signed in to Dhan. Sign in through the app first.")
        client = DhanClient(session, Config.DHAN_API_BASE_URL, timeout=35)
    result = {"fetched": 0, "skipped": 0, "empty": 0, "pending": 0, "failed": []}
    for first, last in windows(start, end):
        until = min(last, end)
        for shift in shifts:
            for side in ("CE", "PE"):
                path = target(folder, underlying, first, side, shift)
                if path.exists():
                    result["skipped"] += 1
                    continue
                time.sleep(PAUSE)
                try:
                    body = client.rolling_option(
                        UNDERLYINGS[underlying], side, strike_name(shift), str(first), str(last)
                    )
                    data = check((body.get("data") or {}).get(side.lower()), until)
                except DhanAPIError as exc:
                    if exc.is_auth_error or exc.status_code in (401, 403):
                        raise PermissionError("Dhan sign-in expired. Sign in again.") from None
                    log(f"failed {path.name}: HTTP {exc.status_code} {exc.error_code}")
                    result["failed"].append(path.name)
                    continue
                except ValueError as exc:
                    log(f"failed {path.name}: {exc}")
                    result["failed"].append(path.name)
                    continue
                if not data["timestamp"] and until >= date.today() - timedelta(days=RECENT_DAYS):
                    result["pending"] += 1  # not saved, so a later run asks again
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                with gzip.open(tmp, "wt", compresslevel=3) as f:
                    json.dump(data, f, separators=(",", ":"))
                tmp.replace(path)
                result["fetched"] += 1
                log(f"saved {path.name} ({len(data['timestamp'])} candles)")
                result["empty"] += not data["timestamp"]
    return result


def coverage(folder: Path) -> list[dict]:
    """What is on disk per underlying: files, first and last window start, size."""
    out = []
    for base in sorted((folder / "options_history").glob("*")):
        days = sorted(m[1] for p in base.glob("*.json.gz") if (m := NAME.match(p.name)))
        if days:
            size = sum(p.stat().st_size for p in base.glob("*.json.gz"))
            out.append(
                {
                    "underlying": base.name,
                    "files": len(days),
                    "first": days[0],
                    "last": days[-1],
                    "megabytes": round(size / 1e6, 1),
                }
            )
    return out


def read(path: Path) -> dict:
    with gzip.open(path, "rt") as f:
        return json.load(f)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("underlying", choices=UNDERLYINGS)
    ap.add_argument("start", type=date.fromisoformat)
    ap.add_argument("end", type=date.fromisoformat)
    ap.add_argument("--shifts", default="0,-1,1", help="ATM offsets, e.g. -2,-1,0,1,2")
    a = ap.parse_args(argv)
    try:
        shifts = tuple(int(x) for x in a.shifts.split(","))
        r = download(Config.DATA_DIR, a.underlying, a.start, a.end, shifts)
    except (ValueError, PermissionError) as exc:
        print(exc)
        return 1
    print(
        f"fetched {r['fetched']}, holidays {r['empty']}, not yet published {r['pending']}, "
        f"on disk {r['skipped']}, failed {len(r['failed'])}"
    )
    return 1 if r["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
