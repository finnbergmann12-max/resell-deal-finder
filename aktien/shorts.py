"""Leerverkaufs-Daten (Short Interest) für US-Aktien über die öffentliche Nasdaq-Schnittstelle.

Die Börsen veröffentlichen die Zahlen zweimal im Monat. Für deutsche Aktien gibt es
keine vergleichbare freie Quelle, dort bleibt das Feld leer.
"""
from __future__ import annotations

import requests

URL = "https://api.nasdaq.com/api/quote/{sym}/short-interest"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; aktien-radar/1.0)", "Accept": "application/json"}


def _num(s) -> float | None:
    try:
        return float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def short_interest(ticker: str) -> dict | None:
    if "." in ticker:
        return None
    try:
        r = requests.get(URL.format(sym=ticker), params={"assetClass": "stocks"}, headers=HEADERS, timeout=20)
        rows = ((r.json().get("data") or {}).get("shortInterestTable") or {}).get("rows") or []
    except (requests.RequestException, ValueError, AttributeError) as e:
        print(f"  ! Leerverkäufe {ticker}: {e}")
        return None
    if not rows:
        return None
    cur, prev = rows[0], rows[1] if len(rows) > 1 else None
    shares = _num(cur.get("interest"))
    prev_shares = _num(prev.get("interest")) if prev else None
    return {
        "datum": cur.get("settlementDate"),
        "aktien": shares,
        "veraenderung": round((shares / prev_shares - 1) * 100, 1) if shares and prev_shares else None,
        "tage_eindecken": _num(cur.get("daysToCover")),
        "verlauf": [[x.get("settlementDate"), _num(x.get("interest"))] for x in rows[:8]][::-1],
    }
