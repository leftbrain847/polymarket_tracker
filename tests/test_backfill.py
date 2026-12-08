import gzip
import csv
import pytest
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
    p.add(rows, keep={"0xc"}, payout={"0xc": [1.0, 0.0]})
    # buy at 0.4 of a winner = winning trade; sell at 0.5 of a winner = losing trade
    assert p.p[("0xa", "0xc", 0)] == [4.0, 10.0, 2.0, 4.0, 2, 5, 9, 1]
    assert len(p.p) == 1
    p.drop({"0xc"})
    assert len(p.p) == 0


def test_payout_fallback_to_gamma_final_prices():
    res = [{"condition_id": "0xa", "status": "resolved", "payouts": [1_000_000, 0]},
           {"condition_id": "0xb", "status": "resolved", "payouts": None},
           {"condition_id": "0xd", "status": "resolved", "payouts": [1, 0]}]  # wrong units: not trusted
    gamma = {"0xa": {}, "0xb": {"outcomePrices": '["0", "1"]'}, "0xc": {"outcomePrices": '["0.3", "0.7"]'},
             "0xd": {"outcomePrices": '["1", "0"]'}}
    out = pull.payouts_for(res, gamma)
    assert out == {"0xa": ([1.0, 0.0], "payouts"), "0xb": ([0.0, 1.0], "gamma_final_price"),
                   "0xd": ([1.0, 0.0], "gamma_final_price")}


def test_share_balance_check_flags_missing_side():
    p = pull.Positions()
    ok = [{"proxy_wallet": "a", "condition_id": "0xm", "outcome_index": 0, "side": "BUY", "size": "5", "price": "0.5", "timestamp": 1},
          {"proxy_wallet": "b", "condition_id": "0xm", "outcome_index": 1, "side": "BUY", "size": "5", "price": "0.5", "timestamp": 1}]
    bad = [{"proxy_wallet": "a", "condition_id": "0xn", "outcome_index": 0, "side": "SELL", "size": "5", "price": "0.5", "timestamp": 1},
           {"proxy_wallet": "b", "condition_id": "0xn", "outcome_index": 1, "side": "BUY", "size": "5", "price": "0.5", "timestamp": 1}]
    p.add(ok + bad)
    assert p.unbalanced() == {"0xn"}


def test_fetch_markets_stops_when_offset_is_ignored(monkeypatch):
    import api
    page = [{"conditionId": "0x1"}, {"conditionId": "0x2"}]
    calls = []
    monkeypatch.setattr(api, "get", lambda url, params: calls.append(1) or page)
    assert len(api.fetch_markets_window("2026-01-01", "2026-01-02")) == 2
    assert len(calls) == 1  # a short page ends the list
    full = [{"conditionId": f"0x{i}"} for i in range(500)]
    calls.clear()
    monkeypatch.setattr(api, "get", lambda url, params: calls.append(1) or full)  # same full page every time
    assert len(api.fetch_markets_window("2026-01-01", "2026-01-02")) == 500
    assert len(calls) == 2  # the repeat adds nothing new, so it stops


def test_fetch_markets_lists_one_day_at_a_time(monkeypatch):
    import api
    seen = []

    def fake(url, params):
        seen.append((params["end_date_min"], params["end_date_max"], params["offset"]))
        if params["offset"]:
            return []
        return [{"conditionId": "0x" + params["end_date_min"]}, {"conditionId": "0xshared"}]
    monkeypatch.setattr(api, "get", fake)
    rows = api.fetch_markets("2026-02-27", "2026-03-02")
    assert [w[:2] for w in seen if w[2] == 0] == [("2026-02-27", "2026-02-28"), ("2026-02-28", "2026-03-01"),
                                                  ("2026-03-01", "2026-03-02")]
    assert len(rows) == 4  # 3 day-specific + 1 shared, de-duplicated
    assert max(w[2] for w in seen) <= api.C.gamma_max_offset


def test_fetch_markets_fails_loudly_past_the_offset_cap(monkeypatch):
    import api
    n = iter(range(10 ** 6))
    monkeypatch.setattr(api, "get", lambda url, params: [{"conditionId": f"0x{next(n)}"} for _ in range(500)])
    with pytest.raises(SystemExit):
        api.fetch_markets_window("2026-01-01", "2026-01-02")


def test_score_bet_held_side_and_implied_chance():
    # bought 100 YES at 0.25, YES won
    b = analyze.score_bet({0: [25.0, 100.0, 0.0, 0.0, 3, 100, 200]}, [1.0, 0.0])
    assert b["held"] == 0 and b["hit"] and abs(b["p"] - 0.25) < 1e-9 and abs(b["pnl"] - 75) < 1e-9
    # sold everything before resolution: no held side, scored on cash only
    b = analyze.score_bet({1: [30.0, 100.0, 50.0, 100.0, 2, 1, 2]}, [1.0, 0.0])
    assert b["held"] is None and b["p"] is None and abs(b["pnl"] - 20) < 1e-9
    # minted by splitting, sold NO at 0.40 (never bought): capital at risk is 0.60 a share, not zero
    b = analyze.score_bet({1: [0.0, 0.0, 40.0, 100.0, 1, 1, 1]}, [1.0, 0.0])
    assert abs(b["pnl"] - 40) < 1e-9 and abs(b["wager"] - 60) < 1e-9


