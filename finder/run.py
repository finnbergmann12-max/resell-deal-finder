"""Ein Scan-Durchlauf: Deals finden, bewerten, lernen, Push senden, Daten für die App schreiben."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import cart, http, ki, learning, matching, notify, scoring
from .sources import ebay_api, mydealz

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PUBLIC = ROOT / "docs" / "data"
KEEP_HOURS = 72
VAL_CACHE_HOURS = 12
BACKTEST_DAYS = 21


def jload(p: Path, default):
    return json.loads(p.read_text()) if p.exists() else default


def jsave(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, ensure_ascii=False))


def dashboard_url() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return ""


def market_value(prod: dict, cat_cfg: dict, enrich_top: int = 12) -> dict:
    cat_id = cat_cfg.get("ebay_category", 0)
    listings, total = ebay_api.search(prod["query"], cat_id)
    kept, _ = scoring.filter_listings(listings, prod)
    for l in sorted(kept, key=lambda x: x.price)[:enrich_top]:
        try:
            ebay_api.enrich(l)
        except Exception as e:
            print(f"  ! eBay-Details {l.id}: {e}")
    val = scoring.valuate(kept, total, prod)
    val["search_url"] = ebay_api.human_search_url(prod["query"], cat_id)
    return val


def ki_budget(state: dict, cfg: dict) -> dict:
    today = date.today().isoformat()
    k = state.setdefault("ki", {})
    if k.get("date") != today:
        k.update(date=today, count=0, cost_usd=0.0)
    k.setdefault("total_usd", 0.0)
    return k


def get_valuation(deal, prod: dict, cat_cfg: dict, cfg: dict, cache: dict, now: float, history: dict,
                  state: dict) -> dict:
    search_url = ebay_api.human_search_url(prod["query"], cat_cfg.get("ebay_category", 0))
    c = cache.get(prod["key"])
    if ebay_api.enabled():
        if c and c["val"].get("source") != "ki" and now - c["ts"] < VAL_CACHE_HOURS * 3600:
            return c["val"]
        val = market_value(prod, cat_cfg)
    else:
        kcfg = cfg.get("ki", {})
        if c and c["val"].get("source") == "ki" and now - c["ts"] < kcfg.get("cache_tage", 7) * 86400:
            return c["val"]
        if not (kcfg.get("aktiv", True) and ki.available()):
            return {"n": 0, "median": None, "confidence": 0.0, "search_url": search_url,
                    "note": "Noch kein Marktwert: eBay-Zugang fehlt und die KI-Schätzung ist aus."}
        budget = ki_budget(state, cfg)
        if budget["count"] >= kcfg.get("max_produkte_pro_tag", 15) or budget["cost_usd"] >= kcfg.get("max_usd_pro_tag", 0.30):
            return {"n": 0, "median": None, "confidence": 0.0, "search_url": search_url,
                    "note": "Tageslimit der KI-Schätzung erreicht, wird morgen bewertet."}
        est, cost = ki.estimate(deal.title, cat_cfg["label"], deal.price, deal.list_price,
                                kcfg.get("modell", "claude-haiku-5-5"), kcfg.get("max_suchen", 2))
        budget["count"] += 1
        budget["cost_usd"] = round(budget["cost_usd"] + cost, 4)
        budget["total_usd"] = round(budget["total_usd"] + cost, 4)
        if est is None:
            return {"n": 0, "median": None, "confidence": 0.0, "search_url": search_url,
                    "note": "KI-Schätzung fehlgeschlagen, nächster Versuch beim nächsten Scan."}
        val = ki.to_valuation(est, search_url)
        print(f"  KI: {prod['key']} → {val.get('median')} € (Sicherheit {val.get('confidence')}, {cost * 100:.2f} ct)")
    # Trend: heutiger Wert gegen den Wert vor ca. 3 Wochen aus dem eigenen Verlauf
    h = history.get(prod["key"], [])
    if val.get("median") and h:
        ref_day = (date.today() - timedelta(days=21)).isoformat()
        older = [x for x in h if x[0] <= ref_day]
        if older:
            val["trend"] = round(val["median"] / older[-1][1] - 1, 3)
    cache[prod["key"]] = {"ts": now, "val": val}
    return val


def evaluate(deal, cat: str, cfg: dict, model: dict, cache: dict, now: float, history: dict, state: dict) -> dict | None:
    cat_cfg = cfg["categories"][cat]
    prod = matching.product(deal.title, cat)
    val = get_valuation(deal, prod, cat_cfg, cfg, cache, now, history, state)
    out = {
        "id": deal.id, "title": deal.title, "category": cat, "category_label": cat_cfg["label"],
        "merchant": deal.merchant, "price": deal.price, "list_price": deal.list_price,
        "deal_url": deal.deal_url, "shop_url": deal.shop_url, "image": deal.image,
        "temperature": deal.temperature, "published": deal.published, "product": prod, "valuation": val,
        "seen_at": int(now),
    }
    if not val.get("median"):
        out["status"] = "kein_marktwert"
        return out

    pf = learning.price_factor(model, cat)
    df = learning.days_factor(model, cat)
    resale = round(val["median"] * pf, 2)
    days = round(val["days_to_sell"] * df, 1)
    out["resale"] = resale
    out["resale_range"] = [round(val["p25"] * pf, 2), round(val["p75"] * pf, 2)]
    out["days_to_sell"] = days
    out["calibration"] = {"price_factor": round(pf, 3), "days_factor": round(df, 3)}

    channels = {}
    for name, ch in cfg["channels"].items():
        only = ch.get("only_categories")
        if only and cat not in only:
            continue
        channels[name] = {"label": ch["label"], **scoring.profit(deal.price, resale, ch, cfg["kleinunternehmer"])}
    best = max(channels, key=lambda k: channels[k]["profit"])
    out["channels"] = channels
    out["best_channel"] = best
    bp = channels[best]
    val_for_risk = {**val, "days_to_sell": days, "median": resale}
    r = scoring.risk(val_for_risk, deal.price, bp["profit"], cat_cfg.get("volatility_prior", 0.3),
                     learning.merchant_cancel_rate(model, deal.merchant), deal.list_price)
    if val.get("source") == "ki":
        # Ohne harte Verkaufsdaten bleibt ein Rest-Risiko: KI-Werte vor dem Kauf kurz gegenprüfen
        r["score"] = min(100, r["score"] + 10)
        r["label"] = "niedrig" if r["score"] < 35 else ("mittel" if r["score"] < 60 else "hoch")
        r["reasons"].append("Marktwert ist eine KI-Schätzung, kurz die eBay-Verkäufe prüfen")
    out["risk"] = r
    x = learning.features(bp["roi_pct"], r["score"], val["confidence"], days)
    p_learned = learning.success_probability(model, x)
    p = p_learned if p_learned is not None else max(0.05, 1 - r["score"] / 100 * 0.7)
    out["success_p"] = round(p, 2)
    out["success_source"] = "gelernt" if p_learned is not None else "Schätzung aus Risiko"
    out["expected_profit"] = round(bp["profit"] * p * (1 - r["storno_p"]), 2)
    a = cfg["alert"]
    out["qualifies"] = bool(bp["profit"] >= a["min_profit_eur"] and bp["roi_pct"] >= a["min_roi_pct"]
                            and r["score"] <= a["max_risk"] and val["confidence"] >= a["min_confidence"])
    out["status"] = "ok"
    return out


def backtest(predictions: list, cfg: dict, model: dict, now: float, limit: int = 3) -> None:
    """Prognosen von vor 21 Tagen gegen den heutigen Markt prüfen."""
    due = [p for p in predictions if not p.get("checked") and now - p["at"] > BACKTEST_DAYS * 86400][:limit]
    for p in due:
        cat_cfg = cfg["categories"].get(p["category"], {})
        if not ebay_api.enabled():
            return
        val = market_value(p["product"], cat_cfg)
        p["checked"] = True
        if val.get("median") and val["n"] >= 3 and val.get("sold_total", 0) > 0:
            learning.add_price_obs(model, p["category"], p["raw_median"], val["median"], learning.W_AUTO)
            model["stats"]["auto_checks"] += 1
            p["actual"] = val["median"]
            print(f"  Selbstkontrolle {p['product']['key']}: Prognose {p['raw_median']} €, heute {val['median']} €")


def push(d: dict, link: dict, dash: str) -> None:
    bp = d["channels"][d["best_channel"]]
    title = f"{d['category_label']}: +{bp['profit']:.0f} € ({bp['roi_pct']:.0f} %) · Risiko {d['risk']['label']}"
    v = d["valuation"]
    src = " (KI-Schätzung)" if v.get("source") == "ki" else f" ({v.get('sold_total', 0)} eBay-Verkäufe)"
    msg = (f"{d['title'][:90]}\n{d['price']:.2f} € bei {d['merchant'] or 'Shop'} → Marktwert {d['resale']:.0f} €{src}"
           f"\nVerkauf über {bp['label']}, ~{d['days_to_sell']:.0f} Tage")
    actions = [{"action": "view", "label": "Warenkorb" if link["type"] == "cart" else "Zum Shop", "url": link["url"]}]
    if dash:
        actions.append({"action": "view", "label": "Details", "url": f"{dash}#deal-{d['id']}"})
    actions.append({"action": "view", "label": "eBay-Verkäufe", "url": d["valuation"].get("search_url") or d["deal_url"]})
    notify.send(title, msg, link["url"], actions, priority=5 if d["risk"]["score"] < 35 else 4, tags=["moneybag"])


def main() -> int:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    http.set_delay(cfg["http"]["delay_seconds"])
    now = time.time()
    model = learning.load(DATA / "model.json")
    cache = jload(DATA / "valcache.json", {})
    state = jload(DATA / "state.json", {"alerted": {}, "runs": 0})
    predictions = jload(DATA / "predictions.json", [])
    history = jload(DATA / "history.json", {})
    previous = {d["id"]: d for d in jload(PUBLIC / "deals.json", {}).get("deals", [])}
    dash = dashboard_url()

    print("1) Deals sammeln")
    raw = {}
    for cat, c in cfg["categories"].items():
        for g in c.get("mydealz_groups", []):
            for d in mydealz.fetch_group(g):
                raw.setdefault(d.id, d)
    cutoff = now - KEEP_HOURS * 3600
    cands = []
    for d in raw.values():
        if d.expired or d.price is None or (d.published and d.published < cutoff):
            continue
        cat = matching.classify(d.title, cfg["categories"])
        if not cat or d.price < cfg["categories"][cat].get("min_price_eur", 0):
            continue
        cands.append((d, cat))
    cands.sort(key=lambda x: -x[0].published)
    # Kategorien abwechselnd, damit das KI-Tageslimit nicht nur bei einer Kategorie landet
    by_cat: dict[str, list] = {}
    for c in cands:
        by_cat.setdefault(c[1], []).append(c)
    mixed = []
    while any(by_cat.values()):
        for lst in by_cat.values():
            if lst:
                mixed.append(lst.pop(0))
    cands = mixed[: cfg["http"]["max_deals_per_run"]]
    print(f"   {len(raw)} Deals gefunden, {len(cands)} passen in deine Kategorien")

    print("2) Marktwerte von eBay und Bewertung")
    results = {}
    for d, cat in cands:
        try:
            r = evaluate(d, cat, cfg, model, cache, now, history, state)
        except Exception as e:  # ein kaputter Deal soll den Scan nicht stoppen
            print(f"  ! {d.title[:60]}: {e}")
            continue
        if r:
            results[d.id] = r
            v = r["valuation"]
            tag = f"+{r['channels'][r['best_channel']]['profit']:.0f} €, Risiko {r['risk']['score']}" if r["status"] == "ok" else "kein Marktwert"
            print(f"  {d.price:>7.2f} € | {tag:<22} | n={v.get('n', 0):>3} | {d.title[:60]}")

    print("3) Shop-Links auflösen und Push senden")
    for r in sorted(results.values(), key=lambda x: -x.get("expected_profit", -999)):
        if r["status"] != "ok" or r["channels"][r["best_channel"]]["profit"] <= 0:
            continue
        old = previous.get(r["id"], {})
        r["shop_url_resolved"] = old.get("shop_url_resolved") or mydealz.resolve_shop_url(r["shop_url"])
        r["checkout"] = cart.checkout_link(r["shop_url_resolved"])
        if r["qualifies"] and r["id"] not in state["alerted"]:
            push(r, r["checkout"], dash)
            state["alerted"][r["id"]] = int(now)
            predictions.append({"id": r["id"], "category": r["category"], "product": r["product"],
                                "raw_median": r["valuation"]["median"], "at": now})
        r["alerted"] = r["id"] in state["alerted"]

    print("4) Lernen: Selbstkontrolle alter Prognosen")
    backtest(predictions, cfg, model, now)

    # Preisverlauf je Produkt für Trend-Grafik in der App
    today = date.today().isoformat()
    for r in results.values():
        v = r["valuation"]
        if v.get("median"):
            h = history.setdefault(r["product"]["key"], [])
            if not h or h[-1][0] != today:
                h.append([today, v["median"], v["n"]])
            else:
                h[-1] = [today, v["median"], v["n"]]
            history[r["product"]["key"]] = h[-90:]
            r["history"] = history[r["product"]["key"]]

    # Ältere, noch frische Deals behalten, damit die App nicht nach jedem Scan leer wirkt
    merged = dict(results)
    for pid, d in previous.items():
        if pid not in merged and d.get("seen_at", 0) > cutoff:
            merged[pid] = {**d, "stale": True}
    deals = sorted(merged.values(), key=lambda x: (x.get("status") != "ok", -x.get("expected_profit", -999)))

    state["runs"] += 1
    state["alerted"] = {k: v for k, v in state["alerted"].items() if v > now - 30 * 86400}
    state["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cache = {k: v for k, v in cache.items() if now - v["ts"] < 8 * 86400}
    predictions = [p for p in predictions if now - p["at"] < 120 * 86400]

    jsave(PUBLIC / "deals.json", {"updated": state["last_run"], "runs": state["runs"], "deals": deals,
                                   "learning": learning.summary(model), "ki": state.get("ki", {}),
                                   "settings": {"alert": cfg["alert"], "kleinunternehmer": cfg["kleinunternehmer"],
                                                "categories": {k: v["label"] for k, v in cfg["categories"].items()}}})
    jsave(DATA / "state.json", state)
    jsave(DATA / "valcache.json", cache)
    jsave(DATA / "predictions.json", predictions)
    jsave(DATA / "history.json", history)
    learning.save(model, DATA / "model.json")
    ok = sum(1 for d in deals if d.get("status") == "ok")
    print(f"Fertig: {len(deals)} Deals in der App, {ok} mit Marktwert, {sum(1 for d in deals if d.get('qualifies'))} lohnen sich.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
