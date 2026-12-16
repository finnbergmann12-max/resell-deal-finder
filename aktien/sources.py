"""News-Quellen: öffentliche RSS-Feeds (Google News DE/EN, Yahoo Finance)."""
from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus
from xml.etree import ElementTree as ET

import requests

UA = "Mozilla/5.0 (compatible; aktien-radar/1.0; +https://github.com/finnbergmann12-max/resell-deal-finder)"
_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.5"})


_last = 0.0
PAUSE = 1.2  # Sekunden zwischen Abrufen, damit Google News nicht drosselt (HTTP 429)


def _get(url: str, timeout: int = 20) -> str | None:
    global _last
    for attempt in range(3):
        wait = PAUSE - (time.time() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.time()
        try:
            r = _session.get(url, timeout=timeout)
            if r.status_code == 200:
                return r.text
            print(f"  ! {url[:90]} -> HTTP {r.status_code}")
            if r.status_code == 429:
                time.sleep(8 * (attempt + 1))
                continue
        except requests.RequestException as e:
            print(f"  ! {url[:90]}: {e}")
        time.sleep(2 * (attempt + 1))
    return None


def _clean(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _date(text: str | None) -> str:
    if text:
        try:
            dt = parsedate_to_datetime(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def article_id(title: str) -> str:
    norm = re.sub(r"[^a-z0-9äöüß]+", " ", title.lower()).strip()
    return hashlib.sha1(norm.encode()).hexdigest()[:14]


def parse_rss(xml_text: str, quelle: str) -> list[dict]:
    """Liest einen RSS-2.0-Feed in eine Liste einfacher Artikel."""
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        print(f"  ! RSS nicht lesbar ({quelle}): {e}")
        return out
    for item in root.iter("item"):
        title = _clean(item.findtext("title") or "")
        if not title:
            continue
        source_el = item.find("source")
        publisher = _clean(source_el.text) if source_el is not None and source_el.text else quelle
        # Google News hängt " - Verlag" an den Titel
        if publisher and title.endswith(" - " + publisher):
            title = title[: -len(" - " + publisher)]
        desc = _clean(item.findtext("description") or "")
        if desc.startswith(title):
            desc = desc[len(title):].strip(" -–")
        out.append({
            "id": article_id(title),
            "titel": title,
            "text": desc[:600],
            "link": (item.findtext("link") or "").strip(),
            "quelle": publisher,
            "zeit": _date(item.findtext("pubDate")),
        })
    return out


def google_news(query: str, lang: str = "de") -> list[dict]:
    if lang == "de":
        params = "hl=de&gl=DE&ceid=DE:de"
    else:
        params = "hl=en-US&gl=US&ceid=US:en"
    url = f"https://news.google.com/rss/search?q={quote_plus(query + ' when:2d')}&{params}"
    xml_text = _get(url)
    return parse_rss(xml_text, "Google News") if xml_text else []


def yahoo_finance(ticker: str) -> list[dict]:
    url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote_plus(ticker)}&region=US&lang=en-US"
    xml_text = _get(url)
    return parse_rss(xml_text, "Yahoo Finance") if xml_text else []


def news_for_stock(stock: dict) -> list[dict]:
    """Alle Meldungen zu einer Aktie aus mehreren Quellen, ohne Dubletten."""
    name = stock["name"]
    q_de = f'"{name}" Aktie'
    q_en = f'"{name}" stock'
    found: dict[str, dict] = {}
    for batch in (google_news(q_de, "de"), google_news(q_en, "en"), yahoo_finance(stock["ticker"])):
        for a in batch:
            found.setdefault(a["id"], a)
    return list(found.values())


def news_for_node(node: dict) -> list[dict]:
    """Meldungen zu einem verbundenen Unternehmen (z. B. Zulieferer)."""
    found: dict[str, dict] = {}
    for a in google_news(f'"{node["name"]}"', "en") + google_news(f'"{node["name"]}"', "de"):
        found.setdefault(a["id"], a)
    return list(found.values())
