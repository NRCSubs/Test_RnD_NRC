"""Screener.in client using the user's own login.

Requests are spaced out (SCREENER_DELAY_S) so a full universe refresh looks like a
patient human, not a burst. Parsing functions are pure (HTML in, dicts out) so they can be
tested against saved pages and fixed quickly if Screener changes its markup.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlencode, urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://www.screener.in"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
STATEMENT_SECTIONS = ["quarters", "profit-loss", "balance-sheet", "cash-flow", "ratios", "shareholding"]


class ScreenerError(RuntimeError):
    pass


def parse_number(text: str | None) -> float | None:
    if text is None:
        return None
    t = text.replace(",", "").replace("₹", "").replace("%", "").replace("Cr.", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group()) if m else None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ").replace("+", "")).strip()


# ---------------------------------------------------------------- pure parsers

def parse_screen_results(html: str) -> tuple[list[dict], bool]:
    """Parse one page of a /screen/raw/ query. Returns (rows, has_next_page).

    Each row carries every column shown in the user's Screener column set, keyed by the column's
    full name (its tooltip, e.g. "Market Capitalization", "Return on capital employed").
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.data-table")
    if table is None:
        return [], False
    header = table.select_one("tr")
    names = [th.get("data-tooltip") or _clean(th.get_text(" ")) for th in header.find_all("th")] if header else []
    rows = []
    for tr in table.select("tr"):
        link = tr.select_one('a[href^="/company/"]')
        if link is None:
            continue
        m = re.match(r"/company/([^/]+)/", link["href"])
        values = {}
        for name, td in zip(names, tr.find_all("td")):
            if name in ("S.No.", "Company", "Name") or td.select_one("a"):
                continue
            v = parse_number(td.get_text())
            if v is not None:
                values[name] = v
        mcap = next((v for k, v in values.items() if k.lower().startswith("market cap") or k.lower().startswith("mar cap")), None)
        rows.append({"symbol": m.group(1) if m else None, "name": _clean(link.get_text()),
                     "mcap_cr": mcap, "columns": values})
    has_next = any(_clean(a.get_text()).lower().startswith("next") for a in soup.select("a"))
    return [r for r in rows if r["symbol"]], has_next


def parse_company(html: str) -> dict:
    """Parse a company page into ids, sector, headline ratios, statements and documents."""
    soup = BeautifulSoup(html, "lxml")
    out: dict = {"name": None, "nse_symbol": None, "bse_code": None, "sector": None, "industry": None,
                 "top_ratios": {}, "statements": {}, "documents": []}

    h1 = soup.select_one("h1")
    out["name"] = _clean(h1.get_text()) if h1 else None

    for a in soup.select('a[href*="bseindia.com"]'):
        m = re.search(r"BSE:\s*([0-9A-Z]+)", a.get_text())
        if m:
            out["bse_code"] = m.group(1)
    for a in soup.select('a[href*="nseindia.com"]'):
        m = re.search(r"NSE:\s*([A-Z0-9&\-]+)", a.get_text())
        if m:
            out["nse_symbol"] = m.group(1)

    market_links = [_clean(a.get_text()) for a in soup.select('a[href^="/market/"]')]
    if market_links:
        out["sector"] = market_links[0]
        out["industry"] = market_links[-1]

    for li in soup.select("#top-ratios li"):
        name = li.select_one(".name")
        num = li.select_one(".number")
        value = parse_number(num.get_text()) if num else None
        if name and value is not None:
            out["top_ratios"][_clean(name.get_text())] = value

    for section in STATEMENT_SECTIONS:
        table = soup.select_one(f"section#{section} table.data-table")
        if table is None:
            continue
        # "(S)" marks standalone figures shown inside the consolidated view; the period is the same.
        periods = [re.sub(r"\s*\(S\)$", "", _clean(th.get_text())) for th in table.select("thead th")][1:]
        rows = []
        for tr in table.select("tbody tr"):
            tds = tr.find_all("td")
            if len(tds) < 2:
                continue
            item = _clean(tds[0].get_text())
            if not item:
                continue
            for period, td in zip(periods, tds[1:]):
                rows.append({"line_item": item, "period": period, "value": parse_number(td.get_text())})
        out["statements"][section] = rows

    for a in soup.select("#documents .annual-reports a"):
        m = re.search(r"(?:Financial Year|FY|Annual Report)\s*(\d{4})", a.get_text())
        out["documents"].append({"kind": "annual_report", "period": f"FY{m.group(1)}" if m else _clean(a.get_text()),
                                 "url": urljoin(BASE, a["href"])})
    for li in soup.select("#documents .concalls li"):
        period_el = li.select_one("div")
        period = _clean(period_el.get_text()) if period_el else None
        for a in li.select("a[href]"):
            label = _clean(a.get_text()).lower()
            kind = {"transcript": "transcript", "ppt": "ppt", "rec": "recording", "notes": "notes"}.get(label, label)
            out["documents"].append({"kind": kind, "period": period, "url": urljoin(BASE, a["href"])})
    return out


