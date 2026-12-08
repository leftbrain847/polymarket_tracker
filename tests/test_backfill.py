import gzip
import csv
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import analyze  # noqa: E402
import pull  # noqa: E402
from config import Config, category_of  # noqa: E402


def test_month_bounds_wrap_year():
    assert pull.month_bounds("2025-12") == ("2025-12-01", "2026-01-01")
    assert pull.month_bounds("2026-06") == ("2026-06-01", "2026-07-01")


def test_big_markets_pulled_alone():
    cfg = Config(batch_size=2, big_market_usd=100)
    ms = [{"cid": c, "volume": v} for c, v in [("a", 500), ("b", 10), ("c", 20), ("d", 30)]]
    assert pull.plan_batches(ms, cfg) == [["a"], ["b", "c"], ["d"]]


def test_positions_roll_up_and_drop():
    p = pull.Positions()
    rows = [{"proxy_wallet": "0xA", "condition_id": "0xC", "outcome_index": 0, "side": "BUY", "size": "10", "price": "0.4", "timestamp": 5},
            {"proxy_wallet": "0xa", "condition_id": "0xc", "outcome_index": 0, "side": "SELL", "size": "4", "price": "0.5", "timestamp": 9},
            {"proxy_wallet": "0xa", "condition_id": "0xother", "outcome_index": 0, "side": "BUY", "size": "1", "price": "0.5", "timestamp": 1}]
    p.add(rows, keep={"0xc"})
    assert p.p[("0xa", "0xc", 0)] == [4.0, 10.0, 2.0, 4.0, 2, 5, 9]
    assert len(p.p) == 1
    p.drop({"0xc"})
    assert len(p.p) == 0


def test_payout_fallback_to_gamma_final_prices():
    res = [{"condition_id": "0xa", "status": "resolved", "payouts": [1_000_000, 0]},
           {"condition_id": "0xb", "status": "resolved", "payouts": None}]
    gamma = {"0xa": {}, "0xb": {"outcomePrices": '["0", "1"]'}, "0xc": {"outcomePrices": '["0.3", "0.7"]'}}
    out = pull.payouts_for(res, gamma)
    assert out == {"0xa": ([1.0, 0.0], "payouts"), "0xb": ([0.0, 1.0], "gamma_final_price")}


def test_score_bet_held_side_and_implied_chance():
    # bought 100 YES at 0.25, YES won
    b = analyze.score_bet({0: [25.0, 100.0, 0.0, 0.0, 3, 100, 200]}, [1.0, 0.0])
    assert b["held"] == 0 and b["hit"] and abs(b["p"] - 0.25) < 1e-9 and abs(b["pnl"] - 75) < 1e-9
    # sold everything before resolution: no held side, scored on cash only
    b = analyze.score_bet({1: [30.0, 100.0, 50.0, 100.0, 2, 1, 2]}, [1.0, 0.0])
    assert b["held"] is None and b["p"] is None and abs(b["pnl"] - 20) < 1e-9


def test_wallet_z_rewards_beating_prices():
    lucky_longshots = [{"won": True, "pnl": 1, "wager": 1, "fills": 1, "p": 0.2, "hit": True}] * 10
    favourites = [{"won": True, "pnl": 1, "wager": 1, "fills": 1, "p": 0.95, "hit": True}] * 10
    a, b = analyze.wallet_stats(lucky_longshots), analyze.wallet_stats(favourites)
    assert a["win_pct"] == b["win_pct"] == 100
    assert a["z"] > b["z"] > 0  # same win rate, but winning at 20c is far less likely than at 95c


def test_spearman():
    assert abs(analyze.spearman([1, 2, 3, 4], [10, 20, 30, 40]) - 1) < 1e-9
    assert abs(analyze.spearman([1, 2, 3, 4], [4, 3, 2, 1]) + 1) < 1e-9


def test_category_keywords():
    assert category_of("LoL: FlyQuest vs Shopify Rebellion") == "Esports"
    assert category_of("Will Bitcoin be above $100k?") == "Crypto"
    assert category_of("something unrelated") == "Other"


def _gz(path, header, rows):
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def test_analyze_end_to_end(tmp_path):
    ind, out = tmp_path / "in", tmp_path / "out"
    ind.mkdir()
    mk, pos, res = [], [], []
    for i in range(12):
        cid = f"0x{i:02d}"
        month = "2026-01" if i < 6 else "2026-07"
        mk.append([cid, f"Q{i}", 50000, f"{month}-15T00:00:00", "s", "e", "NBA", '["Yes", "No"]', 0, 0])
        res.append([cid, json.dumps([1.0, 0.0]), "payouts"])
        pos.append(["0xsharp", cid, 0, 30, 100, 0, 0, 2, 1_700_000_000, 1_700_000_100])   # buys YES at 0.30, wins
        pos.append(["0xfish", cid, 1, 70, 100, 0, 0, 2, 1_700_000_000, 1_700_000_100])    # buys NO at 0.70, loses
    for month in ("2026-01", "2026-07"):
        _gz(ind / f"markets_{month}.csv.gz", ["cid", "question", "volume", "end", "slug", "event", "category",
                                              "outcomes", "neg_risk", "truncated"], [r for r in mk if r[3].startswith(month)])
        ids = {r[0] for r in mk if r[3].startswith(month)}
        _gz(ind / f"resolutions_{month}.csv.gz", ["cid", "payouts", "source"], [r for r in res if r[0] in ids])
        _gz(ind / f"positions_{month}.csv.gz", ["wallet", "cid", "outcome", "buy_cash", "buy_sh", "sell_cash",
                                                "sell_sh", "fills", "first_ts", "last_ts"], [r for r in pos if r[1] in ids])
    analyze.C.min_markets = 10
    analyze.main(str(ind), str(out))
    top = json.load(open(out / "top_wallets.json"))
    assert [w["wallet"] for w in top["wallets"]] == ["0xsharp", "0xfish"]
    assert top["wallets"][0]["win_pct"] == 100 and top["wallets"][0]["pnl"] == 840
    assert "Persistence" in open(out / "report.txt").read()
