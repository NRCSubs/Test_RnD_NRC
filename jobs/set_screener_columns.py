"""Set the user's Screener result columns to the set the screener needs, then print what Screener saved."""
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from screener import config
from screener.sources.screener_in import BASE, ScreenerClient

COLUMNS = [
    # size and price
    "Market Capitalization", "Number of equity shares", "Face value", "Is SME",
    # returns on capital and balance sheet
    "Return on capital employed", "Average return on capital employed 5Years", "Return on equity",
    "Average return on equity 5Years", "Debt to equity", "Interest Coverage Ratio", "Current ratio",
    "Free cash flow 3years", "Cash Conversion Cycle", "Altman Z Score",
    # growth and margins (pricing power proxies)
    "Sales growth 3Years", "Sales growth 5Years", "Profit growth 3Years", "Profit growth 5Years",
    "YOY Quarterly sales growth", "YOY Quarterly profit growth", "OPM", "OPM 5Year", "OPM last year",
    # valuation
    "Price to Earning", "Price to book value", "EVEBITDA", "PEG Ratio", "Industry PE", "Earnings yield",
    "Price to Free Cash Flow", "Dividend yield",
    # ownership
    "Promoter holding", "Change in promoter holding 3Years", "Pledged percentage", "FII holding",
    "Change in FII holding", "DII holding", "Change in DII holding", "Number of Shareholders",
    "Number of Shareholders 1year back",
    # price action
    "Return over 3months", "Return over 6months", "Return over 1year", "Relative Strength",
    "Down from 52w high", "Delivery percentage 1month", "Volume 1month average",
]


def saved(client: ScreenerClient) -> tuple[str, str]:
    soup = BeautifulSoup(client._get("/user/columns/").text, "lxml")
    form = next(f for f in soup.select("form") if (f.get("action") or "").startswith("/user/columns"))
    return form.select_one('input[name="csrfmiddlewaretoken"]')["value"], form.select_one('input[name="data"]')["value"]


def main() -> None:
    cfg = config.load()
    c = ScreenerClient(cfg.screener_username, cfg.screener_password, 2)
    c.login()
    token, before = saved(c)
    print("COLUMNS before:", before)
    r = c.s.post(urljoin(BASE, "/user/columns/"), timeout=30,
                 data={"csrfmiddlewaretoken": token, "data": ",".join(COLUMNS)},
                 headers={"Referer": urljoin(BASE, "/user/columns/")})
    print("COLUMNS post status:", r.status_code)
    _, after = saved(c)
    print("COLUMNS after:", after)
    missing = [x for x in COLUMNS if x not in after.split(",")]
    print("COLUMNS not saved:", missing or "none")


if __name__ == "__main__":
    main()