# ---------------------------------------------------------------- client

class ScreenerClient:
    def __init__(self, username: str, password: str, delay_s: float = 3.0, session: requests.Session | None = None):
        self.username, self.password, self.delay_s = username, password, delay_s
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": UA})
        self._last = 0.0

    def _get(self, path: str, **kw) -> requests.Response:
        wait = self.delay_s - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(4):
            r = self.s.get(urljoin(BASE, path), timeout=30, **kw)
            self._last = time.monotonic()
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(30 * (attempt + 1))
                continue
            return r
        raise ScreenerError(f"Screener kept failing for {path}: HTTP {r.status_code}")

    def login(self) -> None:
        r = self._get("/login/")
        soup = BeautifulSoup(r.text, "lxml")
        token = soup.select_one('input[name="csrfmiddlewaretoken"]')
        if token is None:
            raise ScreenerError("Login page had no CSRF token; Screener may have changed its login form")
        r = self.s.post(urljoin(BASE, "/login/"), timeout=30, data={
            "csrfmiddlewaretoken": token["value"], "username": self.username,
            "password": self.password, "next": "/",
        }, headers={"Referer": urljoin(BASE, "/login/")})
        self._last = time.monotonic()
        if "sessionid" not in self.s.cookies:
            raise ScreenerError("Screener login failed: check SCREENER_USERNAME / SCREENER_PASSWORD")

    MAX_COLUMNS = 15  # Screener saves at most 15 result columns on this account

    def _columns_form(self) -> tuple[str, list[str]]:
        soup = BeautifulSoup(self._get("/user/columns/").text, "lxml")
        form = next((f for f in soup.select("form") if (f.get("action") or "").startswith("/user/columns")), None)
        if form is None:
            raise ScreenerError("Column settings form not found")
        value = form.select_one('input[name="data"]')["value"]
        return form.select_one('input[name="csrfmiddlewaretoken"]')["value"], [x for x in value.split(",") if x]

    def get_columns(self) -> list[str]:
        return self._columns_form()[1]

    def set_columns(self, columns: list[str]) -> list[str]:
        """Save the result columns and return what Screener actually kept."""
        token, _ = self._columns_form()
        self.s.post(urljoin(BASE, "/user/columns/"), timeout=30,
                    data={"csrfmiddlewaretoken": token, "data": ",".join(columns[:self.MAX_COLUMNS])},
                    headers={"Referer": urljoin(BASE, "/user/columns/")})
        self._last = time.monotonic()
        return self.get_columns()

    def run_query_all_columns(self, query: str, columns: list[str]) -> list[dict]:
        """Run the query once per group of 15 columns and merge the results, then put the user's columns back."""
        original = self.get_columns()
        merged: dict[str, dict] = {}
        try:
            for i in range(0, len(columns), self.MAX_COLUMNS):
                self.set_columns(columns[i:i + self.MAX_COLUMNS])
                for row in self.run_query(query):
                    m = merged.setdefault(row["symbol"], {**row, "columns": {}})
                    m["columns"].update(row["columns"])
                    if row["mcap_cr"] is not None:
                        m["mcap_cr"] = row["mcap_cr"]
        finally:
            self.set_columns(original)
        return list(merged.values())

    def run_query(self, query: str, max_pages: int = 500) -> list[dict]:
        """Run a Screener query (e.g. 'Market Capitalization < 25000') and return every matching company."""
        out, seen = [], set()
        for page in range(1, max_pages + 1):
            r = self._get("/screen/raw/?" + urlencode({"query": query, "limit": 50, "page": page}))
            if r.status_code != 200:
                raise ScreenerError(f"Query page {page} returned HTTP {r.status_code}")
            rows, has_next = parse_screen_results(r.text)
            new = [x for x in rows if x["symbol"] not in seen]
            if not new:
                break
            seen.update(x["symbol"] for x in new)
            out.extend(new)
            if not has_next:
                break
        return out

    def company(self, symbol: str) -> dict:
        """Fetch consolidated figures, falling back to standalone when a company has no subsidiaries."""
        r = self._get(f"/company/{symbol}/consolidated/")
        data = parse_company(r.text) if r.status_code == 200 else None
        if not data or not data["statements"].get("profit-loss"):
            r = self._get(f"/company/{symbol}/")
            if r.status_code != 200:
                raise ScreenerError(f"{symbol}: HTTP {r.status_code}")
            data = parse_company(r.text)
            data["basis"] = "standalone"
        else:
            data["basis"] = "consolidated"
        return data
