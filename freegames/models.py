"""Shared data types and HTTP helpers. Standard library only."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 free-games-alerter"
)
RETRYABLE_HTTP = frozenset({429, 500, 502, 503, 504})


@dataclass
class FreeGame:
    """One free-to-keep offer found on a store."""

    store: str                      # e.g. "Epic Games Store"
    key: str                        # unique, stable id for dedupe, e.g. "epic:abc:2026-12-17"
    title: str
    url: str
    image: Optional[str] = None
    ends_at: Optional[datetime] = None   # timezone-aware, if the store tells us
    original_price: Optional[str] = None  # display string, e.g. "19,99 €"
    note: Optional[str] = None            # extra line, e.g. Steam's "Free to keep when..." text
    extra: dict = field(default_factory=dict)


def http_get(url: str, *, headers: Optional[dict] = None, timeout: int = 30, retries: int = 2) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE_HTTP or attempt == retries:
                raise
            wait = min(float(e.headers.get("Retry-After") or (1.5 * (attempt + 1))), 10.0)
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}")


def http_get_json(url: str, **kw):
    return json.loads(http_get(url, **kw))
