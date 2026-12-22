"""API + WebSocket + dashboard web (multi-cartera: BYMA + S&P 500).

Ejecutar:  python -m app.main     (abre http://127.0.0.1:8000)
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from typing import Dict, Optional, Set

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .brokers.base import BrokerError
from .config import ROOT, load_settings
from .orchestrator import LIVE_CONFIRMATION, TradingSystem

settings = load_settings()
desks: Dict[str, TradingSystem] = {
    "byma": TradingSystem(settings, desk_id="byma"),
    "sp500": TradingSystem(settings.for_sp500(), desk_id="sp500"),
}
system = desks["byma"]  # compatibilidad con referencias directas
clients: Set[WebSocket] = set()


def _get_desk(desk: str) -> TradingSystem:
    if desk not in desks:
        raise HTTPException(404, f"Cartera desconocida: {desk}. Disponibles: {', '.join(desks)}")
    return desks[desk]


def combined_snapshot(full_curve: bool = False) -> dict:
    return {
        "ts": time.time(),
        "default_desk": "byma",
        "desks": {k: d.snapshot(full_curve=full_curve) for k, d in desks.items()},
    }


async def broadcaster() -> None:
    while True:
        if clients:
            payload = json.dumps(combined_snapshot(), default=str)
            for ws in list(clients):
                try:
                    await ws.send_text(payload)
                except Exception:
                    clients.discard(ws)
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(_: FastAPI):
    tasks = [asyncio.create_task(d.scheduler_loop()) for d in desks.values()]
    tasks.append(asyncio.create_task(broadcaster()))
    yield
    for t in tasks:
        t.cancel()
    for d in desks.values():
        if d.positions:
            await d.stop("Apagado del servidor", manual=False)


app = FastAPI(title="Investments – Multi-Agent Trading", lifespan=lifespan)


@app.middleware("http")
async def no_cache_static(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")


@app.get("/")
async def index():
    return FileResponse(
        ROOT / "web" / "index.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
    )


@app.get("/api/state")
async def state(desk: Optional[str] = Query(default=None)):
    if desk is not None:
        target = _get_desk(desk)
        return JSONResponse(json.loads(json.dumps(target.snapshot(full_curve=True), default=str)))
    return JSONResponse(json.loads(json.dumps(combined_snapshot(full_curve=True), default=str)))


@app.post("/api/control/{action}")
async def control(action: str, desk: str = Query(default="byma")):
    targets = list(desks.values()) if desk == "all" else [_get_desk(desk)]
    results = {}
    for target in targets:
        actions = {
            "start": target.start,
            "pause": target.pause,
            "resume": target.resume,
            "stop": target.stop,
            "kill": target.kill,
            "reset": target.reset,
            "analyze_instruments": target.run_instrument_analysis,
        }
        if action not in actions:
            raise HTTPException(404, "Acción desconocida")
        await actions[action]()
        results[target.desk_id] = {"state": target.state.value, "reason": target.state_reason}
    if desk == "all":
        return {"ok": True, "desks": results}
    only = targets[0]
    return {"ok": True, "desk": only.desk_id, "state": only.state.value, "reason": only.state_reason}


@app.get("/api/instruments/analysis")
async def instrument_analysis(desk: str = Query(default="byma")):
    target = _get_desk(desk)
    return JSONResponse(json.loads(json.dumps(target.instrument_analyst.last_report, default=str)))


@app.get("/api/brokers")
async def brokers(desk: str = Query(default="byma")):
    target = _get_desk(desk)
    rec = target.broker_analyst.recommend()
    rec["live_confirmation_phrase"] = LIVE_CONFIRMATION
    rec["live_allowed_by_env"] = target.settings.live_allowed_by_env
    rec["desk"] = target.desk_id
    rec["current"] = {"broker": target.broker.name, "live": target.broker.is_live, "feed": target.feed.name}
    return rec


class ConnectReq(BaseModel):
    broker: str
    credentials: Dict[str, str] = {}
    confirmation: str = ""
    desk: str = "byma"


@app.post("/api/brokers/connect")
async def connect(req: ConnectReq):
    target = _get_desk(req.desk)
    try:
        return await target.connect_broker(req.broker, req.credentials, req.confirmation)
    except BrokerError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # errores de red/credenciales
        raise HTTPException(400, f"No se pudo conectar: {e}")


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        clients.discard(ws)


def run() -> None:
    import uvicorn
    uvicorn.run("app.main:app", host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")),
                log_level="info")


if __name__ == "__main__":
    run()
