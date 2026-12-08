# polymarket_tracker

Finds Polymarket wallets that win persistently (not one lucky bet) and are slow enough to copy. The backfill pulls every wallet's fills on every resolved market over $10k for 12 months, scores each wallet against the prices it paid, and tests whether first-half winners keep winning in the second half.

## Run
```
python3 src/pull.py 2026-01        # one month -> out/*.csv.gz (settings in src/config.py)
python3 src/analyze.py out results  # wallet_stats.csv.gz, top_wallets.json, report.txt
```
In GitHub Actions: the `backfill` workflow runs on merge to main (one job per month in parallel), stores month files on the `backfill` release and pushes the report and top wallets to the `results` branch. It runs when `runs/backfill.txt` or the workflow changes on main; to re-run, edit `runs/backfill.txt` in a PR.

## Test
```
pytest -q
```

## Deployed
- Live: (link)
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
