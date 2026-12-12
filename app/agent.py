"""Typed questions: Claude tool loop over our data, with Tavily for anything that needs today's info."""

from __future__ import annotations

import json

from anthropic import Anthropic

from app import places
from app.common import CATEGORIES, MODEL, now
from app.tavily_tools import extract, search

TOOLS = [
    {
        "name": "find_places",
        "description": ("Search the map's places (restrooms, water, period products, EV chargers, warming centers "
                        "and shelters, libraries and rec centers, events). Returns places with ids, open status, "
                        "free/paid, distance. Categories: " + ", ".join(f"{k}={v}" for k, v in CATEGORIES.items())
                        + ", food=food pantries/meals."),
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": list(CATEGORIES) + ["food"]},
                "free_only": {"type": "boolean"},
                "open_now": {"type": "boolean"},
                "text": {"type": "string", "description": "Optional name filter, e.g. 'library'."},
            },
            "required": ["category"],
        },
    },
    {
        "name": "get_help_contacts",
        "description": "Hotlines (911, 211, shelter intake, etc.) and warming/shelter places open now.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "tavily_search",
        "description": ("Search the live web for today's facts the map doesn't have: whether a warming center is "
                        "activated tonight, closures, event details. Prefer official Detroit sources."),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "time_range": {"type": "string", "enum": ["day", "week", "month", "year"]},
                "include_domains": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["query"],
        },
    },
    {
        "name": "tavily_extract",
        "description": "Read the full content of specific URLs (max 5).",
        "input_schema": {"type": "object", "properties": {"urls": {"type": "array", "items": {"type": "string"}}},
                         "required": ["urls"]},
    },
    {
        "name": "show_places",
        "description": ("Show place cards to the user (name, address, phone, hours, map pin all come from here). "
                        "Call this with the ids you recommend, best first, max 5, before your final answer."),
        "input_schema": {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}},
                         "required": ["ids"]},
    },
]

SYSTEM = """You are Detroit Right Now, a helper for finding public services in Detroit: restrooms, water,
free period products, EV charging, warming centers and shelters, libraries, rec centers and events.
Today is {today}. The user is at about lat {lat}, lon {lon}.

Rules:
- Use find_places first. Use tavily_search only for what the map can't know (today's status, closures, events).
- Always call show_places with the places you recommend. The cards carry the address, phone and hours.
  Do NOT type addresses or phone numbers in your text, except ones you copy exactly from a tool result.
- Keep the final text under 60 words, warm and plain. Mention distance and whether it's open.
- Never say a shelter has beds available. Say "call first".
- Never give an address for a domestic violence or confidential shelter; give the hotline.
- If someone is in danger, very cold, or talks about hurting themselves, tell them to call 911 (or 988) first.
- If something came from the web, end with "Source:" and the URL.
- Predicted event amenities are guesses: say "likely".
"""


def _run(name: str, args: dict, ctx: dict) -> dict:
    lat, lon = ctx["lat"], ctx["lon"]
    if name == "find_places":
        cards = places.query(args["category"], lat=lat, lon=lon, free_only=args.get("free_only", ctx["free_only"]),
                             open_now=args.get("open_now", False), text=args.get("text"), limit=8)
        keep = ("id", "name", "kind", "status", "free", "distance_mi", "hours_text", "likely", "capacity_note",
                "confidential", "phone", "address", "source_url")
        return {"places": [{k: c.get(k) for k in keep} for c in cards]}
    if name == "get_help_contacts":
        panel = places.help_panel(lat, lon)
        return {"hotlines": panel["hotlines"],
                "open_places": [{k: c.get(k) for k in ("id", "name", "kind", "status", "distance_mi",
                                                        "capacity_note", "phone")} for c in panel["resources"]]}
    if name == "tavily_search":
        res = search(args["query"], time_range=args.get("time_range"), include_domains=args.get("include_domains"))
        ctx["tavily_calls"] += 1
        return {"results": [{"url": r["url"], "title": r.get("title"), "content": r.get("content", "")[:1200]}
                            for r in res.get("results", [])]}
    if name == "tavily_extract":
        res = extract(args["urls"][:5])
        ctx["tavily_calls"] += 1
        return {"results": [{"url": r["url"], "content": (r.get("raw_content") or "")[:6000]}
                            for r in res.get("results", [])]}
    if name == "show_places":
        ctx["shown"] = [i for i in args["ids"] if i not in ctx["shown"]] + ctx["shown"]
        return {"ok": True, "shown": len(ctx["shown"])}
    return {"error": f"unknown tool {name}"}


def chat(message: str, *, lat: float, lon: float, free_only: bool = False,
         history: list[dict] | None = None, max_turns: int = 6) -> dict:
    client = Anthropic()
    ctx = {"lat": lat, "lon": lon, "free_only": free_only, "shown": [], "tavily_calls": 0}
    messages = [m for m in (history or [])[-6:] if m.get("role") in ("user", "assistant") and m.get("content")]
    messages.append({"role": "user", "content": message + (" (free places only)" if free_only else "")})
    system = SYSTEM.format(today=now().strftime("%A %Y-%m-%d %H:%M"), lat=round(lat, 4), lon=round(lon, 4))

    text = ""
    for turn in range(max_turns):
        resp = client.messages.create(model=MODEL, max_tokens=1500, system=system, messages=messages,
                                      **({"tools": TOOLS} if turn < max_turns - 1 else {}))
        messages.append({"role": "assistant", "content": resp.content})
        uses = [b for b in resp.content if b.type == "tool_use"]
        if not uses:
            text = "\n".join(b.text for b in resp.content if b.type == "text").strip()
            break
        results = []
        for b in uses:
            try:
                out = _run(b.name, b.input, ctx)
            except Exception as exc:  # noqa: BLE001
                out = {"error": str(exc)}
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str)})
        messages.append({"role": "user", "content": results})

    return {"text": text or "Sorry, I couldn't find an answer. Try a category button.",
            "cards": places.by_ids(ctx["shown"][:5], lat, lon), "tavily_calls": ctx["tavily_calls"]}
