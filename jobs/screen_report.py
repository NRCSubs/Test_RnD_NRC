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
    if "is_sme" in frame:
        sme = frame["is_sme"].fillna(0) > 0
        print(f"SCREEN SME universe: {int(sme.sum())}, with Kite listing: {int((sme & frame['kite_token'].notna()).sum())}")
        print("SCREEN SME sample:", frame[sme][["name", "nse_symbol", "mcap_cr"]].reset_index().head(12).to_dict("records"))
        for r in cleanup.REJECT_RULES:
            print(f"SCREEN SME reject {r['id']}: {int((reasons[r['id']] & sme).sum())}")
    others = reasons.drop(columns=["illiquid"]).any(axis=1)
    tv = frame["traded_value_1m_lakh"]
    for cut in (25, 15, 10, 5):
        n = int((~others & ~(tv < cut)).sum())
        print(f"SCREEN kept if liquidity cut were {cut} lakh/day: {n}")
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
