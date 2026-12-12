"""One query layer over base.geojson + help.json + events.json. Returns ready-to-render cards."""

from __future__ import annotations

from datetime import date

from app.common import CATEGORIES, DOWNTOWN, is_stale, miles, now, open_status, read_json

AMENITY_TO_CHIP = {"restroom": "restroom", "water": "water", "warming": "warm", "first_aid": None, "food": None}
AMENITY_LABEL = {"restroom": "portable restrooms", "water": "water", "warming": "a warming tent",
                 "first_aid": "first aid", "food": "food"}


class Store:
    """Reloads the JSON files when they change, so refresh jobs show up without a restart."""

    def __init__(self) -> None:
        self._stamp = None
        self.base: list[dict] = []
        self.help: dict = {}
        self.events: dict = {}

    def load(self) -> "Store":
        from app.common import DATA

        stamp = tuple((DATA / n).stat().st_mtime if (DATA / n).exists() else 0
                      for n in ("base.geojson", "help.json", "events.json"))
        if stamp != self._stamp:
            self.base = read_json("base.geojson", {"features": []})["features"]
            self.help = read_json("help.json", {"hotlines": [], "resources": []})
            self.events = read_json("events.json", {"events": []})
            self._stamp = stamp
        return self


store = Store()


def _event_active(e: dict, today: date) -> str:
    try:
        start = date.fromisoformat(e["start_date"])
        end = date.fromisoformat(e.get("end_date") or e["start_date"])
    except (KeyError, ValueError):
        return "unknown"
    if start <= today <= end:
        return "today"
    if today < start:
        return "upcoming"
    return "past"


def all_cards() -> list[dict]:
    s = store.load()
    cards: list[dict] = []
    for f in s.base:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        cards.append({**p, "lat": lat, "lon": lon, "status": open_status(p.get("hours")),
                      "stale": is_stale(p.get("last_verified")), "likely": False})

    for i, r in enumerate(s.help.get("resources", [])):
        cards.append({
            "id": f"help-{i}", "name": r["name"], "category": r["category"], "kind": r.get("kind", ""),
            "lat": r.get("lat"), "lon": r.get("lon"), "address": r.get("address", ""),
            "phone": r.get("phone"), "hours_text": r.get("hours_text"), "hours": r.get("hours"),
            "status": open_status(r.get("hours")), "free": r.get("free", "unknown"),
            "capacity_note": r.get("capacity_note") or ("Call first" if r["category"] == "warm" else None),
            "confidential": r.get("confidential", False), "source": "Tavily", "source_url": r.get("source_url"),
            "last_verified": r.get("last_verified"), "stale": is_stale(r.get("last_verified")), "likely": False,
        })

    today = now().date()
    for e in s.events.get("events", []):
        when = _event_active(e, today)
        if when == "past":
            continue
        date_text = e["start_date"] if e["start_date"] == e.get("end_date") else f"{e['start_date']} to {e.get('end_date')}"
        base = {"lat": e["lat"], "lon": e["lon"], "address": e.get("address") or e.get("venue"),
                "phone": None, "hours": None, "source": "Tavily", "source_url": e.get("source_url"),
                "last_verified": e.get("last_verified"), "stale": is_stale(e.get("last_verified")),
                "event_name": e["name"], "event_when": when}
        cards.append({**base, "id": e["id"], "name": e["name"], "category": "events",
                      "kind": f"{e['kind'].title()} · {e.get('venue', '')}",
                      "hours_text": f"{date_text} {e.get('time_text') or ''}".strip(),
                      "status": "today" if when == "today" else "upcoming", "free": e.get("free", "unknown"),
                      "note": e.get("price_text"), "likely": False,
                      "amenities": e.get("likely_amenities", [])})
        # Predicted temporary amenities: big events happening today only, always labeled "likely".
        if when == "today" and e.get("crowd") in ("medium", "large"):
            for a in e.get("likely_amenities", []):
                chip = AMENITY_TO_CHIP.get(a["type"])
                if not chip or a["confidence"] == "low":
                    continue
                stated = a.get("stated_in_source")
                card_name = f"{'' if stated else 'Likely '}{AMENITY_LABEL[a['type']]} at {e['name']}"
                cards.append({**base, "id": f"{e['id']}-{a['type']}", "category": chip,
                              "name": card_name[0].upper() + card_name[1:],
                              "kind": "Listed by the event" if stated else f"Predicted ({a['confidence']} confidence)",
                              "hours_text": e.get("time_text") or "During the event",
                              "status": "today", "free": "unknown" if e.get("free") != "free" else "free",
                              "note": a.get("reason"), "likely": not stated})
    return cards


def query(category: str | None = None, *, lat: float | None = None, lon: float | None = None,
          free_only: bool = False, open_now: bool = False, limit: int = 6, text: str | None = None) -> list[dict]:
    lat, lon = (lat, lon) if lat is not None and lon is not None else DOWNTOWN
    out = []
    for c in all_cards():
        if category and c["category"] != category:
            continue
        if free_only and c.get("free") != "free":
            continue
        if open_now and c["status"] not in ("open", "today"):
            continue
        if text and text.lower() not in f"{c['name']} {c.get('kind', '')} {c.get('address', '')}".lower():
            continue
        c = dict(c)
        c["distance_mi"] = round(miles(lat, lon, c["lat"], c["lon"]), 1) if c.get("lat") is not None else None
        out.append(c)
    rank = {"open": 0, "today": 0, "unknown": 1, "upcoming": 1, "closed": 2}
    out.sort(key=lambda c: (c["stale"], rank.get(c["status"], 1), c.get("likely", False),
                            c["distance_mi"] if c["distance_mi"] is not None else 999))
    return out[:limit]


def by_ids(ids: list[str], lat=None, lon=None) -> list[dict]:
    lat, lon = (lat, lon) if lat is not None and lon is not None else DOWNTOWN
    index = {c["id"]: c for c in all_cards()}
    out = []
    for i in ids:
        if i in index:
            c = dict(index[i])
            c["distance_mi"] = round(miles(lat, lon, c["lat"], c["lon"]), 1) if c.get("lat") is not None else None
            out.append(c)
    return out


def help_panel(lat=None, lon=None) -> dict:
    s = store.load()
    hotlines = [{"name": "Emergency", "phone": "911", "what": "Danger, medical emergency, or exposure to cold.",
                 "source_url": None}] + s.help.get("hotlines", [])
    resources = [c for c in query("warm", lat=lat, lon=lon, limit=50) if c["status"] in ("open", "unknown", "today") and not c.get("confidential")]
    # Places you can call come first (Tavily-checked shelter lines have phones; many OSM pins don't).
    resources.sort(key=lambda c: (not c.get("phone"), c["distance_mi"] if c["distance_mi"] is not None else 999))
    resources += [c for c in all_cards() if c.get("confidential")]
    return {"hotlines": hotlines, "resources": resources[:12], "last_verified": s.help.get("last_verified")}


def meta() -> dict:
    s = store.load()
    counts: dict[str, int] = {k: 0 for k in CATEGORIES}
    for c in all_cards():
        counts[c["category"]] = counts.get(c["category"], 0) + 1
    return {"categories": CATEGORIES, "counts": counts,
            "help_checked": s.help.get("last_verified"), "events_checked": s.events.get("last_verified")}
