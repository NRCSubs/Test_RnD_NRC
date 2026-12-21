from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from screener import db, pipeline
from screener.engine import rules, technicals
from screener.engine.screens import SCREENS


def bars(closes, volumes=None, end="2026-12-18"):
    idx = pd.bdate_range(end=end, periods=len(closes))
    v = volumes if volumes is not None else [1000] * len(closes)
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": v}, index=idx)


def test_golden_cross_detected_with_days_since():
    # long decline then a sharp rally: 50 EMA crosses above 200 EMA near the end
    closes = list(np.linspace(200, 100, 400)) + list(np.linspace(100, 260, 90))
    m = technicals.ema_cross(pd.Series(closes, index=pd.bdate_range(end="2026-12-18", periods=len(closes))))
    assert m["ema50_above_200"] == 1.0
    assert m["days_since_golden_cross"] is not None and 0 <= m["days_since_golden_cross"] < 60


def test_no_golden_cross_when_always_below():
    closes = list(np.linspace(300, 100, 400))
    m = technicals.ema_cross(pd.Series(closes, index=pd.bdate_range(end="2026-12-18", periods=400)))
    assert m["ema50_above_200"] == 0.0 and m["days_since_golden_cross"] is None


def test_relative_strength_up_when_outperforming():
    idx = pd.bdate_range(end="2026-12-18", periods=300)
    stock = pd.Series(np.linspace(100, 200, 300), index=idx)
    bench = pd.Series(np.linspace(100, 120, 300), index=idx)
    m = technicals.relative_strength(stock, bench)
    assert m["rs_change_3m"] > 0 and m["rs_slope_3m"] > 0 and m["rs_slope_6m"] > 0 and m["rs_above_50dma"] == 1.0
    m = technicals.relative_strength(bench, stock)
    assert m["rs_change_6m"] < 0 and m["rs_slope_6m"] < 0


def test_weekly_volume_ratio_uses_last_completed_week():
    n = 150  # ends on Friday 2026-12-18
    vols = [1000] * (n - 5) + [3500] * 5
    m = technicals.weekly_volume(bars([100] * n, vols))
    assert m["week_volume_ratio"] == pytest.approx(3.5)
    # on a Wednesday the in-progress week is ignored
    m = technicals.weekly_volume(bars([100] * n, vols, end="2026-12-16"))
    assert m["week_volume_ratio"] < 3


def frame():
    return pd.DataFrame({
        "return_on_capital_employed": [25, 8, 15, None],
        "average_return_on_capital_employed_5years": [22, 9, 14, 30],
        "debt_to_equity": [0.1, 0.2, 1.5, 0.0],
        "interest_coverage_ratio": [20, 3, 2, None],
        "opm": [18, 10, 20, 25], "opm_5year": [16, 15, 21, 20],
        "free_cash_flow_3years": [50, -5, 10, 30],
        "days_since_golden_cross": [3, None, 30, 1],
        "week_volume_ratio": [1.2, 4, 3.1, 0.5],
    }, index=["A", "B", "C", "D"])


def test_conditions_and_missing_data_fail():
    f = frame()
    assert list(rules.run(f, {"screen": "roce_above_10"}, SCREENS).index) == ["A", "C"]
    assert list(rules.run(f, {"screen": "low_debt"}, SCREENS).index) == ["A", "D"]
    assert list(rules.run(f, {"screen": "pricing_power"}, SCREENS).index) == ["A", "C", "D"]
    assert list(rules.run(f, {"screen": "quality_compounder"}, SCREENS).index) == ["A"]


def test_any_not_ref_between_and_sort():
    f = frame()
    cond = {"any": [{"screen": "golden_cross_recent"}, {"screen": "weekly_volume_surge"}]}
    assert set(rules.run(f, cond, SCREENS).index) == {"A", "B", "C", "D"}
    assert list(rules.run(f, {"not": {"screen": "golden_cross_recent"}}, SCREENS).index) == ["B", "C"]
    assert list(rules.run(f, {"field": "opm", "op": ">", "ref": "opm_5year"}).index) == ["A", "D"]
    assert list(rules.run(f, {"field": "opm", "op": "between", "value": [15, 20]}).index) == ["A", "C"]
    out = rules.run(f, {"field": "opm", "op": ">", "value": 0}, sort_by="opm", ascending=False, limit=2)
    assert list(out.index) == ["D", "C"]
    assert rules.run(f, {"field": "no_such_field", "op": ">", "value": 0}).empty
    with pytest.raises(KeyError):
        rules.run(f, {"screen": "nope"}, SCREENS)


def test_all_builtin_screens_evaluate():
    f = frame()
    for name in SCREENS:
        rules.evaluate(f, {"screen": name}, SCREENS)


