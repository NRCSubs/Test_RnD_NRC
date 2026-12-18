"""Backtesting: run a screen on past dates using only the data that was public on each date.

Point-in-time rules
- Annual figures (year ending Mon YYYY) become usable 75 days after the year end; quarterly
  figures and shareholding 60 days after the quarter end. That is roughly when Indian companies
  publish, so the screen never sees results before the market did.
- Prices and technical metrics use bars up to the rebalance date only.
- Fields that cannot be rebuilt for the past (pledging, FII flows, AI scores, Altman Z) are treated
  as "not available": conditions on them are skipped and listed in the report, so you can see how
  much of a screen was actually tested.

Known biases: the universe is today's listed companies (no delisted stocks), and companies removed
by the cleanup filter have had their history purged. Both flatter results; treat outputs as relative
comparisons between screens rather than absolute promises.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import select

from . import db
from .engine import rules, technicals

log = logging.getLogger(__name__)
PERIOD = re.compile(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{4})$")
ANNUAL_LAG, QUARTER_LAG = 75, 60

# Fields the backtest can rebuild from statements and prices.
PIT_FIELDS = {
    "mcap_cr", "current_price", "close", "return_on_capital_employed", "average_return_on_capital_employed_5years",
    "return_on_equity", "average_return_on_equity_5years", "debt_to_equity", "interest_coverage_ratio",
    "sales_growth_3years", "sales_growth_5years", "profit_growth_3years", "profit_growth_5years", "opm", "opm_5year",
    "price_to_earning", "earnings_yield", "price_to_book_value", "free_cash_flow_3years", "cash_conversion_cycle",
    "promoter_holding", "fii_holding", "dii_holding", "yoy_quarterly_sales_growth", "yoy_quarterly_profit_growth",
    "traded_value_1m_lakh", "volume_1month_average",
}


def period_end(label: str) -> pd.Timestamp | None:
    m = PERIOD.match(label or "")
    return (pd.Timestamp(f"1 {m.group(1)} {m.group(2)}") + pd.offsets.MonthEnd(0)) if m else None


def _cagr(new, old, years):
    with np.errstate(all="ignore"):
        out = ((new / old) ** (1 / years) - 1) * 100
    return out.where((old > 0) & (new > 0))


def annual_table(fin: pd.DataFrame) -> pd.DataFrame:
    """One row per company and fiscal year with derived fundamentals and an `available` date."""
    a = fin[fin["statement"].isin(["profit-loss", "balance-sheet", "cash-flow", "ratios"])].copy()
    a["end"] = pd.to_datetime(a["period"].map(period_end))
    a = a.dropna(subset=["end"])
    w = a.pivot_table(index=["symbol", "end"], columns="line_item", values="value", aggfunc="last").sort_index()
    g = lambda c: w[c] if c in w else pd.Series(np.nan, index=w.index)
    out = pd.DataFrame(index=w.index)
    equity = g("Equity Capital") + g("Reserves")
    out["sales"], out["net_profit"], out["eps"] = g("Sales").fillna(g("Revenue")), g("Net Profit"), g("EPS in Rs")
    out["equity"], out["borrowings"] = equity, g("Borrowings")
    out["return_on_capital_employed"] = g("ROCE %")
    out["return_on_equity"] = out["net_profit"] / equity * 100
    out["debt_to_equity"] = g("Borrowings") / equity
    out["opm"] = g("OPM %")
    out["interest_coverage_ratio"] = (g("Profit before tax") + g("Interest")) / g("Interest").replace(0, np.nan)
    out["ebit"] = g("Profit before tax") + g("Interest")
    out["fcf"] = g("Free Cash Flow").fillna(g("Cash from Operating Activity") + g("Cash from Investing Activity"))
    out["cash_conversion_cycle"] = g("Cash Conversion Cycle")
    by = out.groupby(level="symbol")
    out["sales_growth_3years"] = _cagr(out["sales"], by["sales"].shift(3), 3)
    out["sales_growth_5years"] = _cagr(out["sales"], by["sales"].shift(5), 5)
    out["profit_growth_3years"] = _cagr(out["net_profit"], by["net_profit"].shift(3), 3)
    out["profit_growth_5years"] = _cagr(out["net_profit"], by["net_profit"].shift(5), 5)
    out["average_return_on_capital_employed_5years"] = by["return_on_capital_employed"].transform(lambda s: s.rolling(5, min_periods=3).mean())
    out["average_return_on_equity_5years"] = by["return_on_equity"].transform(lambda s: s.rolling(5, min_periods=3).mean())
    out["opm_5year"] = by["opm"].transform(lambda s: s.rolling(5, min_periods=3).mean())
    out["free_cash_flow_3years"] = by["fcf"].transform(lambda s: s.rolling(3, min_periods=3).sum())
    out["shares_cr"] = out["net_profit"] / out["eps"].replace(0, np.nan)   # crore shares
    out = out.reset_index()
    out["available"] = out["end"] + pd.Timedelta(days=ANNUAL_LAG)
    return out


def quarterly_table(fin: pd.DataFrame) -> pd.DataFrame:
    q = fin[fin["statement"].isin(["quarters", "shareholding"])].copy()
    q["end"] = pd.to_datetime(q["period"].map(period_end))
    q = q.dropna(subset=["end"])
    if q.empty:
        return pd.DataFrame(columns=["symbol", "end", "available"]).astype({"end": "datetime64[ns]", "available": "datetime64[ns]"})
    w = q.pivot_table(index=["symbol", "end"], columns="line_item", values="value", aggfunc="last").sort_index()
    g = lambda c: w[c] if c in w else pd.Series(np.nan, index=w.index)
    out = pd.DataFrame(index=w.index)
    by_sales, by_np = g("Sales").groupby(level="symbol"), g("Net Profit").groupby(level="symbol")
    out["yoy_quarterly_sales_growth"] = (g("Sales") / by_sales.shift(4) - 1) * 100
    out["yoy_quarterly_profit_growth"] = (g("Net Profit") / by_np.shift(4) - 1) * 100
    out["promoter_holding"], out["fii_holding"], out["dii_holding"] = g("Promoters"), g("FIIs"), g("DIIs")
    out = out.reset_index()
    out["available"] = out["end"] + pd.Timedelta(days=QUARTER_LAG)
    return out


def asof(table: pd.DataFrame, when: pd.Timestamp) -> pd.DataFrame:
    if table.empty:
        return table.set_index("symbol")
    t = table[table["available"] <= when]
    return t.sort_values("available").groupby("symbol").last()


def frame_at(when: pd.Timestamp, annual: pd.DataFrame, quarterly: pd.DataFrame,
             prices: dict[str, pd.DataFrame], bench: pd.Series) -> pd.DataFrame:
    """Rebuild the screening frame as it would have looked on `when`."""
    a = asof(annual, when).drop(columns=["end", "available"])
    q = asof(quarterly, when).drop(columns=["end", "available"])
    rows = {}
    b = bench[bench.index <= when]
    for sym, px in prices.items():
        hist = px[px.index <= when]
        if len(hist) < 30 or (when - hist.index[-1]).days > 10:
            continue
        m = technicals.compute(hist, b)
        recent = hist.iloc[-21:]
        m["current_price"] = m["close"]
        m["volume_1month_average"] = float(recent["volume"].mean())
        m["traded_value_1m_lakh"] = float((recent["close"] * recent["volume"]).mean() / 1e5)
        rows[sym] = m
    f = pd.DataFrame.from_dict(rows, orient="index").join(a, how="left").join(q, how="left")
    price = f["current_price"]
    f["mcap_cr"] = price * f["shares_cr"]
    f["price_to_earning"] = price / f["eps"].where(f["eps"] > 0)
    f["earnings_yield"] = f["ebit"] / (f["mcap_cr"] + f["borrowings"].fillna(0)) * 100
    f["price_to_book_value"] = f["mcap_cr"] / f["equity"]
    return f


def strip_unavailable(cond: dict, available: set, screens: dict, skipped: set) -> dict | None:
    """Drop conditions on fields the backtest cannot rebuild; record what was dropped."""
    if "screen" in cond:
        return strip_unavailable(screens[cond["screen"]]["condition"], available, screens, skipped)
    for key in ("all", "any"):
        if key in cond:
            kids = [c for c in (strip_unavailable(x, available, screens, skipped) for x in cond[key]) if c is not None]
            return {key: kids} if kids else None
    if "not" in cond:
        inner = strip_unavailable(cond["not"], available, screens, skipped)
        return {"not": inner} if inner else None
    if "rank" in cond:
        missing = [f["field"] for f in cond["rank"] if f["field"] not in available]
        if missing:
            skipped.update(missing)
            return None
        out = dict(cond)
        if "where" in cond:
            out["where"] = strip_unavailable(cond["where"], available, screens, skipped) or {"all": []}
        return out
    fields = {cond["field"]} | ({cond["ref"]} if "ref" in cond else set())
    if fields - available:
        skipped.update(fields - available)
        return None
    return cond


@dataclass
class Result:
    periods: pd.DataFrame          # one row per rebalance date
    summary: dict
    skipped_fields: set


def run_backtest(engine, cond: dict, screens: dict, start: str, end: str | None = None,
                 every: str = "QS", hold_months: int = 3, base_filter: dict | None = None,
                 max_holdings: int | None = None) -> Result:
    """Equal-weight portfolio of the screen's matches, rebalanced on each date, vs Nifty 500."""
    with engine.connect() as conn:
        fin = pd.DataFrame(conn.execute(select(db.financials.c.symbol, db.financials.c.statement,
                                               db.financials.c.line_item, db.financials.c.period,
                                               db.financials.c.value)).all(),
                           columns=["symbol", "statement", "line_item", "period", "value"])
        p = db.prices_daily.c
        px = pd.DataFrame(conn.execute(select(p.symbol, p.date, p.open, p.high, p.low, p.close, p.volume)).all(),
                          columns=["symbol", "date", "open", "high", "low", "close", "volume"])
    px["date"] = pd.to_datetime(px["date"])
    bench = px[px["symbol"] == db.BENCHMARK_SYMBOL].set_index("date")["close"].sort_index()
    prices = {s: g.drop(columns="symbol").set_index("date").sort_index()
              for s, g in px[px["symbol"] != db.BENCHMARK_SYMBOL].groupby("symbol")}
    annual, quarterly = annual_table(fin), quarterly_table(fin)

    skipped: set = set()
    available = PIT_FIELDS | {"rs_change_3m", "rs_change_6m", "rs_slope_3m", "rs_slope_6m", "rs_above_50dma",
                              "ema50_above_200", "days_since_golden_cross", "ema_gap_pct", "week_volume_ratio",
                              "return_3m", "return_6m", "return_1y", "from_52w_high_pct", "avg_traded_value_1m_lakh"}
    tested = strip_unavailable(cond, available, screens, skipped) or {"all": []}
    base = base_filter or {"all": [{"field": "mcap_cr", "op": "between", "value": [100, 25000]},
                                   {"field": "current_price", "op": ">=", "value": 10},
                                   {"field": "traded_value_1m_lakh", "op": ">=", "value": 25}]}

    last = pd.Timestamp(end) if end else bench.index[-1]
    dates = [d for d in pd.date_range(start, last, freq=every)]
    rows = []
    for d in dates:
        exit_d = d + pd.DateOffset(months=hold_months)
        if exit_d > bench.index[-1]:
            break
        f = frame_at(d, annual, quarterly, prices, bench)
        f = f[rules.evaluate(f, base)]
        picks = rules.run(f, tested, screens)
        if max_holdings:
            picks = picks.sort_values("mcap_cr", ascending=False).head(max_holdings)
        rets = []
        for s in picks.index:
            h = prices[s]
            a, b = h[h.index <= d], h[h.index <= exit_d]
            window = h[(h.index > d) & (h.index <= exit_d)]["close"]
            # A one-day fall of more than 55% is almost always an unadjusted split or bonus, not a real loss.
            if len(window) > 1 and (window.pct_change() < -0.55).any():
                continue
            if len(a) and len(b) and a["close"].iloc[-1] > 0:
                rets.append(b["close"].iloc[-1] / a["close"].iloc[-1] - 1)
        bret = bench[bench.index <= exit_d].iloc[-1] / bench[bench.index <= d].iloc[-1] - 1
        port = float(np.mean(rets)) if rets else 0.0
        rows.append({"date": d.date(), "universe": len(f), "holdings": len(rets), "portfolio_return": port,
                     "nifty500_return": float(bret), "excess": port - float(bret),
                     "names": ", ".join(list(picks.index[:15]))})
    per = pd.DataFrame(rows)
    summary = {}
    if not per.empty:
        years = len(per) * hold_months / 12
        eq, beq = (1 + per["portfolio_return"]).cumprod(), (1 + per["nifty500_return"]).cumprod()
        summary = {
            "periods": len(per), "avg_holdings": round(per["holdings"].mean(), 1),
            "cagr_pct": round((eq.iloc[-1] ** (1 / years) - 1) * 100, 1),
            "nifty500_cagr_pct": round((beq.iloc[-1] ** (1 / years) - 1) * 100, 1),
            "hit_rate_pct": round((per["excess"] > 0).mean() * 100, 1),
            "max_drawdown_pct": round(((eq / eq.cummax()) - 1).min() * 100, 1),
            "worst_period_pct": round(per["portfolio_return"].min() * 100, 1),
        }
    return Result(per, summary, skipped)
