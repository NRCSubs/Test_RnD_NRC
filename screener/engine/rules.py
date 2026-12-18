"""Rule engine: build the screening table, then filter and sort it with nested AND/OR/NOT conditions.

A condition is plain JSON, so screens can be saved, combined and edited from the dashboard:

    {"all": [
        {"field": "return_on_capital_employed", "op": ">", "value": 10},
        {"any": [{"screen": "golden_cross_recent"}, {"screen": "weekly_volume_surge"}]},
        {"field": "opm", "op": ">=", "ref": "opm_5year"}        # compare two fields
    ]}

A stock with missing data for a field fails that condition, so gaps never sneak a stock through.
"""
from __future__ import annotations

import re
from typing import Callable

import pandas as pd
from sqlalchemy import select

from .. import db

OPS: dict[str, Callable] = {
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
}


def field_name(label: str) -> str:
    """'Return on capital employed' -> 'return_on_capital_employed'."""
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def load_frame(engine) -> pd.DataFrame:
    """One row per company in the universe: identity, Screener metrics and computed metrics."""
    with engine.connect() as conn:
        comp = pd.DataFrame(conn.execute(
            select(db.companies.c.symbol, db.companies.c.name, db.companies.c.nse_symbol, db.companies.c.sector,
                   db.companies.c.industry, db.companies.c.mcap_cr, db.companies.c.kite_token, db.companies.c.excluded,
                   db.companies.c.exclude_reason).where(db.companies.c.in_universe)).all(),
            columns=["symbol", "name", "nse_symbol", "sector", "industry", "mcap_cr", "kite_token", "excluded",
                     "exclude_reason"]).set_index("symbol")
        parts = [comp]
        for table in (db.top_ratios, db.metrics):
            long = pd.DataFrame(conn.execute(select(table.c.symbol, table.c.key, table.c.value)).all(),
                                columns=["symbol", "key", "value"])
            if not long.empty:
                long["key"] = long["key"].map(field_name)
                parts.append(long.pivot_table(index="symbol", columns="key", values="value", aggfunc="last"))
    frame = pd.concat(parts, axis=1, join="outer")
    frame = frame.loc[frame.index.isin(comp.index)].copy()
    if {"volume_1month_average", "current_price"} <= set(frame.columns):
        frame["traded_value_1m_lakh"] = frame["volume_1month_average"] * frame["current_price"] / 1e5
    return frame


def evaluate(frame: pd.DataFrame, cond: dict, screens: dict | None = None) -> pd.Series:
    """Return a boolean mask over `frame` for a condition tree."""
    screens = screens or {}
    if "all" in cond:
        mask = pd.Series(True, index=frame.index)
        for c in cond["all"]:
            mask &= evaluate(frame, c, screens)
        return mask
    if "any" in cond:
        mask = pd.Series(False, index=frame.index)
        for c in cond["any"]:
            mask |= evaluate(frame, c, screens)
        return mask
    if "not" in cond:
        return ~evaluate(frame, cond["not"], screens)
    if "rank" in cond:
        return _rank_mask(frame, cond)
    if "screen" in cond:
        name = cond["screen"]
        if name not in screens:
            raise KeyError(f"Unknown screen '{name}'")
        return evaluate(frame, screens[name]["condition"], screens)
    field, op = cond["field"], cond.get("op", ">")
    if field not in frame:
        return pd.Series(False, index=frame.index)
    left = pd.to_numeric(frame[field], errors="coerce") if op not in ("==", "!=") or isinstance(cond.get("value"), (int, float)) else frame[field]
    if op == "between":
        lo, hi = cond["value"]
        return (left >= lo) & (left <= hi) & left.notna()
    if op == "is_true":
        return (left > 0) & left.notna()
    if "ref" in cond:
        if cond["ref"] not in frame:
            return pd.Series(False, index=frame.index)
        right = pd.to_numeric(frame[cond["ref"]], errors="coerce") * cond.get("multiplier", 1) + cond.get("offset", 0)
        return OPS[op](left, right).fillna(False) & left.notna() & right.notna()
    return OPS[op](left, cond["value"]).fillna(False) & left.notna()


def _rank_mask(frame: pd.DataFrame, cond: dict) -> pd.Series:
    """Combined-rank condition, e.g. Greenblatt's magic formula:
    {"rank": [{"field": "earnings_yield"}, {"field": "return_on_capital_employed"}], "top": 30}
    Each field is ranked (higher is better unless "higher_is_better": false); ranks are summed and the
    best `top` stocks (or best `top_pct` percent) pass. Stocks missing any field are excluded."""
    fields = cond["rank"]
    if any(f["field"] not in frame for f in fields):
        return pd.Series(False, index=frame.index)
    sub = frame[[f["field"] for f in fields]].apply(pd.to_numeric, errors="coerce").dropna()
    if "where" in cond:
        sub = sub[evaluate(frame.loc[sub.index], cond["where"])]
    total = sum(sub[f["field"]].rank(ascending=not f.get("higher_is_better", True)) for f in fields)
    n = cond.get("top") or max(1, int(len(total) * cond.get("top_pct", 10) / 100))
    return pd.Series(frame.index.isin(total.nsmallest(n).index), index=frame.index)


def run(frame: pd.DataFrame, cond: dict, screens: dict | None = None, sort_by: str | list[str] | None = None,
        ascending: bool | list[bool] = False, limit: int | None = None) -> pd.DataFrame:
    out = frame[evaluate(frame, cond, screens)]
    if sort_by:
        out = out.sort_values(sort_by, ascending=ascending, na_position="last")
    return out.head(limit) if limit else out


def screen_breakdown(frame: pd.DataFrame, names: list[str], screens: dict) -> pd.DataFrame:
    """For each stock, which of the named screens it passes. Useful for 'why did this pass' views."""
    return pd.DataFrame({n: evaluate(frame, screens[n]["condition"], screens) for n in names})
