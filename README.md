# Detroit Right Now

**Detroit's public services in one chat, kept current by Tavily.** Find a free toilet, water, a charger, or a warm place to sleep right now.

Built at Tavily Build Day (track: **City Hall Decoded**, with a Ready for Anything angle through warming centers and shelters).

The city and the community already publish where these places are. The problem is that the lists go stale. Detroit Right Now puts the fixed places on a map from open data, then uses **Tavily search + extract** to keep today's facts current: which warming centers are open tonight, who to call, and what events are happening (and the temporary restrooms, water and warming tents they probably bring).

## What it does

- **Chat-first mobile web app.** Tap a chip (🚻 Toilet, 💧 Water, 🔥 Warm/Sleep, 🩸 Period, ⚡ Charge, 📚 Library/Rec, 🎪 Events) for instant answers from the data, with no AI call. Or type a question and Claude answers, calling Tavily when it needs today's info.
- **Free only** toggle. Every place is `free`, `paid` or `unknown`.
- **Result cards** with distance, hours, open now, Call / Go / Source buttons, and when the info was last checked.
- **🆘 Help** skips the chat: hotlines (pulled from official pages, not typed from memory) plus warm places and shelters that are open now.
- **Events layer**: Tavily finds Detroit events (ice rinks, holiday markets, festivals); Claude estimates likely temporary amenities. These show as dashed **"Likely, not confirmed"** cards and pins.

## Screenshots

| Free toilet near me | Somewhere to sleep tonight | 🆘 Who to call |
|---|---|---|
| ![Toilet, free only](docs/screenshots/toilet.png) | ![Sleep tonight](docs/screenshots/sleep.png) | ![Help panel](docs/screenshots/sos.png) |

| Start screen | Events this week | Likely, not confirmed |
|---|---|---|
| ![Home](docs/screenshots/home.png) | ![Events](docs/screenshots/events.png) | ![Likely amenity](docs/screenshots/likely.png) |

## How it uses Tavily

| Layer | Tavily | Claude |
|---|---|---|
| Help (`jobs/refresh_help.py`) | `search` (official Detroit pages) + `extract` | Normalizes to hours, phone, open now, source |
| Events (`jobs/refresh_events.py`) | `search` with `time_range` + `extract` | Event records + likely amenities with confidence |
| Typed questions (`app/agent.py`) | `search` + `extract` as tools | Tool loop over our map data first, web second |

Fixed places come from **OpenStreetMap** (Overpass), the **NREL Alternative Fuels Data Center** (EV chargers) and **City of Detroit Open Data**.

## Safety rules (in code)

- Domestic violence / confidential shelters: hotline only, never an address or pin.
- Never "beds available": always "call first", phone, and last checked.
- Unknown hours show "hours unknown, call" and are never marked open.
- Data older than 7 days is grayed out.
- Predicted amenities are always labeled "likely".
- Addresses and phone numbers on cards come from the data, not from the model's wording.

## Run it

```bash
uv sync
cp .env.example .env              # add TAVILY_API_KEY and ANTHROPIC_API_KEY

uv run jobs/fetch_base.py         # OSM + NREL + Detroit Open Data -> data/base.geojson (no credits)
uv run jobs/refresh_help.py       # Tavily -> data/help.json   (~15 credits)
uv run jobs/refresh_events.py     # Tavily -> data/events.json (~15 credits)

uv run uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
```

The server reloads the data files when they change, so you can re-run a refresh job while it is running.

## Layout

```
app/
  main.py           FastAPI: /api/places, /api/help, /api/chat, /api/geocode, /api/meta
  places.py         one query layer over base + help + events, returns cards
  agent.py          Claude tool loop: find_places, get_help_contacts, tavily_search, tavily_extract, show_places
  tavily_tools.py   search / extract / gather helpers
  common.py         paths, Claude JSON helper, Nominatim geocoding, opening-hours parser
  static/index.html chat UI + Leaflet mini maps (no build step; Leaflet bundled)
jobs/               fetch_base.py, refresh_help.py, refresh_events.py
data/               base.geojson, help.json, events.json, geocode_cache.json
```

## Credits and data

Map data © OpenStreetMap contributors (ODbL). EV stations: NREL AFDC. City data: City of Detroit Open Data. Geocoding: Nominatim. Built on [tavily-hackathon-starter](https://github.com/lakshyaag-tavily/tavily-hackathon-starter) (see `STARTER_README.md`).

Information can be wrong or out of date. Always call ahead, and call 911 in an emergency.
