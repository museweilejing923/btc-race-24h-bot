"""BTC 24h race bot (agent-fun/bars-replay/v1): slow trend core, tiered sizing.

The race window is 1,440 one-minute cbBTC bars, ranked by net PnL with at
least one trade and max drawdown at most 25%. A full round trip costs about
26 bps, and one-minute direction signals carry no reliable edge, so this bot
trades rarely: it builds a long core in slices only after a slow trend gate
(price above EMA60 with positive 60-bar momentum), sizes the core at 60% of
equity until the trend confirms (EMA60 above EMA240 and positive 240-bar
momentum), then 97%. Exits are a volatility-scaled trailing stop from the
peak close (4x the trailing hourly volatility, clamped to 150-340 bps), a
trend break under EMA240, a breakout-failure exit after re-entries, and a
6% equity-drawdown breaker. Re-entries need a confirmed trend again, a
losing leg halves the next target, and three losing legs halt trading for
240 bars. A strong open (60-bar momentum above 40 bps in the first bars)
may start the core early, a catch-up gate after bar 900 rescues a slow
trend the first gates missed, and a late fallback buy guarantees the
one-trade guardrail. No clock, no randomness, no environment reads: two
runs reply byte for byte alike.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYM = "CBBTC"
USD = 1_000_000
TARGET_FRAC = 0.97
UNCONFIRMED_FRAC = 0.60
SLICE_USD = 230
SLICE_GAP = 4
ENTRY_MIN_BAR = 25
ENTRY_MOM60 = 10
ENTRY_E240_FRAC = 0.998
EARLY_MOM60 = 40
FALLBACK_BAR = 360
FALLBACK_MOM240 = -20
CATCHUP_BAR = 900
CATCHUP_E240_FRAC = 0.995
TRAIL_MULT = 4.0
TRAIL_MIN = 150
TRAIL_MAX = 340
VOL_N = 240
TREND_BREAK_FRAC = 0.9985
TREND_BREAK_MOM60 = -20
RE_COOL = 20
RE_MOM60 = 25
RE_SLICE = 230
MAX_REENTRIES = 6
FAIL_BPS = 30
FAIL_WINDOW = 45
DD_BREAKER = 0.06
DD_COOL = 120
LOSE_HALT_STREAK = 3
LOSE_HALT_BARS = 240
NO_BUY_AFTER = 1360
FORCE_TRADE_BAR = 1100
BUY_SLIP_BPS = 80
SELL_SLIP_BPS = 400


def ema_update(prev, value, n):
    k = 2.0 / (n + 1)
    return value if prev is None else value * k + prev * (1.0 - k)


class Bot:
    def __init__(self):
        self.closes = []
        self.e60 = None
        self.e240 = None
        self.trades = 0
        self.pending = {}
        self.seq_ids = {}
        self.core_started = False
        self.stopped = False
        self.cool = 0
        self.peak = None
        self.break_level = None
        self.reentry_j = None
        self.reentries = 0
        self.last_buy_j = -999
        self.eq_peak = 1000 * USD
        self.leg_entry_eq = None
        self.lose_streak = 0
        self.halt_until = -1

    def _cid(self, prefix):
        n = self.seq_ids.get(prefix, 0) + 1
        self.seq_ids[prefix] = n
        return "%s%d" % (prefix, n)

    def _mom(self, n):
        if len(self.closes) > n:
            return (self.closes[-1] / self.closes[-n - 1] - 1.0) * 10000.0
        return 0.0

    def _confirmed(self, mom240):
        return self.e60 > self.e240 and mom240 > 0

    def _trail_bps(self):
        cs = self.closes[-(VOL_N + 1):]
        if len(cs) < 31:
            hourly = 56.0
        else:
            ss = 0.0
            for i in range(1, len(cs)):
                r = math.log(cs[i] / cs[i - 1])
                ss += r * r
            hourly = (ss / (len(cs) - 1)) ** 0.5 * math.sqrt(60) * 10000.0
        return min(TRAIL_MAX, max(TRAIL_MIN, TRAIL_MULT * hourly))

    def _process_fills(self, state, batch, j):
        for f in batch.get("fills", []):
            cid = f.get("client_id", "")
            if cid.startswith("_"):
                continue
            info = self.pending.pop(cid, None)
            if f.get("status") != "filled" or info is None:
                continue
            self.trades += 1
            kind = info[0]
            if kind == "core":
                if not self.core_started:
                    self.core_started = True
                    self.leg_entry_eq = state.equity
                    self.peak = None
                if info[1]:
                    self.stopped = False
                    self.break_level = info[2]
                    self.reentry_j = info[3]
                    self.reentries += 1
                    self.leg_entry_eq = state.equity
                    self.peak = None
            elif kind == "all":
                self.stopped = True
                self.cool = info[1]
                self.peak = None
                self.break_level = None
                self.reentry_j = None
                if self.leg_entry_eq is not None and state.equity < self.leg_entry_eq:
                    self.lose_streak += 1
                else:
                    self.lose_streak = 0
                if self.lose_streak >= LOSE_HALT_STREAK:
                    self.halt_until = j + LOSE_HALT_BARS

    def _buy(self, state, usd, info):
        amt = min(usd * USD, state.cash, state.weight_room(SYM))
        if amt < 20 * USD:
            return None
        cid = self._cid("c")
        self.pending[cid] = info
        return {"side": "buy", "client_id": cid, "symbol": SYM,
                "notional_quote_units": amt, "max_slippage_bps": BUY_SLIP_BPS}

    def _sell_all(self, qty, cool):
        if qty <= 0:
            return None
        cid = self._cid("v")
        self.pending[cid] = ("all", cool)
        return {"side": "sell", "client_id": cid, "symbol": SYM,
                "qty": qty, "max_slippage_bps": SELL_SLIP_BPS}

    def on_batch(self, state, batch):
        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == SYM:
                bar = b
        if bar is None:
            return []
        j = state.seq - state.warmup_bars
        self._process_fills(state, batch, j)
        c = float(int(bar["c"]))
        self.closes.append(c)
        self.e60 = ema_update(self.e60, c, 60)
        self.e240 = ema_update(self.e240, c, 240)
        if state.warming_up:
            return []
        if self.cool > 0:
            self.cool -= 1
        self.eq_peak = max(self.eq_peak, state.equity)
        pos = state.positions.get(SYM)
        pos_qty = pos.qty if pos else 0
        core_val = state.value(SYM, pos_qty) if pos_qty > 0 else 0
        mom60 = self._mom(60)
        mom240 = self._mom(240)
        confirmed = self._confirmed(mom240)

        if pos_qty > 0 and core_val > 50 * USD:
            self.peak = c if self.peak is None else max(self.peak, c)
            trail = (c / self.peak - 1.0) * 10000.0 <= -self._trail_bps()
            fail = (self.break_level is not None and self.reentry_j is not None
                    and j - self.reentry_j <= FAIL_WINDOW
                    and (c / self.break_level - 1.0) * 10000.0 <= -FAIL_BPS)
            tbreak = c < self.e240 * TREND_BREAK_FRAC and mom60 < TREND_BREAK_MOM60
            eq_dd = self.eq_peak > 0 and (1.0 - state.equity / self.eq_peak) >= DD_BREAKER
            if trail or fail or tbreak or eq_dd:
                order = self._sell_all(pos_qty, DD_COOL if eq_dd else RE_COOL)
                if order:
                    return [order]

        target = TARGET_FRAC * state.equity
        if not confirmed and not self.stopped:
            target = UNCONFIRMED_FRAC * state.equity
        if self.lose_streak >= 1:
            target *= 0.5

        want = False
        is_re = False
        lvl = None
        if j <= self.halt_until:
            want = False
        elif not self.core_started:
            if j >= ENTRY_MIN_BAR and c > self.e60 and mom60 > ENTRY_MOM60 and c > self.e240 * ENTRY_E240_FRAC:
                want = True
            elif j >= 10 and mom60 > EARLY_MOM60 and c > self.e60 * 1.001:
                want = True
            elif j >= FALLBACK_BAR and c > self.e240 and mom240 > FALLBACK_MOM240:
                want = True
            elif j >= CATCHUP_BAR and c > self.e240 * CATCHUP_E240_FRAC and mom60 > 0:
                want = True
        elif self.stopped and self.cool == 0 and self.reentries < MAX_REENTRIES:
            if confirmed and c > self.e60 and mom60 > RE_MOM60 and c >= self.e240 * 0.999:
                want = True
                is_re = True
                lvl = c
        elif self.core_started and not self.stopped:
            want = True
            if self.break_level is not None and c < self.break_level * 0.999:
                want = False

        if want and core_val < target and j < NO_BUY_AFTER and j - self.last_buy_j >= SLICE_GAP:
            order = self._buy(state, RE_SLICE if is_re else SLICE_USD, ("core", is_re, lvl, j))
            if order:
                self.last_buy_j = j
                return [order]

        if self.trades == 0 and not self.pending and j >= FORCE_TRADE_BAR and j < NO_BUY_AFTER:
            order = self._buy(state, 110, ("core", False, None, j))
            if order:
                self.last_buy_j = j
                return [order]
        return []


_bot = Bot()
makefun_bars.run(_bot.on_batch)
