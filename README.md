# polymarket_tracker

Finds Polymarket wallets that win persistently (not one lucky bet) and are slow enough to copy. The backfill pulls every wallet's fills on every resolved market over $10k for 12 months, scores each wallet against the prices it paid, and tests whether first-half winners keep winning in the second half.

## Run
```
python3 src/pull.py 2026-01        # one month -> out/*.csv.gz (settings in src/config.py)
python3 src/analyze.py out results  # wallet_stats.csv.gz, top_wallets.json, report.txt
```
In GitHub Actions: the `backfill` workflow runs on merge to main (one job per month in parallel), stores month files on the `backfill` release and pushes the report and top wallets to the `results` branch. It runs the full 12-month rolling window when `runs/backfill.txt` or the workflow changes on main (or by hand), and nightly at 2:17am ET re-pulls only the newest 2 months, reusing the rest.

The living page (`live/polymarket_tracker.html`, built from `page/wallets.html` with `node scripts/snapshot.mjs page/wallets.html --live --public`) reads `results/wallets_page.json` from the `results` branch each time it opens, so it updates nightly with no new commit. It falls back to the 15-market sample if the feed can't be reached.

## Test
```
pytest -q
```

## Deployed
- Living version: `live/polymarket_tracker.html` (Tools shelf on the homepage)
- Day snapshot: `YYYY-MM-DD - Project` (frozen; never edited)
- Living version: `live/Project.html` (updated by every later change)

## Ship a sprint day
Set `project` in `sprint.config.json`, then freeze the day's page:
```
node scripts/snapshot.mjs <page.html>            # private
node scripts/snapshot.mjs <page.html> --public   # opts in to the public sprint site
```
Commit `snapshots/` to `main` (via PR). The index's nightly refresh logs the day automatically; public pages still have to pass its UAT and secret scan.

After the day, changes refresh the living version instead (never a new snapshot):
```
node scripts/snapshot.mjs <page.html> --live    # live/<Project>.html; the homepage tile opens it
```
