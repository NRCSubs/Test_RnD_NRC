"""Built-in screens. Each can be run alone or combined with others via {"screen": name} in a condition.

Field names are snake_case versions of Screener's column names (see rules.field_name) plus the
computed technical metrics from engine/technicals.py.
"""

SCREENS: dict[str, dict] = {
    # ---------------------------------------------------------------- technical
    "rs_uptrend_3m": {
        "group": "technical",
        "description": "Relative strength vs Nifty 500 trending up over 3 months",
        "condition": {"all": [{"field": "rs_slope_3m", "op": ">", "value": 0},
                              {"field": "rs_change_3m", "op": ">", "value": 0},
                              {"field": "rs_above_50dma", "op": "is_true"}]},
    },
    "rs_uptrend_6m": {
        "group": "technical",
        "description": "Relative strength vs Nifty 500 trending up over 6 months",
        "condition": {"all": [{"field": "rs_slope_6m", "op": ">", "value": 0},
                              {"field": "rs_change_6m", "op": ">", "value": 0}]},
    },
    "golden_cross_recent": {
        "group": "technical",
        "description": "50 EMA crossed above 200 EMA in the last 10 trading days",
        "condition": {"field": "days_since_golden_cross", "op": "<=", "value": 10},
    },
    "rsi_deep_oversold": {
        "group": "technical",
        "description": "Daily 14-day RSI between 18 and 23 (deeply oversold)",
        "condition": {"field": "rsi_14", "op": "between", "value": [18, 23]},
    },
    "weekly_volume_surge": {
        "group": "technical",
        "description": "Last week's volume at least 3x the 20-week average",
        "condition": {"field": "week_volume_ratio", "op": ">=", "value": 3},
    },
    # ---------------------------------------------------------------- fundamental
    "roce_above_10": {
        "group": "fundamental",
        "description": "ROCE above 10%, now and on a 5-year average",
        "condition": {"all": [{"field": "return_on_capital_employed", "op": ">", "value": 10},
                              {"field": "average_return_on_capital_employed_5years", "op": ">", "value": 10}]},
    },
    "low_debt": {
        "group": "fundamental",
        "description": "Debt to equity below 0.5 and interest covered at least 4 times (or no debt)",
        "condition": {"all": [{"field": "debt_to_equity", "op": "<", "value": 0.5},
                              {"any": [{"field": "interest_coverage_ratio", "op": ">=", "value": 4},
                                       {"field": "debt_to_equity", "op": "<=", "value": 0.05}]}]},
    },
    "pricing_power": {
        "group": "fundamental",
        "description": "Proxy: healthy margins that are holding or expanding versus the 5-year average",
        "condition": {"all": [{"field": "opm_5year", "op": ">=", "value": 12},
                              {"field": "opm", "op": ">=", "ref": "opm_5year", "offset": -1}]},
    },
    "growth_momentum": {
        "group": "fundamental",
        "description": "Proxy for market share gains: sales growing over 3 years and in the latest quarter",
        "condition": {"all": [{"field": "sales_growth_3years", "op": ">=", "value": 15},
                              {"field": "yoy_quarterly_sales_growth", "op": ">=", "value": 15},
                              {"field": "profit_growth_3years", "op": ">=", "value": 15}]},
    },
    "clean_promoters": {
        "group": "fundamental",
        "description": "Promoters hold at least 40%, pledge under 5%, not selling over 3 years",
        "condition": {"all": [{"field": "promoter_holding", "op": ">=", "value": 40},
                              {"field": "pledged_percentage", "op": "<", "value": 5},
                              {"field": "change_in_promoter_holding_3years", "op": ">=", "value": -1}]},
    },
    "cash_generative": {
        "group": "fundamental",
        "description": "Positive free cash flow over the last 3 years",
        "condition": {"field": "free_cash_flow_3years", "op": ">", "value": 0},
    },
    # ---------------------------------------------------------------- combined examples
    "quality_compounder": {
        "group": "combined",
        "description": "ROCE above 10%, low debt, pricing power and cash generation",
        "condition": {"all": [{"screen": "roce_above_10"}, {"screen": "low_debt"},
                              {"screen": "pricing_power"}, {"screen": "cash_generative"}]},
    },
    "quality_breakout": {
        "group": "combined",
        "description": "Quality compounder showing a relative strength uptrend plus a cross or volume surge",
        "condition": {"all": [{"screen": "quality_compounder"}, {"screen": "rs_uptrend_3m"},
                              {"any": [{"screen": "golden_cross_recent"}, {"screen": "weekly_volume_surge"}]}]},
    },
}


def all_screens() -> dict[str, dict]:
    """Built-in screens plus book screens, usable together in any condition."""
    from .books import BOOK_SCREENS
    return {**SCREENS, **{k: {**v, "group": "book"} for k, v in BOOK_SCREENS.items()}}
