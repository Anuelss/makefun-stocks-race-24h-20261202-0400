"""Stocks race bot — tokenized US stocks (NVDAX, QQQX, SPYX, TSLAX) on 1-minute bars.

Strategy: a two-leg trend ladder (120/240-bar trailing returns) in $125 chunks,
long only, pure stdlib, deterministic. A leg buys when the symbol's trailing
return over its lookback clears its buy threshold, and sells the lot on
reversal, take-profit, stop-loss or max-hold. A trend gate applies to every
buy (and as an exit): only buy while the 120-bar return is above +60 bps,
sell everything when it falls to -70 bps — this keeps the bot flat when the
trend turns down. A pace guard keeps filled trades on the pace needed for the
20-trade guardrail by rotating the oldest lot into the strongest symbol when
behind pace.

Costs: every round trip pays ~30-35 bps (10 bps fee each way + 5 bps slippage
each way + a few bps of pool impact on $125 chunks), so thresholds sit above it.
No clock, no environment, no network, no randomness: every decision is integer
math on the closes the harness sent, so two runs on the same data agree exactly.
See STRATEGY.md for the search history and the dev-window grade.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

BPS = 10_000
MAX_SLIPPAGE_BPS = 10_000
SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

PARAMS = {
    "mode": "ladder",  # ladder | hold | momentum
    "chunk_usd": 125,
    "pace_chunk_usd": 0,  # 0 = same as chunk_usd
    "legs": [
        {"look": 120, "buy": 100, "sell": -120, "tp": 250, "sl": 120, "hold": 1440, "dir": 1},
        {"look": 240, "buy": 150, "sell": -200, "tp": 400, "sl": 200, "hold": 1440, "dir": 1},
    ],
    "buy_gate_look": 120,
    "buy_gate_min": 60,
    "exit_gate_look": 120,
    "exit_gate_max": -70,
    "pace_every": 30,
    "pace_start": 120,
    "pace_target_trades": 20,
    "pace_window_bars": 1440,
    "pace_deadline_bars": 720,
    # Pace lots ride their own leg (never a signal leg's slot) with their own exits.
    "pace_leg": {"look": 30, "buy": 0, "sell": -50, "tp": 80, "sl": 60, "hold": 240, "dir": 1},
}

# --- module state (reset per run) -------------------------------------------
_closes = {}    # symbol -> list of closes by seq (None before first bar)
_lots = {}      # symbol -> list of lots {leg, qty, entry, seq}
_pending = {}   # client_id -> (symbol, leg, notional) for buys awaiting fill
_trades = 0     # filled orders seen
_seq = -1
_cid = 0
_mom_entering = None  # momentum mode: symbols to buy on the batch after a sell batch


def reset():
    global _closes, _lots, _pending, _trades, _seq, _cid, _mom_entering
    _closes = {s: [] for s in SYMBOLS}
    _lots = {s: [] for s in SYMBOLS}
    _pending = {}
    _trades = 0
    _seq = -1
    _cid = 0
    _mom_entering = None


def _next_id():
    global _cid
    _cid += 1
    return "m%d" % _cid


def _ret(sym, look):
    """Trailing return in bps of sym's latest close vs `look` batches ago, or None."""
    hist = _closes.get(sym, [])
    if len(hist) <= look:
        return None
    now = hist[-1]
    then = hist[-1 - look]
    if now is None or then is None or then == 0:
        return None
    return (now - then) * BPS // then


def _apply_fills(batch):
    """Fold the batch's fills into lots / trade count."""
    global _trades
    for f in batch.get("fills", []) or []:
        if f.get("status") != "filled":
            _pending.pop(f.get("client_id"), None)
            continue
        _trades += 1
        cid = f.get("client_id")
        pend = _pending.pop(cid, None)
        if f.get("side") == "buy":
            if pend is None:
                continue
            sym, leg, _notional = pend
            _lots[sym].append(
                {"leg": leg, "qty": int(f["qty"]), "entry": int(f["price"]), "seq": _seq}
            )
        else:
            # A sell removes its qty from the lots FIFO, whether or not the
            # sell itself was tracked in _pending (sells are not).
            sym = f.get("symbol")
            qty_left = int(f["qty"])
            lots = _lots[sym]
            while qty_left > 0 and lots:
                lot = lots[0]
                if lot["qty"] <= qty_left:
                    qty_left -= lot["qty"]
                    lots.pop(0)
                else:
                    lot["qty"] -= qty_left
                    qty_left = 0


def _lot_qty(sym):
    return sum(l["qty"] for l in _lots.get(sym, []))


