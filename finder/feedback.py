"""Verarbeitet deine Rückmeldungen (Gekauft / Storniert / Verkauft) aus der App und lernt daraus.

Die App öffnet dafür ein vorausgefülltes GitHub-Issue. Nur Issues vom Repo-Besitzer werden verarbeitet.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import yaml

from . import learning

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PUBLIC = ROOT / "docs" / "data"


def parse_body(body: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", body, re.S) or re.search(r"(\{.*\})", body, re.S)
    if not m:
        raise ValueError("Kein JSON im Issue gefunden")
    return json.loads(m.group(1))


def apply(fb: dict, outcomes: list, model: dict, cfg: dict) -> str:
    kind = fb.get("type")
    did = str(fb.get("deal_id", ""))
    pos = next((o for o in outcomes if o["deal_id"] == did and o["status"] in ("gekauft",)), None)

    if kind == "gekauft":
        o = {k: fb.get(k) for k in ("deal_id", "title", "category", "merchant", "buy_price", "qty",
                                     "predicted_resale", "raw_median", "predicted_days", "risk", "roi_pct",
                                     "confidence", "best_channel")}
        o.update(status="gekauft", bought_at=fb.get("date") or date.today().isoformat(), qty=int(fb.get("qty") or 1))
        outcomes.append(o)
        learning.add_order(model, o.get("merchant") or "", cancelled=False)
        return f"Kauf gespeichert: {o.get('title')}"

    if not pos:
        raise ValueError(f"Kein offener Kauf mit Deal-ID {did} gefunden")

    if kind == "storniert":
        pos["status"] = "storniert"
        m = model["merchants"].setdefault((pos.get("merchant") or "").lower().strip(), {"orders": 1, "cancelled": 0})
        m["cancelled"] += 1
        return f"Storno gespeichert, Händler {pos.get('merchant')} wird künftig vorsichtiger bewertet"

    if kind == "verkauft":
        sale = float(fb["sale_price"])
        ch_name = fb.get("channel") or pos.get("best_channel") or "ebay"
        ch = cfg["channels"].get(ch_name, {})
        fees = sale * ch.get("fee_pct", 0) / 100 + ch.get("fee_fixed_eur", 0) + ch.get("packaging_eur", 0)
        profit = sale - fees - float(pos["buy_price"])
        sold_at = fb.get("date") or date.today().isoformat()
        days = (date.fromisoformat(sold_at) - date.fromisoformat(pos["bought_at"])).days
        pos.update(status="verkauft", sale_price=sale, channel=ch_name, sold_at=sold_at,
                   days=days, profit=round(profit, 2))
        cat = pos.get("category") or "lego"
        market_equiv = sale / ch.get("price_factor", 1.0)
        learning.add_price_obs(model, cat, pos.get("raw_median") or pos.get("predicted_resale"), market_equiv, learning.W_USER)
        learning.add_days_obs(model, cat, pos.get("predicted_days") or 30, days)
        x = learning.features(pos.get("roi_pct") or 0, pos.get("risk") or 50, pos.get("confidence") or 0.5,
                              pos.get("predicted_days") or 30)
        learning.train_success(model, x, success=profit > 0 and days <= 60)
        model["stats"]["user_outcomes"] += 1
        return f"Verkauf gespeichert: {profit:+.2f} € Gewinn nach {days} Tagen"

    raise ValueError(f"Unbekannter Typ: {kind}")


def main() -> int:
    author = os.environ.get("ISSUE_AUTHOR", "")
    owner = os.environ.get("REPO_OWNER", "")
    if not author or author.lower() != owner.lower():
        print(f"Ignoriert: Issue von {author}, nicht vom Besitzer {owner}")
        return 0
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    outcomes_path = DATA / "outcomes.json"
    outcomes = json.loads(outcomes_path.read_text()) if outcomes_path.exists() else []
    model = learning.load(DATA / "model.json")
    msg = apply(parse_body(os.environ.get("ISSUE_BODY", "")), outcomes, model, cfg)
    outcomes_path.write_text(json.dumps(outcomes, indent=1, ensure_ascii=False))
    (PUBLIC / "outcomes.json").write_text(json.dumps(outcomes, indent=1, ensure_ascii=False))
    learning.save(model, DATA / "model.json")
    # Lernstand in der App sofort aktualisieren
    dj = PUBLIC / "deals.json"
    if dj.exists():
        d = json.loads(dj.read_text())
        d["learning"] = learning.summary(model)
        dj.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    Path(os.environ.get("GITHUB_OUTPUT", "/dev/null")).open("a").write(f"message={msg}\n")
    print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
