"""ICT chart engine: every concept from the trading-intelligence skill (TI, preferred) and the
ict-smc-algo skill (SA), evaluated on CLOSED bars only.

Rules (TI wins where the two skills differ):
  swing          3-candle fractal (TI = SA), knowable one bar later.
  FVG            TI: Low[t] > High[t-2] and the middle candle closes up (bearish: mirror);
                 gap >= 0.5 x ATR(14). Intraday, gaps spanning two sessions are ignored (SA EXT).
  FVG validity   TI: wicks may probe; a candle BODY closing beyond the CE (50%) compromises it.
  iFVG           TI: first close beyond the far edge flips the gap (bullish FVG -> resistance,
                 bearish FVG -> support); spent on a close back through the opposite edge.
                 "strong" when the inverting candle is a displacement candle.
  sweep          TI Turtle Soup: wick beyond a liquidity level, CLOSE back inside. A close
                 beyond is acceptance (a structure break), not a sweep.
  displacement   TI: body >= 1.5 x ATR(14) and wicks <= 35% of the range.
  BOS            TI: close beyond the most recent swing in the direction of the trend.
  MSS            TI: sweep of sell-side (buy-side) liquidity, then within 10 bars (SA) a close
                 above (below) the most recent swing high (low) formed within 30 bars (TI),
                 with an FVG left by the move.
  order block    TI: lowest down-close candle before the displacement that broke structure and
                 left an FVG (bearish: highest up-close); Mean Threshold = 50% of its body.
                 Compromised when a body closes beyond the Mean Threshold.
  breaker        TI: swing high between two lows where the 2nd low swept the 1st; a close above
  / mitigation   that high makes the down candle at the high a +Breaker. Same with a higher 2nd
                 low (no sweep) = +Mitigation block. Bearish: mirror.
  rejection      TI PD array: wick beyond the bodies at a swing; wick >= 50% of range (EXT).
  BPR            TI: overlap of a BISI and an opposing SIBI formed within 10 bars (EXT window).
  volume imb.    body gap between consecutive candles of one session, >= 0.2 x ATR (EXT size).
  EQH / EQL      TI inducement: consecutive swings within 0.1 x ATR, nothing beyond in between.
  PDH / PDL      previous session high / low (TI Obsidian key pools).
  opening range  09:15-09:30 high / low (TI Indian session table); PO3 accumulation.
  ORG            TI model 3: previous close vs today's open, CE = 50%; NWOG on a week's 1st day.
  CPR / PWH-PWL  EXTENSION (display): central pivot range of the previous session and the
                 previous week's high / low.
  S/R zones      EXTENSION (display): swing prices clustered within 0.5 ATR, 2+ touches.
  1st FVG        TI model 2: first FVG formed 09:15-10:00, reflections 1.0 / 2.0 / 2.5 x height.
  killzones      TI Indian table: morning 09:30-10:30, mid-day 11:30-13:00, afternoon 13:30-14:45.
  premium/disc.  TI PD matrix: latest HTF swing range, equilibrium at 50%.
  Obsidian       TI strategy 1: morning-killzone sweep of PDL / opening-range low / EQL, then
                 displacement (wick <= 30%) + MSS + FVG; entry at the FVG CE, stop at the sweep
                 extreme, TP1 2R, TP2 PDH (bearish: mirror).
  Zone lifetime  (user rule) no zone or level outlives the end of the session after the one it
                 formed in; it also ends earlier when invalidated.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field, replace
from datetime import datetime, time

import numpy as np
import pandas as pd

from app.ict_skill import ict


@dataclass(frozen=True)
class EngineParams:
    atr_len: int = 14
    fvg_min_atr: float = 0.5  # TI
    disp_body_atr: float = 1.5  # TI
    disp_max_wick: float = 0.35  # TI (algorithmic-trading.md)
    obsidian_max_wick: float = 0.30  # TI (Obsidian spec)
    mss_lookback: int = 30  # TI: swing within 10..30 bars
    mss_sweep_window: int = 10  # SA: bars from sweep to break
    eq_tol_atr: float = 0.1  # EXTENSION
    eq_max_bars: int = 60  # EXTENSION
    bpr_max_bars: int = 10  # EXTENSION
    vi_min_atr: float = 0.2  # EXTENSION
    rb_min_wick: float = 0.5  # EXTENSION: wick share of the range
    rb_min_wick_atr: float = 1.0  # EXTENSION: wick >= 1 x ATR
    major_n: int = 3  # EXTENSION: 7-candle fractal = major swing (sweep markers, rejection)
    block_max_bars: int = 20  # EXTENSION: break of the breaker high within N bars
    zone_sessions: int = 1  # user rule: alive until the end of the next session at most
    # Ep3 (ICT 2022 Mentorship episode 3) MSS and setup. Its notes give none of these four values;
    # they are stated defaults, not Ep3 rules.
    ep3_window: int = 10  # bars from the raid to the MSS candle (EXTENSION, same as SA)
    ep3_buffer_ticks: int = (
        3  # Ep3 slide 18: "plus about three pips for spread" (no NQ figure given)
    )
    ep3_stop_ticks: int = 1  # EXTENSION: Ep3 sizes the stop by dollar risk, not by structure
    ep3_tick: float = 0.05  # NSE tick; the chart does not carry per-symbol tick sizes
    ep3_swing_raids: bool = True  # raid pools include major swing lows (highs), not only key levels
    ep3_min_rr: float = 1.0  # EXTENSION: slide 23 says not to take a first target that is too close
    # Ep3 beta: ICT 2022 ep. 4 examples + the trading-system spec (TS). Off in the plain Ep3 layer.
    ep3_pd_filter: bool = False  # entry in premium (short) / discount (long) of the run (TS R11)
    ep3_target_beyond_eq: bool = False  # farthest target beyond the run's 50% (ep. 4 slides 9, 33)
    ep3_fvg_targets: bool = False  # unfilled opposing FVGs are target candidates (TS R14)
    ep3_t_from: int | None = None  # IST minutes: raid not earlier (TS N-R04: 09:30 = 570)
    ep3_t_to: int | None = None  # IST minutes: candle 3 not later (TS N-R04: 11:30 = 690)
    ep3_win_from_extreme: bool = (
        False  # MSS window counts from the raid extreme, not the first cross
    )
    or_end: time = time(9, 30)
    fp_end: time = time(10, 0)
    kz_morning: tuple[time, time] = (time(9, 30), time(10, 30))
    kz_midday: tuple[time, time] = (time(11, 30), time(13, 0))
    kz_afternoon: tuple[time, time] = (time(13, 30), time(14, 45))
    reflections: tuple[float, ...] = (1.0, 2.0, 2.5)
    obsidian_levels: tuple[str, ...] = ("PDL", "ORL", "EQL", "PDH", "ORH", "EQH")


DEFAULT = EngineParams()
SESSION_OPEN = time(9, 15)


def epoch(ts) -> int:
    return int(calendar.timegm(pd.Timestamp(ts).timetuple()))


@dataclass
class Fvg:
    mid: int
    side: str  # bull / bear
    top: float
    bottom: float
    known: int
    end: int = 0
    state: str = "open"
    alive: bool = False
    inv: int | None = None

    @property
    def ce(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def size(self) -> float:
        return self.top - self.bottom


@dataclass
class Level:
    price: float
    side: str  # bsl (above) / ssl (below)
    kind: str  # swing / EQH / EQL / PDH / PDL / ORH / ORL
    origin: int
    start: int  # first bar that may take the level
    cut: int
    alive_at_cut: bool
    end: int = 0
    state: str = "resting"  # resting / swept / taken / expired
    hit: int | None = None
    extra: dict = field(default_factory=dict)


class Bars:
    """Arrays, ATR and session bookkeeping for one closed-bar frame."""

    def __init__(self, df: pd.DataFrame, p: EngineParams) -> None:
        self.df = df
        self.n = len(df)
        self.o, self.h, self.l, self.c = (
            df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close")
        )
        self.times = [epoch(t) for t in df.index]
        self.atr = ict.atr(df, p.atr_len)
        days = pd.Index(df.index.normalize())
        self.sid, uniq = pd.factorize(days)
        self.days = [d.date() for d in uniq]
        self.n_sess = len(uniq)
        idx = np.arange(self.n)
        self.first = [int(idx[self.sid == s][0]) for s in range(self.n_sess)]
        self.last = [int(idx[self.sid == s][-1]) for s in range(self.n_sess)]
        self.tod = np.array([t.hour * 60 + t.minute for t in df.index])
        body = np.abs(self.c - self.o)
        rng = self.h - self.l
        with np.errstate(invalid="ignore", divide="ignore"):
            wick = np.where(rng > 0, (rng - body) / rng, 1.0)
            big = np.nan_to_num(body >= p.disp_body_atr * self.atr, nan=False).astype(bool)
        self.wick_ratio = wick
        self.disp_bull = big & (self.c > self.o) & (wick <= p.disp_max_wick)
        self.disp_bear = big & (self.c < self.o) & (wick <= p.disp_max_wick)

    def T(self, i) -> int:  # noqa: N802
        return self.times[min(max(int(i), 0), self.n - 1)]

    def cutoff(self, i: int, sessions: int) -> tuple[int, bool]:
        """Last bar a zone formed at bar ``i`` may live to, and whether that is still open."""
        s = int(self.sid[min(max(i, 0), self.n - 1)]) + sessions
        if s < self.n_sess - 1:
            return self.last[s], False
        return self.n - 1, True

    def at(self, minutes: int, day_index: int) -> int:
        d = self.days[day_index]
        return epoch(datetime.combine(d, time(minutes // 60, minutes % 60)))


def _first(mask: np.ndarray, offset: int) -> int | None:
    hits = np.flatnonzero(mask)
    return int(hits[0] + offset) if hits.size else None


# =============================================================================== FVGs
def find_fvgs(B: Bars, p: EngineParams, intraday: bool) -> list[Fvg]:
    out: list[Fvg] = []
    for m in range(1, B.n - 1):
        a, z = m - 1, m + 1
        ref = B.atr[z]
        if np.isnan(ref):
            continue
        if intraday and B.sid[a] != B.sid[z]:
            continue
        if B.l[z] > B.h[a] and B.c[m] > B.o[m] and B.l[z] - B.h[a] >= p.fvg_min_atr * ref:
            out.append(Fvg(m, "bull", float(B.l[z]), float(B.h[a]), z))
        elif B.h[z] < B.l[a] and B.c[m] < B.o[m] and B.l[a] - B.h[z] >= p.fvg_min_atr * ref:
            out.append(Fvg(m, "bear", float(B.l[a]), float(B.h[z]), z))
    return out


def track_fvg(B: Bars, f: Fvg, p: EngineParams) -> None:
    cut, open_ = B.cutoff(f.known, p.zone_sessions)
    s = f.known + 1
    seg = slice(s, cut + 1)
    if f.side == "bull":
        viol = _first(B.c[seg] < f.ce, s)
        inv = _first(B.c[seg] < f.bottom, s)
    else:
        viol = _first(B.c[seg] > f.ce, s)
        inv = _first(B.c[seg] > f.top, s)
    f.inv = inv
    if viol is not None:
        f.end, f.state = viol, ("inverted" if inv == viol else "violated")
    else:
        f.end, f.state, f.alive = cut, ("open" if open_ else "expired"), open_


# ============================================================================ levels
def take_level(B: Bars, lv: Level) -> None:
    if lv.start > lv.cut:
        lv.end, lv.state = lv.cut, "resting" if lv.alive_at_cut else "expired"
        return
    seg = slice(lv.start, lv.cut + 1)
    if lv.side == "bsl":
        j = _first(B.h[seg] > lv.price, lv.start)
    else:
        j = _first(B.l[seg] < lv.price, lv.start)
    if j is None:
        lv.end = lv.cut
        lv.state = "resting" if lv.alive_at_cut else "expired"
        return
    lv.hit, lv.end = j, j
    back_inside = B.c[j] < lv.price if lv.side == "bsl" else B.c[j] > lv.price
    lv.state = "swept" if back_inside else "taken"


def equal_levels(B: Bars, rows: list, side: str, p: EngineParams) -> tuple[list[Level], set]:
    """Relative equal highs (lows): consecutive swings within tolerance, nothing beyond between."""
    out: list[Level] = []
    used: set = set()
    cur: Level | None = None
    for a, b in zip(rows, rows[1:], strict=False):
        ia, ib = int(a.idx), int(b.idx)
        ref = B.atr[min(ib + 1, B.n - 1)]
        if np.isnan(ref) or ib - ia > p.eq_max_bars:
            cur = None
            continue
        pa, pb = float(a.price), float(b.price)
        if side == "bsl":
            clean = B.h[ia + 1 : ib].max(initial=-np.inf) <= max(pa, pb)
            price = max(pa, pb)
        else:
            clean = B.l[ia + 1 : ib].min(initial=np.inf) >= min(pa, pb)
            price = min(pa, pb)
        if not (abs(pa - pb) <= p.eq_tol_atr * ref and clean):
            cur = None
            continue
        if cur is not None and cur.extra.get("last") == ia:  # a run of 3+ equal swings
            cur.price = max(cur.price, price) if side == "bsl" else min(cur.price, price)
            cur.start = ib + 2
            cur.extra["last"] = ib
            cur.extra["n"] += 1
        else:
            cur = Level(price, side, "EQH" if side == "bsl" else "EQL", ia, ib + 2, 0, False)
            cur.extra = {"last": ib, "n": 2}
            out.append(cur)
        used.update((ia, ib))
    for lv in out:
        lv.cut, lv.alive_at_cut = B.cutoff(lv.start - 1, p.zone_sessions)
    return out, used


# ========================================================================= structure
def structure(B: Bars, highs, lows, sweeps, fvgs, p: EngineParams) -> list[dict]:
    """BOS and MSS events in one pass over closed bars (TI definitions)."""
    hi = sorted(highs.itertuples(index=False), key=lambda r: int(r.known_at))
    lo = sorted(lows.itertuples(index=False), key=lambda r: int(r.known_at))
    bull_fvg = [f for f in fvgs if f.side == "bull"]
    bear_fvg = [f for f in fvgs if f.side == "bear"]
    ssl_sweeps = sorted((s for s in sweeps if s["side"] == "ssl"), key=lambda s: s["bar"])
    bsl_sweeps = sorted((s for s in sweeps if s["side"] == "bsl"), key=lambda s: s["bar"])
    hp = lp = 0
    sh = sl = None
    trend = 0
    events: list[dict] = []
    for t in range(B.n):
        while hp < len(hi) and int(hi[hp].known_at) <= t:
            sh = (int(hi[hp].idx), float(hi[hp].price))
            hp += 1
        while lp < len(lo) and int(lo[lp].known_at) <= t:
            sl = (int(lo[lp].idx), float(lo[lp].price))
            lp += 1
        for up in (True, False):
            sw = sh if up else sl
            if sw is None:
                continue
            k, px = sw
            broke = B.c[t] > px if up else B.c[t] < px
            if not broke:
                continue
            kind = None
            info: dict = {}
            if trend == (1 if up else -1):
                kind = "BOS"
            else:
                info = _mss(
                    B, k, t, up, ssl_sweeps if up else bsl_sweeps, bull_fvg if up else bear_fvg, p
                )
                if info:
                    kind = "MSS"
            trend = 1 if up else -1
            if kind:
                leg = _leg(B, k, t, up, bull_fvg if up else bear_fvg)
                events.append(
                    {
                        "kind": kind,
                        "side": "bull" if up else "bear",
                        "swing": k,
                        "price": px,
                        "bar": t,
                        **leg,
                        **info,
                    }
                )
                events[-1]["known"] = max(leg["known"], info.get("mss_known", t))
            if up:
                sh = None
            else:
                sl = None
    return events


def _leg(B: Bars, k: int, t: int, up: bool, fvgs: list[Fvg]) -> dict:
    """Origin of the move that broke swing ``k`` at bar ``t`` and the FVG it left (if any)."""
    seg = B.l[k : t + 1] if up else B.h[k : t + 1]
    s = k + int(np.argmin(seg) if up else np.argmax(seg))
    fv = [f for f in fvgs if s < f.mid <= t]
    known = max([t] + ([fv[0].known] if fv else []))
    return {"origin": s, "leg_fvg": fv[0] if fv else None, "known": known}


def _mss(B: Bars, k: int, t: int, up: bool, sweeps: list[dict], fvgs: list[Fvg], p) -> dict:
    if t - k > p.mss_lookback:
        return {}
    cand = [s for s in sweeps if k < s["bar"] < t and t - s["bar"] <= p.mss_sweep_window]
    if not cand:
        return {}
    sw = cand[-1]
    fv = [f for f in fvgs if sw["bar"] <= f.mid <= t]
    if not fv:
        return {}
    j = sw["bar"]
    extreme = float(B.l[j : t + 1].min() if up else B.h[j : t + 1].max())
    return {"sweep": sw, "fvg": fv[0], "extreme": extreme, "mss_known": max(t, fv[0].known)}


# ================================================================== order blocks etc.
def order_blocks(B: Bars, events: list[dict], p: EngineParams) -> list[dict]:
    out = []
    for ev in events:
        if ev.get("leg_fvg") is None:
            continue
        up = ev["side"] == "bull"
        s, k, t = ev["origin"], ev["swing"], ev["bar"]
        cand = [
            j
            for j in range(max(k, s - 2), min(s + 2, t - 1) + 1)
            if (B.c[j] < B.o[j] if up else B.c[j] > B.o[j])
        ]
        if not cand:
            continue
        j = min(cand, key=lambda x: (B.l[x], -x)) if up else max(cand, key=lambda x: (B.h[x], x))
        mt = (B.o[j] + B.c[j]) / 2
        known = ev["known"]
        cut, open_ = B.cutoff(known, p.zone_sessions)
        seg = slice(known + 1, cut + 1)
        bad = _first(B.c[seg] < mt if up else B.c[seg] > mt, known + 1)
        out.append(
            _zone(
                j,
                known,
                bad,
                cut,
                open_,
                float(B.h[j]),
                float(B.l[j]),
                mt,
                "bull" if up else "bear",
                "ob",
                "+OB" if up else "-OB",
                "compromised",
            )
        )
    return out


def _zone(origin, known, bad, cut, open_, top, bottom, mid, side, layer, label, bad_state):
    if bad is not None:
        end, state, alive = bad, bad_state, False
    else:
        end, state, alive = cut, ("open" if open_ else "expired"), open_
    return {
        "origin": origin,
        "known": known,
        "end": end,
        "top": top,
        "bottom": bottom,
        "mid": mid,
        "side": side,
        "layer": layer,
        "label": label,
        "state": state,
        "alive": alive,
    }


def breakers(B: Bars, highs, lows, fvgs: list[Fvg], p: EngineParams) -> list[dict]:
    """TI breaker / mitigation blocks; the breaking move must leave an FVG (failed OB)."""
    out = []
    for up in (True, False):
        piv = list((lows if up else highs).itertuples(index=False))
        opp = list((highs if up else lows).itertuples(index=False))
        for a, b in zip(piv, piv[1:], strict=False):
            i1, i2 = int(a.idx), int(b.idx)
            mids = [r for r in opp if i1 < int(r.idx) < i2]
            if not mids:
                continue
            m = max(mids, key=lambda r: r.price) if up else min(mids, key=lambda r: r.price)
            im, pm = int(m.idx), float(m.price)
            if up:
                between = B.c[im + 1 : i2 + 2]
                if between.size and between.max() > pm:
                    continue
                swept = B.l[i2] < B.l[i1]
            else:
                between = B.c[im + 1 : i2 + 2]
                if between.size and between.min() < pm:
                    continue
                swept = B.h[i2] > B.h[i1]
            s = i2 + 2
            stop = min(i2 + p.block_max_bars, B.n - 1)
            if s > stop:
                continue
            j = _first(B.c[s : stop + 1] > pm if up else B.c[s : stop + 1] < pm, s)
            if j is None:
                continue
            want = "bull" if up else "bear"
            leg = [f for f in fvgs if f.side == want and i2 < f.mid <= j]
            if not leg:
                continue
            known = max(j, leg[0].known)  # the FVG may complete one bar after the break
            cand = [
                x
                for x in range(im, min(im + 3, i2))
                if (B.c[x] < B.o[x] if up else B.c[x] > B.o[x])
            ]
            if not cand:
                continue
            x = cand[0]
            top, bottom = float(B.h[x]), float(B.l[x])
            cut, open_ = B.cutoff(known, p.zone_sessions)
            seg = slice(known + 1, cut + 1)
            bad = _first(B.c[seg] < bottom if up else B.c[seg] > top, known + 1)
            name = ("+BB" if up else "-BB") if swept else ("+MB" if up else "-MB")
            z = _zone(
                x,
                known,
                bad,
                cut,
                open_,
                top,
                bottom,
                (top + bottom) / 2,
                "bull" if up else "bear",
                "breaker",
                name,
                "failed",
            )
            z["kind"] = "breaker" if swept else "mitigation"
            out.append(z)
    return out


def rejection_blocks(B: Bars, highs, lows, major: set, p: EngineParams) -> list[dict]:
    """TI rejection blocks at major swings with a wick >= 50% of range and >= 1 x ATR."""
    out = []
    for up, rows in ((False, highs), (True, lows)):
        for r in rows.itertuples(index=False):
            i = int(r.idx)
            if (i, up) not in major or np.isnan(B.atr[i]):
                continue
            rng = B.h[i] - B.l[i]
            if rng <= 0:
                continue
            if up:
                wick, top, bottom = min(B.o[i], B.c[i]) - B.l[i], min(B.o[i], B.c[i]), B.l[i]
            else:
                wick, top, bottom = B.h[i] - max(B.o[i], B.c[i]), B.h[i], max(B.o[i], B.c[i])
            if wick < p.rb_min_wick * rng or wick < p.rb_min_wick_atr * B.atr[i]:
                continue
            known = min(i + p.major_n, B.n - 1)  # major status needs 3 bars each side
            cut, open_ = B.cutoff(known, p.zone_sessions)
            seg = slice(known + 1, cut + 1)
            bad = _first(B.c[seg] < bottom if up else B.c[seg] > top, known + 1)
            out.append(
                _zone(
                    i,
                    known,
                    bad,
                    cut,
                    open_,
                    float(top),
                    float(bottom),
                    float((top + bottom) / 2),
                    "bull" if up else "bear",
                    "rejection",
                    "+RB" if up else "-RB",
                    "failed",
                )
            )
    return out


def bprs(B: Bars, fvgs: list[Fvg], p: EngineParams) -> list[dict]:
    out = []
    for i, f in enumerate(fvgs):
        for g in fvgs[i + 1 :]:
            if g.mid - f.mid > p.bpr_max_bars:
                break
            if g.side == f.side:
                continue
            lo, hi = max(f.bottom, g.bottom), min(f.top, g.top)
            if hi <= lo:
                continue
            up = g.side == "bull"
            known = max(f.known, g.known)
            cut, open_ = B.cutoff(known, p.zone_sessions)
            seg = slice(known + 1, cut + 1)
            bad = _first(B.c[seg] < lo if up else B.c[seg] > hi, known + 1)
            out.append(
                _zone(
                    f.mid - 1,
                    known,
                    bad,
                    cut,
                    open_,
                    hi,
                    lo,
                    (hi + lo) / 2,
                    "bull" if up else "bear",
                    "bpr",
                    "BPR ▲" if up else "BPR ▼",
                    "failed",
                )
            )
    return out


def volume_imbalances(B: Bars, p: EngineParams) -> list[dict]:
    out = []
    for j in range(1, B.n):
        if B.sid[j] != B.sid[j - 1] or np.isnan(B.atr[j]):
            continue
        b1, t1 = min(B.o[j - 1], B.c[j - 1]), max(B.o[j - 1], B.c[j - 1])
        b2, t2 = min(B.o[j], B.c[j]), max(B.o[j], B.c[j])
        up = B.c[j] > B.o[j] and b2 > t1
        dn = B.c[j] < B.o[j] and t2 < b1
        if not (up or dn):
            continue
        top, bottom = (b2, t1) if up else (b1, t2)
        if top - bottom < p.vi_min_atr * B.atr[j]:
            continue
        cut, open_ = B.cutoff(j, p.zone_sessions)
        seg = slice(j + 1, cut + 1)
        bad = _first(B.c[seg] < bottom if up else B.c[seg] > top, j + 1)
        out.append(
            _zone(
                j - 1,
                j,
                bad,
                cut,
                open_,
                float(top),
                float(bottom),
                float((top + bottom) / 2),
                "bull" if up else "bear",
                "vi",
                "VI",
                "failed",
            )
        )
    return out


# ============================================================================ build
def liquidity_inputs(df, B, p, intraday_tf=True):
    """Build identical input levels for the chart and closed-candle scanner."""
    points = []
    T = B.T
    highs = ict.find_fractal_highs(df, 1)
    lows = ict.find_fractal_lows(df, 1)
    major = {(int(i), False) for i in ict.find_fractal_highs(df, p.major_n)["idx"]}
    major |= {(int(i), True) for i in ict.find_fractal_lows(df, p.major_n)["idx"]}
    levels: list[Level] = []
    eqh, used_h = equal_levels(B, list(highs.itertuples(index=False)), "bsl", p)
    eql, used_l = equal_levels(B, list(lows.itertuples(index=False)), "ssl", p)
    levels += eqh + eql
    for rows, side in ((highs, "bsl"), (lows, "ssl")):
        for r in rows.itertuples(index=False):
            i = int(r.idx)
            points.append(
                {
                    "t": T(i),
                    "price": float(r.price),
                    "layer": "liquidity",
                    "side": "high" if side == "bsl" else "low",
                }
            )
            if i in (used_h if side == "bsl" else used_l):
                continue
            cut, open_ = B.cutoff(int(r.known_at), p.zone_sessions)
            lv = Level(float(r.price), side, "swing", i, int(r.known_at) + 1, cut, open_)
            lv.extra["major"] = (i, side == "ssl") in major
            levels.append(lv)
    for s in range(1, B.n_sess):  # previous session high / low, live through this session
        a, b = B.first[s - 1], B.last[s - 1]
        open_ = s == B.n_sess - 1
        for side, price, kind in (
            ("bsl", B.h[a : b + 1].max(), "PDH"),
            ("ssl", B.l[a : b + 1].min(), "PDL"),
        ):
            levels.append(Level(float(price), side, kind, B.first[s], B.first[s], B.last[s], open_))
    or_info: dict[int, tuple[float, float, int, int]] = {}
    if intraday_tf:
        or_min = p.or_end.hour * 60 + p.or_end.minute
        for s in range(B.n_sess):
            idx = [i for i in range(B.first[s], B.last[s] + 1) if B.tod[i] < or_min]
            if not idx or idx[-1] >= B.last[s]:
                continue
            hi_, lo_, k = float(B.h[idx].max()), float(B.l[idx].min()), idx[-1]
            or_info[s] = (hi_, lo_, idx[0], k)
            open_ = s == B.n_sess - 1
            levels.append(Level(hi_, "bsl", "ORH", idx[0], k + 1, B.last[s], open_))
            levels.append(Level(lo_, "ssl", "ORL", idx[0], k + 1, B.last[s], open_))
    sweeps: list[dict] = []
    for lv in levels:
        take_level(B, lv)
        if lv.state == "swept":
            sweeps.append({"bar": lv.hit, "side": lv.side, "kind": lv.kind, "price": lv.price})
    return highs, lows, major, levels, or_info, sweeps, points


def build(df: pd.DataFrame, htf_rule: str, tf: str, p: EngineParams = DEFAULT) -> dict:
    """All overlays for a CLOSED-bar frame (naive IST index, session-anchored bars)."""
    empty = {
        k: []
        for k in (
            "markers",
            "boxes",
            "lines",
            "points",
            "bands",
            "breaks",
            "vlines",
            "models",
            "setups",
            "ep3",
            "ep3b",
        )
    }
    empty.update(disp={}, counts={})
    if len(df) < 5:
        return empty
    intraday_tf = tf in ("1m", "2m", "3m", "5m", "15m")
    B = Bars(df, p)
    T = B.T
    markers, boxes, lines, points, bands, setups = [], [], [], [], [], []
    vlines: list[dict] = []
    ep3: list[dict] = []
    ep3b: list[dict] = []
    counts: dict[str, int] = {}

    def count(layer: str, k: int = 1) -> None:
        counts[layer] = counts.get(layer, 0) + k

    def box(z: dict, ce: float | None = None, **extra) -> None:
        boxes.append(
            {
                "t1": T(z["origin"]),
                "t2": T(z["end"]),
                "top": z["top"],
                "bottom": z["bottom"],
                "ce": ce,
                "layer": z["layer"],
                "side": z["side"],
                "state": z["state"],
                "label": z["label"],
                "extend": z["alive"],
                **extra,
            }
        )
        count(z["layer"])

    # --- sessions, killzones -----------------------------------------------------------
    breaks = [T(B.first[s]) for s in range(1, B.n_sess)]
    if intraday_tf:
        for s in range(B.n_sess):
            for (a, b), kind, label in (
                (p.kz_morning, "morning", "Morning KZ"),
                (p.kz_midday, "midday", "Mid-day chop"),
                (p.kz_afternoon, "afternoon", "Afternoon KZ"),
            ):
                ta, tb = B.at(a.hour * 60 + a.minute, s), B.at(b.hour * 60 + b.minute, s)
                if ta > B.times[B.last[s]] or tb <= B.times[B.first[s]]:
                    continue
                bands.append(
                    {
                        "t1": ta,
                        "t2": min(tb, B.times[B.last[s]] + 60),
                        "layer": "killzones",
                        "kind": kind,
                        "label": label,
                    }
                )
        count("killzones", len(bands))
        # FnO Times: vertical lines at 09:45 / 12:45 / 14:30 and a box over 12:59-13:15 (IST)
        for s in range(B.n_sess):
            lo, hi = B.times[B.first[s]], B.times[B.last[s]]
            for (hh, mm), kind in (((9, 45), "open"), ((12, 45), "mid"), ((14, 30), "close")):
                t = B.at(hh * 60 + mm, s)
                if lo <= t <= hi:
                    vlines.append(
                        {"t": t, "kind": kind, "label": f"{hh:02d}:{mm:02d}", "layer": "fno"}
                    )
            t1, t2 = B.at(12 * 60 + 59, s), B.at(13 * 60 + 15, s)
            sel = [i for i in range(B.first[s], B.last[s] + 1) if t1 <= B.times[i] < t2]
            if sel:
                top, bot = float(B.h[sel].max()), float(B.l[sel].min())
                boxes.append(
                    {
                        # snapped to candles: first bar starting in the window .. end of the last
                        "t1": B.times[sel[0]],
                        "t2": B.times[min(sel[-1] + 1, B.n - 1)],
                        "top": top,
                        "bottom": bot,
                        "ce": (top + bot) / 2,
                        "layer": "fno",
                        "side": "bull",
                        "state": "active",
                        "label": "FnO Times",
                        "extend": False,
                    }
                )
        count("fno", len(vlines))

    # --- swings, liquidity, sweeps ------------------------------------------------------
    highs, lows, major, levels, or_info, sweeps, points = liquidity_inputs(df, B, p, intraday_tf)
    for lv in levels:
        layer = "levels" if lv.kind in ("PDH", "PDL", "ORH", "ORL") else "liquidity"
        label = {"swing": "BSL" if lv.side == "bsl" else "SSL"}.get(lv.kind, lv.kind)
        lines.append(
            {
                "t1": T(lv.origin),
                "t2": T(lv.end),
                "price": lv.price,
                "layer": layer,
                "kind": lv.kind,
                "side": "bear" if lv.side == "bsl" else "bull",
                "state": lv.state,
                "label": label,
                "extend": lv.state == "resting" and lv.alive_at_cut,
                "major": bool(lv.extra.get("major", lv.kind != "swing")),
            }
        )
        count(layer)
        # a swing is "major" only once its 3 right-hand bars closed: no marker before that
        major_known = (
            bool(lv.extra.get("major")) and lv.hit is not None and lv.hit >= lv.origin + p.major_n
        )
        if lv.state == "swept" and (lv.kind != "swing" or major_known):
            up = lv.side == "ssl"
            markers.append(
                {
                    "time": T(lv.hit),
                    "layer": "sweeps",
                    "position": "belowBar" if up else "aboveBar",
                    "shape": "arrowUp" if up else "arrowDown",
                    "side": "bull" if up else "bear",
                    "text": "" if lv.kind == "swing" else f"{label} sweep",
                }
            )
            count("sweeps")

    # --- FVGs, iFVGs, displacement, BPR, VI ---------------------------------------------
    fvgs = find_fvgs(B, p, intraday=tf in ("1m", "2m", "3m", "5m", "15m", "1h"))
    for f in fvgs:
        track_fvg(B, f, p)
    first_fvg: dict[int, Fvg] = {}
    fp_min = p.fp_end.hour * 60 + p.fp_end.minute
    for f in fvgs:
        s = int(B.sid[f.mid])
        if intraday_tf and s not in first_fvg and B.tod[f.mid] < fp_min:
            first_fvg[s] = f
    for f in fvgs:
        bull = f.side == "bull"
        fp = first_fvg.get(int(B.sid[f.mid])) is f
        boxes.append(
            {
                "t1": T(f.mid - 1),
                "t2": T(f.end),
                "top": f.top,
                "bottom": f.bottom,
                "ce": f.ce,
                "layer": "fvg",
                "side": f.side,
                "state": f.state,
                "label": ("1st FVG " if fp else "") + ("BISI" if bull else "SIBI"),
                "extend": f.alive,
                "first": fp,
            }
        )
        count("fvg")
        if f.inv is not None:
            v = f.inv
            cut, open_ = B.cutoff(v, p.zone_sessions)
            seg = slice(v + 1, cut + 1)
            done = _first(B.c[seg] > f.top if bull else B.c[seg] < f.bottom, v + 1)
            strong = bool(B.disp_bear[v] if bull else B.disp_bull[v])
            boxes.append(
                {
                    "t1": T(v),
                    "t2": T(done if done is not None else cut),
                    "top": f.top,
                    "bottom": f.bottom,
                    "ce": f.ce,
                    "layer": "ifvg",
                    "side": "bear" if bull else "bull",
                    "state": "spent" if done is not None else ("open" if open_ else "expired"),
                    "label": "iFVG ▼" if bull else "iFVG ▲",
                    "strong": strong,
                    "extend": done is None and open_,
                }
            )
            count("ifvg")
    for s, f in first_fvg.items():  # 1st presented FVG reflections (TI model 2)
        end = B.last[s]
        h = f.size
        for k in p.reflections:
            px = f.top + k * h if f.side == "bull" else f.bottom - k * h
            lines.append(
                {
                    "t1": T(f.known),
                    "t2": T(end),
                    "price": float(px),
                    "layer": "fpfvg",
                    "kind": "reflection",
                    "side": f.side,
                    "state": "projection",
                    "label": f"{k:g}x reflection",
                    "extend": s == B.n_sess - 1,
                }
            )
        count("fpfvg")
    disp = {}
    for i in np.flatnonzero(B.disp_bull | B.disp_bear):
        disp[str(T(i))] = "bull" if B.disp_bull[i] else "bear"
    counts["disp"] = len(disp)
    for z in bprs(B, fvgs, p):
        box(z, ce=z["mid"])
    for z in volume_imbalances(B, p):
        box(z)

    # --- structure: BOS / MSS, order blocks, breakers, rejection blocks -----------------
    events = structure(B, highs, lows, sweeps, fvgs, p)
    for ev in events:
        up = ev["side"] == "bull"
        layer = "mss" if ev["kind"] == "MSS" else "bos"
        lines.append(
            {
                "t1": T(ev["swing"]),
                "t2": T(ev["bar"]),
                "price": ev["price"],
                "layer": layer,
                "kind": ev["kind"],
                "side": ev["side"],
                "state": "confirmed",
                "label": f"{ev['kind']} {'▲' if up else '▼'}",
                "extend": False,
            }
        )
        count(layer)
    for z in order_blocks(B, events, p):
        box(z, ce=z["mid"])
    for z in breakers(B, highs, lows, fvgs, p):
        box(z, ce=z["mid"], kind=z["kind"])
    for z in rejection_blocks(B, highs, lows, major, p):
        box(z)

    # --- opening range gap / NWOG (TI model 3) ----------------------------------------
    for s in range(1, B.n_sess):
        prev_c, op = float(B.c[B.last[s - 1]]), float(B.o[B.first[s]])
        if op == prev_c:
            continue
        week = B.days[s].isocalendar()[1] != B.days[s - 1].isocalendar()[1]
        hi_, lo_ = max(prev_c, op), min(prev_c, op)
        boxes.append(
            {
                "t1": T(B.first[s]),
                "t2": T(B.last[s]),
                "top": hi_,
                "bottom": lo_,
                "ce": (hi_ + lo_) / 2,
                "layer": "org",
                "side": "bull" if op > prev_c else "bear",
                "state": "open",
                "label": ("NWOG" if week else "ORG") + f" CE {(hi_ + lo_) / 2:.1f}",
                "extend": s == B.n_sess - 1,
            }
        )
        count("org")

    # --- CPR and previous week's high / low (EXTENSION: display levels) ----------------
    # CPR from the previous session: pivot (H+L+C)/3, BC (H+L)/2, TC = 2*pivot - BC.
    for s in range(1, B.n_sess):
        a_, z_ = B.first[s - 1], B.last[s - 1]
        ph, pl, pc = float(B.h[a_ : z_ + 1].max()), float(B.l[a_ : z_ + 1].min()), float(B.c[z_])
        pivot = (ph + pl + pc) / 3
        bc = (ph + pl) / 2
        tc = 2 * pivot - bc
        top_, bot_ = max(tc, bc), min(tc, bc)
        boxes.append(
            {
                "t1": T(B.first[s]),
                "t2": T(B.last[s]),
                "top": top_,
                "bottom": bot_,
                "ce": pivot,
                "layer": "cpr",
                "side": "bull" if pc >= pivot else "bear",
                "state": "open",
                "label": f"CPR {abs(tc - bc) / pivot * 100:.2f}% · P {pivot:.1f}",
                "extend": s == B.n_sess - 1,
            }
        )
        count("cpr")
    week_key = [d.isocalendar()[:2] for d in B.days]
    weeks = list(dict.fromkeys(week_key))
    for w in range(1, len(weeks)):
        prev_s = [s for s in range(B.n_sess) if week_key[s] == weeks[w - 1]]
        cur_s = [s for s in range(B.n_sess) if week_key[s] == weeks[w]]
        a_, z_ = B.first[prev_s[0]], B.last[prev_s[-1]]
        t1_, t2_ = B.first[cur_s[0]], B.last[cur_s[-1]]
        for kind, price in (
            ("PWH", float(B.h[a_ : z_ + 1].max())),
            ("PWL", float(B.l[a_ : z_ + 1].min())),
        ):
            lines.append(
                {
                    "t1": T(t1_),
                    "t2": T(t2_),
                    "price": price,
                    "layer": "cpr",
                    "kind": kind,
                    "side": "bear" if kind == "PWH" else "bull",
                    "state": "resting",
                    "label": kind,
                    "extend": cur_s[-1] == B.n_sess - 1,
                }
            )
            count("cpr")

    # --- support / resistance zones (EXTENSION: display) -------------------------------
    # Swing prices within half an ATR of each other cluster into a zone (never wider than one
    # ATR); kept with 2+ touches, scored by touches and recency, nearest 6 within 6 ATR shown.
    boxes.extend(sr_zones(B, highs, lows))
    count("zones", sum(1 for b in boxes if b["layer"] == "zones"))

    # --- premium / discount: latest HTF dealing range ----------------------------------
    htf_full = ict.resample_htf(df, htf_rule, ict.NSE)
    htf = htf_full[htf_full["complete"]]
    if len(htf) >= 3:
        hh = ict.find_fractal_highs(htf, 1)
        hl = ict.find_fractal_lows(htf, 1)
        if len(hh) and len(hl):
            fp_ = htf["first_pos"].to_numpy()
            ih, il = int(fp_[int(hh.iloc[-1].idx)]), int(fp_[int(hl.iloc[-1].idx)])
            top = max(float(hh.iloc[-1].price), float(B.h[ih:].max()))
            bot = min(float(hl.iloc[-1].price), float(B.l[il:].min()))
            eq = (top + bot) / 2
            t1 = T(min(ih, il))
            boxes.append(
                {
                    "t1": t1,
                    "t2": T(B.n - 1),
                    "top": top,
                    "bottom": eq,
                    "ce": None,
                    "layer": "pd",
                    "side": "bear",
                    "state": "open",
                    "label": "Premium",
                    "extend": True,
                }
            )
            boxes.append(
                {
                    "t1": t1,
                    "t2": T(B.n - 1),
                    "top": eq,
                    "bottom": bot,
                    "ce": None,
                    "layer": "pd",
                    "side": "bull",
                    "state": "open",
                    "label": "Discount",
                    "extend": True,
                }
            )
            lines.append(
                {
                    "t1": t1,
                    "t2": T(B.n - 1),
                    "price": eq,
                    "layer": "pd",
                    "kind": "eq",
                    "side": "neutral",
                    "state": "open",
                    "label": "EQ 50%",
                    "extend": True,
                }
            )
            count("pd")
        _htf_levels(B, df, htf, htf_rule, p, boxes, lines, count)

    # --- Obsidian setups (TI strategy 1) ------------------------------------------------
    if intraday_tf:
        pdh = {lv.origin: lv.price for lv in levels if lv.kind == "PDH"}
        pdl = {lv.origin: lv.price for lv in levels if lv.kind == "PDL"}
        setups = obsidian_setups(B, sweeps, highs, lows, fvgs, pdh, pdl, p)
        count("obsidian", len(setups))
        for st in setups:
            up = st["side"] == "bull"
            markers.append(
                {
                    "time": st["time"],
                    "layer": "obsidian",
                    "position": "belowBar" if up else "aboveBar",
                    "shape": "arrowUp" if up else "arrowDown",
                    "side": st["side"],
                    "text": f"Obsidian {'▲' if up else '▼'}",
                }
            )
            for key, label in (
                ("entry", "entry (FVG CE)"),
                ("stop", "stop"),
                ("tp1", "TP1 2R"),
                ("tp2", "TP2 PD" + ("H" if up else "L")),
            ):
                if st.get(key) is None:
                    continue
                lines.append(
                    {
                        "t1": st["time"],
                        "t2": st["end_time"],
                        "price": st[key],
                        "layer": "obsidian",
                        "kind": key,
                        "side": st["side"],
                        "state": st["status"],
                        "label": f"Obsidian {label}",
                        "extend": st["alive"],
                    }
                )

    # --- Ep3 MSS and its FVG setup (ICT 2022 Mentorship episode 3; optional layers) ------
    if intraday_tf:
        events3, ep3 = ep3_setups(B, levels, highs, lows, pdh, pdl, p)
        for ev in events3:
            up = ev["side"] == "bull"
            lines.append(
                {
                    "t1": T(ev["swing"]),
                    "t2": T(ev["bar"]),
                    "price": ev["price"],
                    "layer": "mss_ep3",
                    "kind": "MSS",
                    "side": ev["side"],
                    "state": "confirmed",
                    "label": f"MSS Ep3 {'▲' if up else '▼'} ({ev['raided']} raid)",
                    "extend": False,
                }
            )
        count("mss_ep3", len(events3))
        _, ep3b = ep3_setups(B, levels, highs, lows, pdh, pdl, replace(p, **EP3_BETA))
        for st in ep3b:
            st["model"] = "Ep3 MSS β"
        for layer, name, found in (("ep3", "Ep3", ep3), ("ep3b", "Ep3 β", ep3b)):
            count(layer, len(found))
            for st in found:
                up = st["side"] == "bull"
                markers.append(
                    {
                        "time": st["time"],
                        "layer": layer,
                        "position": "belowBar" if up else "aboveBar",
                        "shape": "arrowUp" if up else "arrowDown",
                        "side": st["side"],
                        "text": f"{name} {'▲' if up else '▼'}",
                    }
                )
                for key, label in (
                    ("entry", f"entry ({st['entry_basis']})"),
                    ("tp1", "TP1"),
                    ("tp2", "TP2"),
                ):
                    if st.get(key) is None:
                        continue
                    lines.append(
                        {
                            "t1": st["time"],
                            "t2": st["end_time"],
                            "price": st[key],
                            "layer": layer,
                            "kind": key,
                            "side": st["side"],
                            "state": st["status"],
                            "label": f"{name} {label}",
                            "extend": st["alive"],
                        }
                    )

    # --- Power of 3 on the opening range (TI: 09:15-09:30 accumulation) -----------------
    for s, (hi_, lo_, a, k) in or_info.items():
        boxes.append(
            {
                "t1": T(a),
                "t2": T(k),
                "top": hi_,
                "bottom": lo_,
                "ce": None,
                "layer": "po3",
                "side": "neutral",
                "state": "accumulation",
                "label": "PO3 accumulation (opening range)",
                "extend": False,
            }
        )
        count("po3")
        for j in range(k + 1, B.last[s] + 1):
            if B.l[j] < lo_ or B.h[j] > hi_:
                bull = B.l[j] < lo_
                markers.append(
                    {
                        "time": T(j),
                        "layer": "po3",
                        "side": "bull" if bull else "bear",
                        "position": "belowBar" if bull else "aboveBar",
                        "shape": "circle",
                        "text": "PO3 manipulation (Judas)",
                    }
                )
                back = _first(
                    B.c[j + 1 : B.last[s] + 1] > lo_ if bull else B.c[j + 1 : B.last[s] + 1] < hi_,
                    j + 1,
                )
                if back is not None:
                    markers.append(
                        {
                            "time": T(back),
                            "layer": "po3",
                            "side": "bull" if bull else "bear",
                            "position": "belowBar" if bull else "aboveBar",
                            "shape": "arrowUp" if bull else "arrowDown",
                            "text": "PO3 distribution " + ("▲" if bull else "▼"),
                        }
                    )
                break

    markers.sort(key=lambda m: m["time"])
    return {
        "markers": markers,
        "boxes": boxes,
        "lines": lines,
        "points": points,
        "bands": bands,
        "breaks": breaks,
        "vlines": vlines,
        "models": [],
        "setups": setups,
        "ep3": ep3,
        "ep3b": ep3b,
        "disp": disp,
        "counts": counts,
    }


def _htf_levels(B, df, htf, rule, p, boxes, lines, count) -> None:
    """HTF swings (ERL) and HTF FVGs from closed HTF bars, mapped to LTF positions."""
    first_pos = htf["first_pos"].to_numpy()
    last_pos = htf["last_pos"].to_numpy()
    for side, table in (
        ("low", ict.find_fractal_lows(htf, 1)),
        ("high", ict.find_fractal_highs(htf, 1)),
    ):
        for r in table.itertuples(index=False):
            known = int(last_pos[int(r.known_at)])
            cut, open_ = B.cutoff(known, p.zone_sessions)
            s = known + 1
            seg = slice(s, cut + 1)
            tap = _first(B.l[seg] <= r.price if side == "low" else B.h[seg] >= r.price, s)
            lines.append(
                {
                    "t1": B.T(first_pos[int(r.idx)]),
                    "t2": B.T(tap if tap is not None else cut),
                    "price": float(r.price),
                    "layer": "htf",
                    "kind": "erl",
                    "side": "bull" if side == "low" else "bear",
                    "state": "tapped" if tap is not None else ("resting" if open_ else "expired"),
                    "label": f"HTF {rule} {side} (ERL)",
                    "extend": tap is None and open_,
                }
            )
            count("htf")
    hb = Bars(htf[["open", "high", "low", "close"]], p)
    for f in find_fvgs(hb, p, intraday=False):
        known = int(last_pos[f.known])
        cut, open_ = B.cutoff(known, p.zone_sessions)
        s = known + 1
        seg = slice(s, cut + 1)
        bad = _first(B.c[seg] < f.ce if f.side == "bull" else B.c[seg] > f.ce, s)
        boxes.append(
            {
                "t1": B.T(first_pos[f.mid - 1]),
                "t2": B.T(bad if bad is not None else cut),
                "top": f.top,
                "bottom": f.bottom,
                "ce": f.ce,
                "layer": "htf",
                "side": f.side,
                "state": "violated" if bad is not None else ("open" if open_ else "expired"),
                "label": f"HTF {rule} {'BISI' if f.side == 'bull' else 'SIBI'}",
                "extend": bad is None and open_,
            }
        )
        count("htf")


def obsidian_setups(B: Bars, sweeps, highs, lows, fvgs: list[Fvg], pdh, pdl, p) -> list[dict]:
    """TI strategy 1 (Obsidian), bullish and bearish.

    Morning-killzone sweep of PDL / opening-range low / EQL (bearish: PDH / ORH / EQH) with a
    close back inside; within ``mss_sweep_window`` bars a displacement candle (body >= 1.5 x ATR,
    wicks <= 30%) and a close beyond the internal swing formed before the sweep (MSS), leaving an
    FVG. Entry at the FVG CE, stop at the sweep extreme, TP1 = 2R, TP2 = PDH (PDL) when further.
    Invalidated by a close beyond the sweep extreme before the fill.
    """
    a_min = p.kz_morning[0].hour * 60 + p.kz_morning[0].minute
    b_min = p.kz_morning[1].hour * 60 + p.kz_morning[1].minute
    out: list[dict] = []
    seen: set = set()
    for sw in sorted(sweeps, key=lambda x: x["bar"]):
        up = sw["side"] == "ssl"
        if sw["kind"] not in (("PDL", "ORL", "EQL") if up else ("PDH", "ORH", "EQH")):
            continue
        j = int(sw["bar"])
        if not (a_min <= B.tod[j] < b_min):
            continue
        s = int(B.sid[j])
        rows = highs if up else lows
        prior = rows[(rows["idx"] < j) & (rows["known_at"] <= j)]
        if prior.empty:
            continue
        lvl = float(prior.iloc[-1].price)
        last = min(j + p.mss_sweep_window, B.last[s])
        seg = B.c[j + 1 : last + 1]
        brk = _first(seg > lvl if up else seg < lvl, j + 1)
        if brk is None or (brk, up) in seen:
            continue
        rng = slice(j + 1, brk + 1)
        disp = (B.disp_bull if up else B.disp_bear)[rng] & (
            B.wick_ratio[rng] <= p.obsidian_max_wick
        )
        if not disp.any():
            continue
        want = "bull" if up else "bear"
        fv = [f for f in fvgs if f.side == want and j < f.mid <= brk + 1]
        if not fv:
            continue
        d_bars = set((np.flatnonzero(disp) + j + 1).tolist())
        f = next((x for x in fv if x.mid in d_bars), fv[0])
        seen.add((brk, up))
        extreme = float(B.l[j : brk + 1].min() if up else B.h[j : brk + 1].max())
        entry, stop = f.ce, extreme
        risk = entry - stop if up else stop - entry
        if risk <= 0:
            continue
        tp1 = entry + 2 * risk if up else entry - 2 * risk
        tp2 = (pdh if up else pdl).get(B.first[s])
        if tp2 is not None and (tp2 <= tp1 if up else tp2 >= tp1):
            tp2 = None
        known = max(brk, f.known)
        end = B.last[s]
        status, end_at, filled = "pending", end, None
        for k in range(known + 1, end + 1):
            if filled is None:
                if (B.c[k] < extreme) if up else (B.c[k] > extreme):
                    status, end_at = "invalidated", k
                    break
                if (B.h[k] >= tp1) if up else (B.l[k] <= tp1):
                    status, end_at = "missed (target before fill)", k
                    break
                if (B.l[k] <= entry) if up else (B.h[k] >= entry):
                    filled = k
            if filled is not None:
                if (B.l[k] <= stop) if up else (B.h[k] >= stop):
                    status, end_at = "stopped", k
                    break
                if (B.h[k] >= tp1) if up else (B.l[k] <= tp1):
                    status, end_at = "TP1 hit", k
                    break
                status = "filled"
        out.append(
            {
                "model": "Obsidian",
                "side": want,
                "time": B.T(known),
                "sweep_time": B.T(j),
                "swept": sw["kind"],
                "entry": round(entry, 2),
                "stop": round(stop, 2),
                "tp1": round(tp1, 2),
                "tp2": round(tp2, 2) if tp2 is not None else None,
                "fill_time": B.T(filled) if filled is not None else None,
                "status": status,
                "end_time": B.T(end_at),
                "alive": status in ("pending", "filled") and s == B.n_sess - 1,
                "rr": 2.0,
            }
        )
    return out


# EXPERIMENTAL / BETA: every option above switched on. Not approved; see the Ep3 research report.
EP3_BETA = {
    "ep3_pd_filter": True,
    "ep3_target_beyond_eq": True,
    "ep3_fvg_targets": True,
    "ep3_t_from": 9 * 60 + 30,
    "ep3_t_to": 11 * 60 + 30,
    "ep3_win_from_extreme": True,
}


def ep3_setups(B: Bars, levels: list, highs, lows, pdh, pdl, p, *, trace=None) -> tuple[list[dict], list[dict]]:
    """ICT 2022 Mentorship ep. 3: intraday MSS and its fair-value-gap entry (both sides).

    Slides 9, 12, 16-18, 21-24. Returns ``(mss_events, setups)``.
      raid     price TRADES THROUGH a resting low (high): PDL / ORL / EQL / major swing low. No
               close back inside is needed (the chart's own sweep rule needs one).
      MSS      within ``ep3_window`` bars a candle TRADES above (below) the last short-term swing
               high (low) formed before the raid extreme. A close beyond is not required (slide 16).
      FVG      that MSS candle is candle 2: candle 3's low > candle 1's high (mirror for bearish).
               Any gap counts; Ep3 gives no minimum size.
      entry    limit at the open of the first candle of the down-close (up-close) series at the raid
               extreme, plus ``ep3_buffer_ticks``, clamped into the gap. No series: the gap edge.
      stop     beyond the raid extreme (EXTENSION).
      TP1/TP2  the nearest and next resting swing high (low) above (below) entry, PDH (PDL) too.
      void     target touched before the entry fills (slide 52), or a close beyond the raid extreme.
      beta     the beta ``ep3_*`` options (premium/discount, FVG targets, time window, anchor)
               are off by default; ``EP3_BETA`` switches them on. The 50% level is of the run: the
               session high (low) before the raid to the raid extreme (shortcut: TS uses the last
               15m swing as run origin).
    Decided on closed bars only: a setup is known at candle 3's close.
    """
    tick = p.ep3_tick
    timed = p.ep3_t_from is not None and p.ep3_t_to is not None

    def tod(i: int) -> int:  # IST minutes after midnight (bar times are IST-shifted epochs)
        return int(B.T(i)) % 86400 // 60

    events: list[dict] = []
    setups: list[dict] = []
    seen: set = set()
    raids = [
        lv
        for lv in levels
        if lv.hit is not None
        and (
            lv.kind in ("PDH", "PDL", "ORH", "ORL", "EQH", "EQL")
            or (p.ep3_swing_raids and lv.extra.get("major"))
        )
    ]
    for lv in sorted(raids, key=lambda x: x.hit):
        if trace is not None:
            trace.append({"level": lv, "shift": None, "setup": None, "reason": None})

        up = lv.side == "ssl"  # a low was raided: look for a bullish shift
        j = int(lv.hit)
        if timed and not p.ep3_t_from <= tod(j) <= p.ep3_t_to:
            continue
        s = int(B.sid[j])
        rows = highs if up else lows
        t_end = B.last[s] if p.ep3_win_from_extreme else min(j + p.ep3_window, B.last[s])
        for t in range(j + 1, t_end + 1):
            x = j + int(np.argmin(B.l[j:t]) if up else np.argmax(B.h[j:t]))  # raid extreme so far
            if p.ep3_win_from_extreme and t - x > p.ep3_window:
                break
            prior = rows[  # same session: intraday structure does not reach back over the gap
                (rows["idx"] < x)
                & (rows["idx"] >= B.first[s])
                & (rows["known_at"] <= t)
                & (x - rows["idx"] <= p.mss_lookback)
            ]
            if prior.empty:
                continue
            ref = prior.iloc[-1]
            level, k = float(ref.price), int(ref.idx)
            if not (B.h[t] > level if up else B.l[t] < level):
                continue
            if (t, up) in seen:
                if trace is not None:
                    trace[-1]["reason"] = "Shared shift already counted"
                    trace[-1]["duplicate"] = t
                break
            seen.add((t, up))
            events.append(
                {
                    "side": "bull" if up else "bear",
                    "swing": k,
                    "price": level,
                    "bar": t,
                    "raid": j,
                    "raided": lv.kind,
                }
            )
            if trace is not None:
                trace[-1]["shift"] = events[-1]
                trace[-1]["reason"] = "Shift without a qualifying gap"
            z = t + 1  # candle 3 of the gap
            if z > B.last[s] or not (B.c[t] > B.o[t] if up else B.c[t] < B.o[t]):
                break
            if up and not B.l[z] > B.h[t - 1]:
                break
            if not up and not B.h[z] < B.l[t - 1]:
                break
            if trace is not None:
                trace[-1]["reason"] = "Gap without an eligible target"
            if timed and tod(z) > p.ep3_t_to:
                break
            bottom, top = (
                (float(B.h[t - 1]), float(B.l[z])) if up else (float(B.h[z]), float(B.l[t - 1]))
            )
            ext = float(B.l[j : z + 1].min() if up else B.h[j : z + 1].max())
            # order block: the opposite-colour run at the raid extreme, entered at its first open
            down = (lambda i: B.c[i] < B.o[i]) if up else (lambda i: B.c[i] > B.o[i])
            e = next((i for i in range(x, j - 1, -1) if down(i)), None)
            if e is not None:
                while e - 1 >= B.first[s] and down(e - 1):
                    e -= 1
            buf = p.ep3_buffer_ticks * tick
            if e is None:
                entry, basis = (top if up else bottom), "FVG edge"  # first touch on the way back
            else:
                raw = float(B.o[e]) + (buf if up else -buf)
                entry = min(max(raw, bottom), top)
                basis = "OB open" if entry == raw else "FVG edge"
            stop = ext - p.ep3_stop_ticks * tick if up else ext + p.ep3_stop_ticks * tick
            risk = entry - stop if up else stop - entry
            if risk <= 0:
                break
            f0 = int(
                B.first[s]
            )  # 50% of the run: session extreme before the raid .. the raid extreme
            eq = None
            if j > f0:
                eq = (
                    (float(B.h[f0 : j + 1].max()) + ext) / 2
                    if up
                    else (float(B.l[f0 : j + 1].min()) + ext) / 2
                )
            if p.ep3_pd_filter and (eq is None or (entry > eq if up else entry < eq)):
                break
            cand = [
                float(r.price)
                for r in rows.itertuples(index=False)
                if int(r.known_at) <= z
                and (float(r.price) > entry if up else float(r.price) < entry)
                and (
                    B.h[int(r.idx) + 1 : z + 1].max(initial=-np.inf) <= float(r.price)
                    if up
                    else B.l[int(r.idx) + 1 : z + 1].min(initial=np.inf) >= float(r.price)
                )
            ]
            day_lvl = (pdh if up else pdl).get(B.first[s])
            if day_lvl is not None and (day_lvl > entry if up else day_lvl < entry):
                cand.append(float(day_lvl))
            if p.ep3_fvg_targets and eq is not None:
                for a in range(
                    f0, z - 1
                ):  # unfilled opposing gap beyond the 50% level: its near edge
                    y = a + 2
                    if up and B.h[y] < B.l[a]:
                        near = float(B.h[y])
                        ok = (
                            near > entry
                            and near >= eq
                            and B.h[y + 1 : z + 1].max(initial=-np.inf) < near
                        )
                    elif not up and B.l[y] > B.h[a]:
                        near = float(B.l[y])
                        ok = (
                            near < entry
                            and near <= eq
                            and B.l[y + 1 : z + 1].min(initial=np.inf) > near
                        )
                    else:
                        continue
                    if ok:
                        cand.append(near)
            cand = sorted(c for c in set(cand) if abs(c - entry) >= p.ep3_min_rr * risk)
            cand = cand if up else cand[::-1]
            if not cand:
                break
            tp1, tp2 = cand[0], (cand[1] if len(cand) > 1 else None)
            far = tp2 if tp2 is not None else tp1
            beyond = None if eq is None else (far >= eq if up else far <= eq)
            if p.ep3_target_beyond_eq and not beyond:
                break
            end = B.last[s]
            status, end_at, filled = "pending", end, None
            for q in range(z + 1, end + 1):
                if filled is None:
                    if (B.c[q] < ext) if up else (B.c[q] > ext):
                        status, end_at = "invalidated", q
                        break
                    if (B.h[q] >= tp1) if up else (B.l[q] <= tp1):
                        status, end_at = "missed (target before fill)", q
                        break
                    if (B.l[q] <= entry) if up else (B.h[q] >= entry):
                        filled = q
                if filled is not None:
                    if (B.l[q] <= stop) if up else (B.h[q] >= stop):
                        status, end_at = "stopped", q
                        break
                    if (B.h[q] >= tp1) if up else (B.l[q] <= tp1):
                        status, end_at = "TP1 hit", q
                        break
                    status = "filled"
            setups.append(
                {
                    "model": "Ep3 MSS",
                    "side": "bull" if up else "bear",
                    "time": B.T(z),
                    "sweep_time": B.T(j),
                    "swept": lv.kind,
                    "mss_time": B.T(t),
                    "mss_level": round(level, 2),
                    "entry": round(entry, 2),
                    "entry_basis": basis,
                    "stop": round(stop, 2),
                    "tp1": round(tp1, 2),
                    "tp2": round(tp2, 2) if tp2 is not None else None,
                    "rr1": round(abs(tp1 - entry) / risk, 2),
                    "rr2": round(abs(tp2 - entry) / risk, 2) if tp2 is not None else None,
                    "eq": round(eq, 2) if eq is not None else None,
                    "entry_zone": None
                    if eq is None
                    else ("premium" if entry > eq else "discount" if entry < eq else "equilibrium"),
                    "target_beyond_eq": beyond,
                    "fill_time": B.T(filled) if filled is not None else None,
                    "status": status,
                    "end_time": B.T(end_at),
                    "alive": status in ("pending", "filled") and s == B.n_sess - 1,
                }
            )
            if trace is not None:
                trace[-1].update(setup=setups[-1], reason=None, extreme=float(ext))
            break
    return events, setups


def sr_zones(B: Bars, highs, lows, max_zones: int = 6) -> list[dict]:
    """Current support / resistance zones from all confirmed swings (display only)."""
    if B.n < 30:
        return []
    atr_now = float(B.atr[-1]) if np.isfinite(B.atr[-1]) else 0.0
    if atr_now <= 0:
        return []
    last = float(B.c[-1])
    pts = sorted(
        [
            (float(r.price), int(r.idx))
            for r in highs.itertuples(index=False)
            if int(r.known_at) < B.n
        ]
        + [
            (float(r.price), int(r.idx))
            for r in lows.itertuples(index=False)
            if int(r.known_at) < B.n
        ]
    )
    if not pts:
        return []
    clusters, cur = [], [pts[0]]
    for px, i in pts[1:]:
        if px - cur[-1][0] <= 0.5 * atr_now and px - cur[0][0] <= atr_now:
            cur.append((px, i))
        else:
            clusters.append(cur)
            cur = [(px, i)]
    clusters.append(cur)
    out = []
    for c in clusters:
        if len(c) < 2:
            continue
        prices = [x[0] for x in c]
        mid = float(np.mean(prices))
        if abs(mid - last) > 6 * atr_now:
            continue
        recency = max(x[1] for x in c) / max(B.n - 1, 1)
        out.append(
            (len(c) + 2 * recency, min(prices), max(prices), mid, min(x[1] for x in c), len(c))
        )
    out.sort(key=lambda z: -z[0])
    zones = []
    for _, lo_, hi_, mid, first_i, touches in out[:max_zones]:
        pad = 0.05 * atr_now if hi_ - lo_ < 0.1 * atr_now else 0.0  # keep a thin zone visible
        zones.append(
            {
                "t1": B.T(first_i),
                "t2": B.T(B.n - 1),
                "top": hi_ + pad,
                "bottom": lo_ - pad,
                "layer": "zones",
                "side": "bear" if mid > last else "bull",
                "state": "open",
                "label": f"{'Resistance' if mid > last else 'Support'} ×{touches}",
                "extend": True,
            }
        )
    return zones


def skill_params():
    """SA state-machine params aligned to TI where TI defines the rule (sweep, displacement)."""
    return replace(
        ict.DEFAULT_PARAMS,
        manipulation_body_rule="close",
        displacement_mode="atr",
        displacement_atr_mult=1.5,
        displacement_min_body_ratio=0.65,
    )


__all__ = ["DEFAULT", "EngineParams", "build", "epoch", "skill_params"]
