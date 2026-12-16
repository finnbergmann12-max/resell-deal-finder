"""Aktie hinzufügen oder entfernen, ausgelöst über ein GitHub-Issue aus der App.

Issue-Titel:  "[Aktie] AMD"            -> hinzufügen
              "[Aktie] ASML.AS ASML"   -> hinzufügen mit Namen
              "[Aktie entfernen] TSLA" -> entfernen
"""
from __future__ import annotations

import os
import re
import sys

import requests
import yaml

from . import analyze
from .run import CONFIG, RELATIONS

AUTO = RELATIONS.parent / "relations_auto.yaml"

HEADER = """# Aktien-Radar: deine Watchlist und Einstellungen.
# Neue Aktie: unten einen Eintrag ergänzen oder in der App auf "+ Aktie" tippen.
# ticker  = Yahoo-Finance-Kürzel (US: AAPL, Xetra: SAP.DE, RHM.DE)
# suche   = Begriffe, an denen eine Meldung der Aktie zugeordnet wird

"""


def output(msg: str) -> None:
    print(msg)
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"message={msg}\n")


def lookup(ticker: str) -> dict | None:
    try:
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
                         params={"range": "5d", "interval": "1d"},
                         headers={"User-Agent": "Mozilla/5.0 (compatible; aktien-radar/1.0)"}, timeout=20)
        meta = r.json()["chart"]["result"][0]["meta"]
        return {"name": meta.get("shortName") or meta.get("longName") or ticker}
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError):
        return None


def short_name(name: str) -> str:
    name = re.sub(r",?\s+(Inc\.?|Corp\.?|Corporation|AG|SE|N\.V\.|plc|Ltd\.?|Holdings?|Co\.?|Group|& Co\. KGaA)\b.*$", "", name, flags=re.I)
    return name.strip() or name


def save_config(cfg: dict) -> None:
    body = yaml.safe_dump({"watchlist": cfg["watchlist"]}, allow_unicode=True, sort_keys=False, default_flow_style=None)
    body += "\n" + yaml.safe_dump({"einstellungen": cfg.get("einstellungen", {})}, allow_unicode=True, sort_keys=False)
    CONFIG.write_text(HEADER + body)


def add(ticker: str, hint: str) -> str:
    cfg = yaml.safe_load(CONFIG.read_text())
    if any(s["ticker"].upper() == ticker.upper() for s in cfg["watchlist"]):
        return f"{ticker} ist schon in der Watchlist"
    info = lookup(ticker)
    if not info:
        return f"Ticker {ticker} nicht gefunden. Nutze das Yahoo-Finance-Kürzel, z. B. AAPL oder SAP.DE"
    name = hint or short_name(info["name"])
    model = (cfg.get("einstellungen") or {}).get("ki_modell", "claude-opus-5-5")

    rel = yaml.safe_load(RELATIONS.read_text())
    auto = yaml.safe_load(AUTO.read_text()) if AUTO.exists() else {}
    auto = auto or {}
    auto.setdefault("knoten", {})
    auto.setdefault("verbindungen", {})
    all_nodes = {**rel.get("knoten", {}), **auto["knoten"]}

    gen = analyze.build_relations(ticker, name, all_nodes, model)
    suche = [name]
    n_links = 0
    if gen:
        name = hint or gen["name"] or name
        suche = list(dict.fromkeys([name] + gen.get("suche", [])))[:6]
        links = []
        for v in gen["verbindungen"]:
            nid = re.sub(r"[^a-z0-9-]+", "-", v["id"].lower()).strip("-")
            if not nid:
                continue
            if nid not in all_nodes:
                auto["knoten"][nid] = {"name": v["name"], "typ": v["knotentyp"], "info": v["info"],
                                       "suche": v["suche"][:4] or [v["name"]]}
                all_nodes[nid] = auto["knoten"][nid]
            links.append({"ziel": nid, "typ": v["beziehung"], "gewicht": v["gewicht"], "text": v["text"]})
        auto["verbindungen"][ticker] = links
        n_links = len(links)
        AUTO.write_text("# Automatisch erzeugte Zusammenhänge für neue Aktien (per KI). Gern von Hand korrigieren.\n"
                        + yaml.safe_dump(auto, allow_unicode=True, sort_keys=False))

    cfg["watchlist"].append({"ticker": ticker, "name": name, "suche": suche})
    save_config(cfg)
    extra = f" mit {n_links} Zusammenhängen" if n_links else " (ohne KI-Schlüssel noch ohne Zusammenhänge)"
    return f"{name} ({ticker}) hinzugefügt{extra}"


def remove(ticker: str) -> str:
    cfg = yaml.safe_load(CONFIG.read_text())
    before = len(cfg["watchlist"])
    cfg["watchlist"] = [s for s in cfg["watchlist"] if s["ticker"].upper() != ticker.upper()]
    if len(cfg["watchlist"]) == before:
        return f"{ticker} war nicht in der Watchlist"
    save_config(cfg)
    return f"{ticker} entfernt"


def main() -> int:
    if os.environ.get("ISSUE_AUTHOR") and os.environ.get("ISSUE_AUTHOR") != os.environ.get("REPO_OWNER"):
        output("Nur der Repo-Besitzer kann die Watchlist ändern")
        return 1
    title = os.environ.get("ISSUE_TITLE", " ".join(sys.argv[1:]))
    m = re.match(r"\s*\[Aktie( entfernen)?\]\s*([A-Za-z0-9.\-^=]{1,15})\s*(.*)$", title)
    if not m:
        output("Titel nicht verstanden. Beispiel: [Aktie] AMD")
        return 1
    ticker = m.group(2).upper()
    msg = remove(ticker) if m.group(1) else add(ticker, m.group(3).strip()[:40])
    output(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
