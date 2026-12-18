"""Print cleanup and screen counts on the live data."""
from screener import config, db
from screener.engine import cleanup, rules
from screener.engine.screens import all_screens


def main() -> None:
    frame = rules.load_frame(db.get_engine(config.load().database_url))
    reasons = cleanup.reject_reasons(frame)
    print(f"SCREEN universe: {len(frame)}")
    for r in cleanup.REJECT_RULES:
        only = (reasons[r["id"]] & (reasons.sum(axis=1) == 1)).sum()
        print(f"SCREEN reject {r['id']}: {int(reasons[r['id']].sum())} hit, {int(only)} only by this rule")
    kept = frame[~reasons.any(axis=1)]
    sme = int((kept["is_sme"] > 0).sum()) if "is_sme" in kept else 0
    print(f"SCREEN after cleanup: {len(kept)}  (SME kept: {sme})")
    screens = all_screens()
    for name, s in screens.items():
        try:
            hits = rules.run(kept, {"screen": name}, screens)
        except Exception as e:
            print(f"SCREEN {name}: error {e}")
            continue
        top = ", ".join(hits.sort_values("mcap_cr", ascending=False)["name"].astype(str).head(5))
        print(f"SCREEN {s.get('group')}/{name}: {len(hits)} | {top}")


if __name__ == "__main__":
    main()
