"""Optional read-only import from Dhan using a dated, user-supplied NIFTY instrument manifest."""

from __future__ import annotations

import argparse
import csv
import shutil
import time
from datetime import date, datetime
from pathlib import Path

from app.dhan.auth import IST, TokenManager
from app.dhan.client import DhanAPIError, DhanClient
from app.strategy.data import parse_candles
from app.strategy.ml_archive import HEADER, read_sessions, sequence
from app.strategy.ml_signals import Config, examples

INSTRUMENTS = {"SPOT": "INDEX", "FUT": "FUTIDX", "CE": "OPTIDX", "PE": "OPTIDX"}


def collect_month(client, manifest, folder, *, pause=0.4):
    """One row per listed contract per session. Never publish a partial file."""
    single = date.fromisoformat(manifest.stem) if len(manifest.stem) == 10 else None
    month = sequence(manifest.stem[:7] if single else manifest.stem)[0]
    current = datetime.now(IST)
    if single:
        if single > current.date() or (
            single == current.date() and current.hour * 60 + current.minute < 930
        ):
            raise ValueError("Collect a complete session after 15:30 IST.")
        folder = folder / "daily" / str(single)
    elif month >= current.strftime("%Y-%m"):
        raise ValueError("Use a daily manifest until the month is complete.")
    dest = folder / f"{month}.csv"
    if dest.exists():
        raise ValueError("Month already present.")
    folder.mkdir(parents=True, exist_ok=True)
    work = folder / "staging"
    work.mkdir(exist_ok=True)
    path = work / dest.name
    with manifest.open(encoding="utf-8-sig", newline="") as src, path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        last = None
        seen = set()
        for row in csv.DictReader(src):
            day = date.fromisoformat(row["date"])
            if single and day != single:
                raise ValueError("Session does not match the manifest name.")
            kind = row["kind"]
            sid = row["security_id"]
            key = (day, sid, kind == "SPOT")
            if day.strftime("%Y-%m") != month or (last and day < last) or key in seen:
                raise ValueError("Manifest must list unique instruments ordered by date.")
            if not sid.isdigit() or kind not in INSTRUMENTS or (kind == "SPOT" and sid != "13"):
                raise ValueError("Invalid NIFTY instrument.")
            last = day
            seen.add(key)
            derivative = kind != "SPOT"
            fields = [kind, row["expiry"], row["strike"], row["lot"], row["tick"]]
            if derivative:
                writer.writerow([f"{day}T09:15:00", *fields, "", "", "", "", ""])
            data = client.intraday(
                sid,
                "NSE_FNO" if derivative else "IDX_I",
                INSTRUMENTS[kind],
                f"{day} 09:15:00",
                f"{day} 15:30:00",
                oi=derivative,
            )
            oi = data.get("open_interest") or data.get("oi") or []
            bars = parse_candles(data)
            if not bars:
                raise DhanAPIError(f"No data on {day} for {kind}. Check contract history.")
            for j, b in enumerate(bars):
                if b.t.date() != day or not 555 <= b.t.hour * 60 + b.t.minute < 930:
                    continue
                writer.writerow(
                    [b.t.isoformat(), *fields, b.o, b.h, b.l, b.c, oi[j] if j < len(oi) else ""]
                )
            time.sleep(pause)
    if not seen:
        raise ValueError("Empty instrument manifest.")
    sessions = set()
    for session in read_sessions(path):
        sessions.add(session.day)
        examples(session, Config())
    if sessions != {key[0] for key in seen}:
        raise ValueError("Missing session data.")
    path.rename(dest)
    return dest


def assemble(folder, month):
    if month != sequence(month)[0] or month >= datetime.now(IST).strftime("%Y-%m"):
        raise ValueError("Choose a completed YYYY-MM.")
    dest = folder / f"{month}.csv"
    sources = sorted((folder / "daily").glob(f"{month}-??/{month}.csv"))
    if dest.exists() or not sources:
        raise ValueError("Already published or no daily captures.")
    work = folder / "staging"
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / dest.name
    with tmp.open("wb") as out:
        for i, src in enumerate(sources):
            with src.open("rb") as f:
                if i:
                    f.readline()
                shutil.copyfileobj(f, out)
    for session in read_sessions(tmp):
        examples(session, Config())
    tmp.rename(dest)
    return dest


def main():
    from app.config import Config as AppConfig

    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("manifest", type=Path, nargs="?")
    group.add_argument("--assemble", metavar="YYYY-MM")
    args = parser.parse_args()
    if args.assemble:
        print(assemble(AppConfig.DATA_DIR / "ml" / "NIFTY", args.assemble))
        return
    session = TokenManager(AppConfig.TOKEN_FILE).load()
    if not session:
        parser.error("Sign in to Dhan first.")
    try:
        print(
            collect_month(DhanClient(session), args.manifest, AppConfig.DATA_DIR / "ml" / "NIFTY")
        )
    except (DhanAPIError, KeyError, IndexError, ValueError, OSError) as exc:
        parser.error(f"Collection interrupted ({type(exc).__name__}). No month published.")


if __name__ == "__main__":
    main()
