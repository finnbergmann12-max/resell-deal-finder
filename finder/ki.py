"""KI-Marktwert mit Claude und Websuche: Ersatz, solange kein eBay-API-Zugang da ist.

Claude sucht pro Produkt kurz im Netz (verkaufte eBay-Angebote, Preisvergleiche, Preisverlauf)
und gibt einen Marktwert mit Spanne, Verkaufsgeschwindigkeit, Quellen und Begründung zurück.
Kosten werden klein gehalten: günstigstes Modell (Haiku), höchstens 2 Suchen pro Produkt,
Ergebnis 7 Tage im Cache, Tageslimit aus config.yaml.
"""
from __future__ import annotations

import json
import os

# Grobe Preise in US-Dollar (Stand Dezember 2026) für die Kostenanzeige
PRICE_IN = {"claude-haiku-5-5": 0.10, "claude-sonnet-5-5": 2.0, "claude-opus-5-5": 4.0}
PRICE_OUT = {"claude-haiku-5-5": 0.50, "claude-sonnet-5-5": 10.0, "claude-opus-5-5": 20.0}
PRICE_SEARCH = 0.01

SYSTEM = """Du schätzt für einen Wiederverkäufer in Deutschland den realistischen Wiederverkaufswert von
originalverpackter Neuware (LEGO, Pokémon-Sammelkarten versiegelt, Apple).

Vorgehen:
- Nutze die Websuche höchstens zweimal: zuerst nach verkauften Angeboten (eBay.de "verkauft", Neu),
  dann bei Bedarf nach aktuellen Preisen (idealo, geizhals, brickeconomy, cardmarket).
- marktwert_eur: Preis inkl. Versand, den Käufer in Deutschland für NEUWARE gerade tatsächlich zahlen.
  Orientiere dich an echten Verkäufen, nicht an Wunschpreisen. Liegt der günstigste Neupreis im Handel
  unter dem Verkaufspreis auf eBay, ist der Handelspreis die Obergrenze für schnelle Verkäufe.
- spanne_min/spanne_max: typische Spanne der Verkaufspreise.
- verkaeufe_pro_monat: grobe Zahl verkaufter Exemplare pro Monat auf eBay.de (0, wenn unklar).
- trend: steigend, stabil oder fallend (z. B. Auslaufmodell steigt, Neuheit mit Dauerrabatt fällt).
- sicherheit: 0 bis 1. Hoch nur, wenn du konkrete aktuelle Verkaufspreise gefunden hast. Ohne Treffer
  höchstens 0.3. Bei falschem oder unklarem Produkt 0.
- quellen: bis zu 3 URLs, aus denen die Zahlen stammen.
- begruendung: 1 bis 2 Sätze auf Deutsch, woher der Wert kommt.
- Erfinde keine Zahlen. Wenn du nichts findest, sag das mit niedriger sicherheit."""

SCHEMA = {
    "type": "object",
    "properties": {
        "produkt": {"type": "string"},
        "marktwert_eur": {"type": "number"},
        "spanne_min": {"type": "number"},
        "spanne_max": {"type": "number"},
        "verkaeufe_pro_monat": {"type": "number"},
        "trend": {"type": "string", "enum": ["steigend", "stabil", "fallend"]},
        "sicherheit": {"type": "number"},
        "quellen": {"type": "array", "items": {"type": "string"}},
        "begruendung": {"type": "string"},
    },
    "required": ["produkt", "marktwert_eur", "spanne_min", "spanne_max", "verkaeufe_pro_monat", "trend",
                 "sicherheit", "quellen", "begruendung"],
    "additionalProperties": False,
}


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def _client():
    import anthropic
    return anthropic.Anthropic(max_retries=2, timeout=120)