def _high(sym, look):
    """Max close over the `look` batches before the latest, or None."""
    hist = _closes.get(sym, [])
    if len(hist) <= look:
        return None
    window = [c for c in hist[-1 - look:-1] if c is not None]
    return max(window) if window else None


def _low(sym, look):
    """Min close over the `look` batches before the latest, or None."""
    hist = _closes.get(sym, [])
    if len(hist) <= look:
        return None
    window = [c for c in hist[-1 - look:-1] if c is not None]
    return min(window) if window else None


def _decide_ladder(state):
    orders = []
    spent = 0  # buy notionals already in this reply
    p = PARAMS
    chunk = p["chunk_usd"] * 1_000_000

    # --- exits: per lot, reversal / TP / SL / max-hold -----------------------
    for sym in SYMBOLS:
        close = state.close(sym)
        if close is None:
            continue
        held = state.positions.get(sym)
        held_qty = held.qty if held else 0
        for lot in list(_lots.get(sym, [])):
            if lot["leg"] == "pace":
                leg = p["pace_leg"]
            else:
                leg = p["legs"][lot["leg"]]
            ret = _ret(sym, leg["look"])
            pnl_bps = (close - lot["entry"]) * BPS // lot["entry"] if lot["entry"] else 0
            sell = False
            if leg.get("kind") == "donchian":
                # Trailing stop from the lot's peak close; or a new N-bar low.
                peak = lot.get("peak", lot["entry"])
                if close > peak:
                    lot["peak"] = close
                    peak = close
                if (peak - close) * BPS // peak >= leg.get("trail", 80):
                    sell = True
                lo = _low(sym, leg.get("low_look", 60))
                if lo is not None and close <= lo:
                    sell = True
            else:
                if ret is not None:
                    if leg.get("dir", 1) > 0:
                        if ret <= leg["sell"]:
                            sell = True
                    elif ret >= -leg["sell"]:
                        sell = True
            if pnl_bps >= leg["tp"] or pnl_bps <= -leg["sl"]:
                sell = True
            if _seq - lot["seq"] >= leg["hold"]:
                sell = True
            # Regime exit: long-term trend has turned down — get flat.
            if p.get("exit_gate_look"):
                greg = _ret(sym, p["exit_gate_look"])
                if greg is not None and greg <= p.get("exit_gate_max", -80):
                    sell = True
            if sell and held_qty > 0:
                qty = min(lot["qty"], held_qty)
                if qty > 0:
                    orders.append(
                        {"side": "sell", "symbol": sym, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS,
                         "client_id": _next_id()}
                    )
                    held_qty -= qty
    # --- entries: one lot per leg per symbol --------------------------------
    # Rank symbols by 120-bar return so the strongest gets scarce cash first.
    rank = sorted(SYMBOLS, key=lambda s: -(_ret(s, 120) if _ret(s, 120) is not None else -10**9))
    for sym in rank:
        close = state.close(sym)
        if close is None:
            continue
        for li, leg in enumerate(p["legs"]):
            held_legs = [l for l in _lots.get(sym, []) if l["leg"] == li]
            max_lots = leg.get("max_lots", 1)
            if len(held_legs) >= max_lots:
                continue
            if held_legs and _seq - max(l["seq"] for l in held_legs) < leg.get("min_gap", 0):
                continue
            ret = _ret(sym, leg["look"])
            if ret is None and leg.get("kind") != "donchian":
                continue
            if leg.get("kind") == "donchian":
                # Breakout: latest close above every close of the prior look bars.
                hi = _high(sym, leg["look"])
                if hi is None or close <= hi:
                    continue
            elif leg.get("dir", 1) > 0:
                if ret < leg["buy"]:
                    continue
            else:
                if ret > -leg["buy"]:
                    continue
            # Regime gate: only buy when the long-term trend is not down.
            if p.get("buy_gate_look"):
                greg = _ret(sym, p["buy_gate_look"])
                if greg is None or greg <= p.get("buy_gate_min", 0):
                    continue
            room = state.weight_room(sym)
            cash_left = state.cash - spent
            amount = min(chunk, room, cash_left)
            if amount < 25_000_000:  # $25 minimum sensible chunk
                continue
            cid = _next_id()
            _pending[cid] = (sym, li, amount)
            orders.append(
                {"side": "buy", "symbol": sym, "notional_quote_units": amount,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}
            )
            spent += amount
    # --- pace insurance: stay on pace for the 20-trade guardrail ------------
    # Front-loaded: bank the 20 trades by pace_deadline_bars (the uptrend half
    # is where trades are safe; the downtrend half blocks new buys).
    deadline = p.get("pace_deadline_bars", p["pace_window_bars"] // 2)
    if _seq + 1 < deadline:
        need = (_seq + 1) * p["pace_target_trades"] // deadline
    else:
        need = p["pace_target_trades"]
    if (
        _seq >= p["pace_start"]
        and _seq % p["pace_every"] == 0
        and _trades < need
        and len(orders) < 16
    ):
        # Rotate the oldest lot into the strongest symbol (different if possible);
        # from flat, just buy the strongest symbol.
        oldest = None
        for sym in SYMBOLS:
            for lot in _lots.get(sym, []):
                if oldest is None or lot["seq"] < oldest[1]["seq"]:
                    oldest = (sym, lot)
        sold_sym = None
        if oldest is not None:
            sym, lot = oldest
            sold_sym = sym
            held = state.positions.get(sym)
            held_qty = held.qty if held else 0
            qty = min(lot["qty"], held_qty)
            if qty > 0:
                orders.append(
                    {"side": "sell", "symbol": sym, "qty": qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS,
                     "client_id": _next_id()}
                )
        # Buy the strongest 120-bar symbol that is not the one just sold.
        cands = [s for s in rank if s != sold_sym]
        for cand in cands:
            if state.close(cand) is None:
                continue
            if p.get("buy_gate_look"):
                greg = _ret(cand, p["buy_gate_look"])
                if greg is None or greg <= p.get("buy_gate_min", 0):
                    continue
            room = state.weight_room(cand)
            cash_left = state.cash - spent
            pchunk = (p.get("pace_chunk_usd") or p["chunk_usd"]) * 1_000_000
            amount = min(pchunk, room, cash_left)
            if amount < 25_000_000:
                continue
            li = "pace"  # pace buys ride their own leg, never a signal leg's slot
            cid = _next_id()
            _pending[cid] = (cand, li, amount)
            orders.append(
                {"side": "buy", "symbol": cand, "notional_quote_units": amount,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}
            )
            spent += amount
            break
    return orders[:16]


def _decide_hold(state):
    """Buy-and-hold calibration: equal $250 slices on the first batch."""
    if _seq != 0:
        return []
    orders = []
    per = state.cash // 4
    for sym in SYMBOLS:
        cid = _next_id()
        _pending[cid] = (sym, 0, per)
        orders.append(
            {"side": "buy", "symbol": sym, "notional_quote_units": per,
             "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}
        )
    return orders


def _decide_momentum(state):
    """Kit momentum baseline re-implemented for sim calibration (top-3 by 24-bar
    return, rebalance every 24 bars)."""
    global _mom_entering
    if _mom_entering is not None:
        want = _mom_entering
        _mom_entering = None
        return _momentum_buys(state, want)
    if _seq < 24 or _seq % 24 != 0:
        return []
    ranked = sorted(
        SYMBOLS,
        key=lambda s: -(_ret(s, 24) if _ret(s, 24) is not None else -10**9),
    )
    want = ranked[:3]
    orders = []
    for sym in SYMBOLS:
        held = state.positions.get(sym)
        if held and held.qty > 0 and sym not in want:
            orders.append(
                {"side": "sell", "symbol": sym, "qty": held.qty,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS,
                 "client_id": _next_id()}
            )
    if orders:
        _mom_entering = want
        return orders
    return _momentum_buys(state, want)


def _momentum_buys(state, want):
    coming = [s for s in want if not (state.positions.get(s) and state.positions[s].qty > 0)]
    if not coming:
        return []
    per = state.cash // len(coming)
    room_each = 5000 * state.equity // BPS
    amount = min(per, room_each)
    if amount < 1_000_000:
        return []
    orders = []
    for sym in coming:
        cid = _next_id()
        _pending[cid] = (sym, 0, amount)
        orders.append(
            {"side": "buy", "symbol": sym, "notional_quote_units": amount,
             "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid}
        )
    return orders


def decide(state, batch=None):
    """One reply's orders for the batch just applied to `state`."""
    global _seq
    if state.warming_up:
        return []
    _seq = state.seq
    for sym in SYMBOLS:
        _closes[sym].append(state.close(sym))
    if batch is not None:
        _apply_fills(batch)
    mode = PARAMS["mode"]
    if mode == "hold":
        return _decide_hold(state)
    if mode == "momentum":
        return _decide_momentum(state)
    return _decide_ladder(state)


def on_batch(state, batch):
    return decide(state, batch)


if __name__ == "__main__":
    reset()
    makefun_bars.run(on_batch)
