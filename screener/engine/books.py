"""Book screens: investing frameworks turned into rules on the data we hold.

Each screen names its source and has two parts:
  - condition: hard rules the engine checks on numbers (Screener metrics, prices, AI scores)
  - questions: qualitative tests from the book that numbers cannot settle; the AI step answers these
    from annual reports and concalls (they are listed in the dashboard alongside the result)

These are codified readings of each book's best-known rules, adapted to Indian small caps
(e.g. thresholds in ₹ Cr, Screener field names). They are starting points to tune, not quotations.
"""

BOOK_SCREENS: dict[str, dict] = {
    "greenblatt_magic_formula": {
        "book": "The Little Book That Still Beats the Market — Joel Greenblatt",
        "description": "Top 30 by combined rank of earnings yield and return on capital, excluding the tiniest stocks",
        "condition": {"rank": [{"field": "earnings_yield"}, {"field": "return_on_capital_employed"}], "top": 30,
                      "where": {"field": "mcap_cr", "op": ">=", "value": 100}},
        "questions": [],
    },
    "graham_defensive": {
        "book": "The Intelligent Investor — Benjamin Graham",
        "description": "Defensive investor: adequate size, strong finances, earnings growth, moderate P/E and P/B",
        "condition": {"all": [
            {"field": "mcap_cr", "op": ">=", "value": 500},
            {"field": "current_ratio", "op": ">=", "value": 2},
            {"field": "debt_to_equity", "op": "<", "value": 0.5},
            {"field": "profit_growth_5years", "op": ">=", "value": 5},
            {"field": "price_to_earning", "op": "between", "value": [0.1, 15]},
            {"field": "price_to_book_value", "op": "<", "value": 1.5},
            {"field": "dividend_yield", "op": ">", "value": 0}]},
        "questions": ["Has the company paid an uninterrupted dividend for many years?"],
    },
    "graham_bargain": {
        "book": "Security Analysis — Graham and Dodd",
        "description": "Statistical bargain: low P/B and P/E with a clean balance sheet",
        "condition": {"all": [
            {"field": "price_to_book_value", "op": "<", "value": 1},
            {"field": "price_to_earning", "op": "between", "value": [0.1, 10]},
            {"field": "debt_to_equity", "op": "<", "value": 0.3},
            {"field": "current_ratio", "op": ">=", "value": 1.5}]},
        "questions": ["Are the assets real and realisable (no large receivables or inventory write-off risk)?"],
    },
    "fisher_growth_quality": {
        "book": "Common Stocks and Uncommon Profits — Philip Fisher",
        "description": "Sustained sales growth with improving margins, plus Fisher's qualitative points scored by AI",
        "condition": {"all": [
            {"field": "sales_growth_5years", "op": ">=", "value": 15},
            {"field": "opm", "op": ">=", "ref": "opm_5year"},
            {"field": "ai_management_execution", "op": ">=", "value": 7}]},
        "questions": [
            "Does the company have products or services with enough market potential for sizable sales growth for years?",
            "Is management determined to keep developing new products when current ones are exhausted?",
            "Does the company have a worthwhile profit margin and is it working to improve it?",
            "Does management talk freely to investors when things go wrong, or clam up?",
            "Is management of unquestionable integrity?",
        ],
    },
    "lynch_fast_grower": {
        "book": "One Up on Wall Street — Peter Lynch",
        "description": "Fast grower: profits growing 20–50% a year, PEG under 1, little debt",
        "condition": {"all": [
            {"field": "profit_growth_3years", "op": "between", "value": [20, 50]},
            {"field": "sales_growth_3years", "op": ">=", "value": 15},
            {"field": "peg_ratio", "op": "between", "value": [0.01, 1]},
            {"field": "debt_to_equity", "op": "<", "value": 0.5}]},
        "questions": ["Can the company repeat its success in new markets (is the growth formula replicable)?",
                      "Is the business boring or overlooked by institutions?"],
    },
    "lynch_stalwart": {
        "book": "One Up on Wall Street — Peter Lynch",
        "description": "Stalwart: steady 10–20% growth at a P/E not far above its growth rate",
        "condition": {"all": [
            {"field": "profit_growth_5years", "op": "between", "value": [10, 20]},
            {"field": "mcap_cr", "op": ">=", "value": 2000},
            {"field": "peg_ratio", "op": "between", "value": [0.01, 1.5]}]},
        "questions": [],
    },
    "lynch_institutional_neglect": {
        "book": "Beating the Street — Peter Lynch",
        "description": "Under-owned by institutions with solid growth and returns",
        "condition": {"all": [
            {"field": "fii_holding", "op": "<", "value": 3}, {"field": "dii_holding", "op": "<", "value": 3},
            {"field": "return_on_capital_employed", "op": ">=", "value": 15},
            {"field": "profit_growth_3years", "op": ">=", "value": 15}]},
        "questions": [],
    },
    "buffett_quality_moat": {
        "book": "The Warren Buffett Way — Robert Hagstrom / The Essays of Warren Buffett",
        "description": "Consistently high ROE without leverage, high margins, owner earnings, sensible price",
        "condition": {"all": [
            {"field": "average_return_on_equity_5years", "op": ">=", "value": 15},
            {"field": "return_on_equity", "op": ">=", "value": 15},
            {"field": "debt_to_equity", "op": "<", "value": 0.5},
            {"field": "opm_5year", "op": ">=", "value": 15},
            {"field": "free_cash_flow_3years", "op": ">", "value": 0},
            {"field": "earnings_yield", "op": ">=", "value": 4}]},
        "questions": ["Is the business simple and understandable?",
                      "Does it have favourable long-term prospects (a durable moat)?",
                      "Is management rational about capital allocation and candid with shareholders?"],
    },
    "terry_smith_quality": {
        "book": "Investing for Growth — Terry Smith",
        "description": "Buy good companies: high return on capital, high margins, cash conversion, low leverage",
        "condition": {"all": [
            {"field": "average_return_on_capital_employed_5years", "op": ">=", "value": 20},
            {"field": "opm", "op": ">=", "value": 18},
            {"field": "free_cash_flow_3years", "op": ">", "value": 0},
            {"field": "interest_coverage_ratio", "op": ">=", "value": 8}]},
        "questions": ["Does the company grow by reinvesting at high returns rather than by acquisitions?"],
    },
    "hundred_baggers": {
        "book": "100 Baggers — Christopher Mayer",
        "description": "Small, high-return, reinvesting company with owner-operators and room to grow",
        "condition": {"all": [
            {"field": "mcap_cr", "op": "<", "value": 3000},
            {"field": "return_on_equity", "op": ">=", "value": 18},
            {"field": "average_return_on_equity_5years", "op": ">=", "value": 15},
            {"field": "sales_growth_5years", "op": ">=", "value": 15},
            {"field": "promoter_holding", "op": ">=", "value": 50},
            {"field": "pledged_percentage", "op": "<", "value": 1},
            {"field": "price_to_earning", "op": "between", "value": [0.1, 30]}]},
        "questions": ["Can the company reinvest most of its earnings at its current high returns for many years?",
                      "Is there a long runway in a large addressable market?"],
    },
    "phelps_100_to_1": {
        "book": "100 to 1 in the Stock Market — Thomas Phelps",
        "description": "Buy right and hold: rising return on equity with growing earnings power",
        "condition": {"all": [
            {"field": "return_on_equity", "op": ">", "ref": "average_return_on_equity_5years"},
            {"field": "profit_growth_5years", "op": ">=", "value": 20},
            {"field": "debt_to_equity", "op": "<", "value": 0.5}]},
        "questions": [],
    },
    "dorsey_wide_moat": {
        "book": "The Little Book That Builds Wealth — Pat Dorsey",
        "description": "Moat evidence in the numbers: returns on capital well above cost of capital, sustained",
        "condition": {"all": [
            {"field": "average_return_on_capital_employed_5years", "op": ">=", "value": 18},
            {"field": "return_on_capital_employed", "op": ">=", "value": 18},
            {"field": "opm_5year", "op": ">=", "value": 15},
            {"field": "ai_pricing_power", "op": ">=", "value": 7}]},
        "questions": ["Which moat source applies: intangibles, switching costs, network effect, or cost advantage?"],
    },
    "oneil_canslim": {
        "book": "How to Make Money in Stocks — William O'Neil",
        "description": "CAN SLIM: strong current and annual earnings, leader near highs, institutional buying",
        "condition": {"all": [
            {"field": "yoy_quarterly_profit_growth", "op": ">=", "value": 25},
            {"field": "profit_growth_3years", "op": ">=", "value": 25},
            {"field": "return_on_equity", "op": ">=", "value": 17},
            {"field": "down_from_52w_high", "op": "<=", "value": 15},
            {"field": "rs_change_6m", "op": ">", "value": 0},
            {"any": [{"field": "change_in_fii_holding", "op": ">", "value": 0},
                     {"field": "change_in_dii_holding", "op": ">", "value": 0}]}]},
        "questions": ["Is there something new: a new product, management, or industry condition?"],
    },
    "dreman_contrarian": {
        "book": "Contrarian Investment Strategies — David Dreman",
        "description": "Cheapest fifth by P/E among sound companies",
        "condition": {"rank": [{"field": "price_to_earning", "higher_is_better": False}], "top_pct": 20,
                      "where": {"all": [{"field": "price_to_earning", "op": ">", "value": 0},
                                        {"field": "mcap_cr", "op": ">=", "value": 500},
                                        {"field": "current_ratio", "op": ">=", "value": 1.5},
                                        {"field": "return_on_equity", "op": ">=", "value": 12},
                                        {"field": "debt_to_equity", "op": "<", "value": 0.6}]}},
        "questions": [],
    },
    "pabrai_dhandho": {
        "book": "The Dhandho Investor — Mohnish Pabrai",
        "description": "Heads I win, tails I don't lose much: simple, cheap, low-debt business",
        "condition": {"all": [
            {"field": "price_to_earning", "op": "between", "value": [0.1, 12]},
            {"field": "debt_to_equity", "op": "<", "value": 0.3},
            {"field": "return_on_capital_employed", "op": ">=", "value": 15},
            {"field": "free_cash_flow_3years", "op": ">", "value": 0}]},
        "questions": ["Is the business in a distressed industry or situation that the market is over-punishing?"],
    },
    "klarman_margin_of_safety": {
        "book": "Margin of Safety — Seth Klarman",
        "description": "Deep discount with balance-sheet protection",
        "condition": {"all": [
            {"field": "price_to_book_value", "op": "<", "value": 1.2},
            {"field": "earnings_yield", "op": ">=", "value": 10},
            {"field": "debt_to_equity", "op": "<", "value": 0.3},
            {"field": "altman_z_score", "op": ">=", "value": 3}]},
        "questions": ["Is there a catalyst that will unlock value?"],
    },
    "shenanigans_clean": {
        "book": "Financial Shenanigans — Howard Schilit and Jeremy Perler",
        "description": "Earnings backed by cash, healthy balance sheet, no governance red flags",
        "condition": {"all": [
            {"field": "free_cash_flow_3years", "op": ">", "value": 0},
            {"field": "altman_z_score", "op": ">=", "value": 3},
            {"field": "cash_conversion_cycle", "op": "<", "value": 120},
            {"field": "pledged_percentage", "op": "<", "value": 1},
            {"field": "ai_governance", "op": ">=", "value": 7}]},
        "questions": ["Are receivables or inventory growing much faster than sales?",
                      "Any change in auditor or accounting policy recently?"],
    },
    "greenwald_franchise": {
        "book": "Competition Demystified / Value Investing: From Graham to Buffett and Beyond — Bruce Greenwald",
        "description": "Franchise value: returns above cost of capital with stable market position",
        "condition": {"all": [
            {"field": "average_return_on_capital_employed_5years", "op": ">=", "value": 20},
            {"field": "ai_market_share_gain", "op": ">=", "value": 6},
            {"field": "opm", "op": ">=", "ref": "opm_5year", "offset": -2}]},
        "questions": ["Is there a local or niche dominance (economies of scale plus customer captivity)?"],
    },
    "o_shaughnessy_trending_value": {
        "book": "What Works on Wall Street — James O'Shaughnessy",
        "description": "Cheapest 10% on value composite, then the best 6-month price momentum",
        "condition": {"all": [
            {"rank": [{"field": "earnings_yield"}, {"field": "price_to_book_value", "higher_is_better": False},
                      {"field": "evebitda", "higher_is_better": False}], "top_pct": 10,
             "where": {"field": "mcap_cr", "op": ">=", "value": 200}},
            {"field": "return_6m", "op": ">", "value": 0}]},
        "questions": [],
    },
    "marks_cycle_bargain": {
        "book": "The Most Important Thing / Mastering the Market Cycle — Howard Marks",
        "description": "Quality business beaten down: far from its high while fundamentals hold",
        "condition": {"all": [
            {"field": "down_from_52w_high", "op": ">=", "value": 35},
            {"field": "average_return_on_capital_employed_5years", "op": ">=", "value": 15},
            {"field": "debt_to_equity", "op": "<", "value": 0.5},
            {"field": "yoy_quarterly_sales_growth", "op": ">=", "value": 0}]},
        "questions": ["Is the fall driven by sentiment or by a permanent change in the business?"],
    },
}
