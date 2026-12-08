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
    pnl, unresolved, _ = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert round(pnl[("a", "0xabc")], 6) == 60
    assert round(pnl[("b", "0xabc")], 6) == -60
    assert round(market_sums(pnl)["0xabc"], 6) == 0
    assert unresolved == set()


def test_round_trip_before_resolution_keeps_trading_profit():
    trades = [
        {"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 1, "side": "BUY", "size": "10", "price": "0.3"},
        {"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 1, "side": "SELL", "size": "10", "price": "0.5"},
    ]
    pnl, _, _ = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert round(pnl[("a", "0xabc")], 6) == 2.0


def test_unresolved_market_is_reported_not_scored():
    trades = [{"proxy_wallet": "A", "condition_id": "0xopen", "outcome_index": 0, "side": "BUY", "size": "1", "price": "0.5"}]
    pnl, unresolved, _ = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert pnl == {} and unresolved == {"0xopen"}


import pytest  # noqa: E402


def test_unknown_side_fails_loudly():
    trades = [{"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 0, "side": "buy", "size": "1", "price": "0.5"}]
    with pytest.raises(ValueError):
        wallet_market_pnl(trades, payouts_from_resolutions(RES))


def test_unlabeled_outcome_excludes_market_not_marks_unresolved():
    trades = [
        {"proxy_wallet": "A", "condition_id": "0xABC", "outcome_index": 999, "side": "BUY", "size": "1", "price": "0.5"},
        {"proxy_wallet": "A", "condition_id": "0xabc", "outcome_index": 0, "side": "BUY", "size": "1", "price": "0.5"},
    ]
    pnl, unresolved, unlabeled = wallet_market_pnl(trades, payouts_from_resolutions(RES))
    assert pnl == {} and unresolved == set() and unlabeled == {"0xabc"}


def test_payouts_must_sum_to_one():
    with pytest.raises(ValueError):
        payouts_from_resolutions([{"condition_id": "0x1", "status": "resolved", "payouts": [1, 0]}])


def test_string_payouts_and_case_insensitive_ids():
    p = payouts_from_resolutions([{"conditionId": "0xDEF", "status": "resolved", "payouts": ["500000", "500000"]}])
    assert p == {("0xdef", 0): 0.5, ("0xdef", 1): 0.5}
