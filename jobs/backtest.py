"""Run backtests for one or more screens and save the results for the dashboard.

  python -m jobs.backtest --screens quality_compounder,greenblatt_magic_formula --start 2018-01-01 --hold 3
  python -m jobs.backtest --screens "saved:My screen"
"""
import argparse
import json

from screener import alerts, backtest, config, db
from screener.engine.screens import all_screens


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--screens", required=True)
    ap.add_argument("--start", default="2018-01-01")
    ap.add_argument("--hold", type=int, default=3, help="holding period in months (rebalance interval)")
    ap.add_argument("--max-holdings", type=int, default=0)
    a = ap.parse_args()
    engine = db.get_engine(config.load().database_url)
    screens = all_screens()
    saved = alerts.saved_screens(engine)
    freq = {1: "MS", 3: "QS", 6: "2QS", 12: "YS"}.get(a.hold, "QS")
    for name in [s.strip() for s in a.screens.split(",") if s.strip()]:
        cond = alerts.preset_condition(saved[name[6:]]) if name.startswith("saved:") else {"screen": name}
        res = backtest.run_backtest(engine, cond, screens, start=a.start, every=freq, hold_months=a.hold,
                                    max_holdings=a.max_holdings or None)
        print(f"BACKTEST {name}: {json.dumps(res.summary)}")
        print(f"BACKTEST {name} not tested (no history for these fields): {sorted(res.skipped_fields) or 'none'}")
        for _, r in res.periods.iterrows():
            print(f"BACKTEST {name} {r['date']} n={r['holdings']} port={r['portfolio_return']:+.1%} "
                  f"nifty500={r['nifty500_return']:+.1%} | {r['names']}")
        with engine.begin() as conn:
            conn.execute(db.backtest_runs.insert().values(
                created_at=db.now(), screen=name,
                params=json.dumps({"start": a.start, "hold_months": a.hold, "max_holdings": a.max_holdings}),
                summary=json.dumps(res.summary), periods=res.periods.to_json(orient="records", date_format="iso"),
                skipped_fields=json.dumps(sorted(res.skipped_fields))))


if __name__ == "__main__":
    main()
