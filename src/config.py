"""All tunable settings in one object, so every run can be reconfigured without code edits."""
from dataclasses import dataclass, field


@dataclass
class Config:
    # endpoints (public, no key needed)
    gamma_base: str = "https://gamma-api.polymarket.com"
    data_base: str = "https://data-api.polymarket.com"

    # market selection: smoke test uses mid-size markets so no pull hits the page cap
    n_markets: int = 20
    min_volume_usd: float = 20_000
    max_volume_usd: float = 500_000
    end_date_min: str = "2026-09-01"   # markets that ended after this date
    categories: list = field(default_factory=list)  # empty = all

    # trade pull
    batch_size: int = 5                # conditions per call (API max 20)
    page_limit: int = 1000             # API max rows per page
    max_pages_per_batch: int = 100     # safety cap; truncation is reported
    taker_only: bool = False           # False = include maker rows (market makers)
    sleep_s: float = 0.05              # well under 300 req / 10 s

    # checks
    zero_sum_tolerance: float = 0.01   # flag a market if |sum of wallet PnL| > 1% of its volume

    # output
    out_dir: str = "data"
    trade_columns: tuple = ("proxy_wallet", "condition_id", "outcome_index", "side",
                            "size", "price", "timestamp", "transaction_hash")


CONFIG = Config()
