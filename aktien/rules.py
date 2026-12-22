"""Einfache Regel-Schätzung, wenn kein KI-Schlüssel gesetzt ist.

Sie erkennt typische Schlagwörter (Gewinnwarnung, Rekordumsatz, Klage ...) auf
Deutsch und Englisch. Das ist grob: die KI-Einschätzung liest die Meldung im
Zusammenhang und ist deutlich genauer.
"""
from __future__ import annotations

import re

# (Muster, Stimmung -2..+2, Wichtigkeit 1..5, Kategorie)
RULES: list[tuple[str, int, int, str]] = [
    (r"gewinnwarnung|profit warning|senkt (die )?prognose|cuts? (its )?(guidance|forecast|outlook)|lowers? (guidance|forecast|outlook)", -2, 5, "Prognose"),
    (r"hebt (die )?prognose|raises? (its )?(guidance|forecast|outlook)|erhöht (die )?prognose", 2, 5, "Prognose"),
    (r"übertrifft|beats? (estimates|expectations)|topped estimates|tops estimates|besser als erwartet|record (revenue|quarter|sales)|rekord(umsatz|gewinn|quartal)", 2, 4, "Zahlen"),
    (r"verfehlt|misses? (estimates|expectations)|schlechter als erwartet|fell short|below expectations", -2, 4, "Zahlen"),
    (r"quartalszahlen|earnings|quarterly results|q[1-4] results|bilanz", 0, 3, "Zahlen"),
    (r"großauftrag|rahmenvertrag|milliardenauftrag|wins? (a )?(contract|order)|awarded|auftrag über", 2, 4, "Auftrag"),
    (r"übernahme|übernimmt|acquires?|acquisition|merger|fusion", 1, 4, "Übernahme"),
    (r"upgrade[sd]?|hochgestuft|kaufempfehlung|raises? price target|hebt kursziel|kursziel angehoben", 1, 3, "Analysten"),
    (r"downgrade[sd]?|herabgestuft|abgestuft|verkaufsempfehlung|cuts? price target|senkt kursziel|kursziel gesenkt", -1, 3, "Analysten"),
    (r"klage|lawsuit|sued|kartell|antitrust|strafe|fine[sd]?\b|investigation|ermittlung|probe\b", -1, 3, "Recht"),
    (r"rückruf|recall", -1, 3, "Produkt"),
    (r"export (ban|control|restriction)s?|exportverbot|exportbeschränkung|sanktion|sanction", -1, 4, "Politik"),
    (r"zoll|zölle|tariffs?", -1, 3, "Politik"),
    (r"streik|strike|produktionsstopp|halts? production|lieferengpass|shortage|supply (issue|problem)", -1, 3, "Lieferkette"),
    (r"waffenstillstand|ceasefire|friedens(gespräche|verhandlungen|plan)|peace (talks|deal|plan)", -1, 3, "Politik"),
    (r"aktienrückkauf|buyback|share repurchase|dividende erhöht|raises dividend", 1, 3, "Kapital"),
    (r"kapitalerhöhung|share offering|stock offering|verwässer", -1, 3, "Kapital"),
    (r"rücktritt|tritt zurück|steps down|resigns?|ceo (exit|departure)", -1, 3, "Management"),
    (r"launch|startet|stellt vor|unveils?|präsentiert|neues? (produkt|modell)", 1, 2, "Produkt"),
    (r"stürzt|bricht ein|plunges?|tumbles?|sinks?|slumps?", -1, 2, "Kurs"),
    (r"steigt|springt|soars?|surges?|jumps?|rallies|rallye", 1, 2, "Kurs"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), s, w, k) for p, s, w, k in RULES]

