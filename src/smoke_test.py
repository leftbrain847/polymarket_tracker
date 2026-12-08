"""Step 1: prove we can get every wallet's fills on resolved markets, plus who won.

Pulls N resolved markets, all their fills (taker + maker rows) and resolutions,
computes profit per wallet per market, and writes CSVs plus a report. Standard library only.
"""
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from config import CONFIG as C
from pnl import market_sums, payouts_from_resolutions, wallet_market_pnl


def get(url, params):
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "polymarket_tracker/0.1"})
    last = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", 2)))
                continue
            raise SystemExit(f"HTTP {e.code} on {url}?{q}\n{e.read()[:300]!r}")
        except urllib.error.URLError as e:
            last = e
            time.sleep(2 ** attempt)
    raise SystemExit(f"Network failure on {url}: {last}")


def fetch_markets():
    rows, offset = [], 0
    while len(rows) < C.n_markets:
        page = get(f"{C.gamma_base}/markets", {
            "closed": "true", "limit": 100, "offset": offset,
            "order": "volumeNum", "ascending": "false",
            "volume_num_min": C.min_volume_usd, "volume_num_max": C.max_volume_usd,
            "end_date_min": C.end_date_min,
        })
        if not page:
            break
        rows += [m for m in page if m.get("conditionId")
                 and (not C.categories or m.get("category") in C.categories)]
        offset += 100
    return rows[: C.n_markets]


def fetch_trades(cond_ids):
    out, cursor, pages = [], None, 0
    while True:
        params = {"condition": ",".join(cond_ids), "taker_only": str(C.taker_only).lower(),
                  "filter_amount": 0}
        if cursor:
            params["cursor"] = cursor
        else:
            params["limit"] = C.page_limit
        resp = get(f"{C.data_base}/v2/trades", params)
        out += resp.get("data", [])
        pages += 1
        pag = resp.get("pagination", {})
        cursor = pag.get("next_cursor")
        if not pag.get("has_more") or not cursor:
            return out, False
        if pages >= C.max_pages_per_batch:
            return out, True
        time.sleep(C.sleep_s)


def fetch_resolutions(cond_ids):
    resp = get(f"{C.data_base}/v2/resolutions", {"condition": ",".join(cond_ids)})
    return resp.get("data", []) if isinstance(resp, dict) else resp


def write_csv(path, rows, columns=None):
    if not rows:
        return
    cols = list(columns) if columns else sorted({k for r in rows for k in r})
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})


def main():
    os.makedirs(C.out_dir, exist_ok=True)
    markets = fetch_markets()
    if not markets:
        sys.exit("FAIL: no markets returned from Gamma; check filters")
    write_csv(f"{C.out_dir}/markets.csv", markets,
              ("conditionId", "question", "category", "endDate", "volumeNum", "outcomes"))

    cond_ids = [m["conditionId"] for m in markets]
    trades, resolutions, truncated = [], [], []
    for i in range(0, len(cond_ids), C.batch_size):
        batch = cond_ids[i:i + C.batch_size]
        t, trunc = fetch_trades(batch)
        trades += t
        truncated += batch if trunc else []
        resolutions += fetch_resolutions(batch)
    write_csv(f"{C.out_dir}/trades.csv", trades, C.trade_columns)
    write_csv(f"{C.out_dir}/resolutions.csv", resolutions)

    payout = payouts_from_resolutions(resolutions)
    pnl, unresolved = wallet_market_pnl(trades, payout)
    write_csv(f"{C.out_dir}/wallet_market_pnl.csv",
              [{"wallet": w, "condition_id": c, "pnl_usd": round(v, 2)} for (w, c), v in pnl.items()])

    vol = {m["conditionId"]: float(m.get("volumeNum") or 0) for m in markets}
    titles = {m["conditionId"]: (m.get("question") or "")[:60] for m in markets}
    fills = {}
    for t in trades:
        fills[t["condition_id"]] = fills.get(t["condition_id"], 0) + 1
    sides = {s: sum(1 for t in trades if t["side"] == s) for s in ("BUY", "SELL")}
    lines = [
        f"markets: {len(markets)}",
        f"fills: {len(trades)} (BUY {sides['BUY']}, SELL {sides['SELL']})",
        f"unique wallets: {len({w for w, _ in pnl})}",
        f"markets with payouts: {len({c for c, _ in payout})} / {len(cond_ids)}",
        f"markets missing resolution: {len(unresolved)}",
        f"conditions in truncated batches: {len(truncated)}",
        "",
        "per market: fills | gamma volume | sum of wallet PnL (near 0 = complete) | question",
    ]
    sums = market_sums(pnl)
    for cid in cond_ids:
        lines.append(f"  {fills.get(cid, 0):>7} | {vol[cid]:>11,.0f} | {sums.get(cid, 0):>10,.0f} | {titles[cid]}")
    lines += ["", "top 5 wallet-market results:"]
    for (w, cid), v in sorted(pnl.items(), key=lambda x: -x[1])[:5]:
        lines.append(f"  {w} {v:>10,.0f} | {titles.get(cid, cid)}")
    text = "\n".join(lines)
    print(text)
    with open(f"{C.out_dir}/smoke_report.txt", "w") as f:
        f.write(text + "\n")
    if not trades:
        sys.exit("FAIL: no trades returned")


if __name__ == "__main__":
    main()
