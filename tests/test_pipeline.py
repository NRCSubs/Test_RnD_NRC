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
    assert all(a == date(2026, 12, 18) for _, a, _ in fk.calls) and len(fk.calls) == 2 < first
