"""Alerts: record which stocks pass each screen every night, and report who entered or left.

Screens watched: every saved dashboard screen, plus DEFAULT_WATCH. The report is markdown; the nightly
workflow posts it as a GitHub issue, so it reaches the GitHub app and email.
"""
from __future__ import annotations

import json
from datetime import date

import pandas as pd
from sqlalchemy import delete, func, select

from . import db
from .engine import cleanup, rules
from .engine.screens import all_screens

DEFAULT_WATCH = ["quality_breakout", "quality_compounder", "golden_cross_recent", "weekly_volume_surge",
                 "greenblatt_magic_formula", "oneil_canslim", "hundred_baggers", "lynch_fast_grower"]


def saved_screens(engine) -> dict[str, dict]:
    with engine.connect() as conn:
        rows = conn.execute(select(db.settings.c.key, db.settings.c.value).where(db.settings.c.key.like("preset:%"))).all()
    return {k.removeprefix("preset:"): json.loads(v) for k, v in rows}


def preset_condition(cfg: dict) -> dict:
    parts = [{"screen": s} for s in cfg.get("screens", [])]
    for r in cfg.get("custom", []):
        c = {"field": r["field"], "op": r["op"]}
        if r["op"] == "between":
            c["value"] = [r["value"], r.get("value2", r["value"])]
        elif r["op"] != "is_true":
            c["value"] = r["value"]
        parts.append(c)
    return {"all": parts} if cfg.get("mode", "AND") == "AND" else {"any": parts}


def record_and_diff(engine, today: date | None = None) -> tuple[str, int]:
    """Store today's hits for every watched screen and return (markdown report, number of changes)."""
    today = today or date.today()
    frame = rules.load_frame(engine)
    screens = all_screens()
    watched: dict[str, tuple[dict, set]] = {n: ({"screen": n}, set()) for n in DEFAULT_WATCH if n in screens}
    for name, cfg in saved_screens(engine).items():
        watched[f"saved:{name}"] = (preset_condition(cfg), set(cfg.get("disabled_rules", [])))
    h = db.screen_hits.c
    with engine.connect() as conn:
        prev_date = conn.execute(select(func.max(h.date)).where(h.date < today)).scalar()
        prev = pd.DataFrame(conn.execute(select(h.screen, h.symbol).where(h.date == prev_date)).all(),
                            columns=["screen", "symbol"]) if prev_date else pd.DataFrame(columns=["screen", "symbol"])
    rows, lines, changes = [], [], 0
    for name, (cond, disabled) in watched.items():
        try:
            hits = rules.run(cleanup.clean(frame, disabled=disabled), cond, screens)
        except Exception as e:
            lines.append(f"- **{name}**: could not run ({e})")
            continue
        now = set(hits.index)
        rows += [{"date": today, "screen": name, "symbol": s} for s in now]
        before = set(prev.loc[prev["screen"] == name, "symbol"]) if prev_date else now
        new, gone = sorted(now - before), sorted(before - now)
        changes += len(new) + len(gone)
        if new or gone:
            label = lambda s: f"{frame.at[s, 'name']} ({s})" if s in frame.index else s
            lines.append(f"### {name}: {len(now)} stocks")
            if new:
                lines.append("**New:** " + ", ".join(label(s) for s in new[:40]) + (" …" if len(new) > 40 else ""))
            if gone:
                lines.append("**Dropped out:** " + ", ".join(label(s) for s in gone[:40]) + (" …" if len(gone) > 40 else ""))
    with engine.begin() as conn:
        conn.execute(delete(db.screen_hits).where(h.date == today))
    db.upsert(engine, db.screen_hits, rows)
    if not prev_date:
        return f"First snapshot saved for {len(watched)} screens; alerts start tomorrow.", 0
    header = f"Screen changes for {today:%d %b %Y} (compared with {prev_date:%d %b})\n\n"
    return header + ("\n\n".join(lines) if lines else "No changes."), changes
