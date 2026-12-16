"""Push-Nachrichten über ntfy (kostenlose App für iPhone, Android und Mac)."""
from __future__ import annotations

import os

import requests


def send(title: str, message: str, click: str, actions: list[dict], priority: int = 4, tags=None) -> bool:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("  (kein NTFY_TOPIC gesetzt, Push übersprungen)")
        return False
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    body = {"topic": topic, "title": title, "message": message, "click": click,
            "actions": actions[:3], "priority": priority, "tags": tags or []}
    try:
        r = requests.post(server, json=body, timeout=15)
        print(f"  Push gesendet: {title} (HTTP {r.status_code})")
        return r.ok
    except requests.RequestException as e:
        print(f"  ! Push fehlgeschlagen: {e}")
        return False
