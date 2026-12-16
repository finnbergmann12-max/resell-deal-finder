"""Echte Verkaufspreise aus beendeten eBay-Auktionen/Sofortkäufen (Filter: verkauft, neu)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from bs4 import BeautifulSoup

from .. import http

SEARCH = "https://www.ebay.de/sch/i.html"

MONTHS = {"jan": 1, "feb": 2, "mär": 3, "mrz": 3, "apr": 4, "mai": 5, "jun": 6, "jul": 7,
          "aug": 8, "sep": 9, "okt": 10, "nov": 11, "dez": 12}

_PRICE = re.compile(r"EUR\s*([\d.]+,\d{2})|([\d.]+,\d{2})\s*€")
_SOLD = re.compile(r"Verkauft\s+(?:am\s+)?(\d{1,2})\.?\s*([A-Za-zä]{3})\.?\w*\s+(\d{4})", re.I)
_COUNT = re.compile(r"([\d.]+)\s+Ergebnis", re.I)


@dataclass
class Sale:
    title: str
    price: float
    sold: date | None
    url: str = ""


def _price(text: str) -> float | None:
    m = _PRICE.search(text)
    if not m:
        return None
    raw = (m.group(1) or m.group(2)).replace(".", "").replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _sold_date(text: str) -> date | None:
    m = _SOLD.search(text)
    if not m:
        return None
    mon = MONTHS.get(m.group(2).lower()[:3])
    if not mon:
        return None
    try:
        return date(int(m.group(3)), mon, int(m.group(1)))
    except ValueError:
        return None


def parse_results(text: str) -> tuple[list[Sale], int | None]:
    soup = BeautifulSoup(text, "lxml")
    items = soup.select("ul.srp-results > li") or soup.select("li.s-item, li.s-card")
    out: list[Sale] = []
    for li in items:
        t = li.select_one(".s-item__title, .s-card__title, [role=heading]")
        title = t.get_text(" ", strip=True) if t else ""
        title = re.sub(r"^Neues Angebot\s*", "", title).replace("Wird in neuem Fenster oder Tab geöffnet", "").strip()
        if not title or title.lower().startswith("shop on ebay"):
            continue
        p = li.select_one(".s-item__price, .s-card__price")
        price = _price(p.get_text(" ", strip=True)) if p else _price(li.get_text(" ", strip=True))
        if price is None:
            continue
        # Preisspannen ("20,00 EUR bis 30,00 EUR") überspringen: unklar, welche Variante verkauft wurde
        if p and " bis " in p.get_text(" "):
            continue
        a = li.select_one("a[href*='/itm/']")
        url = a["href"].split("?")[0] if a else ""
        out.append(Sale(title=title, price=price, sold=_sold_date(li.get_text(" ", strip=True)), url=url))
    count = None
    h = soup.select_one(".srp-controls__count-heading, h1")
    if h:
        m = _COUNT.search(h.get_text(" ", strip=True))
        if m:
            count = int(m.group(1).replace(".", ""))
    return out, count


def sold(query: str, category: int = 0) -> tuple[list[Sale], int | None, str]:
    params = {"_nkw": query, "LH_Sold": "1", "LH_Complete": "1", "LH_ItemCondition": "1000",
              "_ipg": "120", "LH_PrefLoc": "1", "rt": "nc"}
    if category:
        params["_sacat"] = str(category)
    r = http.get(SEARCH, params=params)
    if r is None or not r.ok:
        print(f"  ! eBay verkauft '{query}': HTTP {getattr(r, 'status_code', '-')}")
        return [], None, ""
    sales, count = parse_results(r.text)
    return sales, count, r.url


def active_count(query: str, category: int = 0) -> int | None:
    params = {"_nkw": query, "LH_ItemCondition": "1000", "LH_PrefLoc": "1", "_ipg": "60", "rt": "nc"}
    if category:
        params["_sacat"] = str(category)
    r = http.get(SEARCH, params=params)
    if r is None or not r.ok:
        return None
    sales, count = parse_results(r.text)
    return count if count is not None else len(sales)


def today() -> date:
    return datetime.utcnow().date()
