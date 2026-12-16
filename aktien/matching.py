"""Ordnet Meldungen Aktien und Knoten der Zusammenhangs-Grafik zu."""
from __future__ import annotations

import re
from functools import lru_cache


@lru_cache(maxsize=2048)
def _pattern(term: str) -> re.Pattern:
    # Wortgrenzen, damit "Intel" nicht in "Intelligence" und "Fed" nicht in "Federal" trifft
    return re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])", re.IGNORECASE)


def mentions(text: str, terms: list[str]) -> bool:
    return any(_pattern(t).search(text) for t in terms if t)


def stock_terms(stock: dict) -> list[str]:
    terms = list(stock.get("suche") or [])
    terms.append(stock["name"])
    base = stock["ticker"].split(".")[0]
    if len(base) >= 3:
        terms.append(base)
    return terms


def node_terms(node_id: str, node: dict) -> list[str]:
    return list(node.get("suche") or []) + [node.get("name", node_id)]


def match_stocks(article: dict, watchlist: list[dict]) -> list[str]:
    text = f"{article['titel']} {article.get('text', '')}"
    return [s["ticker"] for s in watchlist if mentions(text, stock_terms(s))]


def match_nodes(article: dict, nodes: dict, allowed: set[str] | None = None) -> list[str]:
    text = f"{article['titel']} {article.get('text', '')}"
    hits = []
    for nid, node in nodes.items():
        if allowed is not None and nid not in allowed:
            continue
        if mentions(text, node_terms(nid, node)):
            hits.append(nid)
    return hits
