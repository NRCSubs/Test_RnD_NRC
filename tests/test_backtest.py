from datetime import date, timedelta

import numpy as np
import pandas as pd

from screener import backtest, db
from screener.engine.screens import all_screens


def seed():
    e = db.get_engine("sqlite:///:memory:")
    days = pd.bdate_range("2019-01-01", "2026-12-18")
    rows = []
    for s, drift in (("WIN", 0.0012), ("LOSE", -0.0004)):
        close = 100 * np.exp(np.arange(len(days)) * drift)
        rows += [{"symbol": s, "date": d.date(), "open": c, "high": c, "low": c, "close": float(c), "volume": 1e5}
                 for d, c in zip(days, close)]
    rows += [{"symbol": db.BENCHMARK_SYMBOL, "date": d.date(), "open": 1, "high": 1, "low": 1,
              "close": float(100 * np.exp(i * 0.0004)), "volume": 0} for i, d in enumerate(days)]
    db.upsert(e, db.prices_daily, rows)
    fin = []
    for s, roce in (("WIN", 25.0), ("LOSE", 6.0)):
        for y in range(2016, 2027):
            vals = {"Sales": 100 * 1.2 ** (y - 2016), "Net Profit": 10 * 1.2 ** (y - 2016), "EPS in Rs": 1.0 * 1.2 ** (y - 2016),
                    "ROCE %": roce, "OPM %": 18.0, "Equity Capital": 10.0, "Reserves": 50.0, "Borrowings": 5.0,
                    "Profit before tax": 14.0, "Interest": 1.0, "Free Cash Flow": 5.0}
            fin += [{"symbol": s, "statement": st, "line_item": k, "period": f"Mar {y}", "value": v}
                    for k, v in vals.items() for st in (["ratios"] if k == "ROCE %" else ["profit-loss"])]
    db.upsert(e, db.financials, fin)
    return e


def test_period_end_and_point_in_time():
    assert backtest.period_end("Mar 2024") == pd.Timestamp("2024-03-31")
    assert backtest.period_end("TTM") is None
    e = seed()
    from sqlalchemy import select
    with e.connect() as c:
        fin = pd.DataFrame(c.execute(select(db.financials.c.symbol, db.financials.c.statement, db.financials.c.line_item,
                                            db.financials.c.period, db.financials.c.value)).all(),
                           columns=["symbol", "statement", "line_item", "period", "value"])
    a = backtest.annual_table(fin)
    # On 1 May 2024 the March 2024 results are not public yet (75-day lag), so FY2023 is used.
    assert backtest.asof(a, pd.Timestamp("2024-05-01")).loc["WIN", "sales"] == 100 * 1.2 ** 7
    assert backtest.asof(a, pd.Timestamp("2024-07-01")).loc["WIN", "sales"] == 100 * 1.2 ** 8


def test_backtest_picks_winner_and_reports_skipped_fields():
    e = seed()
    res = backtest.run_backtest(e, {"screen": "roce_above_10"}, all_screens(), start="2022-01-01",
                                base_filter={"all": []})
    assert res.summary["periods"] >= 15
    assert set(res.periods["names"]) == {"WIN"}
    assert res.summary["cagr_pct"] > res.summary["nifty500_cagr_pct"]
    res = backtest.run_backtest(e, {"screen": "clean_promoters"}, all_screens(), start="2024-01-01", base_filter={"all": []})
    assert {"pledged_percentage", "change_in_promoter_holding_3years"} <= res.skipped_fields
