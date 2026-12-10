"""Event-driven execution simulator shared by backtests, historical replay and live paper trading.

Price model
  Candles are BID prices (Dukascopy convention). ASK = BID + spread.
  Long:  enters at ASK (+slippage), exits at BID.  Short: enters at BID (-slippage), exits at ASK.
  Market fills (entries, stops, time/invalidation exits) pay slippage; take-profit limits fill at
  their price, never better.  Gaps through a stop fill at the (worse) open.

Causality
  Signals are evaluated on CLOSED bar i using features computed from bars <= i and are filled
  no earlier than bar i+1 (+ entry_delay_bars).  Exits decided at a bar close fill at the next open.

Intrabar ambiguity
  If one bar touches both a stop and a target, 1-minute data (when supplied) is replayed in order;
  if a 1-minute bar is itself ambiguous, or no lower-timeframe data exists, the STOP is assumed to
  come first (never the favourable outcome).  Each trade records how ambiguity was resolved.

Risk
  units = risk_amount / (stop distance + expected stop slippage + round-trip commission per unit),
  rounded DOWN to the size step; risk_amount = risk% x (balance if compounding else initial capital).
  The 1% hard cap is re-checked here.  Margin (notional / leverage), max simultaneous positions,
  max total open risk and the account drawdown halt are enforced.  Nothing here can reach a broker.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .. import instruments
from ..config import HARD_MAX_RISK_PCT
from ..sessions import session_label, session_mask
from ..strategy.spec import condition_matrix, describe_condition


@dataclass
class ExecModel:
    spread: float
    slippage: float
    commission: float = 0.0          # per unit per side
    entry_delay_bars: int = 0
    limit_expiry_bars: int = 6
    leverage: float = 20.0
    ambiguity: str = "lower_tf_then_conservative"
    point_value: float = 1.0
    min_size: float = 0.01
    size_step: float = 0.01

    @classmethod
    def from_config(cls, cfg: dict, symbol: str, cost_mult: float = 1.0):
        x, inst = cfg["execution"], instruments.get(symbol)
        return cls(spread=x["spread_points"][symbol] * cost_mult, slippage=x["slippage_points"][symbol] * cost_mult,
                   commission=x["commission_per_unit_per_side"] * cost_mult, entry_delay_bars=x["entry_delay_bars"],
                   limit_expiry_bars=x["limit_expiry_bars"], leverage=x["leverage"], ambiguity=x["ambiguity"],
                   point_value=inst.point_value, min_size=inst.min_size, size_step=inst.size_step)

    def describe(self):
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class AccountRules:
    starting_capital: float = 1000.0
    risk_pct: float = 1.0
    sizing: str = "compounding"
    max_positions: int = 3
    max_total_risk_pct: float = 3.0
    max_drawdown_pct: float = 25.0

    def __post_init__(self):
        if not 0 < self.risk_pct <= HARD_MAX_RISK_PCT:
            raise ValueError(f"risk per trade {self.risk_pct}% exceeds hard maximum {HARD_MAX_RISK_PCT}%")

    @classmethod
    def from_config(cls, cfg):
        c = cfg["capital"]
        return cls(c["starting_capital"], c["risk_per_trade_pct"], c["sizing"], c["max_positions"],
                   c["max_total_risk_pct"], c["max_drawdown_pct"])


@dataclass
class Stream:
    spec: dict
    symbol: str
    f: pd.DataFrame                      # features on spec["execution_tf"]
    execm: ExecModel
    m1: pd.DataFrame | None = None       # optional lower-timeframe data for ambiguity resolution
    session_times: dict | None = None

    def prepare(self):
        from ..config import DEFAULTS
        st = self.session_times or DEFAULTS["session_times"]
        e = self.spec["entry"]
        self.cm = condition_matrix(self.f, e["conditions"])
        self.signal = self.cm.all(axis=1) & session_mask(self.f.index, self.spec["sessions"], st).to_numpy()
        self.invalid = condition_matrix(self.f, self.spec.get("invalidation", [])).any(axis=1) \
            if self.spec.get("invalidation") else np.zeros(len(self.f), bool)
        self.sess = session_label(self.f.index, st).to_numpy()
        self.o, self.h, self.l, self.c = (self.f[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        self.atr = self.f["atr"].to_numpy(float)
        self.ts = self.f.index
        self.close_time = self.f["close_time"]
        self.key = f"{self.spec['id']}@v{self.spec['version']}:{self.symbol}"
        if self.m1 is not None and len(self.m1):
            self.m1_idx = self.m1.index
            self.m1_ohlc = self.m1[["open", "high", "low", "close"]].to_numpy(float)
        else:
            self.m1_idx = None
        return self


def _floor_step(x, step):
    return math.floor(x / step + 1e-9) * step


def trade_id(spec, symbol, signal_ts) -> str:
    raw = f"{spec['id']}|{spec['version']}|{symbol}|{pd.Timestamp(signal_ts).isoformat()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


class Simulator:
    def __init__(self, streams: list[Stream], rules: AccountRules, mode: str = "backtest", state: dict | None = None,
                 record_mtm: bool = True, max_events: int = 20000):
        self.streams = [s.prepare() for s in streams]
        self.rules = rules
        self.mode = mode
        st = state or {}
        self.balance = float(st.get("balance", rules.starting_capital))
        self.initial = float(st.get("initial", rules.starting_capital))
        self.peak = float(st.get("peak", self.balance))
        self.halted = bool(st.get("halted", False))
        self.positions: list[dict] = list(st.get("positions", []))
        self.pending: list[dict] = list(st.get("pending", []))
        self.pending_exits: dict = dict(st.get("pending_exits", {}))
        self.watermarks: dict = dict(st.get("watermarks", {}))
        self.seen: set = set(st.get("seen", []))
        self.trades: list[dict] = []
        self.events: list[dict] = []
        self.equity: list[tuple] = []
        # persisted pending orders store bar indices of a previous feature frame: re-anchor by signal time
        for od in self.pending:
            s = self._stream(od["stream"])
            if s is None:
                continue
            i = int(s.ts.searchsorted(pd.Timestamp(od["signal_time"])))
            d_first = od["first_bar"] - od["signal_bar"]
            if "expires" in od:
                od["expires"] = i + (od["expires"] - od["signal_bar"])
            od["signal_bar"], od["first_bar"] = i, i + d_first
        self.record_mtm = record_mtm
        self.max_events = max_events
        self.event_counts: dict = {}

    # ------------------------------------------------------------------ helpers
    def _event(self, kind, s: Stream, i, **kw):
        self.event_counts[kind] = self.event_counts.get(kind, 0) + 1
        if len(self.events) < self.max_events:
            self.events.append({"kind": kind, "strategy_id": s.spec["id"], "instrument": s.symbol,
                                "time": s.ts[i].isoformat(), **kw})

    def _open_risk(self):
        return sum(p["open_risk"] for p in self.positions)

    def _mtm(self):
        u = 0.0
        for p in self.positions:
            s = self._stream(p["stream"])
            if s is None or p.get("last_close") is None:
                continue
            px = p["last_close"] if p["dir"] > 0 else p["last_close"] + s.execm.spread
            u += (px - p["entry"]) * p["dir"] * p["units"] * s.execm.point_value
        return u

    def _stream(self, key):
        for s in self.streams:
            if s.key == key:
                return s
        return None

    # ------------------------------------------------------------------ main loop
    def run(self):
        # global timeline: union of bar open times across streams
        all_ts = sorted(set().union(*[set(s.ts) for s in self.streams])) if self.streams else []
        ptr = {s.key: 0 for s in self.streams}
        pos_of = {s.key: {t: i for i, t in enumerate(s.ts)} for s in self.streams}
        for t in all_ts:
            for s in self.streams:
                i = pos_of[s.key].get(t)
                if i is None:
                    continue
                wm = self.watermarks.get(s.key)
                if wm is not None and t <= pd.Timestamp(wm):
                    continue
                self._on_bar(s, i)
                self.watermarks[s.key] = t.isoformat()
                ptr[s.key] = i
            if self.record_mtm:
                self.equity.append((t, self.balance, self.balance + self._mtm()))
        if self.mode == "backtest":
            for s in self.streams:
                for p in [p for p in self.positions if p["stream"] == s.key]:
                    i = len(s.ts) - 1
                    self._close(s, p, i, s.c[i] if p["dir"] > 0 else s.c[i] + s.execm.spread, "end_of_data",
                                "Backtest data ended; position closed at last close.", slip=True)
        return self

    def _on_bar(self, s: Stream, i: int):
        # 1. exits decided at the previous close -> fill at this open
        for p in [p for p in self.positions if p["stream"] == s.key and p["id"] in self.pending_exits]:
            reason, expl = self.pending_exits.pop(p["id"])
            px = s.o[i] if p["dir"] > 0 else s.o[i] + s.execm.spread
            self._close(s, p, i, px, reason, expl, slip=True)
        # 2. pending entry orders
        for od in [o for o in self.pending if o["stream"] == s.key]:
            if i < od["first_bar"]:
                continue
            self._try_fill(s, od, i)
        # 3. manage open positions inside this bar
        for p in [p for p in self.positions if p["stream"] == s.key]:
            self._manage(s, p, i)
        # 4. at bar close: update counters, invalidation/time exits, new signals
        for p in [p for p in self.positions if p["stream"] == s.key]:
            p["bars_held"] += 1
            p["last_close"] = float(s.c[i])
            if s.invalid[i]:
                trig = [describe_condition(c) for c, m in zip(s.spec["invalidation"],
                        condition_matrix(s.f.iloc[[i]], s.spec["invalidation"])[0]) if m]
                self.pending_exits[p["id"]] = ("invalidated", f"Invalidation condition met at {s.ts[i].isoformat()}: {', '.join(trig)}")
                p["violated"] = trig
            elif p["bars_held"] >= s.spec["max_hold_bars"]:
                self.pending_exits[p["id"]] = ("time_exit", f"Maximum holding period of {s.spec['max_hold_bars']} bars reached.")
        eq = self.balance + self._mtm()
        self.peak = max(self.peak, eq)
        if not self.halted and eq <= self.peak * (1 - self.rules.max_drawdown_pct / 100):
            self.halted = True
            self._event("drawdown_halt", s, i, detail=f"equity {eq:.2f} fell {self.rules.max_drawdown_pct}% below peak {self.peak:.2f}")
        if s.signal[i] and not np.isnan(s.atr[i]):
            self._on_signal(s, i)

    # ------------------------------------------------------------------ entries
    def _on_signal(self, s: Stream, i: int):
        tid = trade_id(s.spec, s.symbol, s.ts[i])
        if tid in self.seen:
            return  # idempotency: never act twice on the same signal (paper-trading recovery)
        self.seen.add(tid)
        if self.halted:
            return self._event("rejected", s, i, reason="drawdown_halt")
        if s.spec.get("one_position_per_instrument", True) and (
                any(p["stream"] == s.key for p in self.positions) or any(o["stream"] == s.key for o in self.pending)):
            return self._event("skipped", s, i, reason="position_or_order_already_open")
        sat = [describe_condition(c) for c in s.spec["entry"]["conditions"]]
        e = s.spec["entry"]
        od = {"id": tid, "stream": s.key, "signal_bar": i, "signal_time": s.ts[i].isoformat(),
              "first_bar": i + 1 + s.execm.entry_delay_bars, "type": e["type"], "atr": float(s.atr[i]),
              "dir": 1 if s.spec["direction"] == "long" else -1, "conditions": sat}
        if e["type"] == "limit":
            lvl = float(s.f[e["limit_ref"]].iloc[i])
            if np.isnan(lvl):
                return self._event("rejected", s, i, reason="limit_level_unavailable")
            od["limit"] = lvl
            od["expires"] = od["first_bar"] + e.get("expiry_bars", s.execm.limit_expiry_bars)
        if s.spec["stop"]["type"] == "level":
            lv = float(s.f[s.spec["stop"]["f"]].iloc[i])
            if np.isnan(lv):
                return self._event("rejected", s, i, reason="stop_level_unavailable")
            od["stop_level"] = lv - od["dir"] * s.spec["stop"].get("buffer_atr", 0.0) * od["atr"]
        self.pending.append(od)
        self._event("signal", s, i, order_id=tid, conditions=sat)

    def _try_fill(self, s: Stream, od: dict, i: int):
        x, d = s.execm, od["dir"]
        if od["type"] == "market":
            fill = (s.o[i] + x.spread + x.slippage) if d > 0 else (s.o[i] - x.slippage)
        else:
            lim = od["limit"]
            if i >= od["expires"]:
                self.pending.remove(od)
                return self._event("unfilled", s, i, order_id=od["id"], reason="limit_expired", limit=lim)
            ask_low, bid_high = s.l[i] + x.spread, s.h[i]
            if d > 0 and ask_low <= lim:
                fill = min(lim, s.o[i] + x.spread)
            elif d < 0 and bid_high >= lim:
                fill = max(lim, s.o[i])
            else:
                return
        self.pending.remove(od)
        self._open(s, od, i, fill)

    def _open(self, s: Stream, od: dict, i: int, fill: float):
        x, d, spec = s.execm, od["dir"], s.spec
        st = spec["stop"]
        if st["type"] == "atr":
            stop = fill - d * st["mult"] * od["atr"]
        elif st["type"] == "points":
            stop = fill - d * st["points"]
        else:
            stop = od["stop_level"]
        dist = (fill - stop) * d
        if dist <= 0 or (st["type"] == "level" and dist > st.get("max_atr", 5.0) * od["atr"]):
            return self._event("rejected", s, i, order_id=od["id"], reason="invalid_stop_distance", stop=stop, fill=fill)
        if self.halted:
            return self._event("rejected", s, i, order_id=od["id"], reason="drawdown_halt")
        if len(self.positions) >= self.rules.max_positions:
            return self._event("rejected", s, i, order_id=od["id"], reason="max_positions")
        base = self.balance if self.rules.sizing == "compounding" else self.initial
        risk_amt = base * self.rules.risk_pct / 100.0
        per_unit = (dist + x.slippage + 2 * x.commission / x.point_value) * x.point_value
        units = _floor_step(risk_amt / per_unit, x.size_step)
        # margin / capital constraint
        used = sum(p["margin"] for p in self.positions)
        max_units_margin = _floor_step(max(0.0, self.balance - used) * x.leverage / (fill * x.point_value), x.size_step)
        units = min(units, max_units_margin)
        if units < x.min_size:
            reason = "insufficient_margin" if max_units_margin < x.min_size else "below_min_size"
            return self._event("rejected", s, i, order_id=od["id"], reason=reason, units=units)
        risk_used = units * per_unit
        if self._open_risk() + risk_used > self.balance * self.rules.max_total_risk_pct / 100 + 1e-9:
            return self._event("rejected", s, i, order_id=od["id"], reason="max_total_risk")
        targets = [{"r": t["r"], "frac": t["frac"], "price": fill + d * t["r"] * dist, "done": False} for t in spec["targets"]]
        p = {"id": od["id"], "stream": s.key, "symbol": s.symbol, "dir": d, "entry": fill, "entry_bar_time": s.ts[i].isoformat(),
             "signal_time": od["signal_time"], "stop": stop, "stop_initial": stop, "dist": dist, "units": units,
             "units_initial": units, "risk_amount": risk_used, "open_risk": risk_used, "balance_before": self.balance,
             "margin": units * fill * x.point_value / x.leverage, "targets": targets, "fills": [], "bars_held": 0,
             "ambiguity": "none", "conditions": od["conditions"], "atr": od["atr"], "last_close": float(s.c[i]),
             "violated": [], "entry_type": od["type"], "session": s.sess[od["signal_bar"]] if od["signal_bar"] < len(s.sess) else "off"}
        self.positions.append(p)
        self._event("entry", s, i, order_id=od["id"], price=fill, stop=stop, units=units,
                    targets=[t["price"] for t in targets])
        self._manage(s, p, i)  # the entry bar's own range can already hit stop/targets

    # ------------------------------------------------------------------ exits
    def _manage(self, s: Stream, p: dict, i: int):
        if p not in self.positions:
            return
        x = s.execm
        res = self._bar_hits(p, s.o[i], s.h[i], s.l[i], x, entry_bar=(p["entry_bar_time"] == s.ts[i].isoformat()))
        if res == "ambiguous":
            done = False
            limit_entry_bar = p["entry_type"] == "limit" and p["entry_bar_time"] == s.ts[i].isoformat()
            if x.ambiguity == "lower_tf_then_conservative" and s.m1_idx is not None and not limit_entry_bar:
                a = s.m1_idx.searchsorted(s.ts[i])
                b = s.m1_idx.searchsorted(s.close_time.iloc[i])
                if b > a:
                    p["ambiguity"] = "lower_tf"
                    for j in range(a, b):
                        if p not in self.positions:
                            break
                        o, h, l, _ = s.m1_ohlc[j]
                        r = self._bar_hits(p, o, h, l, x, entry_bar=False)
                        if r == "ambiguous":
                            p["ambiguity"] = "conservative"
                            self._apply(s, p, i, [("stop", p["stop"], "")], (h, l))
                        else:
                            self._apply(s, p, i, r, (h, l))
                    done = True
            if not done:
                p["ambiguity"] = "conservative"
                self._apply(s, p, i, [("stop", p["stop"], "")], (s.h[i], s.l[i]))
        else:
            self._apply(s, p, i, res, (s.h[i], s.l[i]))

    def _bar_hits(self, p, o, h, l, x: ExecModel, entry_bar=False):
        """Return ('gap_stop',px) | list of actions | 'ambiguous'. Prices: long exits on BID, short on ASK."""
        d = p["dir"]
        lo, hi, op = (l, h, o) if d > 0 else (l + x.spread, h + x.spread, o + x.spread)
        pending = [t for t in p["targets"] if not t["done"]]
        if not entry_bar:
            if (d > 0 and op <= p["stop"]) or (d < 0 and op >= p["stop"]):
                return [("stop", op, "gap")]
        stop_hit = (lo <= p["stop"]) if d > 0 else (hi >= p["stop"])
        tps = [t for t in pending if ((hi >= t["price"]) if d > 0 else (lo <= t["price"]))]
        if stop_hit and tps:
            return "ambiguous"
        if stop_hit:
            return [("stop", p["stop"], "")]
        return [("tp", t["price"], t) for t in tps]

    def _apply(self, s, p, i, actions, hl):
        for kind, px, extra in actions:
            if p not in self.positions:
                return
            if kind == "stop":
                slip = s.execm.slippage
                fill = px - slip if p["dir"] > 0 else px + slip
                be = abs(p["stop"] - p["entry"]) < 1e-9
                self._close(s, p, i, fill, "breakeven_stop" if be and p["fills"] else "stop_loss",
                            ("Price gapped through the stop; filled at the open. " if extra == "gap" else "") +
                            ("Stop moved to breakeven after TP1 was hit." if be and p["fills"] else
                             f"Stop-loss at {p['stop']:.2f} was touched."), slip=False)
            else:
                self._partial(s, p, i, extra)
        # after a TP with breakeven, the same bar may also reach the new stop: unknown order -> conservative
        if p in self.positions and any(a[0] == "tp" for a in actions):
            x = s.execm
            h, l = hl
            lo, hi = (l, h) if p["dir"] > 0 else (l + x.spread, h + x.spread)
            if (p["dir"] > 0 and lo <= p["stop"]) or (p["dir"] < 0 and hi >= p["stop"]):
                p["ambiguity"] = "conservative"
                self._apply(s, p, i, [("stop", p["stop"], "")], hl)

    def _partial(self, s, p, i, t):
        units = _floor_step(p["units_initial"] * t["frac"], s.execm.size_step)
        remaining_targets = [x for x in p["targets"] if not x["done"]]
        if len(remaining_targets) == 1 or units >= p["units"] or units < s.execm.min_size:
            units = p["units"]
        t["done"] = True
        self._fill(s, p, i, units, t["price"], f"tp_{t['r']}R")
        if p["units"] <= 1e-12:
            self._finalize(s, p, i, "take_profit", f"All targets reached (final {t['r']}R).")
        elif s.spec.get("breakeven_after_tp1") and abs(p["stop"] - p["entry"]) > 1e-9:
            p["stop"] = p["entry"]
            p["open_risk"] = 0.0

    def _fill(self, s, p, i, units, price, label):
        x = s.execm
        pnl = (price - p["entry"]) * p["dir"] * units * x.point_value - 2 * x.commission * units
        p["fills"].append({"time": s.ts[i].isoformat(), "units": units, "price": price, "label": label, "pnl": pnl})
        p["units"] = round(p["units"] - units, 10)
        self.balance += pnl
        self._event("exit_fill", s, i, order_id=p["id"], price=price, units=units, label=label, pnl=pnl)

    def _close(self, s, p, i, price, reason, expl, slip=False):
        if slip:
            price = price - s.execm.slippage if p["dir"] > 0 else price + s.execm.slippage
        if p["units"] > 0:
            self._fill(s, p, i, p["units"], price, reason)
        self._finalize(s, p, i, reason, expl)

    def _finalize(self, s, p, i, reason, expl):
        x, d = s.execm, p["dir"]
        self.positions.remove(p)
        self.pending_exits.pop(p["id"], None)
        net = sum(f["pnl"] for f in p["fills"])
        units0 = p["units_initial"]
        exit_px = sum(f["price"] * f["units"] for f in p["fills"]) / max(1e-12, sum(f["units"] for f in p["fills"]))
        spread_cost = x.spread * units0 * x.point_value
        market_fills = (p["entry_type"] == "market") + sum(1 for f in p["fills"] if not f["label"].startswith("tp_"))
        entry_slip_units = units0 if p["entry_type"] == "market" else 0.0
        slip_cost = x.slippage * x.point_value * (entry_slip_units + sum(f["units"] for f in p["fills"] if not f["label"].startswith("tp_")))
        commission = 2 * x.commission * units0
        gross = net + spread_cost + slip_cost + commission
        tp_hits = [f for f in p["fills"] if f["label"].startswith("tp_")]
        if reason == "take_profit":
            outcome = "full_take_profit"
        elif tp_hits:
            outcome = f"partial_take_profit_then_{reason}"
        else:
            outcome = reason
        spec = s.spec
        entry_t = pd.Timestamp(p["entry_bar_time"])
        exit_t = pd.Timestamp(p["fills"][-1]["time"]) if p["fills"] else s.ts[i]
        dur_min = (exit_t - entry_t).total_seconds() / 60 + (s.close_time.iloc[i] - s.ts[i]).total_seconds() / 60
        planned = sum(t["r"] * t["frac"] for t in spec["targets"])
        stop_desc = {"atr": f"{spec['stop'].get('mult')} x ATR ({p['atr']:.2f}) from the fill",
                     "points": f"{spec['stop'].get('points')} points from the fill",
                     "level": f"beyond {spec['stop'].get('f')} with {spec['stop'].get('buffer_atr', 0)} ATR buffer"}[spec["stop"]["type"]]
        tr = {
            "id": p["id"], "mode": self.mode, "strategy_id": spec["id"], "strategy_version": spec["version"],
            "strategy_name": spec["name"], "category": spec["category"], "instrument": s.symbol,
            "direction": "long" if d > 0 else "short", "signal_time": p["signal_time"], "entry_time": p["entry_bar_time"],
            "entry_price": round(p["entry"], 4), "exit_time": exit_t.isoformat(), "exit_price": round(exit_px, 4),
            "stop_loss": round(p["stop_initial"], 4), "take_profits": [round(t["price"], 4) for t in p["targets"]],
            "size": units0, "capital_allocated": round(p["margin"], 2), "notional": round(units0 * p["entry"] * x.point_value, 2),
            "risk_amount": round(p["risk_amount"], 4), "planned_rr": round(planned, 4),
            "realized_r": round(net / p["risk_amount"], 4) if p["risk_amount"] else 0.0,
            "gross_pnl": round(gross, 4), "net_pnl": round(net, 4), "spread_cost": round(spread_cost, 4),
            "slippage_cost": round(slip_cost, 4), "fees": round(commission, 4),
            "balance_before": round(p["balance_before"], 4), "balance_after": round(self.balance, 4),
            "pnl_pct_equity": round(100 * net / p["balance_before"], 4) if p["balance_before"] else 0.0,
            "holding_minutes": round(dur_min, 1), "partials": p["fills"], "session": p["session"],
            "timeframes": spec.get("timeframes", [spec["execution_tf"]]), "execution_tf": spec["execution_tf"],
            "entry_type": p["entry_type"], "ambiguity": p["ambiguity"], "exit_reason": reason, "execution_outcome": outcome,
            "conditions_satisfied": p["conditions"], "conditions_violated": p["violated"],
            "entry_explanation": (f"{spec['direction'].title()} {spec['name']} on {s.symbol}: all entry conditions true at the close of "
                                  f"{p['signal_time']} ({'; '.join(p['conditions'])}). Filled {p['entry_type']} at {p['entry']:.2f}. "
                                  f"Stop {stop_desc} at {p['stop_initial']:.2f}; targets {', '.join(f'{t['r']}R@{t['price']:.2f}' for t in p['targets'])}."),
            "exit_explanation": expl, "market_fills": market_fills,
        }
        self.trades.append(tr)
        self._event("close", s, i, order_id=p["id"], reason=reason, net_pnl=net, r=tr["realized_r"])

    # ------------------------------------------------------------------ state
    def state(self) -> dict:
        return {"balance": self.balance, "initial": self.initial, "peak": self.peak, "halted": self.halted,
                "positions": self.positions, "pending": self.pending, "pending_exits": self.pending_exits,
                "watermarks": self.watermarks, "seen": sorted(self.seen)[-5000:]}

    def equity_frame(self) -> pd.DataFrame:
        if not self.equity:
            return pd.DataFrame(columns=["balance", "equity"])
        t, b, e = zip(*self.equity)
        return pd.DataFrame({"balance": b, "equity": e}, index=pd.DatetimeIndex(t, name="ts"))


def run_backtest(streams, rules, mode="backtest", **kw) -> Simulator:
    return Simulator(streams, rules, mode=mode, **kw).run()
