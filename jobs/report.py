"""Print a short health summary of the database to the job log."""
from sqlalchemy import func, select

from screener import config, db


def main() -> None:
    engine = db.get_engine(config.load().database_url)
    c, p, d, t = db.companies.c, db.prices_daily.c, db.documents.c, db.top_ratios.c
    with engine.connect() as conn:
        q = lambda s: conn.execute(s).scalar()
        print("REPORT companies in universe:", q(select(func.count()).where(c.in_universe)))
        print("REPORT with fundamentals:", q(select(func.count()).where(c.fundamentals_updated_at.is_not(None))))
        print("REPORT Kite token saved at:", q(select(db.settings.c.updated_at).where(db.settings.c.key == "kite_access_token")))
        print("REPORT mapped to Kite:", q(select(func.count()).where(c.kite_token.is_not(None))))
        print("REPORT financial rows:", q(select(func.count()).select_from(db.financials)))
        print("REPORT price bars:", q(select(func.count()).select_from(db.prices_daily)),
              "symbols:", q(select(func.count(func.distinct(p.symbol)))),
              "latest:", q(select(func.max(p.date))))
        print("REPORT benchmark bars:", q(select(func.count()).where(p.symbol == db.BENCHMARK_SYMBOL)))
        print("REPORT documents:", q(select(func.count()).select_from(db.documents)),
              "with text:", q(select(func.count()).where(d.text.is_not(None))),
              "fetched but failed:", q(select(func.count()).where(d.fetched_at.is_not(None), d.text.is_(None))))
        for sym, in conn.execute(select(c.symbol).where(c.fundamentals_updated_at.is_not(None)).limit(3)):
            row = conn.execute(select(c.name, c.sector, c.industry, c.mcap_cr, c.kite_exchange).where(c.symbol == sym)).one()
            ratios = dict(conn.execute(select(t.key, t.value).where(t.symbol == sym)).all())
            print("REPORT sample", sym, tuple(row), ratios)


if __name__ == "__main__":
    main()
