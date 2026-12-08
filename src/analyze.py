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
    fills, first, win_fills = 0, 10 ** 12, 0
    for oi, a in legs.items():
        net = a[1] - a[3]
        pnl += a[2] - a[0] + net * payout[oi]
        wager += a[0]
        if net < 0 and a[3] > 0:  # sold shares it never bought here (minted by splitting): capital at risk is 1 - sell price
            wager += -net * (1 - a[2] / a[3])
        fills += a[4]
        win_fills += a[7] if len(a) > 7 else 0
        first = min(first, a[5])
        if net > held_net + 1e-9:
            held, held_net = oi, net
    bet = {"pnl": pnl, "wager": wager, "fills": fills, "win_fills": win_fills, "first": first, "won": pnl > 0,
           "held": held, "payout_if_hit": held_net, "p": None, "hit": None}
    if held is not None and legs[held][1] > 0:
        bet["p"] = min(max(legs[held][0] / legs[held][1], 0.001), 0.999)  # avg price paid = implied chance
        bet["hit"] = payout[held]  # 1 won, 0 lost, 0.5 for a 50/50 resolution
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
            "fills": sum(b["fills"] for b in bets), "win_fills": sum(b.get("win_fills", 0) for b in bets)}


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


def usable_months(in_dir, run_id, cfg=C, pulled=None):
    """Window months with data. Months this run pulled must carry this run's id (so a failed pull can't pass off
    an older file as new); months it didn't pull are reused from earlier runs."""
    pulled = set(cfg.months if pulled is None else pulled)
    ok, missing = [], []
    for month in cfg.months:
        path = os.path.join(in_dir, f"report_{month}.txt")
        first = open(path).readline().strip() if os.path.exists(path) else ""
        fresh = run_id is None or month not in pulled or first == f"run={run_id}"
        (ok if os.path.exists(path) and fresh else missing).append(month)
    return ok, missing


