"""Refresh steps. Each one is safe to re-run and only writes what changed."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import func, select, update

from . import db
from .sources import kite as kite_src
from .sources.documents import fetch_text
from .ai.scoring import MAX_DOC_CHARS, extract_mdna
from .sources.screener_in import ScreenerClient

log = logging.getLogger(__name__)
HISTORY_YEARS = 10

# Captured for every company each night from Screener's query results (15 per pass).
SCREEN_COLUMNS = [
    "Market Capitalization", "Number of equity shares", "Face value", "Is SME",
    "Return on capital employed", "Average return on capital employed 5Years", "Return on equity",
    "Average return on equity 5Years", "Debt to equity", "Interest Coverage Ratio", "Current ratio",
    "Free cash flow 3years", "Cash Conversion Cycle", "Altman Z Score", "Sales growth 3Years",
    "Sales growth 5Years", "Profit growth 3Years", "Profit growth 5Years", "YOY Quarterly sales growth",
    "YOY Quarterly profit growth", "OPM", "OPM 5Year", "OPM last year", "Price to Earning",
    "Price to book value", "EVEBITDA", "PEG Ratio", "Industry PE", "Earnings yield",
    "Price to Free Cash Flow", "Dividend yield", "Promoter holding", "Change in promoter holding 3Years",
    "Pledged percentage", "FII holding", "Change in FII holding", "DII holding", "Change in DII holding",
    "Number of Shareholders", "Number of Shareholders 1year back", "Return over 3months",
    "Return over 6months", "Return over 1year", "Relative Strength", "Down from 52w high",
    "Delivery percentage 1month", "Volume 1month average",
]
DOCS_PER_COMPANY = {"annual_report": 2, "transcript": 4}


def refresh_universe(client: ScreenerClient, engine, max_mcap_cr: float) -> int:
    rows = client.run_query_all_columns(f"Market Capitalization < {max_mcap_cr:g}", SCREEN_COLUMNS)
    if len(rows) < 500:
        raise RuntimeError(f"Universe query returned only {len(rows)} companies; refusing to shrink the universe")
    stamp = db.now()
    db.upsert(engine, db.companies, [
        {"symbol": r["symbol"], "name": r["name"], "in_universe": True, "updated_at": stamp,
         **({"mcap_cr": r["mcap_cr"]} if r["mcap_cr"] is not None else {})}
        for r in rows])
    # Every column in the user's Screener column set becomes a headline ratio for all companies at once.
    db.upsert(engine, db.top_ratios, [
        {"symbol": r["symbol"], "key": k, "value": v, "as_of": stamp}
        for r in rows for k, v in r.get("columns", {}).items()])
    keep = {r["symbol"] for r in rows}
    with engine.begin() as conn:
        current = {s for (s,) in conn.execute(select(db.companies.c.symbol).where(db.companies.c.in_universe))}
        dropped = current - keep
        if dropped:
            conn.execute(update(db.companies).where(db.companies.c.symbol.in_(dropped)).values(in_universe=False))
    log.info("universe: %d companies, %d dropped", len(rows), len(dropped))
    return len(rows)


def store_company(engine, symbol: str, data: dict) -> None:
    stamp = db.now()
    db.upsert(engine, db.companies, [{
        "symbol": symbol, "name": data.get("name"), "nse_symbol": data.get("nse_symbol"),
        "bse_code": data.get("bse_code"), "sector": data.get("sector"), "industry": data.get("industry"),
        "fundamentals_updated_at": stamp,
        **({"mcap_cr": data["top_ratios"]["Market Cap"]} if data["top_ratios"].get("Market Cap") else {}),
    }])
    db.upsert(engine, db.top_ratios, [
        {"symbol": symbol, "key": k, "value": v, "as_of": stamp} for k, v in data["top_ratios"].items()])
    rows = [{"symbol": symbol, "statement": st, **r} for st, rs in data["statements"].items() for r in rs]
    # Screener sometimes repeats a line item name within a table; keep the first occurrence.
    seen, unique = set(), []
    for r in rows:
        key = (r["statement"], r["line_item"], r["period"])
        if key not in seen:
            seen.add(key)
            unique.append(r)
    db.upsert(engine, db.financials, unique)
    docs, counts = [], {}
    for d in data["documents"]:
        counts[d["kind"]] = counts.get(d["kind"], 0) + 1
        if d["url"].lower().split("?")[0].endswith(".zip"):
            continue  # SME IPO prospectus bundles, not annual reports
        if counts[d["kind"]] <= DOCS_PER_COMPANY.get(d["kind"], 0):
            docs.append({"symbol": symbol, "url": d["url"], "kind": d["kind"], "period": d["period"]})
    db.upsert(engine, db.documents, docs)


def refresh_fundamentals(client: ScreenerClient, engine, batch: int) -> int:
    """Refresh the `batch` companies with the oldest fundamentals, so the whole universe rotates through."""
    c = db.companies.c
    with engine.connect() as conn:
        symbols = [s for (s,) in conn.execute(
            select(c.symbol).where(c.in_universe, c.excluded.is_not(True))
            .order_by(c.fundamentals_updated_at.is_not(None), c.fundamentals_updated_at).limit(batch))]
    done = 0
    for sym in symbols:
        try:
            store_company(engine, sym, client.company(sym))
            done += 1
        except Exception:
            log.exception("fundamentals failed for %s", sym)
    log.info("fundamentals: %d/%d refreshed", done, len(symbols))
    return done


def get_kite_token(engine, env_token: str) -> str:
    with engine.connect() as conn:
        row = conn.execute(select(db.settings.c.value).where(db.settings.c.key == "kite_access_token")).first()
    return row[0] if row else env_token


def store_mapping(engine, comps: list[dict], nse: list[dict], bse: list[dict]) -> dict:
    mapping = kite_src.map_instruments(comps, nse, bse)
    db.upsert(engine, db.companies, [
        {"symbol": s, "kite_exchange": ex, "kite_token": tok} for s, (ex, tok) in mapping.items()])
    return mapping


def refresh_mapping(engine) -> int:
    """Map companies to Kite instruments using Kite's public instrument dump (no login needed)."""
    import csv
    import io

    import requests

    def dump(exchange):
        r = requests.get(f"https://api.kite.trade/instruments/{exchange}", timeout=60)
        r.raise_for_status()
        rows = list(csv.DictReader(io.StringIO(r.text)))
        for row in rows:
            row["instrument_token"] = int(row["instrument_token"])
        return rows

    c = db.companies.c
    with engine.connect() as conn:
        comps = [dict(r._mapping) for r in conn.execute(
            select(c.symbol, c.nse_symbol, c.bse_code).where(c.in_universe))]
    mapping = store_mapping(engine, comps, dump("NSE"), dump("BSE"))
    log.info("mapping: %d of %d companies have a Kite listing", len(mapping), len(comps))
    return len(mapping)


