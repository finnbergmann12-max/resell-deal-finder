"""Direktlinks: Amazon unterstützt einen Link, der den Artikel sofort in den Warenkorb legt."""
from __future__ import annotations

import re
from urllib.parse import urlparse

ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d|exec/obidos/asin)/([A-Z0-9]{10})")


def amazon_asin(url: str) -> str | None:
    host = urlparse(url).netloc
    if "amazon." not in host:
        return None
    m = ASIN.search(url)
    return m.group(1) if m else None


def checkout_link(shop_url: str) -> dict:
    asin = amazon_asin(shop_url)
    if asin:
        host = urlparse(shop_url).netloc or "www.amazon.de"
        return {"url": f"https://{host}/gp/aws/cart/add.html?ASIN.1={asin}&Quantity.1=1", "type": "cart",
                "label": "In den Amazon-Warenkorb"}
    return {"url": shop_url, "type": "product", "label": "Zum Angebot im Shop"}
