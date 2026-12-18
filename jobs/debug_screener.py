"""Print what the logged-in Screener pages look like, to check the parsers. Prints markup only, never credentials."""
import sys
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from screener import config
from screener.sources.screener_in import ScreenerClient, parse_company, parse_screen_results


def main(symbol: str) -> None:
    cfg = config.load()
    c = ScreenerClient(cfg.screener_username, cfg.screener_password, cfg.screener_delay_s)
    c.login()
    r = c._get("/screen/raw/?" + urlencode({"query": "Market Capitalization < 25000", "limit": 50, "page": 1}))
    soup = BeautifulSoup(r.text, "lxml")
    t = soup.select_one("table.data-table")
    print("DEBUG screen status", r.status_code, "table found:", t is not None)
    if t:
        for tr in t.select("tr")[:3]:
            print("DEBUG screen row", str(tr)[:1500])
    print("DEBUG parsed", parse_screen_results(r.text)[0][:3])
    r = c._get(f"/company/{symbol}/consolidated/")
    soup = BeautifulSoup(r.text, "lxml")
    print("DEBUG company status", r.status_code, "logged in:", "logout" in r.text.lower())
    print("DEBUG top-ratios", str(soup.select_one("#top-ratios"))[:2500])
    print("DEBUG peers", str(soup.select_one("#peers"))[:2500])
    print("DEBUG market links", [a.get("href") for a in soup.select('a[href*="/market/"]')][:10])
    print("DEBUG data attrs", [(k, v) for el in soup.select("[data-warehouse-id],[data-company-id]") for k, v in el.attrs.items() if k.startswith("data-")][:10])
    d = parse_company(r.text)
    print("DEBUG parsed ratios", d["top_ratios"], d["sector"], d["industry"])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "RELAXO")