def refresh_prices(kite: kite_src.KiteSource, engine, today: date | None = None) -> int:
    today = today or date.today()
    nse, bse = kite.instruments("NSE"), kite.instruments("BSE")
    c = db.companies.c
    with engine.connect() as conn:
        comps = [dict(r._mapping) for r in conn.execute(
            select(c.symbol, c.nse_symbol, c.bse_code, c.excluded).where(c.in_universe))]
        last = dict(conn.execute(select(db.prices_daily.c.symbol, func.max(db.prices_daily.c.date))
                                 .group_by(db.prices_daily.c.symbol)).all())
    mapping = store_mapping(engine, comps, nse, bse)
    excluded = {x["symbol"] for x in comps if x.get("excluded")}
    targets = [(db.BENCHMARK_SYMBOL, kite_src.benchmark_token(nse))] + [
        (s, tok) for s, (_, tok) in mapping.items() if s not in excluded]
    written = 0
    for sym, tok in targets:
        # Re-fetch the last stored day too: a refresh during market hours stores a part-day bar,
        # which the next refresh must overwrite with the final close.
        start = last[sym] if sym in last else today - timedelta(days=365 * HISTORY_YEARS)
        try:
            bars = kite.history(tok, start, today)
            written += db.upsert(engine, db.prices_daily, [{"symbol": sym, **b} for b in bars])
        except Exception as e:
            if type(e).__name__ == "TokenException":
                raise RuntimeError("Kite login has expired. Click 'Connect Kite' on the dashboard, "
                                   "which also starts a price refresh.") from e
            log.exception("prices failed for %s", sym)
    log.info("prices: %d instruments, %d bars written, %d companies unmapped",
             len(targets), written, len(comps) - len(mapping))
    return written


def fetch_documents(engine, limit: int = 1500) -> int:
    """Download pending documents, companies that pass the AI prefilter first."""
    d = db.documents.c
    try:
        from .engine import rules
        from .engine.screens import SCREENS
        priority = set(rules.run(rules.load_frame(engine), AI_PREFILTER, SCREENS).index)
    except Exception:
        log.exception("could not compute document priority")
        priority = set()
    with engine.connect() as conn:
        skip = {x for (x,) in conn.execute(select(db.companies.c.symbol).where(db.companies.c.excluded.is_(True)))}
        pending = [r for r in conn.execute(select(d.symbol, d.url, d.kind).where(d.fetched_at.is_(None))
                                           .where(d.kind.in_(list(DOCS_PER_COMPANY)))).all() if r[0] not in skip]
    pending = sorted(pending, key=lambda r: r[0] not in priority)[:limit]
    done = 0
    for sym, url, kind in pending:
        try:
            text = fetch_text(url)
            # Keep only what the AI step reads, so the database stays small.
            text = extract_mdna(text) if kind == "annual_report" else text[:MAX_DOC_CHARS]
        except Exception as e:
            log.warning("document failed %s %s: %s", sym, url, e)
            text = None
        try:
            db.upsert(engine, db.documents, [{"symbol": sym, "url": url, "text": text, "fetched_at": db.now()}])
            done += text is not None
        except Exception:
            log.exception("saving document failed %s %s", sym, url)
    log.info("documents: %d/%d fetched", done, len(pending))
    return done


