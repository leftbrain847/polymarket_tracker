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
            last = f"HTTP {e.code}"
            if e.code == 429 or e.code >= 500:
                ra = e.headers.get("Retry-After", "")
                time.sleep(int(ra) if ra.isdigit() else 2 ** attempt)
                continue
            raise SystemExit(f"HTTP {e.code} on {url}?{q}\n{e.read()[:300]!r}")
        except (urllib.error.URLError, TimeoutError) as e:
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
        if not isinstance(resp, dict) or "data" not in resp or "pagination" not in resp:
            raise SystemExit(f"FAIL: unexpected /v2/trades shape: {str(resp)[:300]}")
        out += resp["data"]
        pages += 1
        pag = resp["pagination"]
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

    cond_ids = list(dict.fromkeys(m["conditionId"].lower() for m in markets))  # dedupe, keep order
    trades, resolutions, truncated = [], [], []
    for i in range(0, len(cond_ids), C.batch_size):
        batch = cond_ids[i:i + C.batch_size]
        t, trunc = fetch_trades(batch)
        trades += t
        truncated += batch if trunc else []
        if t:
            missing = [k for k in C.trade_columns if k not in t[0]]
            if missing:
                raise SystemExit(f"FAIL: /v2/trades rows lack {missing}; got {sorted(t[0])}")
        resolutions += fetch_resolutions(batch)
    write_csv(f"{C.out_dir}/trades.csv", trades, C.trade_columns)
    write_csv(f"{C.out_dir}/resolutions.csv", resolutions)

    payout = payouts_from_resolutions(resolutions)
    pnl, unresolved, unlabeled = wallet_market_pnl(trades, payout)
    trunc = set(truncated)
    pnl = {k: v for k, v in pnl.items() if k[1] not in trunc}  # partial fills can't be scored
    write_csv(f"{C.out_dir}/wallet_market_pnl.csv",
              [{"wallet": w, "condition_id": c, "pnl_usd": round(v, 2)} for (w, c), v in pnl.items()])

    vol = {m["conditionId"].lower(): float(m.get("volumeNum") or 0) for m in markets}
    titles = {m["conditionId"].lower(): (m.get("question") or "")[:60] for m in markets}
    fills = {}
    for t in trades:
        c = t["condition_id"].lower()
        fills[c] = fills.get(c, 0) + 1
    sides = {s: sum(1 for t in trades if t["side"] == s) for s in ("BUY", "SELL")}
    lines = [
        f"markets: {len(cond_ids)}",
        f"fills: {len(trades)} (BUY {sides['BUY']}, SELL {sides['SELL']})",
        f"unique wallets: {len({w for w, _ in pnl})}",
        f"markets with payouts: {len({c for c, _ in payout})} / {len(cond_ids)}",
        f"markets missing resolution: {len(unresolved)}",
        f"conditions in truncated batches (not scored): {len(truncated)}",
        f"conditions with unlabeled fills (not scored): {len(unlabeled)}",
        "",
        "per market: fills | gamma volume | sum of wallet PnL (near 0 = complete) | question",
    ]
    sums = market_sums(pnl)
    flags = 0
    skip = {**{c: "no payout" for c in unresolved}, **{c: "unlabeled fills" for c in unlabeled},
            **{c: "truncated" for c in trunc}}
    for cid in cond_ids:
        if cid in skip or cid not in sums:
            reason = skip.get(cid, "no fills")
            lines.append(f"  {fills.get(cid, 0):>7} | {vol[cid]:>11,.0f} | {'SKIP':>10} | {reason}: {titles[cid]}")
            continue
        s_ = sums[cid]
        flag = abs(s_) > C.zero_sum_tolerance * max(vol[cid], 1)
        flags += flag
        lines.append(f"  {fills.get(cid, 0):>7} | {vol[cid]:>11,.0f} | {s_:>10,.0f} | "
                     f"{'FLAG ' if flag else ''}{titles[cid]}")
    lines.insert(7, f"markets failing zero-sum check (> {C.zero_sum_tolerance:.0%} of volume): {flags}")
    lines += ["", "top 5 wallet-market results:"]
    for (w, cid), v in sorted(pnl.items(), key=lambda x: -x[1])[:5]:
        lines.append(f"  {w} {v:>10,.0f} | {titles.get(cid, cid)}")
    text = "\n".join(lines)
    print(text)
    with open(f"{C.out_dir}/smoke_report.txt", "w") as f:
        f.write(text + "\n")
    if not trades:
        sys.exit("FAIL: no trades returned")
    if not sums:
        sys.exit("FAIL: no market could be scored")


if __name__ == "__main__":
    main()
