"""Marktwert, Nettogewinn pro Kanal und Risiko. Jede Zahl ist nachvollziehbar begründet."""
from __future__ import annotations

import math
import statistics
from datetime import date

from . import matching


# ---------------------------------------------------------------- Marktwert

def _wmedian(values: list[float], weights: list[float]) -> float:
    pairs = sorted(zip(values, weights))
    total = sum(weights)
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= total / 2:
            return v
    return pairs[-1][0]


def _quantile(values: list[float], q: float) -> float:
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def filter_listings(listings: list, prod: dict) -> tuple[list, list[float]]:
    """Nur Angebote behalten, die wirklich dasselbe Produkt sind."""
    min_sim = 1.0 if prod.get("strict") else 0.6
    kept, sims = [], []
    for l in listings:
        if not matching.listing_ok(l.title):
            continue
        sim = matching.similarity(prod["core"], l.title)
        if sim < min_sim:
            continue
        if prod.get("strict"):
            # Bei Lego darf keine andere Setnummer im Titel stehen (Bundles, "passt zu ...")
            others = {n for n in matching.LEGO_SET.findall(matching.norm(l.title)) if len(n) >= 5}
            if others - set(prod["core"]):
                continue
        kept.append(l)
        sims.append(sim)
    if len(kept) >= 4:
        # Ausreißer (Lots, Fantasiepreise, falsche Produkte) per MAD entfernen
        prices = [l.price for l in kept]
        med = statistics.median(prices)
        mad = statistics.median([abs(p - med) for p in prices]) or med * 0.05
        pairs = [(l, s) for l, s in zip(kept, sims) if abs(l.price - med) <= 3.5 * 1.4826 * mad]
        kept, sims = [l for l, _ in pairs], [s for _, s in pairs]
    return kept, sims


def valuate(listings: list, total_active: int, prod: dict) -> dict:
    """Marktwert aus aktuellen eBay-Angeboten und deren echten Verkaufszahlen.

    listings: gefilterte Angebote; die günstigsten davon tragen sold/age_days (Verkäufe und Alter).
    Verkaufspreis = Preis gewichtet mit der Verkaufsrate je Angebot: Angebote, die oft verkaufen,
    zeigen den Preis, den Käufer wirklich zahlen.
    """
    res = {"n": len(listings), "active": total_active}
    if len(listings) < 3:
        res.update(median=None, confidence=0.0)
        return res
    prices = [l.price for l in listings]
    enriched = [l for l in listings if l.sold is not None and l.age_days]
    rates = [(l.price, l.sold / max(l.age_days, 7)) for l in enriched if l.sold]
    total_sold = sum(l.sold for l in enriched)
    if rates and sum(r for _, r in rates) > 0:
        value = _wmedian([p for p, _ in rates], [r for _, r in rates])
        basis = "verkaufsgewichtet"
    else:
        value = _quantile(prices, 0.25) * 0.97
        basis = "unteres Angebotsviertel (noch keine Verkaufszahlen)"
    sold_per_day = sum(r for _, r in rates)
    cheaper = sum(1 for p in prices if p <= value)
    days = min(365.0, (cheaper + 1) / max(sold_per_day, 1 / 120))
    mean = statistics.fmean(prices)
    cv = statistics.pstdev(prices) / mean if mean else 1.0
    sold_factor = min(1.0, 0.5 + total_sold / 20)
    conf = (1 - math.exp(-len(listings) / 8)) * max(0.0, 1 - cv / 0.6) * sold_factor
    res.update(
        median=round(value, 2), p25=round(_quantile(prices, 0.25), 2), p75=round(_quantile(prices, 0.75), 2),
        lowest=round(min(prices), 2), cv=round(cv, 3), trend=0.0, sold_total=total_sold,
        sold_per_30d=round(sold_per_day * 30, 1), days_to_sell=round(days, 1), confidence=round(conf, 2), basis=basis,
        samples=[{"t": l.title[:90], "p": round(l.price, 2), "s": l.sold, "a": round(l.age_days or 0), "u": l.url}
                 for l in sorted(enriched or listings, key=lambda x: x.price)[:8]],
    )
    return res


# ---------------------------------------------------------------- Gewinn

def profit(buy: float, resale: float, ch: dict, kleinunternehmer: bool) -> dict:
    sale = resale * ch.get("price_factor", 1.0)
    fees = sale * ch.get("fee_pct", 0) / 100 + ch.get("fee_fixed_eur", 0)
    pack = ch.get("packaging_eur", 0)
    if kleinunternehmer:
        net = sale - fees - pack - buy
    else:
        # Umsatzsteuer auf Verkauf abführen, Vorsteuer aus Einkauf und Gebühren zurück
        net = (sale - fees - buy) / 1.19 - pack
    return {"sale": round(sale, 2), "fees": round(fees, 2), "profit": round(net, 2),
            "roi_pct": round(net / buy * 100, 1) if buy else 0.0}


# ---------------------------------------------------------------- Risiko

WEIGHTS = {"daten": 0.20, "streuung": 0.15, "liquiditaet": 0.25, "puffer": 0.20, "storno": 0.10, "markt": 0.10}


def risk(val: dict, buy: float, best_profit: float, cat_prior: float, merchant_cancel_rate: float,
         list_price: float | None) -> dict:
    parts, why = {}, []
    conf = val.get("confidence", 0)
    parts["daten"] = 1 - conf
    if conf < 0.5:
        why.append(f"wenig Vergleichsdaten ({val.get('n', 0)} passende Verkäufe)")

    cv = val.get("cv", 0.5)
    parts["streuung"] = min(cv / 0.35, 1)
    if cv > 0.2:
        why.append(f"Verkaufspreise schwanken stark (±{cv * 100:.0f} %)")

    days = val.get("days_to_sell", 120)
    parts["liquiditaet"] = min(days / 90, 1)
    if days > 30:
        why.append(f"Verkauf dauert eher lange (~{days:.0f} Tage)")

    resale = val.get("median") or 0
    drop = best_profit / resale if resale else 0
    parts["puffer"] = 1 - max(0.0, min(drop / 0.30, 1))
    if drop < 0.12:
        why.append(f"kleiner Puffer: Marktpreis darf nur {max(drop, 0) * 100:.0f} % fallen")

    discount = 1 - buy / resale if resale else 0
    ref = list_price or resale
    discount_ref = 1 - buy / ref if ref else 0
    price_error = min(max((max(discount, discount_ref) - 0.55) / 0.3, 0), 1)
    parts["storno"] = min(1.0, 0.6 * price_error + merchant_cancel_rate)
    if price_error > 0.2:
        why.append("sehr hoher Rabatt, Händler storniert evtl. (Preisfehler)")
    if merchant_cancel_rate > 0.25:
        why.append(f"Händler hat bei dir {merchant_cancel_rate * 100:.0f} % storniert")

    trend = val.get("trend", 0)
    parts["markt"] = min(1.0, cat_prior + max(0.0, -trend) * 2)
    if trend < -0.08:
        why.append(f"Preise fallen gerade ({trend * 100:.0f} % in 3 Wochen)")
    elif trend > 0.08:
        why.append(f"Preise steigen gerade (+{trend * 100:.0f} %)")

    score = 100 * sum(WEIGHTS[k] * v for k, v in parts.items())
    label = "niedrig" if score < 35 else ("mittel" if score < 60 else "hoch")
    return {"score": round(score), "label": label, "parts": {k: round(v, 2) for k, v in parts.items()},
            "reasons": why, "storno_p": round(parts["storno"], 2)}
