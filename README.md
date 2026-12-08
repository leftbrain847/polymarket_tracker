# polymarket_tracker

Finds Polymarket wallets that win persistently (not one lucky bet) and are slow enough to copy. Step 1 is a smoke test: pull every fill on a sample of resolved markets, plus who won, and score profit per wallet per market.

## Run
```
python3 src/smoke_test.py   # settings in src/config.py; writes data/
```
In GitHub Actions: the `smoke_test` workflow runs on merge to main and pushes results to the `smoke_results` branch.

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
