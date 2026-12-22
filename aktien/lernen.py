"""Lernen aus echten Kursreaktionen.

Nach jeder Meldung misst das Radar, wie sich der Kurs bewegt hat (nach 15 Minuten,
1 Stunde, 1 Tag und 3 Tagen), und rechnet die allgemeine Marktbewegung heraus
("bereinigt"). Gleichartige Meldungen am selben Tag zählen als ein Fall.

Aus allen Fällen entsteht ein Gedächtnis: Für jede Aktie und Art von Meldung
(z. B. "IonQ, Auftrag, positiv") steht dort, wie stark sich der Kurs im Schnitt
bewegt hat und wie oft die erwartete Richtung stimmte. Neue Meldungen bekommen
diese Erfahrung angehängt, und die erwartete Kursspanne wird umso stärker an die
Erfahrung angepasst, je mehr Fälle es gibt. Das ist reine Statistik, ohne KI-Kosten.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from . import prices

HORIZONTE = (("15m", 900), ("1h", 3600), ("1d", 86400), ("3d", 3 * 86400))

KATEGORIEN = ["Zahlen", "Prognose", "Auftrag", "Übernahme", "Analysten", "Recht", "Politik", "Lieferkette",
              "Produkt", "Kapital", "Management", "Konkurrenz", "Markt", "Kurs", "Partnerschaft", "Forschung", "Allgemein"]
_SYNONYME = {
    "quartal": "Zahlen", "umsatz": "Zahlen", "gewinn": "Zahlen", "bilanz": "Zahlen", "ergebnis": "Zahlen",
    "ausblick": "Prognose", "vertrag": "Auftrag", "kauf": "Übernahme", "fusion": "Übernahme",
    "rating": "Analysten", "kursziel": "Analysten", "klage": "Recht", "regulierung": "Politik",
    "export": "Politik", "zoll": "Politik", "regierung": "Politik", "förderung": "Politik",
    "zulieferer": "Lieferkette", "liefer": "Lieferkette", "technologie": "Produkt", "innovation": "Produkt",
    "finanzierung": "Kapital", "aktie": "Kapital", "dividende": "Kapital", "personal": "Management",
    "wettbewerb": "Konkurrenz", "konjunktur": "Markt", "branche": "Markt", "partner": "Partnerschaft",
    "kooperation": "Partnerschaft", "auftrag": "Auftrag", "kunde": "Auftrag", "investition": "Kapital",
    "insider": "Kapital", "bewertung": "Analysten", "analyse": "Analysten", "meinung": "Analysten",
    "rechenzentrum": "Produkt", "betrieb": "Produkt", "geschäftsmodell": "Produkt", "zölle": "Politik",
    "zins": "Markt", "ki-markt": "Markt", "sicherheit": "Recht", "allianz": "Partnerschaft", "studie": "Forschung", "wissenschaft": "Forschung",
}

MIN_FAELLE_AKTIE = 8    # ab so vielen Fällen zählt die Erfahrung dieser Aktie
MIN_FAELLE_ALLE = 15    # sonst die Erfahrung über alle Aktien
GEWICHT_HALB = 20       # bei so vielen Fällen zählt die Erfahrung so viel wie die KI-Schätzung


def kategorie(text: str | None) -> str:
    t = (text or "").strip().lower()
    for k in KATEGORIEN:
        if t.startswith(k.lower()):
            return k
    for wort, k in _SYNONYME.items():
        if wort in t:
            return k
    return "Sonstiges"


def _sign(x: float | int | None) -> int:
    return 0 if not x else (1 if x > 0 else -1)


def _pct(a: float | None, b: float | None) -> float | None:
    return round((b / a - 1) * 100, 2) if a and b else None


def _ts(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def measure(item: dict, quote: dict | None, market: dict | None, now_ts: int, vergleich: str | None = None) -> None:
    """Trägt die tatsächliche Kursreaktion in item["reaktion"] ein (roh und ohne Branchen-/Marktbewegung).

    market ist der Vergleichswert der Aktie (z. B. ein Branchen-ETF). Wechselt der Vergleich,
    werden die bereinigten Werte neu berechnet.
    """
    if not quote:
        return
    ts = _ts(item["zeit"])
    r = dict(item.get("reaktion") or {})
    if vergleich and market and r.get("vergleich") != vergleich:
        r = {k: v for k, v in r.items() if not k.endswith("_b") and k != "markt_start"}
        r["vergleich"] = vergleich
    if r.get("start") is None:
        r["start"] = prices.price_at(quote, ts, after=False)
    if r.get("markt_start") is None and market:
        r["markt_start"] = prices.price_at(market, ts, after=False)
    start, m_start = r.get("start"), r.get("markt_start")
    if start:
        for key, delta in HORIZONTE:
            if now_ts < ts + delta:
                continue
            if r.get(key) is None:
                r[key] = _pct(start, prices.price_at(quote, ts + delta, after=True))
            if r.get(key) is not None and r.get(key + "_b") is None and m_start:
                m = _pct(m_start, prices.price_at(market, ts + delta, after=True))
                if m is not None:
                    r[key + "_b"] = round(r[key] - m, 2)
        r["seit"] = _pct(start, quote.get("preis"))
    r = {k: v for k, v in r.items() if v is not None}
    if r:
        item["reaktion"] = r


def _mid(e) -> float | None:
    return round((e[0] + e[1]) / 2, 2) if e else None


def near_earnings(ticker: str, datum: str, termine: dict | None, tage: int = 1) -> bool:
    """Liegt der Tag höchstens `tage` Kalendertage vor oder 2 Tage nach Quartalszahlen der Aktie?"""
    d = datetime.strptime(datum, "%Y-%m-%d")
    for z in (termine or {}).get(ticker, []):
        delta = (d - datetime.strptime(z, "%Y-%m-%d")).days
        if -tage <= delta <= 2:
            return True
    return False


def _counts(c: dict) -> bool:
    """Fälle rund um Quartalszahlen zählen nur für die Art "Zahlen": sonst bewegen die Zahlen den Kurs, nicht die Meldung."""
    return c.get("1d") is not None and (not c.get("zahlen_tag") or c["kategorie"] in ("Zahlen", "Prognose"))


def update_cases(cases: dict, news: list[dict], termine: dict | None = None) -> dict:
    """Fasst Meldungen zu Fällen zusammen (Aktie, Tag, Art, Richtung) und speichert sie dauerhaft."""
    groups: dict[str, list[dict]] = {}
    for it in news:
        kat = kategorie(it.get("kategorie"))
        key = f"{it['ticker']}|{it['zeit'][:10]}|{kat}|{_sign(it.get('stimmung'))}"
        groups.setdefault(key, []).append(it)
    for key, items in groups.items():
        ticker, datum, kat, sign = key.split("|")

        def avg(field, sub=None):
            vals = [(i.get("reaktion") or {}).get(field) if sub is None else i.get(field) for i in items]
            vals = [v for v in vals if v is not None]
            return round(sum(vals) / len(vals), 2) if vals else None

        erw = [_mid(i.get("erwartung")) for i in items if i.get("erwartung")]
        erw_ki = [_mid(i.get("erwartung_ki") or i.get("erwartung")) for i in items
                  if i.get("methode") == "ki" and (i.get("erwartung_ki") or i.get("erwartung"))]
        cases[key] = {
            "ticker": ticker, "datum": datum, "kategorie": kat, "richtung": int(sign),
            "meldungen": len(items),
            "wichtigkeit": max(int(i.get("wichtigkeit") or 1) for i in items),
            "ki": any(i.get("methode") == "ki" for i in items),
            "erwartung": round(sum(erw) / len(erw), 2) if erw else None,
            "erwartung_ki": round(sum(erw_ki) / len(erw_ki), 2) if erw_ki else None,
            "zahlen_tag": near_earnings(ticker, datum, termine),
            **{h: avg(h + "_b") for h in ("15m", "1h", "1d", "3d")},
        }
    return cases


def _stats(cs: list[dict]) -> dict:
    v = [c["1d"] for c in cs]
    n = len(v)
    mean = sum(v) / n
    std = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0
    sig = [c for c in cs if c["richtung"]]
    treffer = sum(1 for c in sig if _sign(c["1d"]) == c["richtung"]) / len(sig) if sig else None
    v3 = [c["3d"] for c in cs if c.get("3d") is not None]
    return {"n": n, "mittel": round(mean, 2), "streuung": round(std, 2),
            "treffer": round(treffer, 2) if treffer is not None else None,
            "mittel_3d": round(sum(v3) / len(v3), 2) if v3 else None}


def build_memory(cases: dict) -> dict:
    done = [c for c in cases.values() if _counts(c)]
    aktie: dict[str, list] = {}
    alle: dict[str, list] = {}
    for c in done:
        aktie.setdefault(f"{c['ticker']}|{c['kategorie']}|{c['richtung']}", []).append(c)
        alle.setdefault(f"{c['kategorie']}|{c['richtung']}", []).append(c)
    return {"aktie": {k: _stats(v) for k, v in aktie.items()},
            "alle": {k: _stats(v) for k, v in alle.items()}}


def lookup(memory: dict, ticker: str, kat: str, sign: int) -> dict | None:
    a = (memory.get("aktie") or {}).get(f"{ticker}|{kat}|{sign}")
    if a and a["n"] >= MIN_FAELLE_AKTIE:
        return {**a, "ebene": "aktie"}
    b = (memory.get("alle") or {}).get(f"{kat}|{sign}")
    if b and b["n"] >= MIN_FAELLE_ALLE:
        return {**b, "ebene": "alle"}
    return None


def reliability(e: dict | None, sign: int) -> str:
    """Wie belastbar ist die Erfahrung? "gut", "mittel" oder "unklar" (zu wenig Fälle oder Zufallsniveau)."""
    if not e or e["n"] < 15:
        return "unklar"
    t = abs(e["mittel"]) / (e["streuung"] / math.sqrt(e["n"])) if e["streuung"] else 0.0
    tr = e.get("treffer")
    edge = abs(tr - 0.5) if (sign and tr is not None) else None
    if edge is not None and edge < 0.08:
        return "unklar"   # Richtung stimmt nicht öfter als beim Münzwurf
    if t < 2 and (edge is None or edge < 0.12):
        return "unklar"   # Durchschnitt nicht deutlich von Null verschieden
    if e["n"] >= 30 and (t >= 3 or (edge is not None and edge >= 0.15)):
        return "gut"
    return "mittel"


def apply_experience(item: dict, memory: dict) -> None:
    """Hängt die Erfahrung an eine neue Meldung und passt die erwartete Kursspanne an."""
    kat = kategorie(item.get("kategorie"))
    sign = _sign(item.get("stimmung"))
    e = lookup(memory, item["ticker"], kat, sign)
    item["verlaesslich"] = reliability(e, sign)
    if not e:
        return
    item["erfahrung"] = {k: e[k] for k in ("n", "mittel", "streuung", "treffer", "mittel_3d", "ebene")}
    item["erfahrung"]["kategorie"] = kat
    w = e["n"] / (e["n"] + GEWICHT_HALB)
    old = item.get("erwartung")
    if old and (old[0] or old[1]):
        center, half = (old[0] + old[1]) / 2, max((old[1] - old[0]) / 2, 0.3)
        item["erwartung_ki"] = old
        center = (1 - w) * center + w * e["mittel"]
    else:  # keine KI-Spanne: Erfahrung nur so stark, wie es die Zahl der Fälle hergibt
        center, half = w * e["mittel"], min(max(e["streuung"] / 2, 0.3), 5.0)
    item["erwartung"] = [round(center - half, 1), round(center + half, 1)]


def learning_curve(cases: dict) -> dict:
    """Für die App: Trefferquote je Woche, Fehler der Erwartung, Statistik je Art."""
    done = sorted((c for c in cases.values() if _counts(c)), key=lambda c: c["datum"])
    weeks: dict[str, list] = {}
    for c in done:
        y, w, _ = datetime.strptime(c["datum"], "%Y-%m-%d").isocalendar()
        weeks.setdefault(f"{y}-W{w:02d}", []).append(c)

    def err(cs, field):
        v = [abs(c["1d"] - c[field]) for c in cs if c.get(field) is not None]
        return round(sum(v) / len(v), 2) if v else None

    kurve = []
    for wk, cs in weeks.items():
        sig = [c for c in cs if c["richtung"]]
        kurve.append({"woche": wk, "faelle": len(cs),
                      "treffer": round(sum(1 for c in sig if _sign(c["1d"]) == c["richtung"]) / len(sig), 2) if sig else None,
                      "fehler": err(cs, "erwartung"), "fehler_ki": err(cs, "erwartung_ki")})
    arten = {}
    for c in done:
        arten.setdefault((c["kategorie"], c["richtung"]), []).append(c)
    tabelle = sorted(({"kategorie": k, "richtung": r, **_stats(v)} for (k, r), v in arten.items()),
                     key=lambda x: -x["n"])
    je_aktie = {}
    for c in done:
        je_aktie.setdefault(c["ticker"], []).append(c)
    aktien = {t: {**_stats(v), "verlaesslich": reliability(_stats(v), 1)} for t, v in je_aktie.items()}
    for row in tabelle:
        row["verlaesslich"] = reliability(row, row["richtung"])
    return {"faelle": len(done), "offen": len(cases) - len(done), "kurve": kurve, "arten": tabelle, "aktien": aktien}


def hint_text(memory: dict, ticker: str, limit: int = 8) -> str:
    """Kurze Erfahrungswerte für die KI, damit sie ihre Spannen daran ausrichtet."""
    rows = [(k.split("|"), v) for k, v in (memory.get("aktie") or {}).items()
            if k.startswith(ticker + "|") and v["n"] >= MIN_FAELLE_AKTIE]
    rows.sort(key=lambda x: -x[1]["n"])
    if not rows:
        return ""
    richt = {"1": "positiv", "-1": "negativ", "0": "neutral"}
    lines = ["Bisherige Erfahrung mit dieser Aktie (Kursbewegung 1 Tag nach Meldungen, ohne Branchenbewegung):"]
    for (_, kat, sign), v in rows[:limit]:
        t = f", Richtung stimmte {round(v['treffer'] * 100)} %" if v["treffer"] is not None else ""
        lines.append(f"- {kat}, {richt[sign]} eingeschätzt: Ø {v['mittel']:+.1f} % (Streuung {v['streuung']:.1f}){t}, {v['n']} Fälle")
    return "\n".join(lines)
