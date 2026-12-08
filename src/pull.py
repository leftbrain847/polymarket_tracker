"""Pull one month of resolved markets: every wallet's fills, rolled up to one row per wallet per market outcome.

Usage: python src/pull.py YYYY-MM
Writes out/markets_YYYY-MM.csv.gz, positions_YYYY-MM.csv.gz, resolutions_YYYY-MM.csv.gz, report_YYYY-MM.txt
"""
import csv
import gzip
import json
import os
import sys
import time
from collections import defaultdict

import api
from config import CONFIG as C, category_of


def month_bounds(month):
    y, m = map(int, month.split("-"))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return f"{y:04d}-{m:02d}-01", f"{ny:04d}-{nm:02d}-01"


def plan_batches(markets, cfg=C):
    """Big markets alone (so a page cap only hits them), the rest in batches of cfg.batch_size."""
    big = [m for m in markets if m["volume"] >= cfg.big_market_usd]
    small = [m for m in markets if m["volume"] < cfg.big_market_usd]
    batches = [[m["cid"]] for m in big]
    for i in range(0, len(small), cfg.batch_size):
        batches.append([m["cid"] for m in small[i:i + cfg.batch_size]])
    return batches


class Positions:
    """Rolls fills up to (wallet, condition, outcome): buy cash/shares, sell cash/shares, fills, first/last time."""

    def __init__(self):
        self.p = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0, 10 ** 12, 0, 0])

    def add(self, rows, keep=None, payout=None):
        """payout {cid: [per-outcome payout]} lets each fill be scored: a buy below the payout or a sell above it wins."""
        for t in rows:
            cid = t["condition_id"].lower()
            if keep is not None and cid not in keep:
                continue
            side = t["side"]
            if side not in ("BUY", "SELL"):
                raise SystemExit(f"FAIL: unknown side {side!r} in {cid}")
            a = self.p[(t["proxy_wallet"].lower(), cid, int(t["outcome_index"]))]
            size, price, ts = float(t["size"]), float(t["price"]), int(t["timestamp"])
            if side == "BUY":
                a[0] += size * price
                a[1] += size
            else:
                a[2] += size * price
                a[3] += size
            a[4] += 1
            a[5] = min(a[5], ts)
            a[6] = max(a[6], ts)
            pays = (payout or {}).get(cid)
            if pays and int(t["outcome_index"]) < len(pays):
                pv = pays[int(t["outcome_index"])]
                a[7] += (price < pv) if side == "BUY" else (price > pv)

    def drop(self, cids):
        for k in [k for k in self.p if k[1] in cids]:
            del self.p[k]

    def unbalanced(self, tol=0.01):
        """Markets where outcomes' net shares, summed over all wallets, differ.

        Shares are minted and merged as full sets, so summed over all wallets each outcome's net shares
        should be equal. A failure means fills are missing or sides are not wallet-relative.
        """
        net = defaultdict(lambda: defaultdict(float))
        for (_, cid, oi), a in self.p.items():
            net[cid][oi] += a[1] - a[3]
        bad = set()
        for cid, by in net.items():
            vals = list(by.values())
            scale = max(1.0, max(abs(v) for v in vals))
            # equal across outcomes is the invariant (merges, which aren't in the feed, can push all below 0 together)
            if len(vals) > 1 and max(vals) - min(vals) > tol * scale:
                bad.add(cid)
        return bad


def payouts_for(res_rows, gamma_by_cid):
    """{cid: (payout list, source)}. Data API payouts first; Gamma's final prices if those are missing."""
    out = {}
    for r in res_rows:
        cid = (r.get("condition_id") or "").lower()
        if r.get("status") == "resolved" and r.get("payouts"):
            pays = [float(p) / 1e6 for p in r["payouts"]]
            if abs(sum(pays) - 1) < 1e-6:  # anything else (e.g. [1, 0] in whole units) falls back to Gamma
                out[cid] = (pays, "payouts")
    for cid, m in gamma_by_cid.items():
        if cid in out:
            continue
        try:
            prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
        except (ValueError, TypeError):
            continue
        if prices and abs(sum(prices) - 1) < 1e-6 and all(p in (0.0, 1.0) or 0.49 < p < 0.51 for p in prices):
            out[cid] = (prices, "gamma_final_price")
    return out


