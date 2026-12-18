"""Hand-off for scoring by Claude in a chat session instead of the API.

  export: write the next N prefiltered, unscored companies' document excerpts to ai_queue/<symbol>.md
  import: read ai_results/<symbol>.json (same JSON shape as the API scoring) into the database
"""
import json
import sys
from pathlib import Path

from screener import config, db, pipeline
from screener.ai import scoring
from screener.engine import rules
from screener.engine.screens import SCREENS


def export(n: int, out: Path) -> None:
    engine = db.get_engine(config.load().database_url)
    symbols = list(rules.run(rules.load_frame(engine), pipeline.AI_PREFILTER, SCREENS,
                             sort_by="average_return_on_capital_employed_5years").index)
    out.mkdir(exist_ok=True)
    todo = scoring.candidates(engine, symbols, n * 3)
    order = {s: i for i, s in enumerate(symbols)}
    todo = sorted(todo, key=lambda t: order.get(t[0], 1e9))[:n]
    for sym, name, docs in todo:
        (out / f"{sym}.md").write_text(scoring.build_prompt(name, docs))
    print(f"exported {len(todo)} companies ({len(symbols)} pass the prefilter)")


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
