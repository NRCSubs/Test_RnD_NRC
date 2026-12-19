"""AI judgement scores from annual reports and concall transcripts.

Claude reads each company's latest MD&A section and recent concall transcripts and scores the
judgement items (pricing power, management execution, tailwinds, market share gains, governance),
quoting the passages each score rests on. Runs through the Message Batches API (half price,
results within 24 hours): each night collects finished batches, then submits the next set.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta

from sqlalchemy import func, select

from .. import db

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_DOC_CHARS = 120_000          # per document sent to the model
MAX_INPUT_CHARS = 400_000        # per company, about 100k tokens
RESCORE_AFTER_DAYS = 90
ITEMS = ["pricing_power", "management_execution", "tailwinds", "market_share_gain", "governance"]

ITEM_GUIDE = {
    "pricing_power": "Ability to raise prices without losing volume: price hikes passed through, stable or rising gross/operating margins through input-cost cycles, premium positioning, brand or switching costs.",
    "management_execution": "Track record of doing what was guided: past guidance versus delivery, capacity additions on time and on budget, capital allocation discipline, candour about mistakes.",
    "tailwinds": "Strength and durability of industry or policy tailwinds: demand drivers, PLI or government policy, import substitution, structural shifts that lift the whole industry.",
    "market_share_gain": "Evidence the company is growing faster than its industry or competitors: share figures, client wins, new geographies or products taking share.",
    "governance": "Cleanliness of governance (10 = clean): related-party transactions, auditor remarks, promoter pledging or selling, aggressive accounting, frequent equity dilution, unexplained write-offs.",
}

SYSTEM = """You are a sceptical buy-side analyst covering Indian small and mid-cap companies.
You score companies only from the documents provided. Management commentary is promotional by
nature, so give weight to numbers, specifics and track record over adjectives. When the documents
say little about an item, give a middle score with low confidence rather than guessing.

Score each item from 1 (very weak) to 10 (exceptional). For each item give a confidence of
low, medium or high, two to four short verbatim quotes from the documents that support the score
(each under 300 characters, copied exactly), and one or two sentences of reasoning.
"""

_item_schema = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "quotes": {"type": "array", "items": {"type": "string"}},
        "reasoning": {"type": "string"},
    },
    "required": ["score", "confidence", "quotes", "reasoning"],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        **{k: _item_schema for k in ITEMS},
        "summary": {"type": "string"},
        "red_flags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ITEMS + ["summary", "red_flags"],
    "additionalProperties": False,
}


def extract_mdna(text: str, limit: int = MAX_DOC_CHARS) -> str:
    """Pull the Management Discussion and Analysis section out of an annual report.

    Skips mentions in the table of contents (followed closely by other section names or dotted page
    leaders), then runs until the corporate governance or auditor's report. Falls back to the start."""
    pattern = re.compile(r"management(?:'s)?\s+discussion\s+(?:and|&)\s+analysis", re.I)
    toc_hint = re.compile(r"(\.{4,}|corporate\s+governance|directors'?\s+report|financial\s+statements)", re.I)
    end_pattern = re.compile(r"(corporate\s+governance\s+report|report\s+on\s+corporate\s+governance|independent\s+auditor)", re.I)
    for m in pattern.finditer(text):
        if toc_hint.search(text[m.end():m.end() + 600]):
            continue
        e = end_pattern.search(text, m.start() + 2000)
        stop = e.start() if e else len(text)
        return text[m.start():min(stop, m.start() + limit)]
    return text[:limit]


def is_useful(text: str) -> bool:
    """Drop pages that are only website navigation (e.g. SEBI prospectus listing pages)."""
    t = (text or "")[:20000].lower()
    return bool((text or "").strip()) and not ("securities and exchange board of india" in t and "public issues" in t
                                            and "management discussion" not in t)


def build_prompt(name: str, docs: list[dict]) -> str:
    parts, used = [], 0
    for d in [x for x in docs if is_useful(x["text"])]:
        body = d["text"][:MAX_DOC_CHARS]
        if used + len(body) > MAX_INPUT_CHARS:
            body = body[:max(0, MAX_INPUT_CHARS - used)]
        if not body:
            break
        used += len(body)
        label = "Annual report, MD&A section" if d["kind"] == "annual_report" else "Concall transcript"
        parts.append(f'<document kind="{label}" period="{d["period"]}">\n{body}\n</document>')
    guide = "\n".join(f"- {k}: {v}" for k, v in ITEM_GUIDE.items())
    return (f"Company: {name}\n\n" + "\n\n".join(parts) +
            f"\n\nScore {name} on these items:\n{guide}\n\n"
            "Also give a three-sentence summary of the business and its outlook, and list any red flags.")