def write_gz(path, header, rows):
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main(month):
    t0 = time.time()
    os.makedirs(C.out_dir, exist_ok=True)
    start, end = month_bounds(month)
    raw = api.fetch_markets(start, end)
    gamma = {}
    markets = []
    for m in raw:
        cid = m["conditionId"].lower()
        gamma[cid] = m
        ev = (m.get("events") or [{}])[0] or {}
        text = " ".join([m.get("question") or "", ev.get("title") or "", m.get("slug") or ""])
        markets.append({"cid": cid, "question": m.get("question") or "", "volume": float(m.get("volumeNum") or 0),
                        "end": (m.get("endDate") or "")[:19], "slug": m.get("slug") or "",
                        "event": ev.get("title") or "", "category": category_of(text),
                        "outcomes": m.get("outcomes") or "[]", "neg_risk": bool(m.get("negRisk"))})
    outside = [m for m in markets if not (start <= m["end"][:10] < end)]
    markets = [m for m in markets if start <= m["end"][:10] < end]  # guard in case Gamma ignores the date filter
    keep = {m["cid"] for m in markets}

    res = api.fetch_resolutions(sorted(keep))  # results first, so each fill can be scored as it streams in
    pays = payouts_for(res, {c: gamma[c] for c in keep})
    pay_only = {c: v[0] for c, v in pays.items()}
    pos = Positions()
    fills, truncated = 0, set()
    batches = plan_batches(markets)
    skipped = set()
    for i, b in enumerate(batches):
        if time.time() - t0 > C.time_budget_s:
            skipped.update(b)
            continue
        n, trunc = api.fetch_trades(b, lambda rows: pos.add(rows, keep, pay_only))
        fills += n
        if trunc:
            truncated.update(b)
            pos.drop(set(b))
        if i % 50 == 0:
            print(f"{month}: batch {i + 1}/{len(batches)}, {fills:,} fills, {time.time() - t0:,.0f}s", flush=True)

    truncated |= skipped
    pos.drop(skipped)
    unbalanced = pos.unbalanced()

    p = f"{C.out_dir}/"
    write_gz(p + f"markets_{month}.csv.gz",
             ["cid", "question", "volume", "end", "slug", "event", "category", "outcomes", "neg_risk", "truncated",
              "unbalanced"],
             [[m["cid"], m["question"], m["volume"], m["end"], m["slug"], m["event"], m["category"],
               m["outcomes"], int(m["neg_risk"]), int(m["cid"] in truncated), int(m["cid"] in unbalanced)] for m in markets])
    write_gz(p + f"resolutions_{month}.csv.gz", ["cid", "payouts", "source"],
             [[c, json.dumps(v[0]), v[1]] for c, v in pays.items()])
    write_gz(p + f"positions_{month}.csv.gz",
             ["wallet", "cid", "outcome", "buy_cash", "buy_sh", "sell_cash", "sell_sh", "fills", "first_ts", "last_ts", "win_fills"],
             [[w, c, o, round(a[0], 4), round(a[1], 4), round(a[2], 4), round(a[3], 4), a[4], a[5], a[6], a[7]]
              for (w, c, o), a in pos.p.items()])
    src = defaultdict(int)
    for v in pays.values():
        src[v[1]] += 1
    run = os.environ.get("GITHUB_RUN_ID", "local")
    report = (f"run={run}\n{month}: {len(markets)} markets >= ${C.min_volume_usd:,.0f}, {len(batches)} batches, {fills:,} fills, "
              f"{len({k[0] for k in pos.p}):,} wallets, {len(truncated)} truncated ({len(skipped)} over the time budget), "
              f"{len(unbalanced)} failing the share-balance check, {len(outside)} outside the month dropped, "
              f"{len(keep) - len(pays)} without payout, payout sources {dict(src)}, {time.time() - t0:,.0f}s")
    print(report)
    with open(p + f"report_{month}.txt", "w") as f:
        f.write(report + "\n")
    if not markets:
        sys.exit(f"FAIL: no markets for {month}")


if __name__ == "__main__":
    main(sys.argv[1])
