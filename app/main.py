"""Detroit Right Now: FastAPI server.

Run:  uv run uvicorn app.main:app --reload --port 8000    then open http://localhost:8000
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import places
from app.common import DOWNTOWN, geocode

app = FastAPI(title="Detroit Right Now")
STATIC = Path(__file__).parent / "static"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/meta")
def meta():
    return places.meta()


@app.get("/api/places")
def get_places(cat: str, lat: float = DOWNTOWN[0], lon: float = DOWNTOWN[1], free_only: bool = False,
               open_now: bool = False, limit: int = 6):
    return {"cards": places.query(cat, lat=lat, lon=lon, free_only=free_only, open_now=open_now, limit=limit)}


@app.get("/api/help")
def get_help(lat: float = DOWNTOWN[0], lon: float = DOWNTOWN[1]):
    return places.help_panel(lat, lon)


@app.get("/api/geocode")
def get_geocode(q: str):
    loc = geocode(q)
    if not loc:
        raise HTTPException(404, "Place not found")
    return {"lat": loc[0], "lon": loc[1]}


class ChatIn(BaseModel):
    message: str
    lat: float = DOWNTOWN[0]
    lon: float = DOWNTOWN[1]
    free_only: bool = False
    history: list[dict] = []


@app.post("/api/chat")
def post_chat(body: ChatIn):
    from app.agent import chat

    try:
        return chat(body.message, lat=body.lat, lon=body.lon, free_only=body.free_only, history=body.history)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"Chat failed: {exc}") from exc


app.mount("/static", StaticFiles(directory=STATIC), name="static")
