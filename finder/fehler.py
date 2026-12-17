"""Preisfehler-Wächter: prüft alle paar Minuten die mydealz-Feeds und schlägt sofort Alarm.

Ohne KI und ohne eBay-Abfrage, damit er schnell und kostenlos bleibt. Ein Deal gilt als möglicher
Preisfehler, wenn mindestens eins zutrifft:
- im Titel steht "Preisfehler" (oder ähnlich),
- der Preis liegt mindestens `min_rabatt_pct` unter dem genannten Vergleichspreis ("statt", "UVP", "PVG"),
- der Preis liegt mindestens `min_rabatt_pct` unter einem Marktwert, den der Deal-Finder schon kennt.

Läuft als eine lange Schleife (Workflow preisfehler.yml) und startet sich danach selbst neu.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import yaml

from . import cart, http, matching, notify
from .sources import mydealz

ROOT = Path(__file__).resolve().parent.parent
FEHLER_WORT = re.compile(r"preis\s?fehler|pricing error|price error|fehlerpreis", re.I)


def known_values() -> dict[str, float]:
    """Bekannte Marktwerte aus dem letzten Scan (eBay oder KI), je Produktschlüssel."""
    out = {}
    try:
        cache = json.loads((ROOT / "data" / "valcache.json").read_text())
    except (OSError, ValueError):
        return out
    for key, c in cache.items():
        v = c.get("val", {})
        if v.get("median") and v.get("confidence", 0) >= 0.3:
            out[key] = float(v["median"])
    return out


def check(deal, cat: str, cfg: dict, values: dict) -> dict | None:
    if deal.price is None or deal.expired:
        return None
    min_pct = cfg.get("min_rabatt_pct", 40)
    reasons = []
    if FEHLER_WORT.search(deal.title):
        reasons.append("als Preisfehler gemeldet")
    best_ref, rabatt = None, 0.0
    if deal.list_price and deal.list_price > deal.price:
        r = 1 - deal.price / deal.list_price
        if r * 100 >= min_pct:
            reasons.append(f"{r * 100:.0f} % unter Vergleichspreis {deal.list_price:.2f} €")
        best_ref, rabatt = deal.list_price, r
    prod = matching.product(deal.title, cat)
    mw = values.get(prod["key"])
    if mw and mw > deal.price:
        r = 1 - deal.price / mw
        if r * 100 >= min_pct:
            reasons.append(f"{r * 100:.0f} % unter Marktwert {mw:.0f} €")
        if r > rabatt:
            best_ref, rabatt = mw, r
    if not reasons:
        return None
    return {"reasons": reasons, "ref": best_ref, "rabatt": rabatt, "product": prod}


def alarm(deal, cat_label: str, hit: dict, dash: str) -> None:
    shop = mydealz.resolve_shop_url(deal.shop_url)
    link = cart.checkout_link(shop)
    title = f"⚡ Preisfehler? {cat_label}: {deal.price:.2f} €"
    if hit["ref"]:
        title += f" statt {hit['ref']:.0f} € (-{hit['rabatt'] * 100:.0f} %)"
    msg = (f"{deal.title[:110]}\nbei {deal.merchant or 'Shop'} · " + ", ".join(hit["reasons"])
           + "\nSchnell sein. Shops stornieren Preisfehler oft, Kauf auf eigenes Risiko.")
    actions = [{"action": "view", "label": "Warenkorb" if link["type"] == "cart" else "Zum Shop", "url": link["url"]},
               {"action": "view", "label": "mydealz", "url": deal.deal_url}]
    if dash:
        actions.append({"action": "view", "label": "App", "url": dash})
    notify.send(title, msg, link["url"], actions, priority=5, tags=["rotating_light", "moneybag"])


def main(minutes: float, interval: float) -> int:
    cfg_all = yaml.safe_load((ROOT / "config.yaml").read_text())
    cfg = cfg_all.get("preisfehler", {})
    if not cfg.get("aktiv", True):
        print("Preisfehler-Wächter ist in config.yaml ausgeschaltet")
        return 0
    http.set_delay(1.0)
    cats = cfg_all["categories"]
    groups = sorted({g for c in cats.values() for g in c.get("mydealz_groups", [])} | set(cfg.get("extra_gruppen", [])))
    max_age = cfg.get("max_alter_minuten", 30) * 60
    from .run import dashboard_url
    dash = dashboard_url()
    seen: set[str] = set()
    end = time.time() + minutes * 60
    rnd = 0
    while True:
        rnd += 1
        values = known_values()
        now = time.time()
        found = 0
        for g in groups:
            for d in mydealz.fetch_group(g):
                if d.id in seen:
                    continue
                seen.add(d.id)
                # Nur frische Deals: alte Preisfehler sind meist schon weg oder storniert
                if d.published and now - d.published > max_age:
                    continue
                cat = matching.classify(d.title, cats)
                if not cat:
                    continue
                hit = check(d, cat, cfg, values)
                if hit:
                    found += 1
                    print(f"  ALARM {d.price} € | {d.title[:70]} | {hit['reasons']}")
                    alarm(d, cats[cat]["label"], hit, dash)
        print(f"Runde {rnd}: {len(seen)} Deals bekannt, {found} Alarme")
        if time.time() + interval > end:
            return 0
        time.sleep(interval)


if __name__ == "__main__":
    mins = float(sys.argv[1]) if len(sys.argv) > 1 else 0
    sys.exit(main(mins, float(sys.argv[2]) if len(sys.argv) > 2 else 300))
