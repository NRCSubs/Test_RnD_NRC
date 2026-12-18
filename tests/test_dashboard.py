from datetime import date, timedelta

import pytest

from screener import db, pipeline

st_testing = pytest.importorskip("streamlit.testing.v1")


def seed(path):
    e = db.get_engine(f"sqlite:///{path}")
    today = date.today()
    db.upsert(e, db.companies, [{"symbol": s, "name": f"{s} Ltd", "in_universe": True, "mcap_cr": m, "kite_token": i + 1}
                                for i, (s, m) in enumerate([("AAA", 900.0), ("BBB", 3000.0)])])
    rows, ratios = [], []
    for s, slope in (("AAA", 0.3), ("BBB", -0.05)):
        for i in range(400):
            d = today - timedelta(days=400 - i)
            rows.append({"symbol": s, "date": d, "open": 1, "high": 1, "low": 1, "close": 100 + i * slope, "volume": 1e5})
        ratios += [{"symbol": s, "key": k, "value": v} for k, v in
                   {"Current Price": 150.0, "Volume 1month average": 1e5, "Return on capital employed": 25.0,
                    "Average return on capital employed 5Years": 22.0, "Debt to equity": 0.1,
                    "Interest Coverage Ratio": 20.0, "Promoter holding": 60.0, "Pledged percentage": 0.0}.items()]
    for i in range(400):
        rows.append({"symbol": db.BENCHMARK_SYMBOL, "date": today - timedelta(days=400 - i), "open": 1, "high": 1,
                     "low": 1, "close": 100 + i * 0.05, "volume": 0})
    db.upsert(e, db.prices_daily, rows)
    db.upsert(e, db.top_ratios, ratios)
    pipeline.compute_metrics(e)


def test_dashboard_renders(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    seed(path)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    at = st_testing.AppTest.from_file("../app/dashboard.py", default_timeout=60).run()
    assert not at.exception, at.exception
    assert [m.value for m in at.metric][:2] == ["2", "2"]
    at.sidebar.multiselect[1].set_value(["roce_above_10"]).run()
    assert not at.exception
    assert at.metric[2].value == "2"
    at.sidebar.multiselect[0].set_value(["rs_uptrend_6m"]).run()
    assert at.metric[2].value == "1"
