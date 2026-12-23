"""Nightly refresh. Run after market close (the workflow runs it at 6:30 PM IST)."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback

from screener import config, db, pipeline
from screener.sources.kite import KiteSource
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
        run = {"job": step, "started_at": db.now(), "status": "running", "detail": ""}
        with engine.begin() as conn:
            run_id = conn.execute(db.job_runs.insert().values(**run)).inserted_primary_key[0]
        run["status"] = "ok"
        try:
            if step == "universe":
                run["detail"] = f"{pipeline.refresh_universe(screener, engine, cfg.max_mcap_cr)} companies"
            elif step == "fundamentals":
                run["detail"] = f"{pipeline.refresh_fundamentals(screener, engine, args.batch or cfg.fundamentals_batch)} refreshed"
            elif step == "map":
                run["detail"] = f"{pipeline.refresh_mapping(engine)} mapped"
            elif step == "prices":
                token = pipeline.get_kite_token(engine, cfg.kite_access_token)
                run["detail"] = f"{pipeline.refresh_prices(KiteSource(cfg.kite_api_key, token), engine)} bars"
            elif step == "metrics":
                run["detail"] = f"{pipeline.compute_metrics(engine)} values"
            elif step == "ai":
                if not os.getenv("ANTHROPIC_API_KEY"):
                    run["status"], run["detail"] = "skipped", "ANTHROPIC_API_KEY secret not set"
                else:
                    import anthropic
                    run["detail"] = pipeline.run_ai(engine, anthropic.Anthropic(), int(os.getenv("AI_BATCH_LIMIT", "25")))
            elif step == "cleanup":
                run["detail"] = pipeline.purge_rejected(engine, vacuum=True)
            elif step == "alerts":
                from screener.alerts import record_and_diff
                report, changes = record_and_diff(engine)
                with open("alerts.md", "w") as f:
                    f.write(report)
                run["detail"] = f"{changes} changes"
            elif step == "documents":
                run["detail"] = f"{pipeline.fetch_documents(engine)} documents"
            else:
                raise ValueError(f"unknown step {step}")
        except Exception:
            failed = True
            run["status"], run["detail"] = "error", traceback.format_exc()[-4000:]
            logging.exception("step %s failed", step)
        run["finished_at"] = db.now()
        with engine.begin() as conn:
            conn.execute(db.job_runs.update().where(db.job_runs.c.id == run_id).values(**run))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