WIRKUNG = {
    "Prognose": "Neue Prognosen ändern die Gewinnerwartung direkt und bewegen den Kurs meist stark.",
    "Zahlen": "Quartalszahlen im Vergleich zu den Erwartungen der Analysten bestimmen die Kursreaktion.",
    "Auftrag": "Große Aufträge sichern künftigen Umsatz.",
    "Übernahme": "Übernahmen verändern Wachstum und Schulden, die Reaktion hängt vom Preis ab.",
    "Analysten": "Analysten-Einstufungen bewegen den Kurs oft kurzfristig.",
    "Recht": "Rechtliche Risiken können Strafen oder Auflagen bedeuten.",
    "Produkt": "Produktnachrichten beeinflussen die Umsatzerwartung.",
    "Politik": "Politische Entscheidungen können Absatz oder Kosten verändern.",
    "Lieferkette": "Lieferprobleme können Produktion und Umsatz bremsen.",
    "Kapital": "Kapitalmaßnahmen ändern den Wert pro Aktie.",
    "Management": "Führungswechsel sorgen oft für Unsicherheit.",
    "Kurs": "Bericht über eine Kursbewegung, eher Folge als Ursache.",
}


# Lesbarer Name je Regel: Kategorie und das erste Stichwort des Musters
LABELS = [f"{k}: {re.sub(r'\[[^\]]*\]|\\b|[()?]', '', p.split('|')[0]).strip()}" for p, _, _, k in RULES]

MIN_PRUEF = 15       # ab so vielen ausgewerteten Fällen wird eine Regel bewertet
SCHWACH = 0.45       # trifft eine Regel seltener, zählt ihre Richtung nicht mehr


def matches(text: str) -> list[int]:
    """Nummern der Regeln, deren Stichwörter im Text vorkommen."""
    return [i for i, (rx, _, _, _) in enumerate(_COMPILED) if rx.search(text)]


def rule_ok(guete: dict | None, i: int) -> bool:
    g = (guete or {}).get(str(i))
    return not (g and g["n"] >= MIN_PRUEF and g["treffer"] is not None and g["treffer"] < SCHWACH)


def evaluate(items: list[dict]) -> dict:
    """Prüft jede Regel an echten Kursreaktionen: Wie oft stimmte ihre Richtung 1 Tag später?

    Gleiche Regel, Aktie und Tag zählen nur einmal, damit Mehrfachmeldungen nichts verzerren.
    """
    groups: dict[tuple, list[float]] = {}
    for it in items:
        v = (it.get("reaktion") or {}).get("1d_b")
        if v is None:
            continue
        text = it.get("titel_original") or it.get("titel") or ""
        for i in matches(text):
            if RULES[i][1]:
                groups.setdefault((i, it["ticker"], it["zeit"][:10]), []).append(v)
    per: dict[int, list[bool]] = {}
    for (i, _, _), vals in groups.items():
        mean = sum(vals) / len(vals)
        per.setdefault(i, []).append((mean > 0) == (RULES[i][1] > 0) and mean != 0)
    out = {}
    for i, hits in per.items():
        out[str(i)] = {"regel": LABELS[i], "richtung": RULES[i][1], "n": len(hits),
                       "treffer": round(sum(hits) / len(hits), 2)}
    return out


def estimate(article: dict, guete: dict | None = None) -> dict:
    text = f"{article['titel']} {article.get('text', '')}"
    score, weight, cats, weak = 0, 1, [], False
    for i, (rx, s, w, k) in enumerate(_COMPILED):
        if rx.search(text):
            if rule_ok(guete, i):
                score += s
            else:
                weak = True  # Regel hat sich an echten Kursen nicht bewährt: nur Kategorie, keine Richtung
            weight = max(weight, w)
            if k not in cats:
                cats.append(k)
    score = max(-2, min(2, score))
    kategorie = cats[0] if cats else "Allgemein"
    return {
        "stimmung": score,
        "wichtigkeit": weight,
        "zeitraum": "kurzfristig",
        "kategorie": kategorie,
        "zusammenfassung": article["titel"],
        "wirkung": WIRKUNG.get(kategorie, "Keine eindeutigen Signale erkannt, vermutlich wenig Einfluss auf den Kurs."),
        "sicherheit": 0.15 if (weak or not cats) else 0.3,
        "methode": "regel",
    }
