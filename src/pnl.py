"""Pure functions: payouts from resolutions, and profit per wallet per market from fills."""
from collections import defaultdict


def payouts_from_resolutions(resolutions):
    """{(condition_id, outcome_index): USDC paid per share} for resolved conditions."""
    out = {}
    for r in resolutions:
        cid = (r.get("condition_id") or r.get("conditionId") or r.get("condition") or "").lower()
        if r.get("status") == "resolved" and r.get("payouts"):
            pays = [float(p) / 1e6 for p in r["payouts"]]  # API gives micro-USDC per share
            if abs(sum(pays) - 1.0) > 1e-3:
                raise ValueError(f"payouts for {cid} sum to {sum(pays)}, expected 1.0: {r['payouts']}")
            for idx, p in enumerate(pays):
                out[(cid, idx)] = p
    return out


def wallet_market_pnl(trades, payout):
    """Profit per (wallet, condition): sell cash - buy cash + shares held at resolution * payout.

    Returns (pnl dict, set of condition ids with no payout, set with unlabeled fills).
    Conditions with any unlabeled fill (outcome_index 999) are left out of pnl, since
    their profit can't be computed. Splits, merges and redemptions are not in the
    trades feed, so market makers' numbers are approximate.
    """
    cash, shares, unlabeled = defaultdict(float), defaultdict(float), set()
    for t in trades:
        cid = t["condition_id"].lower()
        oi = int(t["outcome_index"])
        if oi == 999:
            unlabeled.add(cid)
            continue
        if t["side"] not in ("BUY", "SELL"):
            raise ValueError(f"unknown side {t['side']!r} in {cid}")
        key = (t["proxy_wallet"].lower(), cid, oi)
        size, price = float(t["size"]), float(t["price"])
        sign = -1 if t["side"] == "BUY" else 1
        cash[key] += sign * size * price
        shares[key] -= sign * size
    pnl, unresolved = defaultdict(float), set()
    for (w, cid, oi), c in cash.items():
        if cid in unlabeled:
            continue
        p = payout.get((cid, oi))
        if p is None:
            unresolved.add(cid)
            continue
        pnl[(w, cid)] += c + shares[(w, cid, oi)] * p
    return dict(pnl), unresolved, unlabeled


def market_sums(pnl):
    """Sum of all wallets' profit per market. Near 0 = we saw both sides of every fill."""
    out = defaultdict(float)
    for (_, cid), v in pnl.items():
        out[cid] += v
    return dict(out)