def test_compute_metrics_and_load_frame_end_to_end():
    e = db.get_engine("sqlite:///:memory:")
    today = date.today()
    days = [today - timedelta(days=i) for i in range(500, -1, -1)]
    db.upsert(e, db.companies, [{"symbol": "UP", "name": "Up Ltd", "in_universe": True, "mcap_cr": 900},
                                {"symbol": "OLD", "name": "Gone", "in_universe": False}])
    rows = []
    for i, d in enumerate(days):
        rows.append({"symbol": db.BENCHMARK_SYMBOL, "date": d, "open": 100, "high": 100, "low": 100, "close": 100 + i * 0.01, "volume": 0})
        rows.append({"symbol": "UP", "date": d, "open": 1, "high": 1, "low": 1, "close": 50 + i * 0.3, "volume": 1000})
    db.upsert(e, db.prices_daily, rows)
    db.upsert(e, db.top_ratios, [{"symbol": "UP", "key": "Return on capital employed", "value": 21.0}])
    assert pipeline.compute_metrics(e) > 10
    f = rules.load_frame(e)
    assert list(f.index) == ["UP"]
    assert f.loc["UP", "return_on_capital_employed"] == 21.0
    assert f.loc["UP", "rs_slope_6m"] > 0 and f.loc["UP", "ema50_above_200"] == 1.0
    assert rules.run(f, {"screen": "rs_uptrend_6m"}, SCREENS).index.tolist() == ["UP"]


def test_cleanup_rejects_and_keeps_sme():
    from screener.engine import cleanup
    f = pd.DataFrame({
        "kite_token": [1, 2, None, 4], "mcap_cr": [500, 50, 900, 800], "current_price": [120, 40, 200, 5],
        "traded_value_1m_lakh": [80, 80, 80, 80], "volume_1month_average": [1e4] * 4, "is_sme": [1, 0, 0, 0],
        "pledged_percentage": [0, 0, 0, 0], "promoter_holding": [60, 60, 60, 60],
    }, index=["SMEOK", "TINY", "NOKITE", "PENNY"])
    assert list(cleanup.clean(f).index) == ["SMEOK"]
    r = cleanup.reject_reasons(f)
    assert r.loc["TINY", "tiny_mcap"] and r.loc["NOKITE", "no_kite_listing"] and r.loc["PENNY", "penny_price"]
    assert len(cleanup.clean(f, disabled={"no_kite_listing", "tiny_mcap", "penny_price"})) == 4


def test_purge_rejected_deletes_heavy_data_and_readmits():
    e = db.get_engine("sqlite:///:memory:")
    today = date.today()
    db.upsert(e, db.companies, [{"symbol": "GOOD", "name": "Good", "in_universe": True, "mcap_cr": 900, "kite_token": 1},
                                {"symbol": "PENNY", "name": "Penny", "in_universe": True, "mcap_cr": 900, "kite_token": 2}])
    ratios = []
    for sym, price in (("GOOD", 500.0), ("PENNY", 4.0)):
        ratios += [{"symbol": sym, "key": "Current Price", "value": price},
                   {"symbol": sym, "key": "Volume 1month average", "value": 1e5}]
        db.upsert(e, db.prices_daily, [{"symbol": sym, "date": today, "open": 1, "high": 1, "low": 1, "close": price, "volume": 1}])
        db.upsert(e, db.financials, [{"symbol": sym, "statement": "ratios", "line_item": "ROCE %", "period": "Mar 2026", "value": 20}])
    db.upsert(e, db.top_ratios, ratios)
    assert pipeline.purge_rejected(e) == "1 excluded, 0 readmitted, 1 kept"
    from sqlalchemy import select
    with e.connect() as c:
        assert {s for (s,) in c.execute(select(db.prices_daily.c.symbol))} == {"GOOD"}
        assert {s for (s,) in c.execute(select(db.financials.c.symbol))} == {"GOOD"}
        assert c.execute(select(db.companies.c.excluded).where(db.companies.c.symbol == "PENNY")).scalar()
    db.upsert(e, db.top_ratios, [{"symbol": "PENNY", "key": "Current Price", "value": 25.0}])
    assert pipeline.purge_rejected(e) == "0 excluded, 1 readmitted, 2 kept"


def test_rsi_extremes_and_screen():
    import pandas as pd
    from screener.engine import technicals, rules
    from screener.engine.screens import all_screens
    up = pd.Series(range(1, 101), dtype=float)
    assert technicals.rsi(up) == 100.0
    assert technicals.rsi(up[::-1].reset_index(drop=True)) < 1
    assert technicals.rsi(up[:20]) is None
    frame = pd.DataFrame({"rsi_14": [20.0, 30.0, None]}, index=["A", "B", "C"])
    assert list(rules.run(frame, {"screen": "rsi_deep_oversold"}, all_screens()).index) == ["A"]
