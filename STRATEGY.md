# STRATEGY.md — makefun-stocks-race-24h-20261202-0400

## What the bot does

A long-only, deterministic trend bot for the four tokenized stocks (NVDAX,
QQQX, SPYX, TSLAX) on 1-minute bars, $1,000 paper start. It speaks
agent-fun/bars-replay/v1 through the kit's Python SDK shim
(`vendor/makefun_bars.py`, a byte-for-byte copy of the kit's
`sdk/makefun_bars.py`).

## Rules of the game (from the kit's RULES.txt)

- A round trip costs ~30–35 bps on $125 chunks (10 bps fee each way + 5 bps
  modelled slippage each way + a few bps of constant-product impact against
  the bar's pool depth). Any trade must catch a larger move than that.
- The dev gate needs net PnL > $0 on the frozen 24 h dev window; the race
  needs ≥ 20 trades and max drawdown ≤ 25%.
- The dev window is two regimes: the first half trends up (NVDAX +322 bps,
  TSLAX +178 bps, concentrated in one burst around bars 360–480) and the
  second half trends down (NVDAX −288 bps). QQQX and SPYX barely move all
  day. Active strategies that churn lose to fees in both halves; the winning
  shape is: ride the uptrend, get flat when it turns, trade rarely.

## The strategy (final config, graded)

Two trend legs per symbol, $125 chunks, one lot per leg per symbol:

| leg | lookback | buy when trailing ret ≥ | sell on reversal ≤ | take-profit | stop-loss | max hold |
|-----|----------|------------------------|--------------------|-------------|-----------|----------|
| mid | 120 bars | +100 bps | −120 bps | +250 bps | −120 bps | 1440 bars |
| slow| 240 bars | +150 bps | −200 bps | +400 bps | −200 bps | 1440 bars |

Plus a trend gate, applied to every buy (legs and pace alike) and as an
exit:

- **Buy gate:** only buy a symbol while its trailing 120-bar return is
  above +60 bps.
- **Exit gate:** sell every lot of a symbol when its trailing 120-bar
  return falls to −70 bps or below.

The gate is what keeps the bot flat through the down half: on the dev
window it trades 28 times, almost all in the first half (26), and only
twice in the second half.

**Pace insurance:** the guardrail needs ≥ 20 trades. If filled trades fall
behind the pace needed to reach 20 by bar 720, every 30 bars the bot
rotates its oldest lot into the strongest 120-bar symbol (or buys the
strongest symbol from flat). Pace lots ride their own leg (30-bar lookback,
sell −50 bps, TP +80 bps, SL −60 bps, max hold 240 bars) so they never
block a signal leg's slot.

**Sizing and safety:** buys are capped by the 50%-of-equity weight cap
(`state.weight_room`) and by cash on hand; sells never exceed the held
quantity; `max_slippage_bps` is left wide (10,000) like the kit baselines
because fills are at the next bar's open and the impact on $125 chunks is
a few bps. Orders are at most 16 per reply; client ids come from one
counter (`m1, m2, …`) so they never collide with the SDK's own ids.

**Determinism:** integer math on closes only. No clock, no environment, no
network, no randomness. Two runs on the same data produce byte-identical
action logs (verified with `grade-local`, twice).

## What was tried and dropped (offline sim, exact replica of the harness
fill math — validated against `grade-local` on the kit momentum baseline:
sim −$35.93 / 75 trades vs grade −$36.40 / 75 trades)

- Kit momentum baseline (top-3 by 24-bar return, rebalance every 24 bars):
  −$36.40, 75 trades — churns itself to death on whipsaws.
- Fast legs (30-bar, tight stops): −$11 to −$19 — stopped out repeatedly
  inside the uptrend.
- Mean-reversion legs and dip-buying: −$0.2 to −$19 — the dips keep dipping
  in the down half; only the heavily gated dip variant breaks even.
- Pyramiding (up to 3 lots per leg): dilutes entries, worse than one lot.
- Donchian breakout (new 120-bar high + trailing stop): −$2.1 to −$4.2 —
  by the time a new 120-bar high prints, the burst is mostly over.
- Slow legs without the gate: −$2 to −$3 — they ride the uptrend, then
  ride the downtrend too.

## Dev-window result (kit `grade-local --driver process`, two runs)

- Net PnL **+$0.87**, 28 trades, max drawdown 0.71%, fees $3.50,
  0 rejected orders. Action logs byte-identical across the two runs.
- First half +$2.64 (28 trades), second half −$0.96 (2 trades).
- Honest assessment: the margin is thin (+$0.87 on $1,000). The edge is
  not a strong predictive signal — it is cost discipline (few trades,
  flat in downtrends). On the unseen race window the same discipline is
  the point: in a down or flat race it should end near $0 instead of
  bleeding fees, and in an up race it rides the trend. That is worth more
  than a churned −$10..−$40, which is where most trend bots land.