def request_params(name: str, docs: list[dict]) -> dict:
    return {
        "model": MODEL,
        "max_tokens": 16000,
        "system": SYSTEM,
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        "messages": [{"role": "user", "content": build_prompt(name, docs)}],
    }


def to_metrics(symbol: str, result: dict, stamp) -> list[dict]:
    rows = []
    scores = []
    for k in ITEMS:
        item = result.get(k) or {}
        score = item.get("score")
        if isinstance(score, (int, float)):
            score = max(1, min(10, score))
            scores.append(score)
            rows.append({"symbol": symbol, "key": f"ai_{k}", "value": float(score), "as_of": stamp})
            rows.append({"symbol": symbol, "key": f"ai_{k}_confidence",
                         "value": {"low": 1.0, "medium": 2.0, "high": 3.0}.get(item.get("confidence"), 1.0), "as_of": stamp})
    if scores:
        rows.append({"symbol": symbol, "key": "ai_overall", "value": round(sum(scores) / len(scores), 2), "as_of": stamp})
    rows.append({"symbol": symbol, "key": "ai_red_flag_count", "value": float(len(result.get("red_flags") or [])), "as_of": stamp})
    return rows


# ---------------------------------------------------------------- pipeline steps

def _pending(engine) -> list[str]:
    with engine.connect() as conn:
        v = conn.execute(select(db.settings.c.value).where(db.settings.c.key == "ai_pending_batches")).scalar()
    return json.loads(v) if v else []


def _set_pending(engine, ids: list[str]) -> None:
    db.upsert(engine, db.settings, [{"key": "ai_pending_batches", "value": json.dumps(ids), "updated_at": db.now()}])


def candidates(engine, symbols: list[str] | None, limit: int) -> list[tuple[str, str, list[dict]]]:
    """Companies with document text that have never been scored, or not in RESCORE_AFTER_DAYS."""
    d, c, a = db.documents.c, db.companies.c, db.ai_assessments.c
    cutoff = db.now() - timedelta(days=RESCORE_AFTER_DAYS)
    with engine.connect() as conn:
        recent = {s for (s,) in conn.execute(select(a.symbol).where(a.as_of >= cutoff))}
        q = select(d.symbol).where(d.text.is_not(None)).group_by(d.symbol)
        if symbols is not None:
            q = q.where(d.symbol.in_(symbols))
        have = {s for (s,) in conn.execute(q)} - recent
        # Keep the caller's priority order when it passes symbols.
        pool = [s for s in symbols if s in have] if symbols is not None else sorted(have)
        pool = pool[:limit]
        out = []
        for sym in pool:
            name = conn.execute(select(c.name).where(c.symbol == sym)).scalar() or sym
            docs = [dict(r._mapping) for r in conn.execute(
                select(d.kind, d.period, d.text).where(d.symbol == sym, d.text.is_not(None))
                .order_by(d.kind, d.period.desc()))]
            out.append((sym, name, docs))
    return out


def submit(engine, client, symbols: list[str] | None, limit: int) -> int:
    todo = candidates(engine, symbols, limit)
    if not todo:
        return 0
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    batch = client.messages.batches.create(requests=[
        Request(custom_id=sym, params=MessageCreateParamsNonStreaming(**request_params(name, docs)))
        for sym, name, docs in todo])
    _set_pending(engine, _pending(engine) + [batch.id])
    log.info("ai: submitted batch %s with %d companies", batch.id, len(todo))
    return len(todo)


def collect(engine, client) -> int:
    still, stored = [], 0
    for bid in _pending(engine):
        batch = client.messages.batches.retrieve(bid)
        if batch.processing_status != "ended":
            still.append(bid)
            continue
        for res in client.messages.batches.results(bid):
            if res.result.type != "succeeded":
                log.warning("ai: %s %s", res.custom_id, res.result.type)
                continue
            msg = res.result.message
            if msg.stop_reason == "refusal":
                log.warning("ai: %s refused", res.custom_id)
                continue
            text = next((b.text for b in msg.content if b.type == "text"), "")
            try:
                result = json.loads(text)
            except json.JSONDecodeError:
                log.warning("ai: %s returned invalid JSON (stop_reason=%s)", res.custom_id, msg.stop_reason)
                continue
            stamp = db.now()
            db.upsert(engine, db.ai_assessments, [{"symbol": res.custom_id, "as_of": stamp, "model": msg.model,
                                                   "documents": "", "result": json.dumps(result)}])
            db.upsert(engine, db.metrics, to_metrics(res.custom_id, result, stamp))
            stored += 1
    _set_pending(engine, still)
    log.info("ai: stored %d assessments, %d batches still running", stored, len(still))
    return stored
