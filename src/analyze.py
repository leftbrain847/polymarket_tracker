"""Score every wallet across all pulled months and test whether winners keep winning.

Usage: python src/analyze.py IN_DIR OUT_DIR
Reads markets_/positions_/resolutions_*.csv.gz; writes wallet_stats.csv.gz, top_wallets.json, report.txt
"""
import csv
import glob
import gzip
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone

from config import CONFIG as C


def read_gz(path):
    with gzip.open(path, "rt", newline="") as f:
        yield from csv.DictReader(f)


def score_bet(legs, payout):
    """One wallet's result on one market. legs: {outcome: [buy_cash, buy_sh, sell_cash, sell_sh, fills, first, last]}."""
    pnl = wager = 0.0
    held, held_net = None, 0.0
    fills, first = 0, 10 ** 12
    for oi, a in legs.items():
        net = a[1] - a[3]
        pnl += a[2] - a[0] + net * payout[oi]
        wager += a[0]
        fills += a[4]
        first = min(first, a[5])
        if net > held_net + 1e-9:
            held, held_net = oi, net
    bet = {"pnl": pnl, "wager": wager, "fills": fills, "first": first, "won": pnl > 0,
           "held": held, "payout_if_hit": held_net, "p": None, "hit": None}
    if held is not None and legs[held][1] > 0:
        bet["p"] = min(max(legs[held][0] / legs[held][1], 0.001), 0.999)  # avg price paid = implied chance
        bet["hit"] = payout[held] > 0.5
    return bet


def wallet_stats(bets):
    """Win rate, profit, and skill vs. the prices paid: did held sides hit more often than their prices implied?"""
    n = len(bets)
    wins = sum(b["won"] for b in bets)
    held = [b for b in bets if b["p"] is not None]
    hits = sum(b["hit"] for b in held)
    exp = sum(b["p"] for b in held)
    var = sum(b["p"] * (1 - b["p"]) for b in held)
    wager = sum(b["wager"] for b in bets)
    pnl = sum(b["pnl"] for b in bets)
    return {"markets": n, "wins": wins, "win_pct": 100 * wins / n if n else 0, "pnl": pnl, "wager": wager,
            "roi": pnl / wager if wager else 0, "held": len(held), "hits": hits, "exp_hits": exp,
            "edge": (hits - exp) / len(held) if held else 0, "z": (hits - exp) / math.sqrt(var) if var > 0 else 0,
            "fills": sum(b["fills"] for b in bets)}


def spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    if len(xs) < 3:
        return float("nan")
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else float("nan")


