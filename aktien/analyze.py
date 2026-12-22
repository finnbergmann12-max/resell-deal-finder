"""KI-Einschätzung der Meldungen mit Claude (Anthropic API).

Läuft nur, wenn ANTHROPIC_API_KEY gesetzt ist, sonst übernimmt rules.estimate.
"""
from __future__ import annotations

import json
import os

from . import rules

# Modelle, die serverseitige Ausweich-Modelle bei Ablehnung unterstützen
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2"}

SYSTEM = """Du bist ein nüchterner Finanznachrichten-Analyst für einen Privatanleger in Deutschland.
Du bekommst neue Meldungen zu einer Aktie aus seiner Watchlist, dazu das Profil der Firma mit Produkten,
Zulieferern, Kunden, Konkurrenten und Themen. Schätze für jede Meldung ein, ob und wie sie den Aktienkurs
beeinflussen kann.

Regeln:
- relevant=false, wenn die Meldung die Firma nicht wirklich betrifft (Namensgleichheit, reine Werbung,
  Kurszettel ohne Inhalt, Wiederholung alter Nachrichten).
- stimmung: ganze Zahl von -2 (klar negativ für den Kurs) über 0 (neutral/unklar) bis +2 (klar positiv).
- wichtigkeit: ganze Zahl 1 (Rauschen) bis 5 (kann den Kurs stark bewegen, z. B. Prognoseänderung,
  Quartalszahlen weit neben den Erwartungen, Großauftrag, Übernahme, Exportverbot).
- Bei Meldungen über verbundene Firmen (Zulieferer, Kunden, Konkurrenten) erkläre die Kette:
  was passiert dort und warum das bei der Aktie ankommt.
- Alles, was du schreibst, ist auf Deutsch, auch wenn die Meldung englisch ist. Kein Englisch.
- titel_de: die Überschrift auf Deutsch (übersetzt, wenn sie englisch ist; Firmen- und Produktnamen bleiben).
- kategorie: ein deutsches Wort, z. B. Zahlen, Prognose, Auftrag, Übernahme, Analysten, Recht, Politik, Lieferkette, Produkt, Kapital, Management, Konkurrenz, Markt.
- zusammenfassung: 1 kurzer Satz auf Deutsch, was passiert ist.
- wirkung: 1 bis 2 kurze Sätze auf Deutsch, wie sich das auf den Kurs auswirken kann und warum. Bleib vorsichtig,
  nenne Unsicherheit. Keine Kauf- oder Verkaufsempfehlung.
- Bei relevant=false reichen leere Texte für zusammenfassung und wirkung.
- betroffen: IDs aus der Knotenliste, die die Meldung betrifft (Produkte, Firmen, Themen). Nur IDs aus der Liste.
- sicherheit: 0 bis 1, wie sicher du dir bei der Einschätzung bist.
- erwartung_min / erwartung_max: grobe Spanne in Prozent, wie sich der Kurs wegen dieser Meldung im genannten
  Zeitraum bewegen könnte (z. B. -3 und -1). Berücksichtige, wie stark die Aktie üblicherweise schwankt und ob
  die Nachricht schon bekannt oder eingepreist ist. Bei unwichtigen Meldungen 0 und 0.
  Wenn Erfahrungswerte mitgeliefert werden, richte die Spanne daran aus: so hat der Kurs bei ähnlichen
  Meldungen bisher tatsächlich reagiert.
- Sei kalibriert: die meisten Meldungen haben wichtigkeit 1 bis 2."""

SCHEMA = {
    "type": "object",
    "properties": {
        "meldungen": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "relevant": {"type": "boolean"},
                    "titel_de": {"type": "string"},
                    "stimmung": {"type": "integer"},
                    "wichtigkeit": {"type": "integer"},
                    "zeitraum": {"type": "string", "enum": ["kurzfristig", "mittelfristig", "langfristig"]},
                    "kategorie": {"type": "string"},
                    "zusammenfassung": {"type": "string"},
                    "wirkung": {"type": "string"},
                    "betroffen": {"type": "array", "items": {"type": "string"}},
                    "sicherheit": {"type": "number"},
                    "erwartung_min": {"type": "number"},
                    "erwartung_max": {"type": "number"},
                },
                "required": ["id", "relevant", "titel_de", "stimmung", "wichtigkeit", "zeitraum", "kategorie",
                             "zusammenfassung", "wirkung", "betroffen", "sicherheit", "erwartung_min", "erwartung_max"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["meldungen"],
    "additionalProperties": False,
}


# Preise in US-Dollar pro 1 Mio. Tokens (Eingabe, Ausgabe); unbekannte Modelle vorsichtig teuer rechnen
PREISE = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}

