"""Hand-off for scoring by Claude in a chat session instead of the API.

  export: write the next N prefiltered, unscored companies' document excerpts to ai_queue/<symbol>.md
  import: read ai_results/<symbol>.json (same JSON shape as the API scoring) into the database
"""
import json
import sys
from pathlib import Path

from screener import config, db, pipeline
from screener.ai import scoring
from screener.engine import cleanup, rules
from screener.engine.screens import SCREENS, all_screens


def screen_hit_counts(frame) -> dict[str, int]:
    """How many screens each cleaned stock hits. The broad fundamental building blocks
    (ROCE above 10%, low debt, ...) are left out, since most of the prefilter passes them."""
    kept = cleanup.clean(frame)
    screens = all_screens()
    counts: dict[str, int] = {}
    for name, spec in screens.items():
        if spec.get("group") == "fundamental":
            continue
        try:
            hits = rules.run(kept, {"screen": name}, screens).index
        except Exception:
            continue
        for sym in hits:
            counts[sym] = counts.get(sym, 0) + 1
    return counts


def export(n: int, out: Path) -> None:
    engine = db.get_engine(config.load().database_url)
    frame = rules.load_frame(engine)
    symbols = list(rules.run(frame, pipeline.AI_PREFILTER, SCREENS,
                             sort_by="average_return_on_capital_employed_5years").index)
    # Stocks that hit the most screens go first; the rest follow in ROCE order.
    hits = screen_hit_counts(frame)
    rank = {s: i for i, s in enumerate(symbols)}
    symbols.sort(key=lambda s: (-hits.get(s, 0), rank[s]))
    out.mkdir(exist_ok=True)
    todo = scoring.candidates(engine, symbols, n)
    for sym, name, docs in todo:
        (out / f"{sym}.md").write_text(scoring.build_prompt(name, docs))
    with_hits = sum(1 for s in symbols if hits.get(s))
    print(f"exported {len(todo)} companies ({len(symbols)} pass the prefilter, {with_hits} of them hit a screen)")
    print("exported hits:", {sym: hits.get(sym, 0) for sym, _, _ in todo})


def import_results(src: Path) -> None:
    engine = db.get_engine(config.load().database_url)
    n = 0
    for f in sorted(src.glob("*.json")):
        result = json.loads(f.read_text())
        stamp = db.now()
        db.upsert(engine, db.ai_assessments, [{"symbol": f.stem, "as_of": stamp, "model": result.pop("_model", "claude-opus-5-5 (chat)"),
                                               "documents": "", "result": json.dumps(result)}])
        db.upsert(engine, db.metrics, scoring.to_metrics(f.stem, result, stamp))
        n += 1
    print(f"imported {n} assessments")


if __name__ == "__main__":
    if sys.argv[1] == "export":
        export(int(sys.argv[2]), Path("ai_queue"))
    else:
        import_results(Path("ai_results"))
