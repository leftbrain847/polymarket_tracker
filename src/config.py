"""All tunable settings in one object, so every run can be reconfigured without code edits."""
from dataclasses import dataclass, field


@dataclass
class Config:
    # endpoints (public, no key needed)
    gamma_base: str = "https://gamma-api.polymarket.com"
    data_base: str = "https://data-api.polymarket.com"

    # rolling window: the last `window_months` months up to this one; one Actions job per month pulled
    window_months: int = 12
    nightly_months: int = 2            # the nightly run re-pulls only the newest months (plus any missing)
    min_volume_usd: float = 10_000     # skip thin markets

    gamma_max_offset: int = 1900       # Gamma answers 422 "offset too large" past ~2,000; markets are listed per day

    # trade pull
    batch_size: int = 20               # conditions per call (API max 20) for ordinary markets
    big_market_usd: float = 1_000_000  # markets above this are pulled alone, so a cap hits only them
    page_limit: int = 1000             # API max rows per page
    max_pages_per_batch: int = 3000    # ~3M fills; a batch over this is reported and left unscored
    taker_only: bool = False           # False = include maker rows
    sleep_s: float = 0.02
    time_budget_s: int = 300 * 60      # stop pulling a month after this; the rest is marked unscored, files still written

    # scoring
    min_markets: int = 10              # a wallet needs this many scored markets to be ranked
    min_markets_per_half: int = 5      # ...and this many in each half for the persistence test
    fast_lead_hours: float = 1.0       # median entry this close to the end = hard to copy
    many_fills_per_market: float = 100 # bot / market-maker style
    top_n: int = 500                   # wallets written to the results page
    bets_per_wallet: int = 60          # bet rows kept per top wallet

    # categories: first keyword found in question / event title / slug wins (lowercase)
    categories: tuple = (
        ("Esports", ("lol:", "league of legends", "counter-strike", "cs2", "dota", "valorant", "esports")),
        ("NFL", ("nfl", "super bowl", "falcons", "chiefs", "eagles", "cowboys", "49ers", "packers")),
        ("NBA", ("nba", "lakers", "celtics", "knicks", "warriors", "pacers", "raptors", "bulls")),
        ("MLB", ("mlb", "world series", "yankees", "dodgers", "brewers", "cubs", "blue jays", "orioles")),
        ("NHL", ("nhl", "stanley cup", "maple leafs", "senators", "oilers", "rangers")),
        ("Tennis", ("atp", "wta", "open:", "wimbledon", "roland garros", "tennis")),
        ("Soccer", ("premier league", "la liga", "serie a", "bundesliga", "ligue 1", "champions league",
                    "mls", " fc", "win on 20", "uefa", "world cup")),
        ("College sports", ("ncaa", "college", "state vs", "university")),
        ("Politics", ("election", "president", "senate", "congress", "trump", "governor", "mayor",
                      "parliament", "prime minister", "nominee", "poll")),
        ("Geopolitics", ("iran", "israel", "ukraine", "russia", "china", "ceasefire", "war", "hormuz", "nato")),
        ("Crypto", ("bitcoin", "btc", "ethereum", "eth ", "solana", "crypto", "up or down")),
        ("Economy", ("fed ", "interest rate", "cpi", "inflation", "gdp", "recession", "jobs report", "tariff")),
        ("Culture", ("oscar", "grammy", "album", "movie", "box office", "tweet", "spotify", "mrbeast")),
        ("Weather", ("temperature", "hurricane", "weather", "rain")),
        ("Sports other", (" vs. ", " vs ", "spread:", "o/u", "ufc", "f1", "golf", "pga")),
    )

    # output
    out_dir: str = "out"
    release_tag: str = "backfill"      # month files are uploaded as assets of this release
    min_months_ok: int = 9             # analyze refuses to publish with fewer usable months than this

    # living page data (results branch: results/wallets_page.json, read by live/polymarket_tracker.html)
    page_min_bets: int = 5             # wallets below this never reach the page
    # the page file keeps the best win rates within every (avg price band x bet-count tier) group, so the page's
    # max-price and min-bets filters always have wallets left, instead of 3,000 near-certainty "closers"
    page_price_bands: tuple = (0.60, 0.80, 0.90, 0.95, 1.01)   # upper edges of avg price paid
    page_bet_tiers: tuple = (5, 20, 100)                        # lower edges of number of bets
    page_per_group: int = 400
    page_bets_per_wallet: int = 40     # newest bets kept per wallet

    months_override: tuple = ()        # set to pin exact months instead of the rolling window (tests, one-off runs)

    @property
    def months(self):
        return tuple(self.months_override) or window(self.window_months)

    @property
    def split_month(self):
        """Persistence test: rank on the first half of the window, test on the second."""
        m = self.months
        return m[len(m) // 2]


def window(n, today=None):
    """The last n calendar months up to and including today's month, oldest first, as YYYY-MM."""
    from datetime import datetime, timezone
    t = today or datetime.now(timezone.utc)
    y, m = t.year, t.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return tuple(reversed(out))


CONFIG = Config()


def category_of(text, cfg=CONFIG):
    t = (text or "").lower()
    for name, words in cfg.categories:
        if any(w in t for w in words):
            return name
    return "Other"
