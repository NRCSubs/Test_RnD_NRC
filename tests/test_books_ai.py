import json

import pandas as pd

from screener import db
from screener.ai import scoring
from screener.engine import rules
from screener.engine.books import BOOK_SCREENS
from screener.engine.screens import all_screens


def test_rank_condition_top_n_and_where():
    f = pd.DataFrame({"earnings_yield": [10, 8, 2, 12, None], "return_on_capital_employed": [30, 40, 50, 5, 60],
                      "mcap_cr": [500, 500, 500, 50, 500]}, index=list("ABCDE"))
    cond = {"rank": [{"field": "earnings_yield"}, {"field": "return_on_capital_employed"}], "top": 2}
    assert set(rules.run(f, cond).index) == {"A", "B"}
    cond["where"] = {"field": "mcap_cr", "op": ">=", "value": 100}
    assert set(rules.run(f, cond).index) == {"A", "B"}
    cond = {"rank": [{"field": "earnings_yield", "higher_is_better": False}], "top": 1}
    assert list(rules.run(f, cond).index) == ["C"]


def test_every_book_screen_evaluates_and_has_source():
    screens = all_screens()
    f = pd.DataFrame({"mcap_cr": [1000.0]}, index=["X"])
    for name, s in BOOK_SCREENS.items():
        assert s["book"] and s["description"]
        rules.evaluate(f, {"screen": name}, screens)


def test_extract_mdna_skips_table_of_contents():
    text = ("Contents\nManagement Discussion and Analysis ..... 45\nCorporate Governance Report ..... 80\n" +
            "x" * 5000 + "\nMANAGEMENT DISCUSSION AND ANALYSIS\nIndustry overview: demand grew 12%." + "y" * 8000 +
            "\nReport on Corporate Governance\nBoard...")
    out = scoring.extract_mdna(text)
    assert out.startswith("MANAGEMENT DISCUSSION AND ANALYSIS") and "Board" not in out


def test_request_params_and_metrics():
    p = scoring.request_params("Acme", [{"kind": "transcript", "period": "Nov 2026", "text": "We raised prices 5%."}])
    assert p["model"] == "claude-opus-5-5" and p["output_config"]["format"]["type"] == "json_schema"
    assert "We raised prices 5%." in p["messages"][0]["content"]
    result = {k: {"score": 8, "confidence": "high", "quotes": ["q"], "reasoning": "r"} for k in scoring.ITEMS}
    result["governance"]["score"] = 15  # out of range gets clamped
    result.update(summary="s", red_flags=["pledge"])
    rows = {r["key"]: r["value"] for r in scoring.to_metrics("A", result, db.now())}
    assert rows["ai_governance"] == 10 and rows["ai_pricing_power"] == 8 and rows["ai_red_flag_count"] == 1
    assert rows["ai_overall"] == 8.4


class FakeBatches:
    def __init__(self):
        self.created = []

    def create(self, requests):
        self.created.append(requests)
        return type("B", (), {"id": "batch_1"})()

    def retrieve(self, bid):
        return type("B", (), {"processing_status": "ended"})()

    def results(self, bid):
        body = {k: {"score": 7, "confidence": "medium", "quotes": [], "reasoning": ""} for k in scoring.ITEMS}
        body.update(summary="ok", red_flags=[])
        text = type("T", (), {"type": "text", "text": json.dumps(body)})()
        msg = type("M", (), {"content": [text], "stop_reason": "end_turn", "model": "claude-opus-5-5"})()
        res = type("R", (), {"type": "succeeded", "message": msg})()
        return [type("X", (), {"custom_id": "A", "result": res})()]


def test_submit_and_collect_round_trip():
    e = db.get_engine("sqlite:///:memory:")
    db.upsert(e, db.companies, [{"symbol": "A", "name": "Acme", "in_universe": True}])
    db.upsert(e, db.documents, [{"symbol": "A", "url": "u1", "kind": "transcript", "period": "Nov 2026", "text": "hello"}])
    client = type("C", (), {})()
    client.messages = type("Msgs", (), {})()
    client.messages.batches = FakeBatches()
    assert scoring.submit(e, client, ["A"], 10) == 1
    assert scoring.collect(e, client) == 1
    f = rules.load_frame(e)
    assert f.loc["A", "ai_overall"] == 7
    assert scoring.submit(e, client, ["A"], 10) == 0  # scored recently, so not resubmitted


def test_sebi_navigation_pages_are_skipped():
    nav = "Securities and Exchange Board of India ... Public Issues ... Draft Offer Documents " * 50
    assert not scoring.is_useful(nav)
    assert scoring.is_useful("Management Discussion and Analysis: demand grew 12%")
