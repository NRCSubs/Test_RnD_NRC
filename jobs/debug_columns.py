"""Show the structure of Screener's column settings page (markup only, never credentials)."""
import re

from bs4 import BeautifulSoup

from screener import config
from screener.sources.screener_in import ScreenerClient


def flat(x) -> str:
    return re.sub(r"\s+", " ", str(x))


def main() -> None:
    cfg = config.load()
    c = ScreenerClient(cfg.screener_username, cfg.screener_password, 2)
    c.login()
    r = c._get("/screen/raw/?query=Market+Capitalization+%3C+25000")
    soup = BeautifulSoup(r.text, "lxml")
    print("DEBUG column links", [(a.get("href"), a.get_text(strip=True)) for a in soup.select("a") if "column" in (a.get("href") or "").lower() or "column" in a.get_text().lower()])
    for path in ["/user/columns/", "/user/quick_ratios/"]:
        r = c._get(path)
        s = BeautifulSoup(r.text, "lxml")
        print("DEBUG page", path, r.status_code, r.url)
        for f in s.select("form"):
            print("DEBUG form", f.get("action"), f.get("method"))
            for i in f.select("input, select, textarea")[:400]:
                if i.get("name") == "csrfmiddlewaretoken":
                    continue
                print("DEBUG field", i.name, i.get("type"), i.get("name"), i.get("value"), "checked" if i.has_attr("checked") else "",
                      flat(i.find_parent("label").get_text())[:60] if i.find_parent("label") else "")


if __name__ == "__main__":
    main()
