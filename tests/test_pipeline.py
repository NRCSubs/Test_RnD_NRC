from datetime import date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import select

from screener import db, pipeline
from screener.sources import kite as kite_src
from screener.sources.screener_in import parse_company

FIX = Path(__file__).parent / "fixtures"


def engine():
    return db.get_engine("sqlite:///:memory:")


def test_store_company_and_docs_limit():
    e = engine()
    pipeline.store_company(e, "ACMEPUMP", parse_company((FIX / "company.html").read_text()))
    pipeline.store_company(e, "ACMEPUMP", parse_company((FIX / "company.html").read_text()))  # idempotent
    with e.connect() as c:
        comp = c.execute(select(db.companies)).one()._mapping
        assert comp["nse_symbol"] == "ACMEPUMP" and comp["mcap_cr"] == 4512
        assert len(c.execute(select(db.financials)).all()) == 5
        docs = c.execute(select(db.documents.c.kind)).all()
        assert sorted(k for (k,) in docs) == ["annual_report", "annual_report", "transcript"]


def test_map_instruments_prefers_nse_then_bse():
    comps = [{"symbol": "A", "nse_symbol": "AAA", "bse_code": "1"},
             {"symbol": "543210", "nse_symbol": None, "bse_code": "543210"},
             {"symbol": "Z", "nse_symbol": "ZZZ", "bse_code": None}]
    nse = [{"tradingsymbol": "AAA", "segment": "NSE", "instrument_type": "EQ", "instrument_token": 11},
           {"tradingsymbol": "NIFTY 500", "segment": "INDICES", "instrument_type": "EQ", "instrument_token": 99}]
    bse = [{"exchange_token": 543210, "segment": "BSE", "instrument_type": "EQ", "instrument_token": 22}]
    assert kite_src.map_instruments(comps, nse, bse) == {"A": ("NSE", 11), "543210": ("BSE", 22)}
    assert kite_src.benchmark_token(nse) == 99


def test_date_chunks_cover_range_without_overlap():
    chunks = list(kite_src.date_chunks(date(2015, 1, 1), date(2026, 12, 18)))
    assert chunks[0][0] == date(2015, 1, 1) and chunks[-1][1] == date(2026, 12, 18)
    for (_, b), (a, _) in zip(chunks, chunks[1:]):
        assert (a - b).days == 1
    assert all((b - a).days < 2000 for a, b in chunks)


def test_weekly_resample():
    idx = pd.bdate_range("2026-12-07", "2026-12-18")
    df = pd.DataFrame({"open": range(10), "high": range(10), "low": range(10),
                       "close": range(10), "volume": [100] * 10}, index=idx)
    w = kite_src.to_weekly(df)
    assert list(w["volume"]) == [500, 500] and list(w["close"]) == [4, 9]


class FakeKite:
    def __init__(self):
        self.calls = []

    def instruments(self, ex):
        if ex == "NSE":
            return [{"tradingsymbol": "ACMEPUMP", "segment": "NSE", "instrument_type": "EQ", "instrument_token": 11},
                    {"tradingsymbol": "NIFTY 500", "segment": "INDICES", "instrument_type": "EQ", "instrument_token": 99}]
        return []

    def historical_data(self, token, a, b, interval):
        self.calls.append((token, a, b))
        return [{"date": datetime(2026, 12, 17), "open": 1, "high": 2, "low": 1, "close": 2, "volume": 10}]


def test_refresh_prices_incremental(monkeypatch):
    monkeypatch.setattr(kite_src, "CALL_GAP_S", 0)
    e = engine()
    db.upsert(e, db.companies, [{"symbol": "ACMEPUMP", "nse_symbol": "ACMEPUMP", "in_universe": True}])
    fk = FakeKite()
    src = kite_src.KiteSource("", "", kite=fk)
    pipeline.refresh_prices(src, e, today=date(2026, 12, 18))
    first = len(fk.calls)
    assert {t for t, _, _ in fk.calls} == {11, 99}
    fk.calls.clear()
    pipeline.refresh_prices(src, e, today=date(2026, 12, 18))
    # The last stored day (17th) is fetched again so a part-day bar gets its final close.
    assert all(a == date(2026, 12, 17) for _, a, _ in fk.calls) and len(fk.calls) == 2 < first


def test_refresh_prices_stops_on_expired_login(monkeypatch):
    import pytest
    monkeypatch.setattr(kite_src, "CALL_GAP_S", 0)

    class TokenException(Exception):
        pass

    class ExpiredKite(FakeKite):
        def historical_data(self, token, a, b, interval):
            self.calls.append((token, a, b))
            raise TokenException("Incorrect `api_key` or `access_token`.")

    e = engine()
    db.upsert(e, db.companies, [{"symbol": "ACMEPUMP", "nse_symbol": "ACMEPUMP", "in_universe": True}])
    fk = ExpiredKite()
    with pytest.raises(RuntimeError, match="Connect Kite"):
        pipeline.refresh_prices(kite_src.KiteSource("", "", kite=fk), e, today=date(2026, 12, 18))
    assert len(fk.calls) == 1  # no retries, no hammering every symbol


class FakeScreener:
    """Mimics Screener's 15-column limit and per-column-set query results."""
    MAX_COLUMNS = 15

    def __init__(self):
        self.cols = ["Original"]

    def get_columns(self):
        return self.cols

    def set_columns(self, cols):
        self.cols = cols[:15]
        return self.cols

    def run_query(self, q):
        return [{"symbol": f"S{i}", "name": f"Co {i}",
                 "mcap_cr": 100.0 if "Market Capitalization" in self.cols else None,
                 "columns": {c: 1.0 for c in self.cols}} for i in range(600)]