# Tagesbudget: run.py setzt limit und bisherige Ausgaben, _call zählt mit und stoppt bei Erreichen
BUDGET = {"limit": None, "heute": 0.0, "aufrufe": 0, "pause_bis": None, "gestoppt": False}


def cost(model: str, usage) -> float:
    pin, pout = PREISE.get(model, (5.0, 25.0))
    return (getattr(usage, "input_tokens", 0) * pin + getattr(usage, "output_tokens", 0) * pout) / 1e6


def budget_ok() -> bool:
    from datetime import datetime, timezone
    if BUDGET["pause_bis"] and datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") < BUDGET["pause_bis"]:
        return False
    return BUDGET["limit"] is None or BUDGET["heute"] < BUDGET["limit"]


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def _client():
    import anthropic
    return anthropic.Anthropic()


def _call(model: str, system: str, user: str, schema: dict, effort: str = "low") -> dict | None:
    import anthropic
    if not budget_ok():
        if not BUDGET["gestoppt"]:
            print("  ! KI-Tagesbudget erreicht oder pausiert, nutze Regel-Schätzung")
            BUDGET["gestoppt"] = True
        return None
    client = _client()
    kwargs = dict(
        model=model,
        max_tokens=4000,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    if model.startswith("claude-haiku-5") and effort in ("low", "medium", "high"):
        # Für kurze Einordnungen reicht es ohne Nachdenk-Schritt: spart die meisten Tokens.
        kwargs["thinking"] = {"type": "disabled"}
    try:
        if model in _FALLBACK_MODELS:
            resp = client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        else:
            resp = client.messages.create(**kwargs)
    except anthropic.RateLimitError:
        print("  ! KI: Rate-Limit erreicht, nutze Regel-Schätzung")
        return None
    except anthropic.APIStatusError as e:
        print(f"  ! KI-Fehler {e.status_code}: {e.message}")
        if "credit balance" in str(e.message).lower():
            # Guthaben leer: 6 Stunden keine Anfragen mehr, statt bei jedem Lauf erneut zu scheitern
            from datetime import datetime, timedelta, timezone
            BUDGET["pause_bis"] = (datetime.now(timezone.utc) + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
            BUDGET["grund"] = "Guthaben leer"
        return None
    except anthropic.APIConnectionError as e:
        print(f"  ! KI nicht erreichbar: {e}")
        return None
    BUDGET["heute"] += cost(model, resp.usage)
    BUDGET["aufrufe"] += 1
    if resp.stop_reason in ("refusal", "max_tokens"):
        print(f"  ! KI-Antwort unvollständig ({resp.stop_reason})")
        return None
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        print("  ! KI-Antwort war kein gültiges JSON")
        return None


def _profile(stock: dict, links: list[dict], nodes: dict) -> str:
    lines = [f"Aktie: {stock['name']} ({stock['ticker']})", "Zusammenhänge (Knoten-ID: Name, Art, Gewicht):"]
    for l in links:
        n = nodes.get(l["ziel"]) or {"name": l["ziel"] + " (Aktie)"}
        extra = f" - {l['text']}" if l.get("text") else ""
        lines.append(f"- {l['ziel']}: {n.get('name', l['ziel'])}, {l['typ']}, {l.get('gewicht', 'mittel')}{extra}")
    return "\n".join(lines)


def assess(stock: dict, articles: list[dict], links: list[dict], nodes: dict, model: str,
           ki: bool = True, erfahrung: str = "", guete: dict | None = None) -> dict[str, dict]:
    """Gibt pro Artikel-ID eine Einschätzung zurück (KI oder Regel)."""
    result: dict[str, dict] = {}
    if articles and ki and available():
        payload = [{
            "id": a["id"], "titel": a["titel"], "text": (a.get("text") or "")[:300], "quelle": a["quelle"],
            "zeit": a["zeit"],
            "über": ("verbundene Firma: " + a["via_name"]) if a.get("via") else "die Aktie direkt",
        } for a in articles]
        user = _profile(stock, links, nodes) + (("\n\n" + erfahrung) if erfahrung else "") + "\n\nNeue Meldungen (JSON):\n" + json.dumps(payload, ensure_ascii=False)
        data = _call(model, SYSTEM, user, SCHEMA)
        valid_nodes = {l["ziel"] for l in links}
        for m in (data or {}).get("meldungen", []):
            result[m["id"]] = {
                "relevant": bool(m["relevant"]),
                "titel_de": m["titel_de"].strip(),
                "stimmung": max(-2, min(2, int(m["stimmung"]))),
                "wichtigkeit": max(1, min(5, int(m["wichtigkeit"]))),
                "zeitraum": m["zeitraum"],
                "kategorie": m["kategorie"][:30],
                "zusammenfassung": m["zusammenfassung"],
                "wirkung": m["wirkung"],
                "betroffen": [n for n in m["betroffen"] if n in valid_nodes],
                "sicherheit": round(max(0.0, min(1.0, float(m["sicherheit"]))), 2),
                "erwartung": sorted([round(max(-50.0, min(50.0, float(m["erwartung_min"]))), 1),
                                     round(max(-50.0, min(50.0, float(m["erwartung_max"]))), 1)]),
                "methode": "ki",
            }
    for a in articles:
        if a["id"] not in result:
            est = rules.estimate(a, guete)
            est["relevant"] = True
            est["betroffen"] = []
            result[a["id"]] = est
    return result


# ---------- Neue Aktie: Zusammenhänge per KI erzeugen ----------

RELATION_SYSTEM = """Du erstellst für eine Aktie eine Übersicht der wichtigsten Zusammenhänge für eine Grafik:
Produkte/Geschäftsbereiche, wichtige Zulieferer, Großkunden, Konkurrenten, Partner, Absatzmärkte,
Themen (Regulierung, Zinsen, Rohstoffe ...) und Schlüsselpersonen. 10 bis 18 Einträge, nur gut belegte,
aktuelle Fakten, auf Deutsch. Nutze vorhandene Knoten-IDs, wenn derselbe Knoten schon existiert
(z. B. tsmc, china, ki-boom), damit Verbindungen zwischen Aktien sichtbar werden.
gewicht: hoch = bewegt den Kurs typischerweise stark. Neue Knoten-IDs: kleinbuchstaben-mit-bindestrich.
suche: 1 bis 4 eindeutige Suchbegriffe (Deutsch/Englisch), die nicht in fremden Texten vorkommen."""

RELATION_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "suche": {"type": "array", "items": {"type": "string"}},
        "verbindungen": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "knotentyp": {"type": "string", "enum": ["produkt", "firma", "markt", "thema", "person"]},
                    "beziehung": {"type": "string", "enum": ["produkt", "zulieferer", "kunde", "konkurrent", "partner", "markt", "thema", "person"]},
                    "gewicht": {"type": "string", "enum": ["hoch", "mittel", "niedrig"]},
                    "text": {"type": "string"},
                    "info": {"type": "string"},
                    "suche": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "name", "knotentyp", "beziehung", "gewicht", "text", "info", "suche"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["name", "suche", "verbindungen"],
    "additionalProperties": False,
}


def build_relations(ticker: str, hint_name: str, existing_nodes: dict, model: str) -> dict | None:
    if not available():
        return None
    known = ", ".join(f"{k} ({v.get('name', k)})" for k, v in sorted(existing_nodes.items()))
    user = (f"Aktie: {hint_name or ticker} (Ticker {ticker}).\n"
            f"Vorhandene Knoten-IDs: {known}\n"
            "Gib den offiziellen Kurznamen, Suchbegriffe für Meldungen über die Firma und die Verbindungen zurück.")
    return _call(model, RELATION_SYSTEM, user, RELATION_SCHEMA, effort="medium")
