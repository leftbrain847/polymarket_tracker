import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from pnl import market_sums, payouts_from_resolutions, wallet_market_pnl  # noqa: E402

RES = [{"condition_id": "0xabc", "status": "resolved", "payouts": [1_000_000, 0]},
       {"condition_id": "0xopen", "status": "open"}]


def test_payouts_parsed_from_micro_usdc():
    p = payouts_from_resolutions(RES)
    assert p == {("0xabc", 0): 1.0, ("0xabc", 1): 0.0}


def test_two_wallets_zero_sum_and_winner_paid():
    trades = [
        {"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 0, "side": "BUY", "size": "100", "price": "0.4"},
        {"proxy_wallet": "B", "condition_id": "0xabc", "outcome_index": 0, "side": "SELL", "size": "100", "price": "0.4"},
    ]
    pnl, unresolved = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert round(pnl[("A", "0xabc")], 6) == 60
    assert round(pnl[("B", "0xabc")], 6) == -60
    assert round(market_sums(pnl)["0xabc"], 6) == 0
    assert unresolved == set()


def test_round_trip_before_resolution_keeps_trading_profit():
    trades = [
        {"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 1, "side": "BUY", "size": "10", "price": "0.3"},
        {"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 1, "side": "SELL", "size": "10", "price": "0.5"},
    ]
    pnl, _ = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert round(pnl[("A", "0xabc")], 6) == 2.0


def test_unresolved_market_is_reported_not_scored():
    trades = [{"proxy_wallet": "A", "condition_id": "0xopen", "outcome_index": 0, "side": "BUY", "size": "1", "price": "0.5"}]
    pnl, unresolved = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert pnl == {} and unresolved == {"0xopen"}
