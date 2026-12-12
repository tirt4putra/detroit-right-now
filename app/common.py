"""Shared helpers: paths, env, Claude JSON calls, geocoding, opening hours."""

from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import find_dotenv, load_dotenv

load_dotenv(find_dotenv())

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TZ = ZoneInfo("America/Detroit")
MODEL = "claude-sonnet-5-5"
DOWNTOWN = (42.3316, -83.0466)  # Campus Martius
USER_AGENT = "detroit-right-now/0.1 (hackathon project)"

# Chip id -> label. Every place carries one of these in properties.category.
CATEGORIES = {
    "restroom": "Restrooms",
    "water": "Drinking water",
    "period": "Free period products",
    "ev": "EV charging",
    "warm": "Warming & shelter",
    "library": "Libraries & rec centers",
    "events": "Seasonal & events",
}


def now() -> datetime:
    return datetime.now(TZ)


def read_json(name: str, default):
    path = DATA / name
    if not path.exists():
        return default
    return json.loads(path.read_text())


def write_json(name: str, obj) -> Path:
    DATA.mkdir(exist_ok=True)
    path = DATA / name
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False))
    return path


def miles(a_lat, a_lon, b_lat, b_lon) -> float:
    r = 3958.8
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


# --------------------------------------------------------------------------- Claude


def claude_json(system: str, prompt: str, schema: dict, *, max_tokens: int = 8000) -> dict:
    """Force Claude to answer by calling one tool whose input matches `schema`."""
    from anthropic import Anthropic

    client = Anthropic()
    resp = client.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        system=system + "\n\nAlways answer by calling the `save` tool exactly once. Do not reply in plain text.",
        tools=[{"name": "save", "description": "Save the structured result.", "input_schema": schema}],
        # This model rejects forced tool_choice ("tool"/"any"), so ask for it in the system prompt instead.
        tool_choice={"type": "auto"},
        messages=[{"role": "user", "content": prompt}],
    )
    if resp.stop_reason != "tool_use":
        print(f"  claude_json: stop_reason={resp.stop_reason}, output_tokens={resp.usage.output_tokens}")
    for block in resp.content:
        if block.type == "tool_use":
            return block.input
    raise RuntimeError("Claude returned no structured result")


# --------------------------------------------------------------------------- geocoding

_GEOCODE_CACHE = DATA / "geocode_cache.json"


def geocode(query: str) -> tuple[float, float] | None:
    """Nominatim, cached on disk, max 1 request/second (their usage policy)."""
    if not query:
        return None
    cache = json.loads(_GEOCODE_CACHE.read_text()) if _GEOCODE_CACHE.exists() else {}
    if query in cache:
        return tuple(cache[query]) if cache[query] else None
    q = query if "detroit" in query.lower() else f"{query}, Detroit, MI"
    time.sleep(1.1)
    try:
        r = httpx.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "json", "limit": 1, "countrycodes": "us",
                    "viewbox": "-83.29,42.46,-82.90,42.25", "bounded": 0},
            headers={"User-Agent": USER_AGENT},
            timeout=20,
        )
        hits = r.json()
        result = (float(hits[0]["lat"]), float(hits[0]["lon"])) if hits else None
    except Exception:
        result = None
    cache[query] = result
    DATA.mkdir(exist_ok=True)
    _GEOCODE_CACHE.write_text(json.dumps(cache, indent=1))
    return result


# --------------------------------------------------------------------------- opening hours
# Normalized hours: {"always": true} or {"mo": [["09:00","17:00"]], "tu": [...], ...}
# A missing day means closed. None means unknown (never shown as open).

DAYS = ["mo", "tu", "we", "th", "fr", "sa", "su"]


def parse_osm_hours(text: str | None) -> dict | None:
    """Handles the common OSM forms: '24/7', 'Mo-Fr 09:00-17:00; Sa 10:00-14:00'."""
    if not text:
        return None
    text = text.strip()
    if text == "24/7":
        return {"always": True}
    out: dict = {}
    for rule in text.split(";"):
        rule = rule.strip()
        m = re.fullmatch(r"([A-Za-z,\- ]+?)\s+((?:\d{1,2}:\d{2}-\d{1,2}:\d{2},?\s*)+)", rule)
        if not m:
            if re.fullmatch(r"(?:\d{1,2}:\d{2}-\d{1,2}:\d{2},?\s*)+", rule):  # times, every day
                m_days, m_times = "Mo-Su", rule
            else:
                return None  # holidays, "off", sunrise etc.: give up rather than guess
        else:
            m_days, m_times = m.group(1), m.group(2)
        days: list[str] = []
        for part in m_days.replace(" ", "").split(","):
            if "-" in part:
                a, b = (p[:2].lower() for p in part.split("-"))
                if a not in DAYS or b not in DAYS:
                    return None
                i, j = DAYS.index(a), DAYS.index(b)
                days += DAYS[i : j + 1] if i <= j else DAYS[i:] + DAYS[: j + 1]
            elif part[:2].lower() in DAYS:
                days.append(part[:2].lower())
            else:
                return None
        spans = [s.strip().split("-") for s in m_times.split(",") if s.strip()]
        for d in days:
            out.setdefault(d, []).extend([[a.zfill(5), b.zfill(5)] for a, b in spans])
    return out or None


def open_status(hours: dict | None, at: datetime | None = None) -> str:
    """'open' | 'closed' | 'unknown'. Handles spans that run past midnight."""
    if not hours:
        return "unknown"
    if hours.get("always"):
        return "open"
    at = at or now()
    hm = at.strftime("%H:%M")
    today = DAYS[at.weekday()]
    yesterday = DAYS[(at.weekday() - 1) % 7]
    for a, b in hours.get(today, []):
        if a <= b and a <= hm < b:
            return "open"
        if a > b and hm >= a:  # e.g. 19:00-07:00 started today
            return "open"
    for a, b in hours.get(yesterday, []):
        if a > b and hm < b:  # overnight span from yesterday
            return "open"
    return "closed"


def is_stale(last_verified: str | None, days: int = 7) -> bool:
    if not last_verified:
        return False  # base open data: no freshness claim
    try:
        then = datetime.fromisoformat(last_verified)
    except ValueError:
        return True
    if then.tzinfo is None:
        then = then.replace(tzinfo=TZ)
    return (now() - then).days >= days
