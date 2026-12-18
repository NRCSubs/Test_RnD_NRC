from pathlib import Path

from screener.sources.screener_in import parse_company, parse_number, parse_screen_results

FIX = Path(__file__).parent / "fixtures"


def test_parse_number():
    assert parse_number("₹ 4,512 Cr.") == 4512
    assert parse_number("61.20%") == 61.2
    assert parse_number("-3.5") == -3.5
    assert parse_number("") is None


def test_screen_results():
    rows, has_next = parse_screen_results((FIX / "screen_page.html").read_text())
    assert [r["symbol"] for r in rows] == ["ACMEPUMP", "543210"]
    assert rows[0]["mcap_cr"] == 4512.3
    assert rows[0]["columns"] == {"Current Price": 612, "Market Capitalization": 4512.3, "Return on capital employed": 18}
    assert rows[1]["columns"] == {"Current Price": 22, "Market Capitalization": 88.1}
    assert has_next


def test_company_page():
    d = parse_company((FIX / "company.html").read_text())
    assert (d["nse_symbol"], d["bse_code"]) == ("ACMEPUMP", "500123")
    assert (d["sector"], d["industry"]) == ("Capital Goods", "Industrial Machinery")
    assert d["top_ratios"] == {"Market Cap": 4512, "ROCE": 18.4, "High / Low": 812}
    pl = d["statements"]["profit-loss"]
    assert {"line_item": "Sales", "period": "Mar 2024", "value": 1450} in pl
    assert {"line_item": "OPM %", "period": "Mar 2023", "value": 14} in pl
    assert d["statements"]["shareholding"][0]["value"] == 61.2
    kinds = [x["kind"] for x in d["documents"]]
    assert kinds.count("annual_report") == 3 and "transcript" in kinds and "ppt" in kinds
    assert d["documents"][0]["period"] == "FY2024"


def test_live_public_page():
    """A real Screener page as served without login (Dec 2026). Headline numbers are blank there."""
    d = parse_company((FIX / "live_relaxo_public.html").read_text())
    assert (d["nse_symbol"], d["bse_code"]) == ("RELAXO", "530517")
    assert all(not p.endswith("(S)") for r in d["statements"]["profit-loss"] for p in [r["period"]])
    assert len(d["statements"]["profit-loss"]) > 50 and len(d["statements"]["shareholding"]) > 10
    ars = [x for x in d["documents"] if x["kind"] == "annual_report"]
    assert ars[0]["period"].startswith("FY20")
    assert any(x["kind"] == "transcript" for x in d["documents"])


def test_clean_text_strips_nul():
    from screener.sources.documents import clean_text
    assert clean_text("a\x00b") == "ab"
