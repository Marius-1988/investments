"""Cartera de referencia: Plazo Fijo Tradicional 30 días – Banco Galicia ($1.000.000 ARS).

Provee un benchmark vivo día a día libre de volatilidad (con renovación automática
cada 30 días e interés compuesto) para comparar contra BYMA (intradiario) y S&P 500 (largo plazo).
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Deque, List, Optional
from zoneinfo import ZoneInfo

from .config import Settings
from .journal import Journal
from .models import SystemState

TZ_AR = ZoneInfo("America/Argentina/Buenos_Aires")


class FixedDepositSystem:
    def __init__(self, settings: Settings, desk_id: str = "plazo_fijo"):
        self.settings = settings
        self.cfg = settings.plazo_fijo
        self.desk_id = desk_id
        self.journal = Journal()
        self.lock = asyncio.Lock()

        self.state = SystemState.STOPPED
        self.state_reason = "Esperando constitución de Plazo Fijo"
        self.principal: float = self.cfg.capital_ars
        self.realized_interest: float = 0.0
        self.cycle_number: int = 1
        self.started_at: Optional[datetime] = None
        self.cycle_started_at: Optional[datetime] = None
        self.trades: List[dict] = []
        self.activity: Deque[dict] = deque(maxlen=120)
        self.equity_curve: Deque[dict] = deque(maxlen=3000)

    def _now(self) -> datetime:
        return datetime.now(TZ_AR)

    def _log(self, level: str, msg: str) -> None:
        rec = {"ts": time.time(), "desk": self.desk_id, "agent": "plazo_fijo_galicia", "level": level, "msg": msg}
        self.activity.appendleft(rec)
        self.journal.write("log", rec)

    # ------------------------------------------------------------------ cálculos financieros
    @property
    def daily_rate(self) -> float:
        return self.cfg.tna / 365.0

    @property
    def cycle_rate(self) -> float:
        return self.cfg.tna * (self.cfg.term_days / 365.0)

    @property
    def tea(self) -> float:
        periods = 365.0 / self.cfg.term_days
        return (1.0 + self.cycle_rate) ** periods - 1.0

    @property
    def daily_interest_ars(self) -> float:
        return self.principal * self.daily_rate

    @property
    def cycle_interest_ars(self) -> float:
        return self.principal * self.cycle_rate

    def _days_in_cycle(self) -> int:
        if self.state != SystemState.RUNNING or self.cycle_started_at is None:
            return 0
        now = self._now()
        return max(1, (now.date() - self.cycle_started_at.date()).days + 1)

    def _total_days_active(self) -> int:
        if self.state != SystemState.RUNNING or self.started_at is None:
            return 0
        now = self._now()
        return max(1, (now.date() - self.started_at.date()).days + 1)

    def _check_maturity(self) -> None:
        if self.state != SystemState.RUNNING or self.cycle_started_at is None:
            return
        now = self._now()
        while (now.date() - self.cycle_started_at.date()).days >= self.cfg.term_days:
            interest = round(self.cycle_interest_ars, 2)
            prev_principal = self.principal
            maturity_dt = self.cycle_started_at + timedelta(days=self.cfg.term_days)
            self.realized_interest = round(self.realized_interest + interest, 2)
            self.trades.append({
                "id": f"PF-{self.cycle_number:03d}",
                "symbol": f"PF-GAL-{self.cfg.term_days}D",
                "side": "BUY",
                "quantity": 1,
                "entry_price": round(prev_principal, 2),
                "exit_price": round(prev_principal + interest, 2),
                "sleeve": "plazo_fijo",
                "risk_level": "LOW",
                "gross_pnl": interest,
                "fees": 0.0,
                "net_pnl": interest,
                "reason": f"Vencimiento ciclo #{self.cycle_number} ({self.cfg.term_days}d · TNA {self.cfg.tna:.2%})",
                "opened_at": self.cycle_started_at.timestamp(),
                "closed_at": maturity_dt.timestamp(),
                "held_minutes": self.cfg.term_days * 1440,
            })
            if self.cfg.auto_renew:
                self.principal = round(self.principal + interest, 2)
                self.cycle_number += 1
                self.cycle_started_at = maturity_dt
                self._log(
                    "success",
                    f"Vencimiento PF #{self.cycle_number - 1}: acreditados +${interest:,.2f}. "
                    f"Renovación automática ciclo #{self.cycle_number} por ${self.principal:,.2f}.",
                )
            else:
                self.state = SystemState.STOPPED
                self.state_reason = f"Plazo Fijo vencido (+${interest:,.2f})"
                break

    @property
    def accrued_interest(self) -> float:
        if self.state != SystemState.RUNNING or self.cycle_started_at is None:
            return 0.0
        days = min(self.cfg.term_days, self._days_in_cycle())
        return round(self.principal * self.daily_rate * days, 2)

    @property
    def day_pnl(self) -> float:
        if self.state != SystemState.RUNNING:
            return 0.0
        return round(self.daily_interest_ars, 2)

    @property
    def equity(self) -> float:
        return round(self.principal + self.accrued_interest, 2)

    @property
    def total_pnl(self) -> float:
        return round(self.equity - self.cfg.capital_ars, 2)

    def _record_equity(self) -> None:
        self.equity_curve.append({
            "ts": time.time(),
            "equity": self.equity,
            "pnl": self.day_pnl,
            "day_pnl": self.day_pnl,
            "total_pnl": self.total_pnl,
            "realized": round(self.realized_interest, 2),
            "unrealized": round(self.accrued_interest, 2),
        })

    # ------------------------------------------------------------------ controles
    async def start(self, manual: bool = True) -> None:
        async with self.lock:
            if self.state == SystemState.RUNNING:
                return
            now = self._now()
            if self.started_at is None:
                self.started_at = now
                self.cycle_started_at = now
            self.state = SystemState.RUNNING
            self.state_reason = (
                f"Plazo Fijo {self.cfg.bank} activo ({self.cfg.term_days} días · TNA {self.cfg.tna:.2%} · "
                f"renovación automática)"
            )
            self._check_maturity()
            self._record_equity()
            self._log(
                "success",
                f"Constituido Plazo Fijo {self.cfg.bank} #{self.cycle_number} por ${self.principal:,.2f} ARS "
                f"a {self.cfg.term_days} días (TNA {self.cfg.tna:.2%} · +${self.daily_interest_ars:,.2f}/día · "
                f"vencimiento +${self.cycle_interest_ars:,.2f}).",
            )

    async def pause(self) -> None:
        async with self.lock:
            self.state = SystemState.PAUSED
            self.state_reason = "Renovación automática en pausa (mantiene tasa devengada)"
            self._log("warning", self.state_reason)

    async def resume(self) -> None:
        await self.start(manual=True)

    async def stop(self, reason: str = "Detención manual", manual: bool = True) -> None:
        async with self.lock:
            self.state = SystemState.STOPPED
            self.state_reason = f"Plazo Fijo detenido: {reason}"
            self._log("warning", self.state_reason)

    async def kill(self) -> None:
        await self.stop("KILL SWITCH manual")

    async def reset(self) -> None:
        async with self.lock:
            self.principal = self.cfg.capital_ars
            self.realized_interest = 0.0
            self.cycle_number = 1
            now = self._now()
            self.started_at = now
            self.cycle_started_at = now
            self.trades.clear()
            self.activity.clear()
            self.equity_curve.clear()
            self.state = SystemState.RUNNING
            self.state_reason = (
                f"Reiniciado desde $1.000.000 · Plazo Fijo {self.cfg.bank} ({self.cfg.term_days}d · TNA {self.cfg.tna:.2%})"
            )
            self._record_equity()
            self._log(
                "info",
                f"Plazo Fijo {self.cfg.bank} reiniciado en Día 1 con ${self.principal:,.2f} ARS (TNA {self.cfg.tna:.2%}).",
            )

    async def run_instrument_analysis(self) -> dict:
        return {"executed": True, "desk_id": self.desk_id}

    async def scheduler_loop(self) -> None:
        await self.start(manual=False)
        while True:
            try:
                async with self.lock:
                    self._check_maturity()
                    if self.state == SystemState.RUNNING:
                        self._record_equity()
            except Exception as e:
                self._log("error", f"Error en ciclo Plazo Fijo: {e!r}")
            await asyncio.sleep(15)

    # ------------------------------------------------------------------ proyecciones
    def projections(self) -> List[dict]:
        """Tabla de proyección de interés compuesto renovando cada 30 días."""
        out = []
        base = self.cfg.capital_ars
        for days, label in [(1, "1 día"), (7, "7 días"), (15, "15 días"), (30, "30 días (1 ciclo)"),
                            (90, "90 días (3 ciclos)"), (180, "180 días (6 ciclos)"), (365, "365 días (TEA anual)")]:
            full_cycles = days // self.cfg.term_days
            rem_days = days % self.cfg.term_days
            val = base * ((1.0 + self.cycle_rate) ** full_cycles)
            val *= (1.0 + self.daily_rate * rem_days)
            gain = val - base
            out.append({
                "days": days,
                "label": label,
                "equity_ars": round(val, 2),
                "gain_ars": round(gain, 2),
                "gain_pct": round((gain / base) * 100, 3),
            })
        return out

    # ------------------------------------------------------------------ snapshot UI
    def snapshot(self, full_curve: bool = False) -> dict:
        now = self._now()
        days_in_cycle = self._days_in_cycle()
        days_remaining = max(0, self.cfg.term_days - days_in_cycle)
        maturity_dt = (self.cycle_started_at + timedelta(days=self.cfg.term_days)) if self.cycle_started_at else None
        curve = list(self.equity_curve)
        eq = self.equity
        dpnl = self.day_pnl
        tpnl = self.total_pnl
        cap = self.cfg.capital_ars

        return {
            "ts": time.time(),
            "desk_id": self.desk_id,
            "desk_name": self.cfg.name,
            "strategy_mode": "fixed_deposit",
            "currency": "ARS",
            "fx_rate": 1.0,
            "capital_base_ars": cap,
            "state": self.state.value,
            "state_reason": self.state_reason,
            "mode": f"BENCHMARK ({self.cfg.bank} · TNA {self.cfg.tna:.2%})",
            "live": False,
            "broker": self.cfg.bank,
            "feed": "tasa_fija_bcra",
            "session": {
                "is_trading_day": True,
                "is_open": True,
                "phase": "CONTINUOUS",
                "entries_allowed": False,
                "must_flatten": False,
                "now": now.isoformat(),
                "reason": f"Devengamiento diario continuo ({self.cfg.term_days}d renovables)",
            },
            "capital": cap,
            "kpis": {
                "equity": eq,
                "day_pnl": dpnl,
                "day_pnl_pct": dpnl / self.principal if self.principal else 0.0,
                "total_pnl": tpnl,
                "total_pnl_pct": tpnl / cap if cap else 0.0,
                "pnl": dpnl,
                "pnl_pct": dpnl / self.principal if self.principal else 0.0,
                "equity_ars": eq,
                "day_pnl_ars": dpnl,
                "total_pnl_ars": tpnl,
                "realized": round(self.realized_interest, 2),
                "unrealized": round(self.accrued_interest, 2),
                "trades": len(self.trades),
                "win_rate": 1.0,
                "profit_factor": 999.0,
                "avg_win": round(self.cycle_interest_ars, 2),
                "avg_loss": 0.0,
                "exposure": round(self.principal, 2) if self.state == SystemState.RUNNING else 0.0,
                "exposure_pct": 1.0 if self.state == SystemState.RUNNING else 0.0,
                "fees": 0.0,
                "fees_ars": 0.0,
            },
            "fixed_deposit": {
                "bank": self.cfg.bank,
                "product": f"Plazo Fijo Tradicional {self.cfg.term_days} días (Digital)",
                "principal_ars": round(self.principal, 2),
                "tna_pct": round(self.cfg.tna * 100, 2),
                "tem_30d_pct": round(self.cycle_rate * 100, 3),
                "tea_pct": round(self.tea * 100, 2),
                "term_days": self.cfg.term_days,
                "auto_renew": self.cfg.auto_renew,
                "cycle_number": self.cycle_number,
                "days_in_cycle": days_in_cycle,
                "days_remaining": days_remaining,
                "total_days_active": self._total_days_active(),
                "daily_interest_ars": round(self.daily_interest_ars, 2),
                "cycle_interest_ars": round(self.cycle_interest_ars, 2),
                "accrued_interest_ars": round(self.accrued_interest, 2),
                "realized_interest_ars": round(self.realized_interest, 2),
                "started_at": self.started_at.isoformat() if self.started_at else None,
                "cycle_started_at": self.cycle_started_at.isoformat() if self.cycle_started_at else None,
                "maturity_at": maturity_dt.isoformat() if maturity_dt else None,
                "projections": self.projections(),
            },
            "risk": {"gate": {}, "limits": {"max_holding_minutes": 0, "round_trip_cost_pct": 0.0}},
            "mood": {"regime": "CALM", "score": 0, "entries_allowed": False, "size_multiplier": 0,
                     "anomalies": [], "reason": "Tasa fija garantizada en pesos (volatilidad 0%)"},
            "sleeves": [],
            "positions": [],
            "assessments": [],
            "decisions": [],
            "activity": list(self.activity)[:60],
            "trades": list(reversed(self.trades[-50:])),
            "equity_curve": curve if full_curve else curve[-600:],
            "agents": [{
                "name": "plazo_fijo_galicia",
                "title": f"Gestor Plazo Fijo {self.cfg.bank} ({self.cfg.term_days}d)",
                "mission": f"Constituir y renovar automáticamente ${cap:,.0f} ARS a {self.cfg.term_days} días en {self.cfg.bank} "
                           f"(TNA {self.cfg.tna:.2%} · TEA {self.tea:.2%}) como referencia diaria libre de riesgo de mercado.",
                "skills": [],
            }],
            "minute": self._total_days_active(),
            "ticks": len(curve),
        }
