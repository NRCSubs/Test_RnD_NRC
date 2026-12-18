"""Database schema and upsert helpers. Works on Postgres (hosted) and SQLite (local/tests)."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, Integer, MetaData, String, Table, Text,
    create_engine,
)
from sqlalchemy.engine import Engine

metadata = MetaData()

# One row per listed company. `symbol` is Screener's slug: NSE symbol, or BSE code for BSE-only stocks.
companies = Table(
    "companies", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("name", String(256)),
    Column("nse_symbol", String(32)),
    Column("bse_code", String(16)),
    Column("sector", String(128)),
    Column("industry", String(128)),
    Column("mcap_cr", Float),
    Column("in_universe", Boolean, default=True),
    Column("kite_exchange", String(8)),
    Column("kite_token", Integer),
    Column("excluded", Boolean, default=False),   # removed by the cleanup filter; heavy data purged
    Column("exclude_reason", String(256)),
    Column("fundamentals_updated_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)),
)

# Daily OHLCV. The benchmark is stored under symbol BENCHMARK_SYMBOL. Weekly bars are derived from these.
prices_daily = Table(
    "prices_daily", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("date", Date, primary_key=True),
    Column("open", Float), Column("high", Float), Column("low", Float), Column("close", Float),
    Column("volume", Float),
)

# Headline numbers from the top of the Screener company page (Market Cap, ROCE, ROE, P/E, ...).
top_ratios = Table(
    "top_ratios", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("key", String(64), primary_key=True),
    Column("value", Float),
    Column("as_of", DateTime(timezone=True)),
)

# Long-format statements: quarters, profit-loss, balance-sheet, cash-flow, ratios, shareholding.
financials = Table(
    "financials", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("statement", String(32), primary_key=True),
    Column("line_item", String(128), primary_key=True),
    Column("period", String(32), primary_key=True),
    Column("value", Float),
)

# Computed metrics (technicals now, AI scores later), one row per symbol and metric.
metrics = Table(
    "metrics", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("key", String(64), primary_key=True),
    Column("value", Float),
    Column("as_of", DateTime(timezone=True)),
)

# AI judgement assessments: scores, evidence quotes and reasoning, one row per company and run.
ai_assessments = Table(
    "ai_assessments", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("as_of", DateTime(timezone=True), primary_key=True),
    Column("model", String(64)),
    Column("documents", Text),      # which documents were read
    Column("result", Text),         # JSON
)

# Nightly screen membership, used for alerts (who entered or left a screen) and history.
screen_hits = Table(
    "screen_hits", metadata,
    Column("date", Date, primary_key=True),
    Column("screen", String(64), primary_key=True),
    Column("symbol", String(32), primary_key=True),
)

# Saved backtest results, shown in the dashboard.
backtest_runs = Table(
    "backtest_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True)),
    Column("screen", String(128)),
    Column("params", Text),
    Column("summary", Text),
    Column("periods", Text),
    Column("skipped_fields", Text),
)

# Annual reports, concall transcripts, presentations. Text is filled in by the document fetcher.
documents = Table(
    "documents", metadata,
    Column("symbol", String(32), primary_key=True),
    Column("url", String(512), primary_key=True),
    Column("kind", String(32)),          # annual_report | transcript | ppt | recording | notes
    Column("period", String(64)),
    Column("text", Text),
    Column("fetched_at", DateTime(timezone=True)),
)

job_runs = Table(
    "job_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("job", String(64)),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Column("status", String(16)),
    Column("detail", Text),
)

# Small key/value store, e.g. today's Kite access token saved by the login callback.
settings = Table(
    "settings", metadata,
    Column("key", String(64), primary_key=True),
    Column("value", Text),
    Column("updated_at", DateTime(timezone=True)),
)

BENCHMARK_SYMBOL = "^NIFTY500"


def get_engine(url: str) -> Engine:
    if url.startswith("sqlite:///"):
        path = url.removeprefix("sqlite:///")
        if path and path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    # Neon closes idle connections, and steps can spend many minutes scraping between writes.
    engine = create_engine(url, future=True, pool_pre_ping=True, pool_recycle=240)
    metadata.create_all(engine)
    _add_missing_columns(engine)
    return engine


def _add_missing_columns(engine: Engine) -> None:
    """create_all() does not add columns to existing tables, so add any new ones here."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    ddl = col.type.compile(dialect=engine.dialect)
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}'))


def now() -> datetime:
    return datetime.now(timezone.utc)


def upsert(engine: Engine, table: Table, rows: Iterable[dict], chunk: int = 1000) -> int:
    """Insert rows, updating non-key columns on primary-key conflict."""
    rows = list(rows)
    if not rows:
        return 0
    if engine.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    pk = [c.name for c in table.primary_key.columns]
    # Postgres rejects one statement touching the same key twice, so keep the last row per key.
    rows = list({tuple(r[k] for k in pk): r for r in rows}.values())
    # A multi-row INSERT needs every row to have the same columns, so group rows by their key sets.
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault(tuple(sorted(r)), []).append(r)
    with engine.begin() as conn:
        for i, part in ((i, g[i:i + chunk]) for g in groups.values() for i in range(0, len(g), chunk)):
            stmt = insert(table).values(part)
            cols = [k for k in part[0] if k not in pk]
            if cols:
                stmt = stmt.on_conflict_do_update(
                    index_elements=pk, set_={c: stmt.excluded[c] for c in cols})
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=pk)
            conn.execute(stmt)
    return len(rows)
