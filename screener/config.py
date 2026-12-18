import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///data/screener.db")
    kite_api_key: str = os.getenv("KITE_API_KEY", "")
    kite_api_secret: str = os.getenv("KITE_API_SECRET", "")
    kite_access_token: str = os.getenv("KITE_ACCESS_TOKEN", "")
    screener_username: str = os.getenv("SCREENER_USERNAME", "")
    screener_password: str = os.getenv("SCREENER_PASSWORD", "")
    max_mcap_cr: float = float(os.getenv("MAX_MCAP_CR", "25000"))
    screener_delay_s: float = float(os.getenv("SCREENER_DELAY_S", "3"))
    fundamentals_batch: int = int(os.getenv("FUNDAMENTALS_BATCH", "700"))


def load() -> Config:
    return Config()
