"""Kurse über die öffentliche Chart-Schnittstelle von Yahoo Finance."""
from __future__ import annotations

from datetime import datetime, timezone

import requests

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; aktien-radar/1.0)"}


def _chart(ticker: str, rng: str, interval: str) -> dict | None:
    try:
        r = requests.get(URL.format(ticker=ticker), params={"range": rng, "interval": interval},
                         headers=HEADERS, timeout=20)
        if r.status_code != 200:
            print(f"  ! Kurs {ticker} ({interval}): HTTP {r.status_code}")
            return None
        return r.json()["chart"]["result"][0]
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
        print(f"  ! Kurs {ticker}: {e}")
        return None


def _series(res: dict) -> list[tuple[int, float]]:
    closes = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    return [(int(t), float(c)) for t, c in zip(res.get("timestamp") or [], closes) if c is not None]


def quote(ticker: str) -> dict | None:
    res = _chart(ticker, "6mo", "1d")
    if not res:
        return None
    meta = res.get("meta", {})
    daily = _series(res)
    series = [[datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), round(c, 2)] for t, c in daily]
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") if len(series) < 2 else series[-2][1]
    if price is None and series:
        price = series[-1][1]
    change = round((price - prev) / prev * 100, 2) if price and prev else None
    intra = _chart(ticker, "5d", "15m")
    return {
        "preis": price,
        "waehrung": meta.get("currency", ""),
        "veraenderung": change,
        "verlauf": series,
        "intraday": [[t, round(c, 4)] for t, c in _series(intra)] if intra else [],
        # Tagesbalken tragen die Eröffnungszeit, der Wert ist aber der Schlusskurs: auf Handelsschluss schieben
        "taeglich": [[t + 6 * 3600 + 1800, round(c, 4)] for t, c in daily],
        "stand": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def price_before(series: list, ts: int) -> float | None:
    """Letzter Kurs vor oder zum Zeitpunkt ts (Kurs vor der Meldung)."""
    best = None
    for t, c in series:
        if t <= ts:
            best = c
        else:
            break
    return best


def price_after(series: list, ts: int, max_gap: int = 4 * 86400) -> float | None:
    """Erster Kurs ab ts (innerhalb weniger Tage, über Wochenenden hinweg)."""
    for t, c in series:
        if ts <= t <= ts + max_gap:
            return c
    return None


def basket(quotes: list[dict | None]) -> dict | None:
    """Korb aus mehreren Aktien als Vergleich: bewegt sich wie ihr Durchschnitt."""
    qs = [q for q in quotes if q]
    return {"korb": qs} if qs else None


def price_at(quote: dict | None, ts: int, after: bool) -> float | None:
    """Kurs zum Zeitpunkt ts: aus 15-Minuten-Kursen, wenn vorhanden, sonst aus Tagesschlusskursen.

    Bei einem Korb das geometrische Mittel der Einzelkurse: dessen Veränderung ist die
    durchschnittliche Veränderung der Korb-Aktien.
    """
    if not quote:
        return None
    if "korb" in quote:
        vals = [price_at(q, ts, after) for q in quote["korb"]]
        if not vals or any(v is None or v <= 0 for v in vals):
            return None
        prod = 1.0
        for v in vals:
            prod *= v
        return prod ** (1 / len(vals))
    intra = quote.get("intraday") or []
    if intra and ts >= intra[0][0]:
        return price_after(intra, ts) if after else price_before(intra, ts)
    daily = quote.get("taeglich") or []
    if not daily or ts < daily[0][0]:
        return None
    return price_after(daily, ts) if after else price_before(daily, ts)
