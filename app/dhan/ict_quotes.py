"""Read-only Dhan option contracts and market snapshots for the ICT paper desk."""

from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta

import requests

from app.dhan.instruments import MASTER_URL
from app.market.events import FILE
from app.strategy.data import parse_candles
from app.strategy.ict_options import INDICES, frame, rank, scan
from app.strategy.ict_transfer.run import mpc_days


def parse_master(lines, day):
    contracts = []
    for row in csv.DictReader(lines):
        if row.get("SEM_INSTRUMENT_NAME") != "OPTIDX":
            continue
        symbol = row["SEM_TRADING_SYMBOL"].split("-")[0]
        if symbol not in INDICES or row["SEM_EXM_EXCH_ID"] != INDICES[symbol][1]:
            continue
        expiry = date.fromisoformat(row["SEM_EXPIRY_DATE"][:10])
        if expiry < day:
            continue
        sid = row["SEM_SMST_SECURITY_ID"].strip()
        kind = row["SEM_OPTION_TYPE"]
        lot = float(row["SEM_LOT_UNITS"])
        strike = float(row["SEM_STRIKE_PRICE"])
        tick = float(row["SEM_TICK_SIZE"]) / 100  # compact master uses paise
        if not (
            sid.isdigit()
            and kind in ("CE", "PE")
            and lot.is_integer()
            and lot > 0
            and 0 < tick < 1
            and 0 < strike < 1e7
        ):
            raise ValueError("Invalid Dhan option contract metadata.")
        contracts.append(
            dict(
                symbol=symbol,
                expiry=str(expiry),
                sid=sid,
                kind=kind,
                strike=strike,
                lot=int(lot),
                tick=tick,
            )
        )
    return contracts


def master(folder, day):
    path = folder / "contract-master.json"
    if path.exists():
        cached = json.loads(path.read_text())
        if cached["day"] == str(day):
            return cached["contracts"]
    with requests.get(MASTER_URL, stream=True, timeout=30) as r:
        r.raise_for_status()
        contracts = parse_master(
            (x.decode("utf8", errors="replace") for x in r.iter_lines(chunk_size=65536)), day
        )
    if not contracts:
        raise ValueError("Dhan contract list unavailable.")
    folder.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(day=str(day), contracts=contracts)))
    tmp.replace(path)
    return contracts


def candles(broker, symbol, day, through):
    sid = INDICES[symbol][0]
    raw = broker.intraday(
        str(sid), "IDX_I", "INDEX", f"{day} 09:00:00", through.strftime("%Y-%m-%d %H:%M:%S")
    )
    return frame(parse_candles(raw), day, through)


def spot_view(broker, symbol, at, cfg):
    day = at.date()
    mpc, first = mpc_days()
    if not first <= str(day) <= json.loads(FILE.read_text("utf8"))["valid_until"]:
        raise ValueError("Refresh the RBI policy calendar before scanning.")
    raw = broker.daily(
        str(INDICES[symbol][0]), "IDX_I", "INDEX", str(day - timedelta(days=14)), str(day)
    )
    previous = [b for b in parse_candles(raw) if b.t.date() < day]
    if not previous:
        raise ValueError("Previous spot session unavailable.")
    prior = max(previous, key=lambda b: b.t)
    df = candles(broker, symbol, day, at)
    return scan(df, prior.h, prior.l, cfg, mpc=str(day) in mpc)


def quotes(broker, symbol, ids, now):
    segment = INDICES[symbol][1] + "_FNO"
    data = broker._post("/marketfeed/quote", {segment: [int(i) for i in ids]})
    payload = data.get("data", {}).get(segment, {})
    fresh = {}
    for sid in ids:
        try:
            q = payload[sid]
            stamp = datetime.strptime(q["last_trade_time"], "%d/%m/%Y %H:%M:%S")
            if not 0 <= (now() - stamp).total_seconds() <= 60:
                continue
            b = q["depth"]["buy"][0]
            a = q["depth"]["sell"][0] if q["depth"].get("sell") else {}
            fresh[sid] = dict(
                top_bid_price=b["price"],
                top_bid_quantity=b["quantity"],
                top_ask_price=a.get("price", 0),
                top_ask_quantity=a.get("quantity", 0),
                volume=q["volume"],
                oi=q["oi"],
            )
        except (TypeError, KeyError, ValueError, IndexError):
            continue
    return fresh


def entry_chain(broker, symbol, day, signal, contracts, cfg, budget, equity, now):
    sid = INDICES[symbol][0]
    dates = [d for d in broker.expiry_list(sid) if date.fromisoformat(d) >= day]
    if not dates:
        raise ValueError("No listed expiry.")
    expiry = min(dates)
    listed = [k for k in contracts if k["symbol"] == symbol and k["kind"] == signal["kind"]]
    if not listed or min(k["expiry"] for k in listed) != expiry:
        raise ValueError("Expiry list and contract master disagree.")
    chain = broker.option_chain(expiry, sid)
    args = (symbol, day, signal, chain, listed, cfg, budget, equity)
    preview = rank(*args)
    depth = quotes(broker, symbol, [k["sid"] for k in preview["candidates"]], now)
    for v in chain["oc"].values():
        q = (v or {}).get(signal["kind"].lower())
        if q:
            key = str(q.get("security_id"))
            if key in depth:
                q.update(depth[key])
            else:
                q.clear()
    return rank(*args)
