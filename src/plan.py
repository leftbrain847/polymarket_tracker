"""Which months this run pulls. Usage: python src/plan.py EVENT_NAME [existing asset names...]

A scheduled (nightly) run pulls the newest `nightly_months` plus any window month with no report yet;
any other trigger (merge, manual run) pulls the whole window.
"""
import json
import sys

from config import CONFIG as C


def months_to_pull(event, assets, cfg=C):
    window = list(cfg.months)
    if event != "schedule":
        return window
    have = {a[len("report_"):-len(".txt")] for a in assets if a.startswith("report_") and a.endswith(".txt")}
    newest = set(window[-cfg.nightly_months:])
    return [m for m in window if m in newest or m not in have]


if __name__ == "__main__":
    print(json.dumps(months_to_pull(sys.argv[1], sys.argv[2:])))
