"""Exchange the request_token from Kite's login redirect for today's access token and save it in the database."""
import sys

from sqlalchemy import select

from screener import config, db
from screener.sources.kite import exchange_access_token


def main(request_token: str) -> int:
    cfg = config.load()
    token = exchange_access_token(cfg.kite_api_key, cfg.kite_api_secret, request_token.strip())
    engine = db.get_engine(cfg.database_url)
    db.upsert(engine, db.settings, [{"key": "kite_access_token", "value": token, "updated_at": db.now()}])
    with engine.connect() as conn:
        assert conn.execute(select(db.settings.c.value).where(db.settings.c.key == "kite_access_token")).scalar()
    print("Kite access token saved for today.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
