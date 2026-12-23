"""Runs one data step and records it in job_runs. Used by the GitHub jobs and by the dashboard."""
from __future__ import annotations

import logging
import os
import threading
import traceback
from datetime import timedelta

from sqlalchemy import select

from screener import db, pipeline
from screener.sources.kite import KiteSource


def run_step(engine, step: str, cfg, screener=None, batch: int | None = None) -> bool:
    """Run one step and record it in job_runs (status 'running' while it runs). Returns True if it succeeded."""
    run = {"job": step, "started_at": db.now(), "status": "running", "detail": ""}
    with engine.begin() as conn:
        run_id = conn.execute(db.job_runs.insert().values(**run)).inserted_primary_key[0]
    run["status"] = "ok"
    try:
        if step == "universe":
            run["detail"] = f"{pipeline.refresh_universe(screener, engine, cfg.max_mcap_cr)} companies"
        elif step == "fundamentals":
            run["detail"] = f"{pipeline.refresh_fundamentals(screener, engine, batch or cfg.fundamentals_batch)} refreshed"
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
        run["status"], run["detail"] = "error", traceback.format_exc()[-4000:]
        logging.exception("step %s failed", step)
    run["finished_at"] = db.now()
    with engine.begin() as conn:
        conn.execute(db.job_runs.update().where(db.job_runs.c.id == run_id).values(**run))
    return run["status"] != "error"


MARKET_STEPS = ("prices", "metrics", "alerts")
_lock = threading.Lock()


def refresh_running(engine, within_minutes: int = 45) -> bool:
    """True when a price or technicals refresh started recently and has not finished."""
    j = db.job_runs.c
    with engine.connect() as conn:
        row = conn.execute(select(j.id).where(j.job.in_(MARKET_STEPS), j.status == "running",
                                              j.started_at > db.now() - timedelta(minutes=within_minutes))
                           .limit(1)).first()
    return row is not None


def start_market_refresh(engine, cfg) -> bool:
    """Refresh prices, technicals and alerts in a background thread. False if one is already running."""
    with _lock:
        if refresh_running(engine):
            return False

        def work():
            for step in MARKET_STEPS:
                if not run_step(engine, step, cfg) and step == "prices":
                    break  # without new prices there is nothing new to compute

        threading.Thread(target=work, name="market-refresh", daemon=True).start()
        return True
