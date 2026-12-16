"""Lernlogik: wird mit jedem Scan und jedem deiner Käufe/Verkäufe genauer.

Drei Lernschleifen, alle nachvollziehbar statt Blackbox:
1. Selbstkontrolle: Jede Prognose wird nach 21 Tagen mit dem dann echten eBay-Marktpreis verglichen.
   Liegt das Modell z. B. bei Pokémon systematisch 8 % zu hoch, korrigiert es künftige Werte.
2. Deine Ergebnisse: Was du wirklich erzielt hast (Preis, Dauer, Stornos) zählt stärker als Marktdaten.
3. Erfolgsmodell: Ab 10 abgeschlossenen Deals lernt eine logistische Regression, welche Kombination aus
   Rendite, Risiko, Datenlage und Verkaufsdauer bei dir tatsächlich Gewinn bringt.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

PRIOR = 5.0          # Wie viele "Beobachtungen" der Startwert 1.0 wert ist (Bayes-Glättung)
W_USER = 1.0         # Gewicht eines echten Verkaufs von dir
W_AUTO = 0.3         # Gewicht einer automatischen Selbstkontrolle
FEATURES = ["bias", "roi", "risk", "confidence", "log_days"]


def load(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text())
    return {"calibration": {}, "merchants": {}, "logit": {"w": [0.0] * len(FEATURES), "n": 0},
            "stats": {"auto_checks": 0, "user_outcomes": 0, "abs_err": []}}


def save(model: dict, path: Path) -> None:
    model["stats"]["abs_err"] = model["stats"]["abs_err"][-200:]
    path.write_text(json.dumps(model, indent=1, ensure_ascii=False))


def _cal(model: dict, cat: str) -> dict:
    return model["calibration"].setdefault(cat, {"price_sum": 0.0, "price_w": 0.0, "days_sum": 0.0, "days_w": 0.0})


def price_factor(model: dict, cat: str) -> float:
    c = _cal(model, cat)
    return (PRIOR + c["price_sum"]) / (PRIOR + c["price_w"])


def days_factor(model: dict, cat: str) -> float:
    c = _cal(model, cat)
    return (PRIOR + c["days_sum"]) / (PRIOR + c["days_w"])


def add_price_obs(model: dict, cat: str, predicted: float, actual: float, weight: float) -> None:
    if not predicted or not actual:
        return
    ratio = max(0.4, min(2.0, actual / predicted))
    c = _cal(model, cat)
    c["price_sum"] += ratio * weight
    c["price_w"] += weight
    model["stats"]["abs_err"].append(round(abs(actual - predicted) / predicted, 4))


def add_days_obs(model: dict, cat: str, predicted: float, actual: float) -> None:
    if not predicted or actual is None:
        return
    ratio = max(0.2, min(5.0, max(actual, 1) / max(predicted, 1)))
    c = _cal(model, cat)
    c["days_sum"] += ratio * W_USER
    c["days_w"] += W_USER


def merchant_cancel_rate(model: dict, merchant: str) -> float:
    m = model["merchants"].get(merchant.lower().strip())
    if not m:
        return 0.0
    # Beta(1, 6)-Prior: ohne Daten ca. 14 %, wird aber erst mit eigenen Daten angezeigt
    return (m["cancelled"] + 1) / (m["orders"] + 7) if m["orders"] else 0.0


def add_order(model: dict, merchant: str, cancelled: bool) -> None:
    m = model["merchants"].setdefault(merchant.lower().strip(), {"orders": 0, "cancelled": 0})
    m["orders"] += 1
    m["cancelled"] += int(cancelled)


def features(roi_pct: float, risk: float, conf: float, days: float) -> list[float]:
    return [1.0, roi_pct / 100, risk / 100, conf, math.log1p(days) / 5]


def success_probability(model: dict, x: list[float]) -> float | None:
    if model["logit"]["n"] < 10:
        return None
    z = sum(w * v for w, v in zip(model["logit"]["w"], x))
    return 1 / (1 + math.exp(-z))


def train_success(model: dict, x: list[float], success: bool, epochs: int = 20, lr: float = 0.15, l2: float = 0.01) -> None:
    w = model["logit"]["w"]
    y = 1.0 if success else 0.0
    for _ in range(epochs):
        z = sum(wi * xi for wi, xi in zip(w, x))
        p = 1 / (1 + math.exp(-z))
        for i in range(len(w)):
            w[i] -= lr * ((p - y) * x[i] + l2 * w[i])
    model["logit"]["n"] += 1


def summary(model: dict) -> dict:
    errs = model["stats"]["abs_err"]
    return {
        "auto_checks": model["stats"]["auto_checks"],
        "user_outcomes": model["stats"]["user_outcomes"],
        "mean_abs_error_pct": round(sum(errs) / len(errs) * 100, 1) if errs else None,
        "price_factors": {c: round(price_factor(model, c), 3) for c in model["calibration"]},
        "days_factors": {c: round(days_factor(model, c), 3) for c in model["calibration"]},
        "success_model_active": model["logit"]["n"] >= 10,
        "merchants": {k: {**v, "rate": round(merchant_cancel_rate(model, k), 2)} for k, v in model["merchants"].items()},
    }