def compute_metrics(engine, chunk: int = 400, lookback_days: int = 800) -> int:
    """Compute technical metrics for every priced stock and store them in `metrics`."""
    import pandas as pd

    from .engine import technicals

    p = db.prices_daily.c
    since = date.today() - timedelta(days=lookback_days)
    with engine.connect() as conn:
        bench = pd.DataFrame(conn.execute(select(p.date, p.close).where(p.symbol == db.BENCHMARK_SYMBOL, p.date >= since)).all(),
                             columns=["date", "close"])
        symbols = [s for (s,) in conn.execute(select(p.symbol).distinct()) if s != db.BENCHMARK_SYMBOL]
    if bench.empty:
        raise RuntimeError("No Nifty 500 prices; run the prices step first")
    bench_close = bench.assign(date=pd.to_datetime(bench["date"])).set_index("date")["close"]
    stamp, written = db.now(), 0
    for i in range(0, len(symbols), chunk):
        part = symbols[i:i + chunk]
        with engine.connect() as conn:
            df = pd.DataFrame(conn.execute(select(p.symbol, p.date, p.open, p.high, p.low, p.close, p.volume)
                                           .where(p.symbol.in_(part), p.date >= since)).all(),
                              columns=["symbol", "date", "open", "high", "low", "close", "volume"])
        df["date"] = pd.to_datetime(df["date"])
        rows = []
        for sym, g in df.groupby("symbol"):
            if len(g) < 30:
                continue
            try:
                m = technicals.compute(g.set_index("date").drop(columns="symbol"), bench_close)
            except Exception:
                log.exception("metrics failed for %s", sym)
                continue
            rows += [{"symbol": sym, "key": k, "value": v, "as_of": stamp} for k, v in m.items() if v is not None]
        written += db.upsert(engine, db.metrics, rows)
    log.info("metrics: %d values for %d symbols", written, len(symbols))
    return written


AI_PREFILTER = {"all": [{"screen": "roce_above_10"}, {"screen": "low_debt"}]}


def run_ai(engine, client, limit: int) -> str:
    """Collect finished AI batches, then submit the next companies that pass the hard-number prefilter."""
    from .ai import scoring
    from .engine import rules
    from .engine.screens import SCREENS

    stored = scoring.collect(engine, client)
    frame = rules.load_frame(engine)
    symbols = list(rules.run(frame, AI_PREFILTER, SCREENS).index)
    submitted = scoring.submit(engine, client, symbols, limit) if limit > 0 else 0
    return f"{stored} stored, {submitted} submitted ({len(symbols)} pass the prefilter)"


def purge_rejected(engine, vacuum: bool = False) -> str:
    """Apply the cleanup filter: mark rejected companies excluded and delete their heavy data
    (prices, statements, documents, computed metrics). Screener's headline columns are kept so the
    company is re-checked every night; one that passes again is un-excluded and reloaded by the
    normal rotation."""
    from sqlalchemy import delete, text

    from .engine import cleanup, rules

    frame = rules.load_frame(engine)
    reasons = cleanup.reject_reasons(frame)
    hit = reasons.any(axis=1)
    labels = {r["id"]: r["label"] for r in cleanup.REJECT_RULES}
    rejected = {s: "; ".join(labels[k] for k in reasons.columns if reasons.at[s, k]) for s in frame.index[hit]}
    was = set(frame.index[frame["excluded"].fillna(False).astype(bool)])
    readmit = was - set(rejected)
    c = db.companies.c
    db.upsert(engine, db.companies, [{"symbol": s, "excluded": True, "exclude_reason": r[:256]} for s, r in rejected.items()])
    db.upsert(engine, db.companies, [{"symbol": s, "excluded": False, "exclude_reason": None,
                                      "fundamentals_updated_at": None} for s in readmit])
    syms = list(rejected)
    for i in range(0, len(syms), 500):
        part = syms[i:i + 500]
        with engine.begin() as conn:
            for table in (db.prices_daily, db.financials, db.documents, db.metrics):
                conn.execute(delete(table).where(table.c.symbol.in_(part)))
    if vacuum and engine.dialect.name == "postgresql":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            for t in ("prices_daily", "financials", "documents", "metrics"):
                conn.execute(text(f"VACUUM (ANALYZE) {t}"))
    log.info("cleanup: %d excluded (%d newly), %d readmitted, %d kept",
             len(rejected), len(set(rejected) - was), len(readmit), len(frame) - len(rejected))
    return f"{len(rejected)} excluded, {len(readmit)} readmitted, {len(frame) - len(rejected)} kept"