def test_query_all_columns_merges_groups_and_restores():
    from screener.sources.screener_in import ScreenerClient
    fs = FakeScreener()
    fs.run_query_all_columns = ScreenerClient.run_query_all_columns.__get__(fs)
    e = engine()
    assert pipeline.refresh_universe(fs, e, 25000) == 600
    assert fs.cols == ["Original"]
    with e.connect() as c:
        keys = {k for (k,) in c.execute(select(db.top_ratios.c.key).where(db.top_ratios.c.symbol == "S1"))}
        assert keys == set(pipeline.SCREEN_COLUMNS)
        assert c.execute(select(db.companies.c.mcap_cr).where(db.companies.c.symbol == "S1")).scalar() == 100.0


def test_upsert_dedupes_keys_within_one_batch():
    e = engine()
    rows = [{"symbol": "A", "date": date(2026, 12, 17), "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1},
            {"symbol": "A", "date": date(2026, 12, 17), "open": 2, "high": 2, "low": 2, "close": 2, "volume": 2}]
    db.upsert(e, db.prices_daily, rows)
    with e.connect() as c:
        assert c.execute(select(db.prices_daily.c.close)).all() == [(2.0,)]


def test_alerts_report_new_and_dropped(monkeypatch):
    from screener import alerts
    e = engine()
    db.upsert(e, db.companies, [{"symbol": s, "name": s, "in_universe": True, "mcap_cr": 500.0, "kite_token": 1} for s in "AB"])
    db.upsert(e, db.top_ratios, [{"symbol": s, "key": k, "value": v} for s in "AB" for k, v in
                                 {"Current Price": 100.0, "Volume 1month average": 1e5}.items()])
    db.upsert(e, db.metrics, [{"symbol": "A", "key": "days_since_golden_cross", "value": 2.0}])
    monkeypatch.setattr(alerts, "DEFAULT_WATCH", ["golden_cross_recent"])
    report, n = alerts.record_and_diff(e, today=date(2026, 12, 17))
    assert n == 0 and "First snapshot" in report
    db.upsert(e, db.metrics, [{"symbol": "A", "key": "days_since_golden_cross", "value": 40.0},
                              {"symbol": "B", "key": "days_since_golden_cross", "value": 1.0}])
    report, n = alerts.record_and_diff(e, today=date(2026, 12, 18))
    assert n == 2 and "**New:** B (B)" in report and "**Dropped out:** A (A)" in report


def test_map_instruments_finds_sme_series():
    nse = [{"tradingsymbol": "EMRG-SM", "instrument_token": 31, "segment": "NSE", "instrument_type": "EQ"},
           {"tradingsymbol": "T2T-BE", "instrument_token": 32, "segment": "NSE", "instrument_type": "EQ"},
           {"tradingsymbol": "BOTH", "instrument_token": 33, "segment": "NSE", "instrument_type": "EQ"},
           {"tradingsymbol": "BOTH-BE", "instrument_token": 34, "segment": "NSE", "instrument_type": "EQ"}]
    comps = [{"symbol": s, "nse_symbol": s, "bse_code": None} for s in ("EMRG", "T2T", "BOTH")]
    assert kite_src.map_instruments(comps, nse, []) == {
        "EMRG": ("NSE", 31), "T2T": ("NSE", 32), "BOTH": ("NSE", 33)}


def test_map_instruments_falls_back_to_screener_symbol():
    nse = [{"tradingsymbol": "SIMCA-ST", "instrument_token": 41, "segment": "NSE", "instrument_type": "EQ"}]
    bse = [{"exchange_token": 544971, "instrument_token": 42, "segment": "BSE", "instrument_type": "EQ"}]
    comps = [{"symbol": "SIMCA", "nse_symbol": None, "bse_code": None},
             {"symbol": "544971", "nse_symbol": None, "bse_code": None}]
    assert kite_src.map_instruments(comps, nse, bse) == {"SIMCA": ("NSE", 41), "544971": ("BSE", 42)}


def test_market_refresh_runs_once_at_a_time(monkeypatch, tmp_path):
    import threading
    from types import SimpleNamespace
    from screener import runner

    e = db.get_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")  # shared across threads
    gate, ran = threading.Event(), []

    def fake_step(engine_, step, cfg, *a, **k):
        with engine_.begin() as conn:
            conn.execute(db.job_runs.insert().values(job=step, started_at=db.now(), status="running", detail=""))
        gate.wait(5)
        ran.append(step)
        with engine_.begin() as conn:
            conn.execute(db.job_runs.update().where(db.job_runs.c.job == step).values(status="ok", finished_at=db.now()))
        return True

    monkeypatch.setattr(runner, "run_step", fake_step)
    cfg = SimpleNamespace(kite_api_key="k", kite_access_token="")
    assert runner.start_market_refresh(e, cfg) is True
    for _ in range(50):
        if runner.refresh_running(e):
            break
        threading.Event().wait(0.02)
    assert runner.start_market_refresh(e, cfg) is False  # second click while running does nothing
    gate.set()
    for _ in range(100):
        if len(ran) == 3:
            break
        threading.Event().wait(0.02)
    assert ran == ["prices", "metrics", "alerts"] and not runner.refresh_running(e)
