"""Kite Connect price source: instrument mapping and daily OHLCV history."""
from __future__ import annotations

import time
from datetime import date, timedelta

import pandas as pd

MAX_DAYS_PER_CALL = 2000   # Kite's limit for the 'day' interval
CALL_GAP_S = 0.35          # stays under Kite's 3 requests/second historical limit
BENCHMARK_TRADINGSYMBOL = "NIFTY 500"


NSE_ALT_SERIES = ("SM", "ST", "BE", "BZ")


def map_instruments(companies: list[dict], nse: list[dict], bse: list[dict]) -> dict[str, tuple[str, int]]:
    """Map each company symbol to (exchange, instrument_token). Prefers NSE, falls back to BSE scrip code."""
    nse_eq = {}
    for i in nse:
        if i.get("segment") == "NSE" and i.get("instrument_type") == "EQ":
            nse_eq.setdefault(i["tradingsymbol"], i["instrument_token"])
    # SME (Emerge) and trade-to-trade stocks are listed as e.g. "ABC-SM", "ABC-ST", "ABC-BE".
    for i in nse:
        sym = i.get("tradingsymbol", "")
        if i.get("segment") == "NSE" and i.get("instrument_type") == "EQ" and "-" in sym:
            base, series = sym.rsplit("-", 1)
            if series in NSE_ALT_SERIES:
                nse_eq.setdefault(base, i["instrument_token"])
    bse_eq = {str(i["exchange_token"]): i["instrument_token"] for i in bse
              if i.get("segment") == "BSE" and i.get("instrument_type") == "EQ"}
    out = {}
    for c in companies:
        # Screener's own symbol is the NSE symbol, or the BSE code for BSE-only stocks. Use it
        # when the company page gave neither code (common for SME listings).
        sym = str(c["symbol"])
        nse_sym = c.get("nse_symbol") or (None if sym.isdigit() else sym)
        bse = str(c["bse_code"]) if c.get("bse_code") else (sym if sym.isdigit() else None)
        if nse_sym and nse_sym in nse_eq:
            out[c["symbol"]] = ("NSE", nse_eq[nse_sym])
        elif bse and bse in bse_eq:
            out[c["symbol"]] = ("BSE", bse_eq[bse])
    return out


def benchmark_token(nse: list[dict]) -> int:
    for i in nse:
        if i.get("segment") == "INDICES" and i.get("tradingsymbol") == BENCHMARK_TRADINGSYMBOL:
            return i["instrument_token"]
    raise LookupError("NIFTY 500 not found in Kite instruments")


def date_chunks(start: date, end: date, span: int = MAX_DAYS_PER_CALL):
    cur = start
    while cur <= end:
        stop = min(cur + timedelta(days=span - 1), end)
        yield cur, stop
        cur = stop + timedelta(days=1)


def to_weekly(daily: pd.DataFrame) -> pd.DataFrame:
    """Resample daily bars (DatetimeIndex) to weeks ending Friday."""
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return daily.resample("W-FRI").agg(agg).dropna(subset=["close"])


class KiteSource:
    def __init__(self, api_key: str, access_token: str, kite=None):
        if kite is None:
            from kiteconnect import KiteConnect
            kite = KiteConnect(api_key=api_key)
            kite.set_access_token(access_token)
        self.kite = kite

    def instruments(self, exchange: str) -> list[dict]:
        return self.kite.instruments(exchange)

    def history(self, token: int, start: date, end: date) -> list[dict]:
        bars = []
        for a, b in date_chunks(start, end):
            for attempt in range(3):
                try:
                    bars.extend(self.kite.historical_data(token, a, b, "day"))
                    break
                except Exception as e:  # network blips and rate limits
                    if type(e).__name__ == "TokenException":
                        raise  # expired login: retrying cannot help
                    if "Too many requests" in str(e) or attempt < 2:
                        time.sleep(2 * (attempt + 1))
                        continue
                    raise
            time.sleep(CALL_GAP_S)
        return [{"date": (x["date"].date() if hasattr(x["date"], "date") else x["date"]),
                 "open": x["open"], "high": x["high"], "low": x["low"],
                 "close": x["close"], "volume": x.get("volume", 0)} for x in bars]


def exchange_access_token(api_key: str, api_secret: str, request_token: str) -> str:
    """Turn the request_token from Kite's login redirect into today's access token."""
    from kiteconnect import KiteConnect
    return KiteConnect(api_key=api_key).generate_session(request_token, api_secret=api_secret)["access_token"]
