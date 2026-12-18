"""Cleanup filter applied before every screen: penny stocks, illiquid stocks and instant rejects.

Each rule describes what gets a stock REJECTED. Missing data never rejects on its own, except for
rule `no_kite_listing`, which removes companies Kite has no prices for (suspended or unlisted).
SME-platform stocks are kept and face the same rules as everyone else.

Rules use Screener's nightly columns (price, volume, ratios) so rejected companies can be re-checked
every night without their price history. Rejected companies have their heavy data purged from the
database (see pipeline.purge_rejected) and come back automatically if they later pass.
"""
import pandas as pd

from . import rules

REJECT_RULES: list[dict] = [
    {"id": "no_kite_listing", "label": "No Kite listing (suspended or untradeable)",
     "condition": {"not": {"field": "kite_token", "op": ">", "value": 0}}},
    {"id": "tiny_mcap", "label": "Market cap under ₹100 Cr",
     "condition": {"field": "mcap_cr", "op": "<", "value": 100}},
    {"id": "penny_price", "label": "Share price under ₹10",
     "condition": {"field": "current_price", "op": "<", "value": 10}},
    {"id": "illiquid", "label": "Average daily traded value under ₹25 lakh (1 month)",
     "condition": {"field": "traded_value_1m_lakh", "op": "<", "value": 25}},
    {"id": "not_trading", "label": "No trades in the last 10 sessions",
     "condition": {"any": [{"field": "zero_volume_days_10", "op": ">=", "value": 10},
                           {"field": "days_since_last_bar", "op": ">", "value": 14},
                           {"field": "volume_1month_average", "op": "<=", "value": 0}]}},
    {"id": "high_pledge", "label": "Promoter pledge above 20%",
     "condition": {"field": "pledged_percentage", "op": ">", "value": 20}},
    {"id": "low_promoter", "label": "Promoter holding below 26%",
     "condition": {"field": "promoter_holding", "op": "<", "value": 26}},
    {"id": "negative_net_worth", "label": "Negative net worth",
     "condition": {"field": "price_to_book_value", "op": "<", "value": 0}},
    {"id": "loss_making", "label": "Loss-making and burning cash over 3 years",
     "condition": {"all": [{"field": "earnings_yield", "op": "<=", "value": 0},
                           {"field": "free_cash_flow_3years", "op": "<=", "value": 0}]}},
    {"id": "distress", "label": "Altman Z below 1.8",
     "condition": {"field": "altman_z_score", "op": "<", "value": 1.8}},
    {"id": "weak_coverage", "label": "Interest coverage below 1.5x",
     "condition": {"field": "interest_coverage_ratio", "op": "<", "value": 1.5}},
    {"id": "poor_governance", "label": "AI governance score 4 or lower",
     "condition": {"field": "ai_governance", "op": "<=", "value": 4}},
]


def reject_reasons(frame: pd.DataFrame, rule_set: list[dict] = REJECT_RULES) -> pd.DataFrame:
    """Boolean table: one column per rule, True where that rule rejects the stock."""
    return pd.DataFrame({r["id"]: rules.evaluate(frame, r["condition"]) for r in rule_set}, index=frame.index)


def clean(frame: pd.DataFrame, rule_set: list[dict] = REJECT_RULES, disabled: set[str] = frozenset()) -> pd.DataFrame:
    active = [r for r in rule_set if r["id"] not in disabled]
    if not active:
        return frame
    return frame[~reject_reasons(frame, active).any(axis=1)]