def page_data(by_wallet, markets, cfg=C, now=None, months=None):
    """The living page's file: wallets with enough bets, best win rate first, newest bets first."""
    groups = defaultdict(list)
    for w, bets in by_wallet.items():
        if len(bets) < cfg.page_min_bets:
            continue
        ps = [b["p"] for b in bets if b["p"] is not None]
        avg = statistics.fmean(ps) if ps else 0.0
        band = next(i for i, edge in enumerate(cfg.page_price_bands) if avg < edge or i == len(cfg.page_price_bands) - 1)
        tier = max((i for i, lo in enumerate(cfg.page_bet_tiers) if len(bets) >= lo), default=0)
        groups[(band, tier)].append((w, bets))
    ranked = []
    for g in sorted(groups):
        ranked += sorted(groups[g], key=lambda x: (-sum(b["won"] for b in x[1]) / len(x[1]), -len(x[1])))[:cfg.page_per_group]
    cids = sorted({b["cid"] for _, bets in ranked for b in bets})
    idx = {c: i for i, c in enumerate(cids)}
    firsts = sorted(b["first"] for _, bets in ranked for b in bets)
    wallets = []
    for w, bets in ranked:
        outs = {}
        rows = []
        for b in sorted(bets, key=lambda b: -b["first"])[:cfg.page_bets_per_wallet]:
            if b["cid"] not in outs:
                outs[b["cid"]] = json.loads(markets[b["cid"]]["outcomes"] or "[]")
            o = outs[b["cid"]]
            side = o[b["held"]] if b["held"] is not None and b["held"] < len(o) else "Sold out"
            rows.append([idx[b["cid"]], side, round(b["wager"], 2), round(b["payout_if_hit"], 2), round(b["pnl"], 2),
                         b["fills"], b.get("win_fills", 0), int(b["won"]),
                         None if b["p"] is None else round(b["p"], 3), b["hit"], b["first"], b["first"]])
        split = firsts[len(firsts) // 2]
        early = [b for b in bets if b["first"] < split]
        late = [b for b in bets if b["first"] >= split]
        ps = [b["p"] for b in bets if b["p"] is not None]
        cats = defaultdict(int)
        for b in bets:
            cats[b["category"]] += 1
        wallets.append([w, len(bets), sum(b["won"] for b in bets), len(early), sum(b["won"] for b in early),
                        len(late), sum(b["won"] for b in late), round(sum(b["pnl"] for b in bets), 2),
                        round(statistics.fmean(ps), 3) if ps else None, max(cats, key=cats.get), len(cats), rows])
    return {"updated": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d"),
            "months": [(months or cfg.months)[0], (months or cfg.months)[-1]],
            "split": firsts[len(firsts) // 2] if firsts else 0,
            "m": [[markets[c]["question"], markets[c]["category"], markets[c]["end"][:10]] for c in cids],
            "w": wallets}


def load(in_dir, months):
    markets, pays = {}, {}
    for month in months:
        for r in read_gz(f"{in_dir}/markets_{month}.csv.gz"):
            r["month"] = month
            markets[sys.intern(r["cid"])] = r
        for r in read_gz(f"{in_dir}/resolutions_{month}.csv.gz"):
            pays[r["cid"]] = json.loads(r["payouts"])
    legs = defaultdict(dict)
    for month in months:
        for r in read_gz(f"{in_dir}/positions_{month}.csv.gz"):
            m = markets.get(r["cid"])
            if r["cid"] not in pays or m is None or m.get("truncated") == "1" or m.get("unbalanced") == "1":
                continue
            legs[(sys.intern(r["wallet"]), sys.intern(r["cid"]))][int(r["outcome"])] = [
                float(r["buy_cash"]), float(r["buy_sh"]), float(r["sell_cash"]), float(r["sell_sh"]),
                int(r["fills"]), int(r["first_ts"]), int(r["last_ts"]), int(r.get("win_fills") or 0)]
    return markets, pays, legs


def main(in_dir, out_dir, run_id=None, pulled=None):
    os.makedirs(out_dir, exist_ok=True)
    months, missing = usable_months(in_dir, run_id, pulled=pulled)
    if len(months) < C.min_months_ok:
        sys.exit(f"FAIL: only {len(months)} months from this run ({missing} missing or stale); not publishing")
    markets, pays, legs = load(in_dir, months)
    n_scored = len({c for _, c in legs})
    by_wallet = defaultdict(list)
    bad_outcome = 0
    while legs:
        (w, cid), lg = legs.popitem()  # frees memory as it goes
        if any(oi >= len(pays[cid]) for oi in lg):
            bad_outcome += 1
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
            "test_z", "median_lead_h", "fills", "win_fills", "top_category", "tags"]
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
                              round(b["wager"], 2), round(b["payout_if_hit"], 2), round(b["pnl"], 2), b["fills"], b["win_fills"],
                              int(b["won"]), None if b["p"] is None else round(b["p"], 3),
                              None if b["lead_h"] is None else round(b["lead_h"], 1)] for b in bets]})
    with open(f"{out_dir}/wallets_page.json", "w") as f:
        json.dump(page_data(by_wallet, markets, months=months), f, separators=(",", ":"))
    with open(f"{out_dir}/top_wallets.json", "w") as f:
        json.dump({"markets": [[markets[c]["question"], markets[c]["category"], markets[c]["end"][:10]]
                               for c in mlist], "wallets": top}, f, separators=(",", ":"))

    n_trunc = sum(m.get("truncated") == "1" for m in markets.values())
    n_unbal = sum(m.get("unbalanced") == "1" for m in markets.values())
    luck_z = math.sqrt(2 * math.log(len(rows))) if len(rows) > 1 else 0
    report = [
        f"months: {', '.join(months)}" + (f" (missing or stale, left out: {', '.join(missing)})" if missing else ""),
        f"markets: {len(markets):,} pulled, {n_scored:,} scored, {n_trunc} truncated, {n_unbal} failing the "
        f"share-balance check, {len(markets) - len(pays)} without payout, {bad_outcome} bets with an unknown outcome",
        f"wallets: {len(by_wallet):,} with a scored market, {len(rows):,} with >= {C.min_markets} markets",
        f"luck line: with {len(rows):,} ranked wallets, the top z is about {luck_z:.1f} even if nobody has skill. "
        "z also assumes markets are independent, which multi-outcome events break.",
        "",
        "Persistence (are winners still winning out of sample?)",
        *plines,
        "",
        f"Top 15 by z (hits above what their prices implied), >= {C.min_markets} markets:",
    ]
    for s in rows[:15]:
        tz = "  n/a" if s["test_z"] is None else f"{s['test_z']:+5.1f}"
        report.append(f"  {s['wallet']} {s['win_fills']}/{s['fills']} trades, {s['wins']}/{s['markets']} markets, edge {s['edge']:+.3f} "
                      f"z {s['z']:5.1f} test_z {tz} pnl ${s['pnl']:>12,.0f} "
                      f"lead {s['median_lead_h'] or 0:7.1f}h {s['top_category']} {' '.join(s['tags'])}")
    text = "\n".join(report)
    print(text)
    with open(f"{out_dir}/report.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    pulled = os.environ.get("PULLED_MONTHS")
    if os.environ.get("WINDOW_MONTHS"):
        C.months_override = tuple(json.loads(os.environ["WINDOW_MONTHS"]))
    main(sys.argv[1], sys.argv[2], os.environ.get("GITHUB_RUN_ID"), json.loads(pulled) if pulled else None)
