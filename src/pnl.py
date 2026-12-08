"""Pure functions: payouts from resolutions, and profit per wallet per market from fills."""
from collections import defaultdict


def payouts_from_resolutions(resolutions):
    """{(condition_id, outcome_index): USDC paid per share} for resolved conditions."""
    out = {}
    for r in resolutions:
        cid = r.get("condition_id") or r.get("conditionId") or r.get("condition")
        if r.get("status") == "resolved" and r.get("payouts"):
            for idx, p in enumerate(r["payouts"]):
                out[(cid, idx)] = p / 1e6  # API gives micro-USDC per share
    return out


def wallet_market_pnl(trades, payout):
    """Profit per (wallet, condition): sell cash - buy cash + shares held at resolution * payout.

    Returns (pnl dict, set of condition ids with no payout). Splits, merges and
    redemptions are not in the trades feed, so market makers' numbers are approximate.
    """
    cash, shares = defaultdict(float), defaultdict(float)
    for t in trades:
        key = (t["proxy_wallet"], t["condition_id"], int(t["outcome_index"]))
        size, price = float(t["size"]), float(t["price"])
        sign = -1 if t["side"] == "BUY" else 1
        cash[key] += sign * size * price
        shares[key] -= sign * size
    pnl, unresolved = defaultdict(float), set()
    for (w, cid, oi), c in cash.items():
        p = payout.get((cid, oi))
        if p is None:
            unresolved.add(cid)
            continue
        pnl[(w, cid)] += c + shares[(w, cid, oi)] * p
    return dict(pnl), unresolved


def market_sums(pnl):
    """Sum of all wallets' profit per market. Near 0 = we saw both sides of every fill."""
    out = defaultdict(float)
    for (_, cid), v in pnl.items():
        out[cid] += v
    return dict(out)
