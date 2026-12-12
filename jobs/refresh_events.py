"""Events layer: Tavily search + extract -> Claude infers likely temporary amenities -> data/events.json.

Run:  uv run jobs/refresh_events.py    (about 15 Tavily credits)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.common import claude_json, geocode, now, write_json
from app.tavily_tools import gather

QUERIES = [
    {"query": "Detroit events this weekend", "time_range": "week"},
    {"query": "Detroit ice skating rink open hours admission", "time_range": "month"},
    {"query": "Detroit holiday market December", "time_range": "month"},
    {"query": "Detroit festival free outdoor event this week", "time_range": "week"},
    {"query": "Campus Martius Park events", "time_range": "month"},
]

SCHEMA = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": ["ice rink", "festival", "market", "concert", "sports",
                                                       "parade", "community", "other"]},
                    "venue": {"type": "string"},
                    "address": {"type": "string", "description": "Street address or venue name + Detroit."},
                    "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "end_date": {"type": "string", "description": "YYYY-MM-DD (same as start for one-day events)"},
                    "time_text": {"type": "string", "description": "Times as written in the source."},
                    "free": {"type": "string", "enum": ["free", "paid", "unknown"]},
                    "price_text": {"type": "string"},
                    "crowd": {"type": "string", "enum": ["small", "medium", "large"]},
                    "outdoor": {"type": "boolean"},
                    "likely_amenities": {
                        "type": "array",
                        "description": "Temporary amenities this event probably brings. Only for medium/large events.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {"type": "string", "enum": ["restroom", "water", "warming", "first_aid", "food"]},
                                "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                                "stated_in_source": {"type": "boolean",
                                                     "description": "True only if the page explicitly mentions it."},
                                "reason": {"type": "string"},
                            },
                            "required": ["type", "confidence", "stated_in_source", "reason"],
                        },
                    },
                    "source_url": {"type": "string"},
                },
                "required": ["name", "kind", "venue", "address", "start_date", "end_date", "free", "crowd",
                             "outdoor", "likely_amenities", "source_url"],
            },
        }
    },
    "required": ["events"],
}

SYSTEM = (
    "You find events in Detroit from web pages and estimate which temporary public amenities they bring. "
    "Only include events stated in the SOURCES, in or right next to the City of Detroit, that are on or "
    "overlap the next 14 days. Never invent dates, prices or venues. Seasonal attractions (ice rinks, "
    "holiday markets) count as events for their whole season. "
    "For likely_amenities: an outdoor event with a large crowd very likely has portable restrooms and first aid; "
    "winter outdoor events often have warming tents; markets have food. Mark stated_in_source=true only when "
    "the page says so. Keep reasons under 12 words."
)


def main() -> None:
    print("Searching…")
    # --reuse: re-run the Claude step on the last Tavily pull (no credits spent).
    cache = Path(__file__).resolve().parent.parent / "data" / ".cache" / "events_corpus.json"
    if "--reuse" in sys.argv and cache.exists():
        import json
        corpus, urls = json.loads(cache.read_text())
        print("  reusing cached Tavily pull")
    else:
        import json
        corpus, urls = gather(QUERIES, max_urls=12)
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps([corpus, urls]))
    print("Asking Claude to find events and likely amenities…")
    result = claude_json(SYSTEM, f"Today is {now():%A %Y-%m-%d}.\n\nSOURCES:\n{corpus}", SCHEMA, max_tokens=16000)

    checked = now().isoformat(timespec="minutes")
    events = []
    for i, e in enumerate(result.get("events", [])):
        loc = geocode(e.get("address") or e.get("venue")) or geocode(e.get("venue"))
        if not loc:
            print(f"  could not place {e['name']!r}, skipping")
            continue
        e.update(id=f"event-{i}", lat=loc[0], lon=loc[1], last_verified=checked)
        events.append(e)

    path = write_json("events.json", {"last_verified": checked, "sources": urls, "events": events})
    print(f"Wrote {path}: {len(events)} events")


if __name__ == "__main__":
    main()
