"""Print what the logged-in Screener pages look like, to check the parsers. Prints markup only, never credentials."""
import re
import sys
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from screener import config
from screener.sources.screener_in import ScreenerClient, parse_company, parse_screen_results


def flat(x) -> str:
    return re.sub(r"\s+", " ", str(x))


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
            print("DEBUG screen row", flat(tr)[:1500])
    print("DEBUG parsed", parse_screen_results(r.text)[0][:2])
    r = c._get(f"/company/{symbol}/consolidated/")
    soup = BeautifulSoup(r.text, "lxml")
    print("DEBUG company status", r.status_code, "logged in:", "logout" in r.text.lower())
    print("DEBUG top-ratios", flat(soup.select_one("#top-ratios"))[:2500])
    for kw in ["Market Cap", "Industry", "Sector"]:
        i = r.text.find(kw, r.text.find("</ul>", r.text.find('id="top-ratios"')))
        print("DEBUG around", kw, flat(r.text[max(0, i - 300):i + 300]) if i > 0 else None)
    print("DEBUG scripts", [flat(s)[:300] for s in soup.select("script") if "ratio" in str(s).lower() or "market" in str(s).lower()][:5])
    print("DEBUG peers", str(soup.select_one("#peers"))[:2500])
    print("DEBUG market links", [a.get("href") for a in soup.select('a[href*="/market/"]')][:10])
    print("DEBUG data attrs", [(k, v) for el in soup.select("[data-warehouse-id],[data-company-id]") for k, v in el.attrs.items() if k.startswith("data-")][:10])
    cid = soup.select_one("[data-company-id]")
    if cid:
        for path in (f"/api/company/{cid['data-company-id']}/peers/",):
            pr = c._get(path)
            ps = BeautifulSoup(pr.text, "lxml")
            print("DEBUG peers api", path, pr.status_code, [(a.get("href"), a.get_text(strip=True)) for a in ps.select("a")][:6],
                  flat(pr.text)[:600])
    d = parse_company(r.text)
    print("DEBUG parsed ratios", d["top_ratios"], d["sector"], d["industry"])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "RELAXO")
