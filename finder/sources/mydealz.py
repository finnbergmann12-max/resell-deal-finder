"""Deals aus mydealz-Gruppen lesen (Community meldet Preisfehler und Abverkäufe sehr schnell)."""
from __future__ import annotations

import email.utils
import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

from .. import http

BASE = "https://www.mydealz.de"


@dataclass
class Deal:
    id: str
    title: str
    price: float | None
    list_price: float | None
    merchant: str
    deal_url: str
    shop_url: str
    temperature: float = 0.0
    published: int = 0
    image: str = ""
    expired: bool = False
    category: str = ""
    extra: dict = field(default_factory=dict)


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("€", "").replace(".", "").replace(",", ".").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _thread_to_deal(t: dict) -> Deal | None:
    tid = t.get("threadId") or t.get("id")
    title = t.get("title")
    if not tid or not title:
        return None
    merchant = ""
    m = t.get("merchant")
    if isinstance(m, dict):
        merchant = m.get("merchantName") or m.get("name") or ""
    elif isinstance(m, str):
        merchant = m
    slug = t.get("titleSlug") or ""
    deal_url = t.get("shareableLink") or (f"{BASE}/deals/{slug}-{tid}" if slug else f"{BASE}/deals/{tid}")
    img = ""
    mi = t.get("mainImage")
    if isinstance(mi, dict) and mi.get("path") and mi.get("name"):
        img = f"https://static.mydealz.de/{mi['path']}/{mi['name']}/re/300x300/qt/60/{mi['name']}.{mi.get('ext', 'jpg')}"
    return Deal(
        id=str(tid),
        title=html.unescape(str(title)).strip(),
        price=_num(t.get("price")),
        list_price=_num(t.get("nextBestPrice")),
        merchant=merchant,
        deal_url=deal_url,
        shop_url=f"{BASE}/visit/threadmain/{tid}",
        temperature=float(t.get("temperature") or 0),
        published=int(t.get("publishedAt") or 0),
        image=img,
        expired=bool(t.get("isExpired") or t.get("status") == "Expired"),
    )


def parse_group_html(text: str) -> list[Deal]:
    soup = BeautifulSoup(text, "lxml")
    deals: dict[str, Deal] = {}
    for el in soup.select("[data-vue3]"):
        try:
            data = json.loads(el["data-vue3"])
        except (ValueError, KeyError):
            continue
        for d in _walk(data):
            if "threadId" in d and "title" in d:
                deal = _thread_to_deal(d)
                if deal and deal.id not in deals:
                    deals[deal.id] = deal
    return list(deals.values())


_PRICE_RE = re.compile(r"(\d{1,5}(?:[.,]\d{2})?)\s?€")


_OLD = re.compile(r"(?:statt|uvp|vorher|sonst|vergleichspreis|vgl\.?|idealo|pvg)\s*:?\s*(?:ab\s*)?(\d{1,5}(?:[.,]\d{2})?)\s?€?", re.I)


def _old_price(text: str, price: float | None) -> float | None:
    """Vergleichspreis aus Titel oder Text ("statt 99,99 €", "PVG 120 €")."""
    if not price:
        return None
    for m in _OLD.finditer(text):
        v = _num(m.group(1))
        if v and v > price * 1.05:
            return v
    return None


def parse_rss(text: str) -> list[Deal]:
    deals = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return deals
    ns = {"pepper": "http://www.pepper.com/rss"}
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        m = re.search(r"-(\d+)$", link.rstrip("/"))
        if not title or not m:
            continue
        tid = m.group(1)
        price = None
        merchant = ""
        pm = item.find("pepper:merchant", ns)
        if pm is not None:
            price = _num(pm.get("price"))
            merchant = pm.get("name") or ""
        if price is None:
            pm2 = _PRICE_RE.search(title)
            price = _num(pm2.group(1)) if pm2 else None
        published = 0
        pd = item.findtext("pubDate")
        if pd:
            try:
                published = int(email.utils.parsedate_to_datetime(pd).timestamp())
            except (TypeError, ValueError):
                pass
        desc = re.sub(r"<[^>]+>", " ", html.unescape(item.findtext("description") or ""))
        deals.append(Deal(id=tid, title=html.unescape(title), price=price, list_price=_old_price(title + " " + desc, price),
                          merchant=merchant, deal_url=link, shop_url=f"{BASE}/visit/threadmain/{tid}",
                          published=published, extra={"text": re.sub(r"\s+", " ", desc)[:600]}))
    return deals


def fetch_group(group: str) -> list[Deal]:
    """Neueste Deals einer Gruppe über den offiziellen RSS-Feed von mydealz."""
    r = http.get(f"{BASE}/rss/gruppe/{group}")
    deals = parse_rss(r.text) if r is not None and r.ok else []
    status = r.status_code if r is not None else "keine Antwort"
    print(f"  mydealz/{group}: {len(deals)} Deals (HTTP {status})")
    if r is not None and r.ok and deals and all(d.price is None for d in deals):
        i = r.text.find("<item>")
        print("  ! Keine Preise erkannt, Beispiel:", r.text[i:i + 800].replace("\n", " "))
    return deals


def resolve_shop_url(visit_url: str) -> str:
    """Folgt dem mydealz-Weiterleitungslink bis zum Shop."""
    r = http.get(visit_url, allow_redirects=True, tries=2)
    if r is None:
        return visit_url
    url = r.url
    # Manche Weiterleitungen laufen über JS/Meta-Refresh
    if "mydealz.de" in url:
        m = re.search(r'(?:url=|window\.location(?:\.href)?\s*=\s*["\'])(https?://[^"\'>\s]+)', r.text, re.I)
        if m:
            url = html.unescape(m.group(1))
    return url
