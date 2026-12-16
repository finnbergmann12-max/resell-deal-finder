"""HTTP-Helfer mit Browser-Header, Pausen und Wiederholungen."""
from __future__ import annotations

import random
import time

import requests

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_6) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_session = requests.Session()
_session.headers.update({
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.6",
})
_delay = 2.0
_last = 0.0


def set_delay(seconds: float) -> None:
    global _delay
    _delay = seconds


def get(url: str, *, params=None, allow_redirects=True, tries=3, timeout=25) -> requests.Response | None:
    global _last
    for attempt in range(tries):
        wait = _delay - (time.time() - _last)
        if wait > 0:
            time.sleep(wait + random.random() * 0.5)
        _last = time.time()
        try:
            r = _session.get(url, params=params, allow_redirects=allow_redirects, timeout=timeout)
        except requests.RequestException as e:
            print(f"  ! {url}: {e}")
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code in (429, 503):
            time.sleep(5 * (attempt + 1))
            continue
        return r
    return None
