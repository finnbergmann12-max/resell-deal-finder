"""Marktwert, Nettogewinn pro Kanal und Risiko. Jede Zahl ist nachvollziehbar begründet."""
from __future__ import annotations

import math
import statistics
from datetime import date

from . import matching
from .sources.ebay import Sale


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


def valuate(sales: list[Sale], prod: dict, today: date, lookback_days: int = 60,
            active: int | None = None, half_life: float = 21.0) -> dict:
    """Robuster Marktwert aus verkauften, passenden Angeboten."""
    min_sim = 1.0 if prod.get("strict") else 0.6
    used, sims = [], []
    for s in sales:
        if not matching.listing_ok(s.title):
            continue
        sim = matching.similarity(prod["core"], s.title)
        if sim < min_sim:
            continue
        if prod.get("strict"):
            # Bei Lego darf keine andere Setnummer im Titel stehen (Bundles, "passt zu ...")
            others = {n for n in matching.LEGO_SET.findall(matching.norm(s.title)) if len(n) >= 5}
            if others - set(prod["core"]):
                continue
        age = (today - s.sold).days if s.sold else lookback_days / 2
        if age > lookback_days or age < 0:
            continue
        used.append((s, age))
        sims.append(sim)

    res = {"n": len(used), "n_raw": len(sales), "active": active}
    if len(used) < 2:
        res.update(median=None, confidence=0.0)
        return res

    prices = [s.price for s, _ in used]
    # Ausreißer (falsche Produkte, Lots, Spaßangebote) per MAD entfernen
    med = statistics.median(prices)
    mad = statistics.median([abs(p - med) for p in prices]) or med * 0.05
    kept = [(s, a) for s, a in used if abs(s.price - med) <= 3.5 * 1.4826 * mad]
    if len(kept) < 2:
        kept = used
    prices = [s.price for s, _ in kept]
    weights = [0.5 ** (a / half_life) for _, a in kept]
    wmed = _wmedian(prices, weights)
    mean = statistics.fmean(prices)
    cv = statistics.pstdev(prices) / mean if mean else 1.0

    recent = [s.price for s, a in kept if a <= 21]
    older = [s.price for s, a in kept if a > 21]
    trend = (statistics.median(recent) / statistics.median(older) - 1) if len(recent) >= 2 and len(older) >= 2 else 0.0

    n = len(kept)
    sold_per_day = n / lookback_days
    if len(sales) >= 110:  # Seite voll: echte Verkaufsrate ist mindestens so hoch
        sold_per_day *= 1.3
    competing = (active or 0) / 2 + 1
    days = min(365.0, competing / max(sold_per_day, 1 / 120))

    conf = (1 - math.exp(-n / 8)) * max(0.0, 1 - cv / 0.6) * statistics.fmean(sims)
    res.update(
        median=round(wmed, 2), p25=round(_quantile(prices, 0.25), 2), p75=round(_quantile(prices, 0.75), 2),
        cv=round(cv, 3), trend=round(trend, 3), sold_per_30d=round(sold_per_day * 30, 1),
        days_to_sell=round(days, 1), confidence=round(conf, 2),
        samples=[{"t": s.title[:90], "p": s.price, "d": s.sold.isoformat() if s.sold else None, "u": s.url}
                 for s, _ in sorted(kept, key=lambda x: x[1])[:8]],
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
