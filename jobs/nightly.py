"""Nightly refresh. Run after market close (the workflow runs it at 6:30 PM IST)."""
from __future__ import annotations

import argparse
import logging
import sys

from screener import config, db
from screener.runner import run_step
from screener.sources.screener_in import ScreenerClient

STEPS = ["universe", "fundamentals", "prices", "metrics", "cleanup", "alerts", "documents"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", default=",".join(STEPS), help="comma-separated subset of " + ",".join(STEPS) + " (also: map, ai)")
    ap.add_argument("--batch", type=int, help="fundamentals batch size override")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = config.load()
    engine = db.get_engine(cfg.database_url)
    steps = [s.strip() for s in args.steps.split(",") if s.strip()]
    failed = False

    screener = None
    if {"universe", "fundamentals"} & set(steps):
        screener = ScreenerClient(cfg.screener_username, cfg.screener_password, cfg.screener_delay_s)
        screener.login()

    for step in steps:
        failed |= not run_step(engine, step, cfg, screener, args.batch)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
