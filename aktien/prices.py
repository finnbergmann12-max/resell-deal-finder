"""Kurse über die öffentliche Chart-Schnittstelle von Yahoo Finance."""
from __future__ import annotations

from datetime import datetime, timezone

import requests

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; aktien-radar/1.0)"}


def quote(ticker: str) -> dict | None:
    try:
        r = requests.get(URL.format(ticker=ticker), params={"range": "3mo", "interval": "1d"},
                         headers=HEADERS, timeout=20)
        if r.status_code != 200:
            print(f"  ! Kurs {ticker}: HTTP {r.status_code}")
            return None
        res = r.json()["chart"]["result"][0]
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
        print(f"  ! Kurs {ticker}: {e}")
        return None
    meta = res.get("meta", {})
    closes = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    stamps = res.get("timestamp") or []
    series = [
        [datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), round(c, 2)]
        for t, c in zip(stamps, closes) if c is not None
    ]
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") if len(series) < 2 else series[-2][1]
    if price is None and series:
        price = series[-1][1]
    change = round((price - prev) / prev * 100, 2) if price and prev else None
    return {
        "preis": price,
        "waehrung": meta.get("currency", ""),
        "veraenderung": change,
        "verlauf": series,
        "stand": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
