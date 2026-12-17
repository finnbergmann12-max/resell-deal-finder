"""Deal-Titel einer Kategorie und einem eindeutigen Produkt zuordnen."""
from __future__ import annotations

import re
import unicodedata

STOP = {
    "und", "mit", "für", "fur", "der", "die", "das", "von", "im", "in", "the", "and", "for", "set",
    "inkl", "versand", "prime", "amazon", "mediamarkt", "saturn", "otto", "kaufland", "müller",
    "mueller", "galeria", "smyths", "toys", "bestpreis", "preisfehler", "neu", "new", "statt",
    "uvp", "nur", "ab", "bei", "zum", "zur", "gratis", "offline", "lokal", "deal", "angebot",
    "eur", "euro", "stück", "stk", "teile", "teilig", "pcs", "pieces", "jetzt", "sale",
    "rabatt", "gutschein", "code", "coupon", "abholung", "filiale", "marktabholung",
}

LEGO_SET = re.compile(r"(?<![\d.,])(\d{5,6}|\d{4})(?![\d€%]|[.,]\d|\s?(?:€|eur|teile|pcs|teilig|stück|stk))", re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s


def tokens(s: str) -> list[str]:
    s = norm(s)
    s = re.sub(r"\[[^\]]*\]|\([^)]*€[^)]*\)", " ", s)  # [Shop] und (Preis €) entfernen
    s = re.sub(r"\d+[.,]?\d*\s?(€|eur|%)", " ", s)
    toks = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", s)
    return [t for t in toks if t not in STOP and len(t) > 1]


def classify(title: str, categories: dict) -> str | None:
    t = norm(title)
    for key, cat in categories.items():
        if not any(norm(k) in t for k in cat.get("keywords", [])):
            continue
        if any(norm(x) in t for x in cat.get("exclude", [])):
            continue
        req = cat.get("require_any")
        if req and not any(norm(x) in t for x in req):
            continue
        return key
    return None


def lego_set_number(title: str) -> str | None:
    t = norm(title)
    if "lego" not in t:
        return None
    # Jahreszahlen und Mengen ausschließen
    for m in LEGO_SET.finditer(t):
        n = m.group(1)
        if len(n) == 4 and 2000 <= int(n) <= 2035:
            continue
        return n
    return None


POKEMON_TYPES = [
    ("display", ["display", "booster box", "36 booster", "18 booster"]),
    ("etb", ["top-trainer", "top trainer", "elite trainer", "etb"]),
    ("bundle", ["booster bundle", "bundle"]),
    ("collection", ["kollektion", "collection", "premium"]),
    ("tin", ["tin"]),
    ("blister", ["blister", "checklane"]),
]


def product(title: str, category: str) -> dict:
    """Liefert Produktschlüssel, eBay-Suchbegriff und Kerntokens für die Ähnlichkeitsprüfung."""
    toks = tokens(title)
    if category == "lego":
        num = lego_set_number(title)
        if num:
            return {"key": f"lego-{num}", "query": f"lego {num}", "core": [num], "strict": True,
                    "name": f"LEGO {num}"}
    if category == "pokemon":
        t = norm(title)
        ptype = next((k for k, words in POKEMON_TYPES if any(w in t for w in words)), "")
        lang = "en" if any(w in t for w in ("englisch", "english", " en ")) else (
            "jp" if any(w in t for w in ("japanisch", "japanese", " jp ")) else "de")
        core = [x for x in toks if x not in ("pokemon", "tcg", "sammelkartenspiel", "karten", "trading", "card", "game")][:5]
        q = "pokemon " + " ".join(core)
        return {"key": f"pkm-{lang}-{ptype}-" + "-".join(core[:4]), "query": q, "core": core,
                "strict": False, "name": title[:80], "ptype": ptype, "lang": lang}
    core = toks[:7]
    return {"key": f"{category}-" + "-".join(core[:5]), "query": " ".join(core), "core": core,
            "strict": False, "name": title[:80]}


def similarity(deal_core: list[str], listing_title: str) -> float:
    """Anteil der Kerntokens des Deals, die im eBay-Titel vorkommen (0..1)."""
    if not deal_core:
        return 0.0
    lt = set(tokens(listing_title))
    lt_joined = " ".join(lt)
    hit = sum(1 for t in deal_core if t in lt or (len(t) > 3 and t in lt_joined))
    return hit / len(deal_core)


BAD_LISTING = re.compile(
    r"\b(leer|ohne|nur (die )?(box|ovp|anleitung|figur)|anleitung|minifig|minifigur aus|teile aus|"
    r"karton only|empty|defekt|beschädigt|reserved|sticker|polybag aus|einzelne?)\b", re.I)


def listing_ok(listing_title: str) -> bool:
    return not BAD_LISTING.search(norm(listing_title))
