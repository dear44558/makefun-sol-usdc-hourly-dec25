"""makefun-sol-usdc-hourly-dec25: contrarian hourly Solana paper bot (bars-replay/v1).

Paper money only, deterministic, standard library only. Hourly crypto
bars mean-revert more than they trend after fees, so this bot ranks the
universe by blended trailing return and holds the weakest 2 names at
equal weight, rebalancing every 9 bars. Exposure scales down
when the median symbol has already run up (buy broad dips at full
size, de-risk into broad strength). No stop-loss: exits happen only
at rebalances when a name has recovered out of the weakest 2.
Turnover is kept low because each side pays fees plus slippage.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACKS = ((3, 0.3), (9, 0.4), (18, 0.3))  # (bars, weight) trailing-return blend
TOP_N = 2
REBALANCE_EVERY = 9
MIN_GAP = 0.02  # skip top-ups under 2% of equity
MAX_SLIPPAGE_BPS = 300

closes = {}
last_rebalance = -10 ** 9


def blended(series):
    n = len(series)
    if n < 4 or series[-1] <= 0:
        return None
    total_w = 0.0
    acc = 0.0
    for lookback, weight in LOOKBACKS:
        if n > lookback and series[-1 - lookback] > 0:
            acc += weight * (series[-1] / series[-1 - lookback] - 1.0)
            total_w += weight
    if total_w == 0.0:
        return series[-1] / series[0] - 1.0 if series[0] > 0 else None
    return acc / total_w


def exposure(median_score):
    if median_score > 0.02:
        return 0.35
    if median_score > 0.005:
        return 0.60
    return 1.0


def on_batch(state, batch):
    global last_rebalance
    for bar in batch.get("bars", []):
        closes.setdefault(bar["symbol"], []).append(float(bar["c"]) / 10 ** state.symbols[bar["symbol"]]["price_scale"])
    if state.warming_up:
        return []
    seq = state.seq - state.warmup_bars
    if seq - last_rebalance < REBALANCE_EVERY and state.positions:
        return []
    symbols = sorted(closes)
    if not symbols or state.equity <= 0:
        return []
    scores = {s: blended(closes[s]) for s in symbols}
    known = [s for s in symbols if scores[s] is not None]
    if known:
        ranked = sorted(known, key=lambda s: (scores[s], s))
        targets = ranked[:TOP_N]
        expo = exposure(statistics.median(scores[s] for s in known))
    else:
        targets = symbols
        expo = 1.0
    last_rebalance = seq
    orders = []
    for sym in sorted(state.positions):
        if sym not in targets and state.positions[sym].qty > 0:
            orders.append({"side": "sell", "symbol": sym,
                            "qty": state.positions[sym].qty,
                            "max_slippage_bps": MAX_SLIPPAGE_BPS})
    per_name = int(state.equity * expo / max(len(targets), 1))
    cash = state.cash
    for sym in targets:
        held = state.positions.get(sym)
        held_value = state.value(sym, held.qty) if held else 0
        gap = per_name - held_value
        if gap <= MIN_GAP * state.equity:
            continue
        amount = min(gap, cash, state.weight_room(sym))
        if amount <= 0:
            continue
        orders.append({"side": "buy", "symbol": sym,
                        "notional_quote_units": int(amount),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS})
        cash -= int(amount)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
