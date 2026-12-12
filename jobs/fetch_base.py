"""Fetch the fixed places once into data/base.geojson.

Sources: OpenStreetMap (Overpass), NREL AFDC (EV chargers), Detroit Open Data (ArcGIS Hub, best effort).
Run:  uv run jobs/fetch_base.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from app.common import USER_AGENT, now, parse_osm_hours, write_json

OVERPASS = "https://overpass-api.de/api/interpreter"
# Detroit city limits roughly; Overpass area lookup is tried first.
BBOX = "42.255,-83.288,42.450,-82.910"

OVERPASS_QUERY = """
[out:json][timeout:90];
area["wikidata"="Q12439"]["boundary"="administrative"]->.d;
(
  nwr["amenity"="toilets"](area.d);
  nwr["amenity"="drinking_water"](area.d);
  nwr["amenity"="water_point"](area.d);
  nwr["amenity"="library"](area.d);
  nwr["amenity"="community_centre"](area.d);
  nwr["leisure"="sports_centre"]["operator"~"Detroit",i](area.d);
  nwr["amenity"="social_facility"]["social_facility"~"shelter|outreach|soup_kitchen"](area.d);
  nwr["amenity"="charging_station"](area.d);
);
out center tags;
"""


def osm_category(tags: dict) -> tuple[str, str] | None:
    a = tags.get("amenity")
    if a == "toilets":
        return "restroom", "Public restroom"
    if a in ("drinking_water", "water_point"):
        return "water", "Drinking water"
    if a == "library":
        return "library", "Library"
    if a == "community_centre" or tags.get("leisure") == "sports_centre":
        return "library", "Rec / community center"
    if a == "social_facility":
        sf = tags.get("social_facility", "")
        return "warm", {"shelter": "Shelter", "outreach": "Outreach center", "soup_kitchen": "Meal site"}.get(sf, "Social services")
    if a == "charging_station":
        return "ev", "EV charging"
    return None


def osm_free(tags: dict, cat: str) -> str:
    fee = (tags.get("fee") or "").lower()
    if fee in ("no", "free"):
        return "free"
    if fee == "yes" or fee.startswith("$"):
        return "paid"
    if cat in ("water", "library", "warm"):
        return "free"  # fountains, public libraries, shelters don't charge
    return "unknown"


def is_dv(tags: dict) -> bool:
    text = " ".join(str(v) for v in tags.values()).lower()
    return any(k in text for k in ("domestic", "victim", "abuse", "women's shelter", "safe house"))


OVERPASS_MIRRORS = [OVERPASS, "https://overpass.kumi.systems/api/interpreter",
                    "https://overpass.private.coffee/api/interpreter"]


def overpass(query: str) -> list[dict]:
    """POST to Overpass with retries and mirrors (the public servers are often at capacity)."""
    import time
    last = None
    for attempt in range(6):
        url = OVERPASS_MIRRORS[attempt % len(OVERPASS_MIRRORS)]
        try:
            r = httpx.post(url, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=120)
            if r.status_code == 200:
                return r.json().get("elements", [])
            last = f"{url} HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = f"{url} {e}"
        print(f"  Overpass retry ({last})")
        time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"Overpass failed: {last}")


def fetch_osm() -> list[dict]:
    # Area by Wikidata id (Detroit, MI). A name match can pick a different "Detroit".
    import json
    cache = Path(__file__).resolve().parent.parent / "data" / "osm_cache.json"
    try:
        elements = overpass(OVERPASS_QUERY)
        if len(elements) < 50:  # area lookup missing or wrong: fall back to a bounding box
            elements = overpass(OVERPASS_QUERY.replace("(area.d)", f"({BBOX})"))
        cache.write_text(json.dumps(elements))
    except Exception as exc:  # noqa: BLE001  Overpass is often at capacity: reuse the last good pull
        if not cache.exists():
            raise
        print(f"  Overpass down ({exc}); using cached OSM pull")
        elements = json.loads(cache.read_text())

    feats = []
    for el in elements:
        tags = el.get("tags", {})
        cat = osm_category(tags)
        if not cat:
            continue
        lat = el.get("lat") or el.get("center", {}).get("lat")
        lon = el.get("lon") or el.get("center", {}).get("lon")
        if lat is None:
            continue
        category, kind = cat
        if category == "warm" and is_dv(tags):
            continue  # safety rule: never map DV shelters
        addr = " ".join(filter(None, [tags.get("addr:housenumber"), tags.get("addr:street")]))
        feats.append(feature(
            id=f"osm-{el['type']}-{el['id']}",
            lat=lat, lon=lon, category=category, kind=kind,
            name=tags.get("name") or kind,
            address=addr,
            phone=tags.get("phone") or tags.get("contact:phone"),
            hours_text=tags.get("opening_hours"),
            hours=parse_osm_hours(tags.get("opening_hours")),
            free=osm_free(tags, category),
            source="OpenStreetMap",
            source_url=f"https://www.openstreetmap.org/{el['type']}/{el['id']}",
            extra={"wheelchair": tags.get("wheelchair"), "changing_table": tags.get("changing_table")},
        ))
    return feats


def nrel_key() -> str:
    k = (os.getenv("NREL_API_KEY") or "").strip()
    return k if k and not k.startswith(("sk-", "tvly-")) else "DEMO_KEY"


def fetch_nrel() -> list[dict]:
    # NREL is now the National Laboratory of the Rockies: developer.nrel.gov no longer resolves,
    # and the city= filter returns nothing. Use the nearest endpoint around downtown instead.
    r = httpx.get(
        "https://developer.nlr.gov/api/alt-fuel-stations/v1/nearest.json",
        params={"api_key": nrel_key(), "fuel_type": "ELEC",
                "latitude": 42.3314, "longitude": -83.0458, "radius": 10,
                "status": "E", "access": "public", "limit": "all"},
        timeout=60,
    )
    if r.status_code != 200:  # don't print the URL: it carries the API key
        raise RuntimeError(f"NREL HTTP {r.status_code} (check NREL_API_KEY, or leave it blank for DEMO_KEY)")
    feats = []
    lat0, lon0, lat1, lon1 = map(float, BBOX.split(","))
    for s in r.json().get("fuel_stations", []):
        if not (lat0 <= s["latitude"] <= lat1 and lon0 <= s["longitude"] <= lon1):
            continue
        pricing = (s.get("ev_pricing") or "").strip()
        free = "free" if "free" in pricing.lower() else ("paid" if pricing else "unknown")
        ports = []
        if s.get("ev_dc_fast_num"):
            ports.append(f"{s['ev_dc_fast_num']} DC fast")
        if s.get("ev_level2_evse_num"):
            ports.append(f"{s['ev_level2_evse_num']} Level 2")
        hours_text = s.get("access_days_time") or ""
        feats.append(feature(
            id=f"nrel-{s['id']}", lat=s["latitude"], lon=s["longitude"], category="ev",
            kind="EV charging" + (f" ({', '.join(ports)})" if ports else ""),
            name=s.get("station_name") or "EV charger",
            address=s.get("street_address") or "",
            phone=s.get("station_phone"),
            hours_text=hours_text,
            hours={"always": True} if "24 hours" in hours_text.lower() else None,
            free=free, source="NREL Alternative Fuels Data Center",
            source_url=f"https://afdc.energy.gov/stations#/station/{s['id']}",
            extra={"network": s.get("ev_network"), "pricing": pricing},
        ))
    return feats


# Detroit Open Data (ArcGIS Hub). Best effort: search the hub, take the first feature layer.
DETROIT_HUB = "https://data.detroitmi.gov"
DETROIT_SEARCHES = [("Recreation Centers", "library", "Rec center"),
                    ("Libraries", "library", "Library"),
                    ("Warming Centers", "warm", "Warming center")]


def fetch_detroit() -> list[dict]:
    feats = []
    for q, category, kind in DETROIT_SEARCHES:
        try:
            r = httpx.get(f"{DETROIT_HUB}/api/search/v1/collections/dataset/items",
                          params={"q": q, "limit": 5}, timeout=30, follow_redirects=True)
            items = r.json().get("features", [])
            layer = next((i["properties"]["url"] for i in items
                          if "FeatureServer" in str(i.get("properties", {}).get("url", ""))
                          or "MapServer" in str(i.get("properties", {}).get("url", ""))), None)
            if not layer:
                print(f"  Detroit Open Data: no layer found for {q!r}")
                continue
            if layer.rstrip("/").split("/")[-1].isdigit() is False:
                layer = layer.rstrip("/") + "/0"
            g = httpx.get(f"{layer}/query", params={"where": "1=1", "outFields": "*", "outSR": 4326,
                                                    "f": "geojson"}, timeout=60).json()
            n = 0
            for f in g.get("features", []):
                geom = f.get("geometry") or {}
                if geom.get("type") != "Point":
                    continue
                p = {k.lower(): v for k, v in (f.get("properties") or {}).items()}
                name = p.get("name") or p.get("facility_name") or p.get("site_name") or p.get("location") or kind
                addr = p.get("address") or p.get("street_address") or p.get("site_address") or ""
                feats.append(feature(
                    id=f"det-{category}-{q[:4]}-{n}", lat=geom["coordinates"][1], lon=geom["coordinates"][0],
                    category=category, kind=kind, name=str(name).title() if str(name).isupper() else str(name),
                    address=str(addr), phone=p.get("phone") or p.get("phone_number"),
                    hours_text=p.get("hours"), hours=None, free="free",
                    source="City of Detroit Open Data", source_url=layer,
                ))
                n += 1
            print(f"  Detroit Open Data {q!r}: {n}")
        except Exception as exc:  # noqa: BLE001
            print(f"  Detroit Open Data {q!r} failed: {exc}")
    return feats


def feature(*, id, lat, lon, category, kind, name, address, phone, hours_text, hours, free,
            source, source_url, extra=None, last_verified=None, note=None) -> dict:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
        "properties": {
            "id": id, "name": name, "category": category, "kind": kind, "address": address,
            "phone": phone, "hours_text": hours_text, "hours": hours, "free": free,
            "source": source, "source_url": source_url, "last_verified": last_verified,
            "note": note, **{k: v for k, v in (extra or {}).items() if v},
        },
    }


def main() -> None:
    feats: list[dict] = []
    for label, fn in [("OpenStreetMap", fetch_osm), ("NREL EV", fetch_nrel), ("Detroit Open Data", fetch_detroit)]:
        try:
            got = fn()
            print(f"{label}: {len(got)} places")
            feats += got
        except Exception as exc:  # noqa: BLE001
            print(f"{label} FAILED: {exc}")

    # NREL is the better EV source; drop OSM chargers if NREL worked.
    if any(f["properties"]["id"].startswith("nrel-") for f in feats):
        feats = [f for f in feats if not (f["properties"]["category"] == "ev" and f["properties"]["id"].startswith("osm-"))]

    # Libraries and rec centers have restrooms during open hours: add them to the restroom chip too.
    for f in [f for f in feats if f["properties"]["category"] == "library"]:
        p = dict(f["properties"])
        p.update(id=p["id"] + "-wc", category="restroom", kind=f"Restroom inside {p['kind'].lower()}",
                 note="Restroom inside a public building, available during open hours.")
        feats.append({**f, "properties": p})

    counts: dict[str, int] = {}
    for f in feats:
        counts[f["properties"]["category"]] = counts.get(f["properties"]["category"], 0) + 1
    write_json("base.geojson", {"type": "FeatureCollection", "fetched_at": now().isoformat(), "features": feats})
    print("Counts by chip:", counts)


if __name__ == "__main__":
    main()