def test_persistence_finds_a_consistent_wallet():
    def bets(month, p, hit, n):
        return [{"month": month, "won": hit, "pnl": 1 if hit else -1, "wager": 1, "fills": 1, "p": p, "hit": 1.0 if hit else 0.0}] * n
    by = {f"0x{i}": bets("2026-01", 0.5, i % 2 == 0, 6) + bets("2026-07", 0.5, i % 3 == 0, 6) for i in range(30)}
    by["0xsharp"] = bets("2026-01", 0.3, True, 6) + bets("2026-07", 0.3, True, 6)
    lines, test_z = analyze.persistence(by)
    assert "rank correlation" in lines[1] and test_z["0xsharp"] > 2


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
        (ind / f"report_{month}.txt").write_text("run=42\n" + month + ": ok\n")
    old = (analyze.C.months_override, analyze.C.min_months_ok)
    analyze.C.months_override, analyze.C.min_months_ok = ("2026-01", "2026-07"), 2
    try:
        analyze.main(str(ind), str(out), run_id="42")
        with pytest.raises(SystemExit):  # months this run pulled must come from this run
            analyze.main(str(ind), str(tmp_path / "o2"), run_id="43")
        # a nightly run that pulled only 2026-07 reuses 2026-01 from the earlier run
        (ind / "report_2026-07.txt").write_text("run=44\n2026-07: ok\n")
        analyze.main(str(ind), str(tmp_path / "o3"), run_id="44", pulled=["2026-07"])
        page = json.load(open(tmp_path / "o3" / "wallets_page.json"))
        sharp = next(w for w in page["w"] if w[0] == "0xsharp")
        assert sharp[1:8] == [12, 12, 0, 0, 12, 12, 840.0] and sharp[8] == 0.3 and sharp[9] == "NBA" and len(sharp[11]) == 12
        assert page["months"] == ["2026-01", "2026-07"] and len(page["m"]) == 12
    finally:
        analyze.C.months_override, analyze.C.min_months_ok = old
    top = json.load(open(out / "top_wallets.json"))
    assert [w["wallet"] for w in top["wallets"]] == ["0xsharp", "0xfish"]
    assert top["wallets"][0]["win_pct"] == 100 and top["wallets"][0]["pnl"] == 840
    assert "Persistence" in open(out / "report.txt").read()


def test_rolling_window():
    from datetime import datetime
    from config import window
    assert window(3, datetime(2026, 2, 10)) == ("2025-12", "2026-01", "2026-02")
    assert len(window(12)) == 12


def test_nightly_pulls_newest_and_missing_months():
    import plan
    from config import Config
    cfg = Config(months_override=("2026-01", "2026-02", "2026-03", "2026-04"), nightly_months=2)
    have = ["report_2026-01.txt", "report_2026-03.txt", "positions_2026-02.csv.gz"]
    assert plan.months_to_pull("schedule", have, cfg) == ["2026-02", "2026-03", "2026-04"]
    assert plan.months_to_pull("push", have, cfg) == ["2026-01", "2026-02", "2026-03", "2026-04"]


def test_get_retries_a_connection_reset(monkeypatch):
    import api
    calls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": 1}'

    def fake_urlopen(req, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionResetError(104, "Connection reset by peer")
        return Resp()
    monkeypatch.setattr(api.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(api.time, "sleep", lambda s: None)
    assert api.get("https://example.test/x", {}) == {"ok": 1} and len(calls) == 2


def test_page_keeps_every_price_band():
    from config import Config
    cfg = Config(page_min_bets=1, page_per_group=1, page_price_bands=(0.5, 1.01), page_bet_tiers=(1,))
    mk = {"0xm": {"outcomes": '["Yes", "No"]', "question": "Q", "category": "NBA", "end": "2026-01-10T00:00:00"}}

    def bets(p, won):
        return [{"cid": "0xm", "first": 1, "p": p, "won": won, "held": 0, "wager": 1, "payout_if_hit": 1,
                 "pnl": 1 if won else -1, "fills": 1, "hit": 1.0 if won else 0.0, "category": "NBA"}]
    by = {"0xcloser": bets(0.99, True), "0xcloser2": bets(0.99, True), "0xpicker": bets(0.3, False)}
    out = analyze.page_data(by, mk, cfg=cfg)
    # one per band: the cheap-price band keeps its only wallet even though it lost
    assert sorted(w[0] for w in out["w"]) == ["0xcloser", "0xpicker"]