def persistence(by_wallet, cfg=C):
    """Rank on the first half, test on the second. Returns report lines and per-wallet test-half z."""
    pairs = []
    for w, bets in by_wallet.items():
        a = [b for b in bets if b["month"] < cfg.split_month]
        z = [b for b in bets if b["month"] >= cfg.split_month]
        if len(a) >= cfg.min_markets_per_half and len(z) >= cfg.min_markets_per_half:
            pairs.append((w, wallet_stats(a), wallet_stats(z)))
    lines = [f"wallets with >= {cfg.min_markets_per_half} markets in both halves: {len(pairs):,}"]
    if len(pairs) < 20:
        return lines + ["too few for a persistence test"], {}
    for key in ("edge", "roi", "win_pct"):
        lines.append(f"  rank correlation of {key}, first half vs second: "
                     f"{spearman([p[1][key] for p in pairs], [p[2][key] for p in pairs]):+.3f}")
    pairs.sort(key=lambda p: -p[1]["z"])
    dec = max(len(pairs) // 10, 1)
    top, rest = pairs[:dec], pairs[dec:]

    def summ(group):
        return (f"edge {statistics.fmean(p[2]['edge'] for p in group):+.3f}, "
                f"{100 * sum(p[2]['edge'] > 0 for p in group) / len(group):.0f}% beat their prices, "
                f"median ROI {statistics.median(p[2]['roi'] for p in group):+.1%}")
    lines += [f"  top 10% by first-half z ({len(top)} wallets), in the second half: {summ(top)}",
              f"  everyone else ({len(rest)} wallets), in the second half:          {summ(rest)}"]
    return lines, {p[0]: p[2]["z"] for p in pairs}


def load(in_dir):
    markets, pays = {}, {}
    for path in sorted(glob.glob(f"{in_dir}/markets_*.csv.gz")):
        month = path.rsplit("_", 1)[1][:7]
        for r in read_gz(path):
            r["month"] = month
            markets[r["cid"]] = r
    for path in sorted(glob.glob(f"{in_dir}/resolutions_*.csv.gz")):
        for r in read_gz(path):
            pays[r["cid"]] = json.loads(r["payouts"])
    legs = defaultdict(dict)
    for path in sorted(glob.glob(f"{in_dir}/positions_*.csv.gz")):
        for r in read_gz(path):
            if r["cid"] not in pays or markets.get(r["cid"], {}).get("truncated") == "1":
                continue
            legs[(r["wallet"], r["cid"])][int(r["outcome"])] = [
                float(r["buy_cash"]), float(r["buy_sh"]), float(r["sell_cash"]), float(r["sell_sh"]),
                int(r["fills"]), int(r["first_ts"]), int(r["last_ts"])]
    return markets, pays, legs


def main(in_dir, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    markets, pays, legs = load(in_dir)
    by_wallet = defaultdict(list)
    for (w, cid), lg in legs.items():
        if any(oi >= len(pays[cid]) for oi in lg):
            continue
        b = score_bet(lg, pays[cid])
        m = markets[cid]
        b.update(cid=cid, month=m["month"], category=m["category"])
        try:
            end = datetime.fromisoformat(m["end"]).replace(tzinfo=timezone.utc).timestamp()
            b["lead_h"] = (end - b["first"]) / 3600
        except ValueError:
            b["lead_h"] = None
        by_wallet[w].append(b)

    plines, test_z = persistence(by_wallet)
    rows = []
    for w, bets in by_wallet.items():
        if len(bets) < C.min_markets:
            continue
        s = wallet_stats(bets)
        leads = [b["lead_h"] for b in bets if b["lead_h"] is not None]
        s["median_lead_h"] = statistics.median(leads) if leads else None
        cats = defaultdict(int)
        for b in bets:
            cats[b["category"]] += 1
        s["top_category"] = max(cats, key=cats.get)
        s["categories"] = dict(sorted(cats.items(), key=lambda x: -x[1]))
        tags = []
        if s["median_lead_h"] is not None and s["median_lead_h"] < C.fast_lead_hours:
            tags.append("fast")
        if s["fills"] / len(bets) > C.many_fills_per_market:
            tags.append("many fills")
        s["tags"] = tags
        s["test_z"] = test_z.get(w)
        s["wallet"] = w
        rows.append(s)
    rows.sort(key=lambda s: -s["z"])

    cols = ["wallet", "markets", "wins", "win_pct", "pnl", "wager", "roi", "held", "hits", "exp_hits", "edge", "z",
            "test_z", "median_lead_h", "fills", "top_category", "tags"]
    with gzip.open(f"{out_dir}/wallet_stats.csv.gz", "wt", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(cols)
        for s in rows:
            wr.writerow([";".join(s[c]) if c == "tags" else s[c] for c in cols])

    mlist = sorted({b["cid"] for s in rows[:C.top_n] for b in by_wallet[s["wallet"]]})
    midx = {c: i for i, c in enumerate(mlist)}
    top = []
    for s in rows[:C.top_n]:
        bets = sorted(by_wallet[s["wallet"]], key=lambda b: -b["first"])[:C.bets_per_wallet]
        outs = lambda cid: json.loads(markets[cid]["outcomes"] or "[]")  # noqa: E731
        top.append({**{k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()},
                    "bets": [[midx[b["cid"]], (outs(b["cid"])[b["held"]] if b["held"] is not None
                              and b["held"] < len(outs(b["cid"])) else "sold out"),
                              round(b["wager"], 2), round(b["payout_if_hit"], 2), round(b["pnl"], 2), b["fills"],
                              int(b["won"]), None if b["p"] is None else round(b["p"], 3),
                              None if b["lead_h"] is None else round(b["lead_h"], 1)] for b in bets]})
    with open(f"{out_dir}/top_wallets.json", "w") as f:
        json.dump({"markets": [[markets[c]["question"], markets[c]["category"], markets[c]["end"][:10]]
                               for c in mlist], "wallets": top}, f, separators=(",", ":"))

    n_trunc = sum(m.get("truncated") == "1" for m in markets.values())
    report = [
        f"months: {', '.join(sorted({m['month'] for m in markets.values()}))}",
        f"markets: {len(markets):,} pulled, {len({c for _, c in legs}):,} scored, {n_trunc} truncated, "
        f"{len(markets) - len(pays)} without payout",
        f"wallets: {len(by_wallet):,} with a scored market, {len(rows):,} with >= {C.min_markets} markets",
        "",
        "Persistence (are winners still winning out of sample?)",
        *plines,
        "",
        f"Top 15 by z (hits above what their prices implied), >= {C.min_markets} markets:",
    ]
    for s in rows[:15]:
        tz = "  n/a" if s["test_z"] is None else f"{s['test_z']:+5.1f}"
        report.append(f"  {s['wallet']} n={s['markets']:>4} win {s['win_pct']:5.1f}% edge {s['edge']:+.3f} "
                      f"z {s['z']:5.1f} test_z {tz} pnl ${s['pnl']:>12,.0f} "
                      f"lead {s['median_lead_h'] or 0:7.1f}h {s['top_category']} {' '.join(s['tags'])}")
    text = "\n".join(report)
    print(text)
    with open(f"{out_dir}/report.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
