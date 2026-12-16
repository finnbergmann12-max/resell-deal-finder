"""Marktdaten über die offizielle eBay Browse API (kostenloser Entwickler-Zugang).

Liefert aktuelle Neuware-Angebote in Deutschland und für die wichtigsten davon, wie oft sie schon
verkauft wurden (estimatedSoldQuantity) und seit wann sie online sind. Daraus ergeben sich der
Preis, zu dem tatsächlich verkauft wird, und die Verkaufsgeschwindigkeit.
"""
from __future__ import annotations

import base64
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote_plus

import requests

API = "https://api.ebay.com"
MARKET = "EBAY_DE"
_token: dict = {}


@dataclass
class Listing:
    id: str
    title: str
    price: float           # inkl. Versand
    url: str
    sold: int | None = None
    age_days: float | None = None


def enabled() -> bool:
    return bool(os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET"))


def _auth() -> str:
    if _token.get("exp", 0) > time.time() + 60:
        return _token["value"]
    cred = f"{os.environ['EBAY_CLIENT_ID']}:{os.environ['EBAY_CLIENT_SECRET']}".encode()
    r = requests.post(f"{API}/identity/v1/oauth2/token", timeout=20,
                      headers={"Authorization": "Basic " + base64.b64encode(cred).decode(),
                               "Content-Type": "application/x-www-form-urlencoded"},
                      data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"})
    r.raise_for_status()
    j = r.json()
    _token.update(value=j["access_token"], exp=time.time() + int(j.get("expires_in", 7200)))
    return _token["value"]


def _get(path: str, params=None) -> dict:
    r = requests.get(f"{API}{path}", params=params, timeout=25,
                     headers={"Authorization": f"Bearer {_auth()}", "X-EBAY-C-MARKETPLACE-ID": MARKET,
                              "Accept-Language": "de-DE"})
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return r.json()


def _total_price(it: dict) -> float | None:
    try:
        p = float(it["price"]["value"])
    except (KeyError, TypeError, ValueError):
        return None
    ship = 0.0
    for so in it.get("shippingOptions") or []:
        try:
            ship = float(so["shippingCost"]["value"])
            break
        except (KeyError, TypeError, ValueError):
            pass
    return p + ship


def search(query: str, category: int = 0, limit: int = 100) -> tuple[list[Listing], int]:
    params = {"q": query, "limit": str(limit),
              "filter": "conditionIds:{1000},buyingOptions:{FIXED_PRICE},itemLocationCountry:DE,deliveryCountry:DE"}
    if category:
        params["category_ids"] = str(category)
    j = _get("/buy/browse/v1/item_summary/search", params)
    out = []
    for it in j.get("itemSummaries", []) or []:
        price = _total_price(it)
        if price is None or it.get("price", {}).get("currency", "EUR") != "EUR":
            continue
        out.append(Listing(id=it["itemId"], title=it.get("title", ""), price=price, url=it.get("itemWebUrl", "")))
    return out, int(j.get("total", len(out)))


def enrich(listing: Listing) -> None:
    """Verkaufte Menge und Alter eines Angebots nachladen."""
    j = _get(f"/buy/browse/v1/item/{listing.id}")
    if not j:
        return
    sold = 0
    for a in j.get("estimatedAvailabilities") or []:
        sold += int(a.get("estimatedSoldQuantity") or 0)
    listing.sold = sold
    created = j.get("itemCreationDate")
    if created:
        dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
        listing.age_days = max(1.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)


def human_search_url(query: str, category: int = 0) -> str:
    """Link für dich zum Nachprüfen: verkaufte Neuware auf eBay.de."""
    url = f"https://www.ebay.de/sch/i.html?_nkw={quote_plus(query)}&LH_Sold=1&LH_Complete=1&LH_ItemCondition=1000"
    return url + (f"&_sacat={category}" if category else "")
