"""Thin client for Polymarket's public Gamma and Data APIs. Standard library only; fails loudly on surprises."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from config import CONFIG as C


def get(url, params):
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "polymarket_tracker/0.2"})
    last = None
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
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
    raise SystemExit(f"Gave up on {url}?{q} after retries: {last}")


def fetch_markets(end_min, end_max):
    """Closed markets that ended in [end_min, end_max), at or above the volume floor."""
    rows, offset, seen = [], 0, set()
    while True:
        page = get(f"{C.gamma_base}/markets", {
            "closed": "true", "limit": 500, "offset": offset,
            "volume_num_min": C.min_volume_usd,
            "end_date_min": end_min, "end_date_max": end_max,
        })
        if not page:
            return rows
        new = 0
        for m in page:
            cid = (m.get("conditionId") or "").lower()
            if cid and cid not in seen:
                seen.add(cid)
                rows.append(m)
                new += 1
        if new == 0:  # Gamma ignoring offset would otherwise loop until the job timeout
            return rows
        offset += len(page)


def fetch_trades(cond_ids, on_rows):
    """Stream every fill (taker + maker rows) for these conditions into on_rows. Returns (rows, truncated)."""
    cursor, pages, n = None, 0, 0
    while True:
        params = {"condition": ",".join(cond_ids), "taker_only": str(C.taker_only).lower(), "filter_amount": 0}
        if cursor:
            params["cursor"] = cursor
        else:
            params["limit"] = C.page_limit
        resp = get(f"{C.data_base}/v2/trades", params)
        if not isinstance(resp, dict) or "data" not in resp or "pagination" not in resp:
            raise SystemExit(f"FAIL: unexpected /v2/trades shape: {str(resp)[:300]}")
        on_rows(resp["data"])
        n += len(resp["data"])
        pages += 1
        pag = resp["pagination"]
        cursor = pag.get("next_cursor")
        if not pag.get("has_more") or not cursor:
            return n, False
        if pages >= C.max_pages_per_batch:
            return n, True
        time.sleep(C.sleep_s)


def fetch_resolutions(cond_ids):
    out = []
    for i in range(0, len(cond_ids), 20):
        resp = get(f"{C.data_base}/v2/resolutions", {"condition": ",".join(cond_ids[i:i + 20])})
        out += resp.get("data", []) if isinstance(resp, dict) else resp
    return out
