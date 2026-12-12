"""Help layer: Tavily search + extract on official pages -> Claude normalizes -> data/help.json.

Run:  uv run jobs/refresh_help.py      (about 15 Tavily credits)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.common import claude_json, geocode, now, write_json
from app.tavily_tools import gather

QUERIES = [
    {"query": "City of Detroit warming centers open locations hours", "time_range": "month"},
    {"query": "Detroit warming centers open tonight", "time_range": "week"},
    {"query": "Detroit warming centers activated", "include_domains": ["detroitmi.gov"]},
    {"query": "Detroit emergency shelter intake phone number CAM coordinated assessment"},
    {"query": "211 United Way Southeastern Michigan Detroit help line"},
    {"query": "Detroit free menstrual period products library recreation center"},
    {"query": "Detroit Public Library free menstrual products pads tampons"},
    {"query": "Detroit free tampons pads distribution", "time_range": "year"},
    {"query": "Michigan Detroit period poverty program free period supplies locations"},
    {"query": "988 Suicide and Crisis Lifeline Michigan Detroit Wayne County crisis line"},
    {"query": "Detroit Public Library branch hours locations", "include_domains": ["detroitpubliclibrary.org"]},
    {"query": "Detroit free meals food pantry open today", "time_range": "month"},
]

HOURS = {
    "type": ["object", "null"],
    "description": ("Weekly hours, 24h clock. Keys mo,tu,we,th,fr,sa,su -> list of [open, close] e.g. "
                    "{\"mo\": [[\"09:00\",\"17:00\"]]}. Overnight spans like [\"19:00\",\"07:00\"] are allowed. "
                    "Use {\"always\": true} for 24/7. null if the source does not state hours."),
}

SCHEMA = {
    "type": "object",
    "properties": {
        "hotlines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "phone": {"type": "string", "description": "Copied exactly from the source."},
                    "what": {"type": "string", "description": "One short line: when to call."},
                    "hours_text": {"type": "string"},
                    "source_url": {"type": "string"},
                },
                "required": ["name", "phone", "what", "source_url"],
            },
        },
        "resources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "category": {"type": "string", "enum": ["warm", "period", "library", "restroom", "food"]},
                    "kind": {"type": "string", "description": "e.g. Warming center, Shelter, Library, Food pantry"},
                    "address": {"type": "string", "description": "Street address as written in the source, or empty."},
                    "phone": {"type": "string"},
                    "hours_text": {"type": "string", "description": "Hours as written in the source."},
                    "hours": HOURS,
                    "free": {"type": "string", "enum": ["free", "paid", "unknown"]},
                    "capacity_note": {"type": "string", "description": "e.g. 'call first', 'walk-ins', 'ID required'."},
                    "dv_or_confidential": {"type": "boolean",
                                           "description": "True for domestic violence or confidential-location shelters."},
                    "temporary": {"type": "boolean", "description": "True if only open during a cold-weather activation or a date range."},
                    "valid_until": {"type": "string", "description": "YYYY-MM-DD if the source gives an end date, else empty."},
                    "source_url": {"type": "string"},
                },
                "required": ["name", "category", "kind", "address", "free", "dv_or_confidential", "source_url"],
            },
        },
    },
    "required": ["hotlines", "resources"],
}

SYSTEM = (
    "You turn web pages about Detroit public services into clean structured records. "
    "Only use facts that appear in the SOURCES. Never invent a phone number, address or hours. "
    "Copy phone numbers exactly. Each record's source_url must be the SOURCE it came from. "
    "Skip anything outside the City of Detroit area. Seasonal activations (warming centers, respite "
    "locations, stand-by shelters) count only if the page is from the current cold season; skip ones from a "
    "previous winter. Permanent services (year-round shelters, libraries, period-product programs, food "
    "pantries) from a page published in the last two years are fine: include them with temporary=false "
    "and capacity_note 'call first'. A free period product program counts only if it names a Detroit "
    "location or a way to get products in Detroit. Include national lines (988, 211) only "
    "if a source mentions them. Do not include 911; the app adds it."
)


def main() -> None:
    print("Searching…")
    # --reuse: re-run the Claude step on the last Tavily pull (no credits spent).
    cache = Path(__file__).resolve().parent.parent / "data" / ".cache" / "help_corpus.json"
    if "--reuse" in sys.argv and cache.exists():
        import json
        corpus, urls = json.loads(cache.read_text())
        print("  reusing cached Tavily pull")
    else:
        import json
        corpus, urls = gather(QUERIES, max_urls=18)
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps([corpus, urls]))
    print("Asking Claude to structure the results…")
    result = claude_json(SYSTEM, f"Today is {now():%A %Y-%m-%d}.\n\nSOURCES:\n{corpus}", SCHEMA, max_tokens=16000)

    checked = now().isoformat(timespec="minutes")
    resources = []
    for r in result.get("resources", []):
        r["last_verified"] = checked
        if r.pop("dv_or_confidential", False):
            # Safety rule: hotline only, never an address or a pin.
            r.update(address="", lat=None, lon=None, confidential=True,
                     capacity_note="Confidential location. Call the hotline.")
        else:
            loc = geocode(r["address"]) if r.get("address") else None
            r["lat"], r["lon"] = loc if loc else (None, None)
        resources.append(r)

    path = write_json("help.json", {
        "last_verified": checked,
        "sources": urls,
        "hotlines": [h | {"last_verified": checked} for h in result.get("hotlines", [])],
        "resources": resources,
    })
    pinned = sum(1 for r in resources if r.get("lat"))
    print(f"Wrote {path}: {len(result.get('hotlines', []))} hotlines, {len(resources)} resources ({pinned} on map)")


if __name__ == "__main__":
    main()
