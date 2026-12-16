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


def estimate(article: dict) -> dict:
    text = f"{article['titel']} {article.get('text', '')}"
    score, weight, cats = 0, 1, []
    for rx, s, w, k in _COMPILED:
        if rx.search(text):
            score += s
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
        "sicherheit": 0.3 if cats else 0.15,
        "methode": "regel",
    }
