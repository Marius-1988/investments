"""API + WebSocket + dashboard web (3 carteras: BYMA + S&P 500 + Plazo Fijo Galicia).

Ejecutar:  python -m app.main     (abre http://127.0.0.1:8000)
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional, Set
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .brokers.base import BrokerError
from .config import ROOT, load_settings
from .orchestrator import LIVE_CONFIRMATION, TradingSystem
from .plazo_fijo import FixedDepositSystem

TZ_AR = ZoneInfo("America/Argentina/Buenos_Aires")
COMPARISON_FILE = ROOT / "journal" / "comparison_history.json"

settings = load_settings()
desks: Dict[str, Any] = {
    "byma": TradingSystem(settings, desk_id="byma"),
    "sp500": TradingSystem(settings.for_sp500(), desk_id="sp500"),
    "plazo_fijo": FixedDepositSystem(settings, desk_id="plazo_fijo"),
}
system = desks["byma"]  # compatibilidad con referencias directas
clients: Set[WebSocket] = set()
_comparison_history: Dict[str, dict] = {}


def _load_comparison_history() -> None:
    global _comparison_history
    if COMPARISON_FILE.exists():
        try:
            _comparison_history = json.loads(COMPARISON_FILE.read_text(encoding="utf-8"))
        except Exception:
            _comparison_history = {}


def _save_comparison_history() -> None:
    try:
        COMPARISON_FILE.parent.mkdir(parents=True, exist_ok=True)
        COMPARISON_FILE.write_text(json.dumps(_comparison_history, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


_load_comparison_history()


def _get_desk(desk: str) -> Any:
    if desk not in desks:
        raise HTTPException(404, f"Cartera desconocida: {desk}. Disponibles: {', '.join(desks)}")
    return desks[desk]


def build_comparison(snaps: Dict[str, dict]) -> dict:
    """Construye la comparativa viva día a día en ARS ($1.000.000 base por cartera)."""
    rows: List[dict] = []
    for desk_id, s in snaps.items():
        k = s.get("kpis", {})
        cap_ars = s.get("capital_base_ars", 1_000_000.0)
        eq_ars = k.get("equity_ars", k.get("equity", cap_ars))
        day_ars = k.get("day_pnl_ars", k.get("day_pnl", 0.0))
        tot_ars = k.get("total_pnl_ars", k.get("total_pnl", 0.0))
        day_pct = k.get("day_pnl_pct", 0.0)
        tot_pct = k.get("total_pnl_pct", (eq_ars / cap_ars - 1.0) if cap_ars else 0.0)
        if desk_id == "sp500":
            extra = f"TC MEP ${s.get('fx_rate', 1665):,.0f} · US$ {k.get('equity', 0):,.2f} · Largo Plazo"
            strat = "Largo Plazo (USD · Días/Semanas)"
        elif desk_id == "plazo_fijo":
            fd = s.get("fixed_deposit", {})
            extra = f"TNA {fd.get('tna_pct', 18.25):.2f}% · +${fd.get('daily_interest_ars', 500):,.0f}/día · Riesgo nulo"
            strat = "Plazo Fijo 30d (Tasa Fija)"
        else:
            extra = f"Intradiario 30-120m · Fees ${k.get('fees_ars', 0):,.0f}"
            strat = "Intradiario BYMA (ARS)"
        rows.append({
            "desk_id": desk_id,
            "name": s.get("desk_name", desk_id),
            "strategy": strat,
            "state": s.get("state", "STOPPED"),
            "capital_ars": round(cap_ars, 2),
            "equity_ars": round(eq_ars, 2),
            "day_pnl_ars": round(day_ars, 2),
            "day_pnl_pct": day_pct,
            "total_pnl_ars": round(tot_ars, 2),
            "total_pnl_pct": tot_pct,
            "fees_ars": round(k.get("fees_ars", k.get("fees", 0.0)), 2),
            "trades": k.get("trades", 0),
            "win_rate": k.get("win_rate"),
            "extra": extra,
        })

    rows.sort(key=lambda r: r["total_pnl_ars"], reverse=True)
    for idx, r in enumerate(rows, 1):
        r["rank"] = idx

    today = datetime.now(TZ_AR).strftime("%Y-%m-%d")
    entry = {
        "date": today,
        "updated_at": datetime.now(TZ_AR).strftime("%H:%M:%S"),
        "leader": rows[0]["desk_id"] if rows else None,
        "leader_name": rows[0]["name"] if rows else "—",
        "byma_equity_ars": next((r["equity_ars"] for r in rows if r["desk_id"] == "byma"), 1_000_000.0),
        "byma_pnl_pct": next((r["total_pnl_pct"] for r in rows if r["desk_id"] == "byma"), 0.0),
        "sp500_equity_ars": next((r["equity_ars"] for r in rows if r["desk_id"] == "sp500"), 1_000_000.0),
        "sp500_pnl_pct": next((r["total_pnl_pct"] for r in rows if r["desk_id"] == "sp500"), 0.0),
        "pf_equity_ars": next((r["equity_ars"] for r in rows if r["desk_id"] == "plazo_fijo"), 1_000_000.0),
        "pf_pnl_pct": next((r["total_pnl_pct"] for r in rows if r["desk_id"] == "plazo_fijo"), 0.0),
    }
    prev = _comparison_history.get(today)
    _comparison_history[today] = entry
    if prev is None or abs(prev.get("byma_equity_ars", 0) - entry["byma_equity_ars"]) > 10 or abs(prev.get("sp500_equity_ars", 0) - entry["sp500_equity_ars"]) > 10:
        _save_comparison_history()

    history = [_comparison_history[k] for k in sorted(_comparison_history.keys(), reverse=True)[:30]]
    return {
        "base_capital_ars": 1_000_000.0,
        "leader": rows[0] if rows else None,
        "ranking": rows,
        "daily_history": history,
    }


def combined_snapshot(full_curve: bool = False) -> dict:
    snaps = {k: d.snapshot(full_curve=full_curve) for k, d in desks.items()}
    return {
        "ts": time.time(),
        "default_desk": "byma",
        "desks": snaps,
        "comparison": build_comparison(snaps),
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
        if getattr(d, "positions", None):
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
    if desk == "all" and action == "reset":
        _comparison_history.clear()
        _save_comparison_history()
    if desk == "all":
        return {"ok": True, "desks": results}
    only = targets[0]
    return {"ok": True, "desk": only.desk_id, "state": only.state.value, "reason": only.state_reason}


@app.get("/api/instruments/analysis")
async def instrument_analysis(desk: str = Query(default="byma")):
    target = _get_desk(desk)
    if not hasattr(target, "instrument_analyst"):
        return JSONResponse({"executed": False, "desk_id": desk, "rankings": [], "bibliography": []})
    return JSONResponse(json.loads(json.dumps(target.instrument_analyst.last_report, default=str)))


@app.get("/api/brokers")
async def brokers(desk: str = Query(default="byma")):
    target = _get_desk(desk)
    if not hasattr(target, "broker_analyst"):
        target = desks["byma"]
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
    if not hasattr(target, "connect_broker"):
        raise HTTPException(400, "El Plazo Fijo de referencia no requiere conexión a broker")
    try:
        return await target.connect_broker(req.broker, req.credentials, req.confirmation)
    except BrokerError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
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
