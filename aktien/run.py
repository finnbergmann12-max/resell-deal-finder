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

import hashlib
import re

from . import analyze, lernen, matching, prices, rules, shorts, sources, termine

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "aktien.yaml"
RELATIONS = Path(__file__).resolve().parent / "relations.yaml"
STATE = ROOT / "data" / "aktien" / "seen.json"
CASES = ROOT / "data" / "aktien" / "faelle.json"     # gelernte Fälle, dauerhaft (1 Jahr)
COSTS = ROOT / "data" / "aktien" / "kosten.json"     # KI-Kosten je Tag
RULES_Q = ROOT / "data" / "aktien" / "regeln.json"   # wie gut die Stichwort-Regeln an echten Kursen trafen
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


def add_reaction(item: dict, quote: dict | None, market: dict | None = None, vergleich: str | None = None) -> None:
    """Misst, wie sich der Kurs nach der Meldung tatsächlich bewegt hat (siehe lernen.measure)."""
    lernen.measure(item, quote, market, int(now().timestamp()), vergleich)


def title_key(ticker: str, title: str) -> str:
    """Gleiche Nachricht aus mehreren Quellen erkennen: Überschrift vereinfacht vergleichen."""
    t = re.sub(r"[^a-z0-9äöüß]+", " ", title.lower()).strip()
    return f"t:{ticker}:" + hashlib.sha1(t.encode()).hexdigest()[:16]


