"""Aktien-Radar: ein Scan-Durchlauf.

Holt neue Meldungen zu deinen Aktien und zu eng verbundenen Firmen, lässt sie
einschätzen, schickt wichtige als Push und schreibt die Daten für die App.
Aufruf: python -m aktien.run   (optional --offline für einen Test ohne Netz)
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import analyze, matching, prices, shorts, sources

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "aktien.yaml"
RELATIONS = Path(__file__).resolve().parent / "relations.yaml"
STATE = ROOT / "data" / "aktien" / "seen.json"
OUT = ROOT / "docs" / "aktien" / "data"


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def load_config():
    cfg = yaml.safe_load(CONFIG.read_text())
    rel = yaml.safe_load(RELATIONS.read_text())
    nodes, links = dict(rel.get("knoten", {})), dict(rel.get("verbindungen", {}))
    auto_path = RELATIONS.parent / "relations_auto.yaml"
    if auto_path.exists():
        auto = yaml.safe_load(auto_path.read_text()) or {}
        for k, v in (auto.get("knoten") or {}).items():
            nodes.setdefault(k, v)
        for k, v in (auto.get("verbindungen") or {}).items():
            links.setdefault(k, v)
    return cfg["watchlist"], cfg.get("einstellungen", {}), nodes, links


def app_url() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "finnbergmann12-max/resell-deal-finder")
    owner, name = repo.split("/")
    return f"https://{owner}.github.io/{name}/aktien/"


def build_graph(watchlist, nodes, links) -> dict:
    g_nodes, g_edges, used = [], [], set()
    tickers = {s["ticker"] for s in watchlist}
    for s in watchlist:
        g_nodes.append({"id": s["ticker"], "name": s["name"], "typ": "aktie"})
        for l in links.get(s["ticker"], []):
            nid = l["ziel"]
            if nid in tickers:  # Verbindung zwischen zwei Aktien der Watchlist
                g_edges.append({"von": s["ticker"], "zu": nid, "typ": l["typ"],
                                "gewicht": l.get("gewicht", "mittel"), "text": l.get("text", "")})
                continue
            if nid not in nodes:
                continue
            used.add(nid)
            g_edges.append({"von": s["ticker"], "zu": nid, "typ": l["typ"],
                            "gewicht": l.get("gewicht", "mittel"), "text": l.get("text", "")})
    for nid in sorted(used):
        n = nodes[nid]
        g_nodes.append({"id": nid, "name": n.get("name", nid), "typ": n.get("typ", "thema"), "info": n.get("info", "")})
    return {"knoten": g_nodes, "kanten": g_edges}


def _pct(a: float | None, b: float | None) -> float | None:
    return round((b / a - 1) * 100, 2) if a and b else None


def add_reaction(item: dict, quote: dict | None) -> None:
    """Misst, wie sich der Kurs nach der Meldung tatsächlich bewegt hat."""
    if not quote:
        return
    intra = quote.get("intraday") or []
    ts = int(parse_iso(item["zeit"]).timestamp())
    r = dict(item.get("reaktion") or {})
    if r.get("start") is None and intra and ts >= intra[0][0]:
        r["start"] = prices.price_before(intra, ts)
    start = r.get("start")
    if start:
        now_ts = int(now().timestamp())
        for key, delta in (("1h", 3600), ("1d", 86400)):
            if r.get(key) is None and now_ts >= ts + delta and intra:
                r[key] = _pct(start, prices.price_after(intra, ts + delta))
        r["seit"] = _pct(start, quote.get("preis"))
    if r:
        item["reaktion"] = r


def push(item: dict, stock: dict) -> None:
    from finder import notify  # gemeinsamer ntfy-Versand mit dem Deal-Finder
    arrow = {2: "▲▲", 1: "▲", 0: "●", -1: "▼", -2: "▼▼"}[item["stimmung"]]
    via = f" (über {item['via_name']})" if item.get("via") else ""
    title = f"{arrow} {stock['name']}{via}: {item['kategorie']}"
    if item.get("depot"):
        title = "💼 " + title
    msg = f"{item['zusammenfassung']}\n\nMögliche Wirkung: {item['wirkung']}"
    tags = ["chart_with_upwards_trend"] if item["stimmung"] > 0 else (["chart_with_downwards_trend"] if item["stimmung"] < 0 else ["newspaper"])
    url = app_url()
    notify.send(title=title, message=msg, click=item["link"] or url,
                actions=[{"action": "view", "label": "Im Radar öffnen", "url": url},
                         {"action": "view", "label": "Artikel", "url": item["link"] or url}],
                priority=5 if item["wichtigkeit"] >= 5 else 4, tags=tags)


def run(offline: bool = False) -> None:
    watchlist, settings, nodes, links = load_config()
    model = settings.get("ki_modell", "claude-opus-5-5")
    keep_days = int(settings.get("tage_behalten", 21))
    max_new = int(settings.get("max_neu_pro_aktie", 12))
    push_min = int(settings.get("push_ab_wichtigkeit", 4))
    # Aktien im Depot (privat als Repo-Variable FOKUS_AKTIEN, z. B. "IONQ,QBTS"): mehr Meldungen, früherer Push
    fokus = {t.strip().upper() for t in os.environ.get("FOKUS_AKTIEN", "").split(",") if t.strip()}
    push_min_fokus = int(settings.get("push_ab_wichtigkeit_depot", 3))
    cutoff = now() - timedelta(days=keep_days)
    fresh_cutoff = now() - timedelta(days=2)

    seen: dict[str, str] = load_json(STATE, {})
    first_run = not seen
    old_news: list[dict] = load_json(OUT / "news.json", {}).get("meldungen", [])
    if analyze.available():
        # Meldungen aus der Regel-Schätzung (oft englisch) noch einmal von der KI auf Deutsch einschätzen lassen
        redo = {i["key"] for i in old_news if i.get("methode") != "ki" or "titel_original" not in i}
        old_news = [i for i in old_news if i["key"] not in redo]
        seen = {k: v for k, v in seen.items() if k not in redo}
    by_ticker = {s["ticker"]: s for s in watchlist}

    print(f"Aktien-Radar: {len(watchlist)} Aktien, KI {'an (' + model + ')' if analyze.available() else 'aus (Regel-Schätzung)'}")

    # 1) Meldungen sammeln: pro Aktie direkt
    candidates: dict[str, list[dict]] = {s["ticker"]: [] for s in watchlist}
    if not offline:
        for s in watchlist:
            arts = sources.news_for_stock(s)
            hits = [a for a in arts if s["ticker"] in matching.match_stocks(a, [s])]
            print(f"  {s['name']}: {len(arts)} Meldungen, {len(hits)} passend")
            candidates[s["ticker"]].extend(hits)

        # 2) verbundene Firmen (Zulieferer, Kunden ...), die mit scan: true markiert sind
        if settings.get("verbundene_scannen", True):
            scan_nodes = {}
            for t, ls in links.items():
                if t not in by_ticker:
                    continue
                for l in ls:
                    n = nodes.get(l["ziel"])
                    if n and n.get("scan"):
                        scan_nodes.setdefault(l["ziel"], []).append(t)
            for nid, tickers in scan_nodes.items():
                node = nodes[nid]
                arts = [a for a in sources.news_for_node(node)
                        if matching.mentions(f"{a['titel']} {a['text']}", matching.node_terms(nid, node))]
                print(f"  verbunden {node['name']}: {len(arts)} Meldungen -> {', '.join(tickers)}")
                for a in arts:
                    for t in tickers:
                        if t in matching.match_stocks(a, [by_ticker[t]]):
                            continue  # kommt schon direkt
                        candidates[t].append({**a, "via": nid, "via_name": node["name"]})

    # 3) neue Meldungen filtern und einschätzen
    new_items: list[dict] = []
    for t, arts in candidates.items():
        stock = by_ticker[t]
        uniq: dict[str, dict] = {}
        for a in arts:
            key = f"{a['id']}:{t}"
            if key in seen or parse_iso(a["zeit"]) < cutoff:
                continue
            uniq.setdefault(key, a)
        limit = max_new * 2 if t.upper() in fokus else max_new
        fresh = sorted(uniq.values(), key=lambda a: a["zeit"], reverse=True)[:limit]
        if not fresh:
            continue
        stock_links = [l for l in links.get(t, []) if l["ziel"] in nodes or l["ziel"] in by_ticker]
        allowed = {l["ziel"] for l in stock_links}
        verdicts = analyze.assess(stock, fresh, stock_links, nodes, model)
        for a in fresh:
            key = f"{a['id']}:{t}"
            seen[key] = iso(now())
            v = verdicts[a["id"]]
            if not v.pop("relevant", True):
                continue
            knoten = set(v.pop("betroffen", [])) | set(matching.match_nodes(a, nodes, allowed))
            if a.get("via"):
                knoten.add(a["via"])
            titel_de = v.pop("titel_de", "") or a["titel"]
            item = {"key": key, "ticker": t, "titel": titel_de, "titel_original": a["titel"],
                    **{k: a[k] for k in ("link", "quelle", "zeit")},
                    "via": a.get("via"), "via_name": a.get("via_name"), "knoten": sorted(knoten), **v,
                    "gefunden": iso(now())}
            new_items.append(item)
        print(f"  {stock['name']}: {len(fresh)} neu eingeschätzt")

    # 4) Push für wichtige, frische Meldungen (nicht beim allerersten Lauf, sonst Flut)
    if not first_run and not offline:
        pushed: set[tuple] = set()
        for it in sorted(new_items, key=lambda i: (i["ticker"].upper() not in fokus, -i["wichtigkeit"])):
            # dieselbe Nachricht kommt oft aus mehreren Quellen: pro Aktie und Thema nur ein Push
            topic = (it["ticker"], it["kategorie"].lower(), it["stimmung"])
            if len(pushed) >= 5 or topic in pushed:
                continue
            need = push_min_fokus if it["ticker"].upper() in fokus else push_min
            if it["wichtigkeit"] >= need and parse_iso(it["zeit"]) >= fresh_cutoff:
                push({**it, "depot": it["ticker"].upper() in fokus}, by_ticker[it["ticker"]])
                pushed.add(topic)

    # 5) zusammenführen und speichern
    merged = {i["key"]: i for i in old_news if i["ticker"] in by_ticker and parse_iso(i["zeit"]) >= cutoff}
    for it in new_items:
        merged[it["key"]] = it
    news = sorted(merged.values(), key=lambda i: i["zeit"], reverse=True)
    seen = {k: v for k, v in seen.items() if parse_iso(v) >= cutoff - timedelta(days=3)}

    old_radar = load_json(OUT / "radar.json", {})
    old_by = {a["ticker"]: a for a in old_radar.get("aktien", [])}
    aktien = []
    for s in watchlist:
        q = None if offline else prices.quote(s["ticker"])
        q = q or (old_by.get(s["ticker"]) or {}).get("kurs")
        short = (old_by.get(s["ticker"]) or {}).get("leerverkauf")
        if not offline and (not short or short.get("geholt", "") < iso(now() - timedelta(hours=20))):
            fresh_short = shorts.short_interest(s["ticker"])
            if fresh_short:
                short = {**fresh_short, "geholt": iso(now())}
        aktien.append({"ticker": s["ticker"], "name": s["name"], "kurs": q, "leerverkauf": short})

    # 6) tatsächliche Kursreaktion je Meldung (vor der Meldung -> 1 Std, 1 Tag, heute)
    quotes = {a["ticker"]: a["kurs"] for a in aktien if a["kurs"]}
    for it in news:
        add_reaction(it, quotes.get(it["ticker"]))
    for a in aktien:  # Intraday-Kurse nur zum Rechnen, nicht für die App speichern
        if a["kurs"]:
            a["kurs"] = {k: v for k, v in a["kurs"].items() if k != "intraday"}

    radar = {
        "stand": iso(now()),
        "methode": "ki" if analyze.available() else "regel",
        "modell": model if analyze.available() else None,
        "aktien": aktien,
        "grafik": build_graph(watchlist, nodes, links),
    }
    save_json(OUT / "news.json", {"stand": radar["stand"], "meldungen": news})
    save_json(OUT / "radar.json", radar)
    save_json(STATE, seen)
    print(f"Fertig: {len(new_items)} neue Meldungen, {len(news)} insgesamt")


if __name__ == "__main__":
    run(offline="--offline" in sys.argv)
