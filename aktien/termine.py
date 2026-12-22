"""Termine für Quartalszahlen über die öffentliche Nasdaq-Schnittstelle (nur US-Aktien).

Rund um Quartalszahlen springen Kurse aus anderen Gründen als einzelne Meldungen. Das Radar
zeigt deshalb den nächsten Termin an, erinnert einen Tag vorher und lässt diese Tage beim
Lernen für die übrigen Meldungsarten außen vor.
"""
from __future__ import annotations

import re
from datetime import datetime

import requests

URL = "https://api.nasdaq.com/api/analyst/{sym}/earnings-date"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; aktien-radar/1.0)", "Accept": "application/json"}
_MONATE = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_date(text: str | None) -> str | None:
    """Liest z. B. "Earnings announcement* for AAPL: Jan 29, 2027" als "2027-01-29"."""
    m = re.search(r"\b([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}), (\d{4})", text or "")
    if not m or m.group(1).lower() not in _MONATE:
        return None
    try:
        return datetime(int(m.group(3)), _MONATE[m.group(1).lower()], int(m.group(2))).strftime("%Y-%m-%d")
    except ValueError:
        return None


def next_earnings(ticker: str) -> str | None:
    if "." in ticker:
        return None
    try:
        r = requests.get(URL.format(sym=ticker), headers=HEADERS, timeout=20)
        data = r.json().get("data") or {}
    except (requests.RequestException, ValueError, AttributeError) as e:
        print(f"  ! Termine {ticker}: {e}")
        return None
    return parse_date(data.get("announcement")) or parse_date(data.get("reportText"))


def update(old: dict | None, fetched: str | None, today: str) -> dict:
    """Merkt sich den nächsten Termin und schiebt vergangene Termine in die Liste "frueher"."""
    t = dict(old or {})
    frueher = list(t.get("frueher") or [])
    nxt = t.get("zahlen")
    if nxt and nxt < today and nxt not in frueher:
        frueher.append(nxt)
    if fetched and fetched >= today:
        nxt = fetched
    elif nxt and nxt < today:
        nxt = None
    t["zahlen"] = nxt
    t["frueher"] = sorted(frueher)[-8:]
    return t


def all_dates(t: dict | None) -> list[str]:
    t = t or {}
    return list(t.get("frueher") or []) + ([t["zahlen"]] if t.get("zahlen") else [])