def _cost(model: str, usage) -> float:
    inp = (getattr(usage, "input_tokens", 0) or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) * 0.1 \
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * 1.25
    out = getattr(usage, "output_tokens", 0) or 0
    stu = getattr(usage, "server_tool_use", None)
    searches = (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
    return inp / 1e6 * PRICE_IN.get(model, 4.0) + out / 1e6 * PRICE_OUT.get(model, 20.0) + searches * PRICE_SEARCH


def estimate(title: str, category_label: str, buy_price: float, list_price: float | None, model: str,
             max_searches: int = 2) -> tuple[dict | None, float]:
    """Gibt (Schätzung, Kosten in USD) zurück. Schätzung ist None bei Fehlern."""
    import anthropic
    user = (f"Kategorie: {category_label}\nDeal-Titel: {title}\nDeal-Preis: {buy_price:.2f} €"
            + (f"\nVorheriger Bestpreis laut Deal: {list_price:.2f} €" if list_price else "")
            + "\nWie hoch ist der realistische Wiederverkaufswert als Neuware in Deutschland?")
    messages = [{"role": "user", "content": user}]
    cost = 0.0
    client = _client()
    for _ in range(3):  # pause_turn bei langen Suchen fortsetzen
        try:
            resp = client.messages.create(
                model=model,
                max_tokens=4000,
                system=SYSTEM,
                messages=messages,
                tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": max_searches,
                        "user_location": {"type": "approximate", "country": "DE"}}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            )
        except anthropic.RateLimitError:
            print("  ! KI: Rate-Limit erreicht")
            return None, cost
        except anthropic.APIStatusError as e:
            print(f"  ! KI-Fehler {e.status_code}: {e.message}")
            return None, cost
        except anthropic.APIConnectionError as e:
            print(f"  ! KI nicht erreichbar: {e}")
            return None, cost
        cost += _cost(model, resp.usage)
        if resp.stop_reason == "pause_turn":
            messages = [messages[0], {"role": "assistant", "content": resp.content}]
            continue
        if resp.stop_reason in ("refusal", "max_tokens"):
            print(f"  ! KI-Antwort unvollständig ({resp.stop_reason})")
            return None, cost
        text = next((b.text for b in reversed(resp.content) if b.type == "text"), "")
        try:
            return json.loads(text), cost
        except json.JSONDecodeError:
            print("  ! KI-Antwort war kein gültiges JSON")
            return None, cost
    return None, cost


def to_valuation(e: dict, search_url: str) -> dict:
    """Wandelt die KI-Schätzung in dasselbe Format wie die eBay-Bewertung um."""
    mw = float(e.get("marktwert_eur") or 0)
    sic = max(0.0, min(1.0, float(e.get("sicherheit") or 0)))
    if mw <= 0 or sic < 0.15:
        return {"n": 0, "median": None, "confidence": 0.0, "source": "ki", "search_url": search_url,
                "note": "KI hat keinen belastbaren Marktwert gefunden: " + (e.get("begruendung") or "")[:200]}
    lo = float(e.get("spanne_min") or mw * 0.9)
    hi = float(e.get("spanne_max") or mw * 1.1)
    lo, hi = min(lo, mw), max(hi, mw)
    cv = max(0.03, (hi - lo) / 2.7 / mw)  # Spanne entspricht grob ±1,35 Standardabweichungen
    vpm = max(0.0, float(e.get("verkaeufe_pro_monat") or 0))
    # Annahme: zum Marktpreis bekommt man etwa ein Drittel der monatlichen Verkäufe ab
    days = min(365.0, 30 / max(vpm / 3, 0.25))
    trend = {"steigend": 0.1, "stabil": 0.0, "fallend": -0.1}.get(e.get("trend"), 0.0)
    return {
        "source": "ki", "basis": "KI-Schätzung mit Websuche", "n": len(e.get("quellen") or []),
        "median": round(mw, 2), "p25": round(lo, 2), "p75": round(hi, 2), "lowest": None,
        "cv": round(cv, 3), "trend": trend, "sold_total": None, "sold_per_30d": round(vpm, 1),
        "days_to_sell": round(days, 1), "confidence": round(min(sic, 0.8), 2), "active": None,
        "reason": (e.get("begruendung") or "")[:400], "product_name": (e.get("produkt") or "")[:120],
        "samples": [{"t": u, "u": u} for u in (e.get("quellen") or [])[:3] if str(u).startswith("http")],
        "search_url": search_url,
    }