def push(item: dict, stock: dict) -> None:
    from finder import notify  # gemeinsamer ntfy-Versand mit dem Deal-Finder
    arrow = {2: "▲▲", 1: "▲", 0: "●", -1: "▼", -2: "▼▼"}[item["stimmung"]]
    via = f" (über {item['via_name']})" if item.get("via") else ""
    title = f"{arrow} {stock['name']}{via}: {item['kategorie']}"
    if item.get("depot"):
        title = "💼 " + title
    msg = f"{item['zusammenfassung']}\n\nMögliche Wirkung: {item['wirkung']}"
    x = item.get("erfahrung")
    if x and item.get("verlaesslich") in ("gut", "mittel"):
        msg += f"\n\nErfahrung: ähnliche Meldungen bewegten den Kurs nach 1 Tag im Schnitt um {x['mittel']:+.1f} % ({x['n']} Fälle)."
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
    max_new = int(settings.get("max_neu_pro_aktie", 5))
    budget = settings.get("ki_budget_pro_tag_usd")
    market_ticker = settings.get("markt_index", "QQQ")
    push_min = int(settings.get("push_ab_wichtigkeit", 4))
    # Aktien im Depot (privat als Repo-Variable FOKUS_AKTIEN, z. B. "IONQ,QBTS"): mehr Meldungen, früherer Push
    fokus = {t.strip().upper() for t in os.environ.get("FOKUS_AKTIEN", "").split(",") if t.strip()}
    push_min_fokus = int(settings.get("push_ab_wichtigkeit_depot", 3))
    cutoff = now() - timedelta(days=keep_days)
    fresh_cutoff = now() - timedelta(days=2)

    seen: dict[str, str] = load_json(STATE, {})
    first_run = not seen
    old_news: list[dict] = load_json(OUT / "news.json", {}).get("meldungen", [])
    by_ticker = {s["ticker"]: s for s in watchlist}
    cases: dict = load_json(CASES, {})
    guete: dict = load_json(RULES_Q, {})
    memory = lernen.build_memory(cases)

    today = now().strftime("%Y-%m-%d")
    costs: dict = load_json(COSTS, {})
    day = costs.get(today) or {"usd": 0.0, "aufrufe": 0}
    analyze.BUDGET.update(limit=float(budget) if budget is not None else None, heute=day["usd"],
                          aufrufe=day["aufrufe"], pause_bis=costs.get("pause_bis"))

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
    # Depot-Aktien zuerst, damit sie KI-Budget bekommen, bevor es aufgebraucht ist
    for t, arts in sorted(candidates.items(), key=lambda kv: kv[0].upper() not in fokus):
        stock = by_ticker[t]
        uniq: dict[str, dict] = {}
        titles: set[str] = set()
        for a in sorted(arts, key=lambda a: a["zeit"]):
            key = f"{a['id']}:{t}"
            if key in seen or parse_iso(a["zeit"]) < cutoff:
                continue
            tk = title_key(t, a["titel"])
            if tk in seen or tk in titles:
                seen[key] = iso(now())  # dieselbe Nachricht von einer anderen Seite: nicht noch einmal bewerten
                continue
            titles.add(tk)
            uniq.setdefault(key, a)
        limit = max_new * 2 if t.upper() in fokus else max_new
        fresh = sorted(uniq.values(), key=lambda a: a["zeit"], reverse=True)[:limit]
        if not fresh:
            continue
        stock_links = [l for l in links.get(t, []) if l["ziel"] in nodes or l["ziel"] in by_ticker]
        allowed = {l["ziel"] for l in stock_links}
        # Nur frische Meldungen (letzte 2 Tage) gehen an die KI, ältere bekommen die kostenlose Regel-Schätzung
        recent = [a for a in fresh if parse_iso(a["zeit"]) >= fresh_cutoff]
        older = [a for a in fresh if parse_iso(a["zeit"]) < fresh_cutoff]
        verdicts = analyze.assess(stock, recent, stock_links, nodes, model, erfahrung=lernen.hint_text(memory, t), guete=guete)
        verdicts.update(analyze.assess(stock, older, stock_links, nodes, model, ki=False, guete=guete))
        for a in fresh:
            key = f"{a['id']}:{t}"
            seen[key] = iso(now())
            seen[title_key(t, a["titel"])] = iso(now())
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
            lernen.apply_experience(item, memory)
            new_items.append(item)
        print(f"  {stock['name']}: {len(fresh)} neu eingeschätzt")

    # 4) Push für wichtige, frische Meldungen (nicht beim allerersten Lauf, sonst Flut)
    if not first_run and not offline:
        pushed: set[tuple] = set()
        for it in sorted(new_items, key=lambda i: (i["ticker"].upper() not in fokus, -i["wichtigkeit"])):
            # dieselbe Nachricht kommt oft aus mehreren Quellen: pro Aktie und Thema nur ein Push
            topic = (it["ticker"], it["kategorie"].lower(), it["stimmung"])
            if len(pushed) >= 3 or topic in pushed:
                continue
            need = push_min_fokus if it["ticker"].upper() in fokus else push_min
            # Nur melden, wenn die Meldung sehr wichtig ist oder ähnliche Meldungen den Kurs nachweislich bewegt haben
            e = it.get("erwartung") or [0, 0]
            proven = it.get("verlaesslich") in ("gut", "mittel") and abs((e[0] + e[1]) / 2) >= 1.5
            if (it["wichtigkeit"] >= 5 or (it["wichtigkeit"] >= need and proven)) and parse_iso(it["zeit"]) >= fresh_cutoff:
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
        day_ago = iso(now() - timedelta(hours=20))
        if (not offline and "." not in s["ticker"] and (not short or short.get("geholt", "") < day_ago)
                and (short or {}).get("versucht", "") < day_ago):
            fresh_short = shorts.short_interest(s["ticker"])
            # bei Fehlschlag erst in 20 Stunden wieder versuchen, damit der Scan nicht jedes Mal wartet
            short = {**fresh_short, "geholt": iso(now())} if fresh_short else {**(short or {}), "versucht": iso(now())}
        term = (old_by.get(s["ticker"]) or {}).get("termine") or {}
        if not offline and term.get("geholt", "") < iso(now() - timedelta(hours=20)):
            auto = termine.next_earnings(s["ticker"])
            term = {**termine.update(term, auto, today), "geholt": iso(now())}
            if auto:
                term["auto"] = auto
        else:
            term = {**termine.update(term, None, today), "geholt": term.get("geholt", "")}
        hand = str(s.get("zahlen") or "")  # von Hand eingetragener Termin in aktien.yaml (z. B. zahlen: 2027-01-29)
        if hand and term.get("auto", "") < today:
            # nur nutzen, solange die automatische Abfrage keinen eigenen Termin geliefert hat
            term = {**termine.update(term, hand, today), "geholt": term.get("geholt", "")}
            if term.get("zahlen") == hand:
                term["geschaetzt"] = not s.get("zahlen_bestaetigt", False)
        elif term.get("zahlen") != hand:
            term.pop("geschaetzt", None)
        v = s.get("vergleich") or market_ticker
        aktien.append({"ticker": s["ticker"], "name": s["name"], "kurs": q, "leerverkauf": short, "termine": term,
                       "vergleich": ",".join(v) if isinstance(v, list) else str(v)})

    # Erinnerung einen Tag vor Quartalszahlen (einmal je Termin)
    tomorrow = (now() + timedelta(days=1)).strftime("%Y-%m-%d")
    for a in aktien:
        term = a["termine"]
        if term.get("zahlen") in (today, tomorrow) and term.get("erinnert") != term["zahlen"] and not first_run and not offline:
            from finder import notify
            wann = "heute" if term["zahlen"] == today else "morgen"
            depot = "💼 " if a["ticker"].upper() in fokus else ""
            notify.send(title=f"📅 {depot}{a['name']}: Quartalszahlen {wann}",
                        message="Rund um Quartalszahlen schwankt der Kurs oft stark. Das Radar wertet Meldungen dieser Tage beim Lernen gesondert.",
                        click=app_url(), priority=3, tags=["calendar"])
            term["erinnert"] = term["zahlen"]
    earn = {a["ticker"]: termine.all_dates(a["termine"]) for a in aktien}

    # 6) tatsächliche Kursreaktion je Meldung (15 Min, 1 Std, 1 Tag, 3 Tage; roh und ohne Marktbewegung)
    quotes = {a["ticker"]: a["kurs"] for a in aktien if a["kurs"] and a["kurs"].get("intraday") is not None}
    # Vergleich je Aktie: Branchen-ETF (z. B. QTUM für Quanten-Aktien), sonst der Marktindex
    # Korb-Mitglieder, die selbst in der Watchlist sind, nicht doppelt laden
    have = {a["ticker"]: a["kurs"] for a in aktien if a["kurs"] and a["kurs"].get("intraday") is not None}
    single: dict[str, dict | None] = {}
    def get(sym: str):
        if sym not in single:
            single[sym] = have.get(sym) or (None if offline else prices.quote(sym))
        return single[sym]
    bench = {}
    for name in {a["vergleich"] for a in aktien} | {market_ticker}:
        parts = [p.strip() for p in name.split(",") if p.strip()]
        bench[name] = get(parts[0]) if len(parts) == 1 else prices.basket([get(p) for p in parts])
    vergleich_of = {a["ticker"]: (a["vergleich"] if bench.get(a["vergleich"]) else market_ticker) for a in aktien}
    for it in news:
        v = vergleich_of.get(it["ticker"], market_ticker)
        add_reaction(it, quotes.get(it["ticker"]), bench.get(v), v)
        it["zahlen_tag"] = lernen.near_earnings(it["ticker"], it["zeit"][:10], earn) or None
        if not it["zahlen_tag"]:
            it.pop("zahlen_tag")
    for a in aktien:  # Intraday- und Rechenkurse nur zum Rechnen, nicht für die App speichern
        if a["kurs"]:
            intra = a["kurs"].get("intraday") or []
            a["kurs"] = {k: v for k, v in a["kurs"].items() if k not in ("intraday", "taeglich")}
            # letzter Handelstag in 15-Minuten-Schritten für die 1-Tages-Ansicht der App
            if intra:
                last_day = datetime.fromtimestamp(intra[-1][0], timezone.utc).date()
                a["kurs"]["heute"] = [[t, round(c, 2)] for t, c in intra
                                      if datetime.fromtimestamp(t, timezone.utc).date() == last_day]

    # 7) lernen: Fälle aktualisieren (1 Jahr behalten), Lernkurve für die App
    cases = lernen.update_cases(cases, news, earn)
    year_ago = (now() - timedelta(days=365)).strftime("%Y-%m-%d")
    cases = {k: v for k, v in cases.items() if v["datum"] >= year_ago and v["ticker"] in by_ticker}
    lern = lernen.learning_curve(cases)
    # Stichwort-Regeln an echten Kursreaktionen prüfen (für die Regel-Schätzung ohne KI)
    guete = rules.evaluate(news)
    lern["regeln"] = sorted(guete.values(), key=lambda g: -g["n"])
    lern["vergleich"] = vergleich_of

    # KI-Kosten des Tages speichern (30 Tage)
    costs[today] = {"usd": round(analyze.BUDGET["heute"], 4), "aufrufe": analyze.BUDGET["aufrufe"]}
    if analyze.BUDGET.get("pause_bis"):
        costs["pause_bis"] = analyze.BUDGET["pause_bis"]
        costs["grund"] = analyze.BUDGET.get("grund", costs.get("grund"))
    month_ago = (now() - timedelta(days=30)).strftime("%Y-%m-%d")
    costs = {k: v for k, v in costs.items() if not k[:1].isdigit() or k >= month_ago}
    tage = {k: v for k, v in costs.items() if k[:1].isdigit()}
    lern["kosten"] = {"heute_usd": costs[today]["usd"], "aufrufe_heute": costs[today]["aufrufe"],
                      "30_tage_usd": round(sum(v["usd"] for v in tage.values()), 2),
                      "budget_pro_tag_usd": float(budget) if budget is not None else None,
                      "pause_bis": costs.get("pause_bis") if costs.get("pause_bis", "") > iso(now()) else None,
                      "grund": costs.get("grund") if costs.get("pause_bis", "") > iso(now()) else None}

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
    save_json(CASES, cases)
    save_json(COSTS, costs)
    save_json(RULES_Q, guete)
    save_json(OUT / "lernen.json", {"stand": radar["stand"], **lern})
    print(f"Lernen: {lern['faelle']} ausgewertete Fälle, KI-Kosten heute {costs[today]['usd']:.3f} $ ({costs[today]['aufrufe']} Anfragen)")
    print(f"Fertig: {len(new_items)} neue Meldungen, {len(news)} insgesamt")


if __name__ == "__main__":
    run(offline="--offline" in sys.argv)
