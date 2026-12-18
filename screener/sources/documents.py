"""Download annual reports and concall transcripts and extract their text for the AI scoring step."""
from __future__ import annotations

import io
import logging
import time

import requests

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
MAX_CHARS = 2_000_000  # large annual reports are cut off here
logging.getLogger("pypdf").setLevel(logging.ERROR)  # malformed-but-readable PDFs are common on BSE


def clean_text(text: str) -> str:
    """Postgres text columns reject NUL bytes, which some PDFs contain."""
    return text.replace("\x00", "")


def pdf_to_text(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    parts, total = [], 0
    for page in reader.pages:
        t = page.extract_text() or ""
        parts.append(t)
        total += len(t)
        if total > MAX_CHARS:
            break
    return clean_text("\n".join(parts)[:MAX_CHARS])


def fetch_text(url: str, session: requests.Session | None = None, delay_s: float = 1.0) -> str:
    s = session or requests.Session()
    r = s.get(url, timeout=120, headers={"User-Agent": UA, "Referer": "https://www.screener.in/"})
    r.raise_for_status()
    time.sleep(delay_s)
    ctype = r.headers.get("content-type", "")
    if "pdf" in ctype or r.content[:4] == b"%PDF":
        return pdf_to_text(r.content)
    from bs4 import BeautifulSoup
    return clean_text(BeautifulSoup(r.text, "lxml").get_text("\n")[:MAX_CHARS])
