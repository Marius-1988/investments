"""Agente principal: Analista Jefe de Mercado (supervisor con poder de veto).

Prioridad absoluta: preservar capital. Ninguna orden llega al mercado sin su aprobación.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional

from ..indicators import returns, stdev, zscore
from ..market_hours import MarketCalendar, SessionStatus
from ..market_state import MarketState
from ..models import Decision, OrderProposal, Position, Regime, Side, Trade
from .base import Agent

CONFIRM_SIZE = {Regime.CALM: 1.0, Regime.TRENDING_UP: 1.0, Regime.VOLATILE: 0.5}
CONFIRM_SIZE_LONG_TERM = {Regime.CALM: 1.0, Regime.TRENDING_UP: 0.8, Regime.VOLATILE: 0.6, Regime.TRENDING_DOWN: 0.7}


@dataclass
class DayStats:
    start_equity: float
    peak_equity: float
    realized: float = 0.0
    gross_total: float = 0.0
    daily_fees: float = 0.0
    trades: int = 0
    wins: int = 0
    gross_win: float = 0.0
    gross_loss: float = 0.0
    consecutive_losses: int = 0
    cooldown_until_minute: int = -1
    trade_minutes: Deque[int] = field(default_factory=lambda: deque(maxlen=500))
    halted_reason: Optional[str] = None
    profit_locked: bool = False
    positive_day_protected: bool = False
    dynamic_profit_floor_pct: float = 0.0
    symbol_cooldown: Dict[str, int] = field(default_factory=dict)   # símbolo -> minuto hasta el que no se re-entra


class ChiefMarketAnalyst(Agent):
    name = "chief"
    title = "Analista Jefe de Mercado"
    mission = ("Validar y controlar cada decisión de los subagentes priorizando perder lo menos posible: "
               "márgenes de ganancia claros, cortes máximos/mínimos, lectura del ánimo del mercado y "
               "bloqueo de ventanas horarias de alto riesgo.")
    skills = ["chief-market-analyst"]

    def __init__(self, settings, log_fn, calendar: MarketCalendar):
        super().__init__(settings, log_fn)
        self.calendar = calendar
        self.day = DayStats(settings.capital_ars, settings.capital_ars)
        self.regime_hist: Deque[Regime] = deque(maxlen=10)
        self.mood: dict = {"regime": Regime.WARMUP.value, "score": 0, "entries_allowed": False,
                           "size_multiplier": 0, "anomalies": [], "reason": "Calentando indicadores"}
        self.symbol_sectors: Dict[str, str] = {i.symbol: getattr(i, "sector", "GENERAL") for i in settings.universe}

    # ------------------------------------------------------------------ día
    def reset_day(self, equity: float) -> None:
        self.day = DayStats(equity, equity)
        self.regime_hist.clear()
        self.log(f"Nuevo día operativo. Equity inicial ${equity:,.0f}", "info")

    # ------------------------------------------------------------------ sesión
    def session(self, simulated: bool) -> SessionStatus:
        st = self.calendar.status()
        if simulated and self.settings.market_hours.ignore_schedule_in_simulation:
            return SessionStatus(True, True, "SIMULATION", True, False, st.now, None, None,
                                 "Simulación: horario ignorado (configurable)")
        return st

    # ------------------------------------------------------------------ ánimo de mercado
    def assess_mood(self, market: MarketState) -> dict:
        m = self.settings.mood
        idx = list(market.index)
        if len(idx) < 31:
            self.mood = {"regime": Regime.WARMUP.value, "score": 0, "entries_allowed": False, "size_multiplier": 0,
                         "anomalies": [], "reason": f"Calentando ({len(idx)}/31 velas)", "breadth": None,
                         "vol_ratio": None, "index_z": None, "trend_15m_pct": None, "spread_ratio": None}
            return self.mood
        rets = returns(idx[-61:])
        z = zscore(rets[-1], rets[:-1])
        vol_l = stdev(rets) or 1e-9
        vol_ratio = stdev(rets[-10:]) / vol_l
        trend = idx[-1] / idx[-16] - 1

        ups, total = 0, 0
        for s in market.symbols:
            c = market.closes(s)
            if len(c) > 5:
                total += 1
                ups += 1 if c[-1] > c[-6] else 0
        breadth = ups / total if total else 0.5

        ratios = []
        for s in market.symbols:
            sp = list(market.spreads[s])
            if len(sp) > 20:
                base = sum(sp[:-5]) / len(sp[:-5])
                if base > 0:
                    ratios.append((sum(sp[-5:]) / 5) / base)
        spread_ratio = sum(ratios) / len(ratios) if ratios else 1.0

        anomalies = []
        if abs(z) > m.chaotic_index_z:
            anomalies.append(f"Movimiento del índice de {z:+.1f}σ en 1 minuto")
        if vol_ratio > m.chaotic_vol_ratio:
            anomalies.append(f"Volatilidad x{vol_ratio:.1f} sobre su media")
        if spread_ratio > m.spread_widening_ratio:
            anomalies.append(f"Spreads ensanchados x{spread_ratio:.1f} (liquidez en retirada)")

        if anomalies and (abs(z) > m.chaotic_index_z or vol_ratio > m.chaotic_vol_ratio
                          or spread_ratio > m.spread_widening_ratio * 1.5):
            regime = Regime.CHAOTIC
        elif vol_ratio > m.volatile_vol_ratio or spread_ratio > m.spread_widening_ratio:
            regime = Regime.VOLATILE
        elif trend > 0.003 and breadth >= 0.55:
            regime = Regime.TRENDING_UP
        elif trend < -0.003 and breadth <= 0.45:
            regime = Regime.TRENDING_DOWN
        else:
            regime = Regime.CALM

        self.regime_hist.append(regime)
        flips = sum(1 for a, b in zip(list(self.regime_hist)[:-1], list(self.regime_hist)[1:]) if a != b)
        if flips >= m.regime_flip_limit and regime != Regime.CHAOTIC:
            anomalies.append(f"{flips} cambios de régimen en {len(self.regime_hist)} ticks: mercado difícil de diagnosticar")
            regime = Regime.UNCERTAIN

        score = max(-100.0, min(100.0, trend * 10000 * 0.5 + (breadth - 0.5) * 100 - max(0.0, vol_ratio - 1) * 30))
        is_long_term = getattr(self.settings, "strategy_mode", "intraday") == "long_term"
        if is_long_term:
            size_mult = CONFIRM_SIZE_LONG_TERM.get(regime, 0.0)
            entries = size_mult > 0
            reason = {
                Regime.CALM: "Mercado tranquilo: acumulación selectiva en puntas bajas",
                Regime.TRENDING_UP: "Tendencia alcista: compras selectivas en retrocesos",
                Regime.TRENDING_DOWN: "Retroceso amplio: ventana de compra a descuento (largo plazo)",
                Regime.VOLATILE: "Volatilidad elevada: acumulación gradual al 60%",
                Regime.CHAOTIC: "Dislocación extrema: se pausan compras nuevas",
                Regime.UNCERTAIN: "Régimen inestable: se pausan compras nuevas",
            }[regime]
        else:
            size_mult = CONFIRM_SIZE.get(regime, 0.0)
            entries = size_mult > 0 and breadth >= m.min_breadth_for_longs
            reason = {
                Regime.CALM: "Mercado tranquilo: operar con tamaño normal",
                Regime.TRENDING_UP: "Tendencia alcista amplia: favorable para largos",
                Regime.TRENDING_DOWN: "Tendencia bajista amplia: sin largos (long-only)",
                Regime.VOLATILE: "Volatilidad elevada: tamaño reducido al 50%",
                Regime.CHAOTIC: "Comportamiento anómalo: se frena la operación",
                Regime.UNCERTAIN: "Cambios difíciles de diagnosticar: se frenan entradas",
            }[regime]
            if size_mult > 0 and not entries:
                reason += f" | amplitud baja ({breadth:.0%})"

        prev = self.mood.get("regime")
        self.mood = {"regime": regime.value, "score": round(score, 1), "entries_allowed": entries,
                     "size_multiplier": size_mult if entries else 0, "anomalies": anomalies, "reason": reason,
                     "breadth": round(breadth, 3), "vol_ratio": round(vol_ratio, 2), "index_z": round(z, 2),
                     "trend_15m_pct": round(trend * 100, 3), "spread_ratio": round(spread_ratio, 2)}
        if prev != regime.value:
            lvl = "warning" if regime in (Regime.CHAOTIC, Regime.UNCERTAIN, Regime.TRENDING_DOWN) else "info"
            self.log(f"Régimen de mercado: {prev} → {regime.value}. {reason}", lvl)
        return self.mood

    # ------------------------------------------------------------------ eficiencia viva costos vs ganancia
    def live_cost_efficiency(self) -> dict:
        """Evalúa en vivo la relación ganancia bruta promedio vs costos por operación.
        - Si la ganancia supera holgadamente a los costos => ESTIMULADO (opera fluido sin techo rígido).
        - Si hay desgaste por costos => AJUSTADO (NO frena el día; sube exigencia de margen y confianza).
        """
        r, d = self.settings.risk, self.day
        min_t = getattr(r, "cost_efficiency_min_trades", 3)
        base_ratio = r.min_reward_cost_ratio
        trades = d.trades
        avg_gross = (d.gross_total / trades) if trades else 0.0
        avg_fee = (d.daily_fees / trades) if trades else 0.0
        avg_net = (d.realized / trades) if trades else 0.0
        gross_to_fee = (d.gross_total / d.daily_fees) if d.daily_fees > 0 else None

        if trades < min_t or gross_to_fee is None:
            status = "WARMUP"
            req_ratio = base_ratio
            conf_delta = 0.0
            size_mult = 1.0
            note = f"Base inicial ({trades}/{min_t} ops para calibración viva)"
        elif d.realized > 0 and gross_to_fee >= 2.0:
            status = "ESTIMULADO"
            req_ratio = base_ratio
            conf_delta = 0.0
            size_mult = 1.0
            note = f"Ganancia bruta {gross_to_fee:.1f}x costos: operatoria estimulada sin techo"
        elif d.realized >= 0 or gross_to_fee >= 1.2:
            status = "NORMAL"
            req_ratio = base_ratio
            conf_delta = 0.0
            size_mult = 1.0
            note = f"Eficiencia equilibrada ({gross_to_fee:.1f}x costos)"
        else:
            status = "AJUSTADO"
            req_ratio = round(base_ratio * 1.50, 2)
            conf_delta = 0.12
            size_mult = 0.65
            note = f"Desgaste por costos ({gross_to_fee:.1f}x): exige setups A+ (+{conf_delta:.2f} conf., {req_ratio:.1f}x margen) sin frenar el día"

        return {
            "status": status,
            "trades": trades,
            "avg_gross": round(avg_gross, 2),
            "avg_fee": round(avg_fee, 2),
            "avg_net": round(avg_net, 2),
            "gross_to_fee": round(gross_to_fee, 2) if gross_to_fee is not None else None,
            "req_cost_ratio": req_ratio,
            "conf_delta": conf_delta,
            "size_mult": size_mult,
            "note": note,
        }

    # ------------------------------------------------------------------ circuit breakers
    def risk_gate(self, equity: float) -> dict:
        r = self.settings.risk
        d = self.day
        d.peak_equity = max(d.peak_equity, equity)
        day_pnl = equity - d.start_equity
        day_pnl_pct = day_pnl / d.start_equity if d.start_equity else 0
        peak_pnl_pct = (d.peak_equity - d.start_equity) / d.start_equity if d.start_equity else 0
        dd_pct = (d.peak_equity - equity) / d.peak_equity if d.peak_equity else 0
        is_long_term = getattr(self.settings, "strategy_mode", "intraday") == "long_term"
        halt, flatten, reasons = False, False, []
        if day_pnl_pct <= -r.daily_max_loss_pct:
            halt = flatten = True
            reasons.append(f"Pérdida diaria {day_pnl_pct:.2%} alcanzó el límite (-{r.daily_max_loss_pct:.2%})")
        if dd_pct >= r.max_drawdown_pct:
            halt = flatten = True
            reasons.append(f"Drawdown intradiario {dd_pct:.2%} ≥ {r.max_drawdown_pct:.2%}")
        if r.daily_profit_lock_pct > 0 and day_pnl_pct >= r.daily_profit_lock_pct and not d.profit_locked:
            d.profit_locked = True
            self.log(f"Objetivo diario alcanzado (+{day_pnl_pct:.2%}). Se bloquean entradas y se protege la ganancia.", "success")

        # Piso móvil de ganancia (Trailing Profit Floor - SIN techo fijo de ganancia)
        trig = getattr(r, "positive_day_protect_trigger_pct", 0.005)
        base_floor = getattr(r, "positive_day_floor_pct", 0.0015)
        keep_ratio = getattr(r, "trailing_profit_keep_ratio", 0.60)
        if not is_long_term and day_pnl_pct >= trig:
            new_floor = max(d.dynamic_profit_floor_pct, base_floor, peak_pnl_pct * keep_ratio)
            if not d.positive_day_protected:
                d.positive_day_protected = True
                d.dynamic_profit_floor_pct = new_floor
                self.log(
                    f"Piso móvil de ganancia ACTIVO (+{day_pnl_pct:.2%}): protege +{new_floor:.2%} y sigue subiendo sin techo.",
                    "success",
                )
            elif new_floor > d.dynamic_profit_floor_pct + 0.001:
                d.dynamic_profit_floor_pct = new_floor
                self.log(f"Piso móvil elevado a +{new_floor:.2%} (pico del día +{peak_pnl_pct:.2%}).", "success")

        if not is_long_term and d.positive_day_protected and not d.profit_locked and day_pnl_pct <= d.dynamic_profit_floor_pct:
            d.profit_locked = True
            flatten = True
            reasons.append(
                f"Piso móvil de ganancia (+{d.dynamic_profit_floor_pct:.2%}) alcanzado desde pico (+{peak_pnl_pct:.2%}): se asegura el día en verde"
            )
            self.log(
                f"Piso móvil (+{d.dynamic_profit_floor_pct:.2%}) activado: se cierran posiciones y se asegura ganancia positiva.",
                "success",
            )

        max_fees = getattr(r, "max_daily_fees_pct", 0.0)
        daily_fees_pct = (d.daily_fees / d.start_equity) if d.start_equity else 0.0
        eff = self.live_cost_efficiency()
        return {"halt": halt, "flatten": flatten, "reasons": reasons, "day_pnl": day_pnl, "day_pnl_pct": day_pnl_pct,
                "peak_pnl_pct": peak_pnl_pct, "drawdown_pct": dd_pct, "profit_locked": d.profit_locked,
                "positive_day_protected": d.positive_day_protected,
                "dynamic_profit_floor_pct": d.dynamic_profit_floor_pct,
                "cost_efficiency": eff,
                "daily_fees": round(d.daily_fees, 2),
                "daily_fees_pct": daily_fees_pct,
                "daily_fees_used": min(1.0, max(0.0, daily_fees_pct / max_fees)) if max_fees > 0 else 0.0,
                "daily_loss_used": min(1.0, max(0.0, -day_pnl_pct / r.daily_max_loss_pct)),
                "drawdown_used": min(1.0, dd_pct / r.max_drawdown_pct)}

    # ------------------------------------------------------------------ validación de propuestas
    def validate(self, p: OrderProposal, *, minute: int, session: SessionStatus, gate: dict,
                 equity: float, exposure: float, entries_enabled: bool,
                 open_positions: Optional[List[Position]] = None) -> Decision:
        r, s = self.settings.risk, p.signal
        is_long_term = getattr(self.settings, "strategy_mode", "intraday") == "long_term"
        eff = self.live_cost_efficiency()
        fails: List[str] = []
        if not entries_enabled:
            fails.append("Sistema sin entradas habilitadas (pausa/stop)")
        if not session.entries_allowed:
            fails.append(f"Horario: {session.reason}")
        if gate["halt"] or self.day.halted_reason:
            fails.append("Circuit breaker activo")
        if gate["profit_locked"]:
            fails.append("Ganancia diaria asegurada (piso móvil / profit lock)")
        if minute < self.day.cooldown_until_minute:
            fails.append(f"Enfriamiento tras {r.max_consecutive_losses} pérdidas seguidas")
        if minute < self.day.symbol_cooldown.get(s.symbol, -1):
            fails.append(f"{s.symbol} en enfriamiento tras pérdida (evita 'revancha')")
        max_day_trades = getattr(r, "max_trades_per_day", 0)
        if max_day_trades > 0 and self.day.trades >= max_day_trades:
            fails.append(f"Límite de {max_day_trades} operaciones/día alcanzado")
        if r.max_trades_per_hour > 0:
            recent = [t for t in self.day.trade_minutes if minute - t < 60]
            if len(recent) >= r.max_trades_per_hour:
                fails.append(f"Límite de {r.max_trades_per_hour} operaciones/hora")
        # Tope fijo de comisiones SOLO si se configuró explícitamente > 0
        max_fees_pct = getattr(r, "max_daily_fees_pct", 0.0)
        if max_fees_pct > 0:
            max_fees_abs = max_fees_pct * self.day.start_equity
            if self.day.daily_fees + p.est_round_trip_cost > max_fees_abs:
                fails.append(f"Presupuesto diario de costos alcanzado (${self.day.daily_fees:,.0f} + ${p.est_round_trip_cost:,.0f} > ${max_fees_abs:,.0f})")
        # Filtro de correlación sectorial (máx 1 posición simultánea por sector)
        sym_sec = self.symbol_sectors.get(s.symbol, "GENERAL")
        if open_positions and sym_sec != "GENERAL":
            for op in open_positions:
                if op.symbol != s.symbol and self.symbol_sectors.get(op.symbol, "GENERAL") == sym_sec:
                    fails.append(f"Sector '{sym_sec}' ya tiene posición activa en {op.symbol} (filtro anti-correlación)")
                    break
        if not self.mood.get("entries_allowed"):
            fails.append(f"Ánimo de mercado: {self.mood.get('reason')}")
        if not is_long_term and eff["status"] == "AJUSTADO" and self.mood.get("regime") == Regime.VOLATILE.value:
            fails.append("Eficiencia AJUSTADA: se evitan entradas en régimen VOLATILE hasta recuperar margen sobre costos")
        if s.side == Side.SELL and not self.settings.allow_short:
            fails.append("Ventas en corto deshabilitadas")
        req_conf = min(0.95, r.min_confidence + eff["conf_delta"])
        if s.confidence < req_conf:
            extra = f" (ajustada por eficiencia {eff['status']})" if eff["conf_delta"] > 0 else ""
            fails.append(f"Confianza {s.confidence:.2f} < {req_conf:.2f}{extra}")
        if s.reward_risk < r.min_reward_risk:
            fails.append(f"Beneficio/riesgo {s.reward_risk:.2f} < {r.min_reward_risk}")
        min_target = getattr(r, "min_target_pct", 0.020)
        if s.target_pct < min_target:
            fails.append(f"Objetivo {s.target_pct:.2%} < {min_target:.2%} mínimo requerido")
        cost = self.settings.costs.round_trip
        req_cost_ratio = eff["req_cost_ratio"]
        if s.target_pct < req_cost_ratio * cost:
            fails.append(f"Objetivo {s.target_pct:.2%} no cubre {req_cost_ratio:.1f}x costos ({cost:.2%}) [{eff['status']}]")
        if s.spread_pct > r.max_spread_pct:
            fails.append(f"Spread {s.spread_pct:.2%} > {r.max_spread_pct:.2%}")
        stretch = s.features.get("stretch_atr", 0)
        if not is_long_term and stretch > 2.5:
            fails.append(f"Precio sobreextendido ({stretch:.1f} ATR sobre VWAP): no se persigue la puja")
        if not is_long_term and abs(s.features.get("last_bar_ret", 0)) > 2.5 * s.features.get("atr_pct", 1):
            fails.append("Vela de 1m anómala: posible spike, se espera confirmación")
        if exposure + p.notional > r.max_total_exposure_pct * equity:
            fails.append(f"Exposición total superaría {r.max_total_exposure_pct:.0%} del capital")

        if fails:
            return Decision(p.id, s.symbol, False, self.name, fails)

        qty = p.quantity
        frac = getattr(self.settings, "allow_fractional_qty", False)
        mult = self.mood.get("size_multiplier", 1.0) * eff["size_mult"]
        if mult < 1.0:
            qty = round(qty * mult, 4) if frac else math.floor(qty * mult)
            if (frac and qty < 0.001) or (not frac and qty < 1):
                return Decision(p.id, s.symbol, False, self.name, ["Tamaño reducido por volatilidad/eficiencia < mínimo"])

        # Si el piso móvil está activo y la eficiencia NO está estimulada, acota el riesgo al colchón;
        # si viene ESTIMULADO (ganando bien sobre costos), deja correr el tamaño completo para maximizar ganancias
        if not is_long_term and self.day.positive_day_protected and eff["status"] != "ESTIMULADO":
            floor = self.day.dynamic_profit_floor_pct or getattr(r, "positive_day_floor_pct", 0.002)
            cushion = equity - self.day.start_equity * (1 + floor)
            unit_loss = (s.entry - s.stop) + s.entry * cost
            if unit_loss > 0 and cushion > 0:
                max_qty_safe = round(cushion / unit_loss, 4) if frac else math.floor(cushion / unit_loss)
                if (frac and max_qty_safe >= 0.001) or (not frac and max_qty_safe >= 1):
                    qty = min(qty, max_qty_safe)

        qty_str = f"{qty:.4f}" if frac else f"{int(qty)}"
        ok = [f"✔ {s.symbol} x{qty_str} @ {s.entry:,.2f} | SL {s.stop:,.2f} ({(s.stop / s.entry - 1):.2%}) | "
              f"TP {s.target:,.2f} (+{s.target_pct:.2%}) | B/R {s.reward_risk:.1f} | conf {s.confidence:.2f} | "
              f"eficiencia {eff['status']} | régimen {self.mood.get('regime')}"]
        if qty != p.quantity:
            ok.append(f"Tamaño ajustado {p.quantity}→{qty_str} por régimen/eficiencia/piso móvil")
        return Decision(p.id, s.symbol, True, self.name, ok, adjusted_quantity=qty)

    # ------------------------------------------------------------------ supervisión continua
    def supervise(self, session: SessionStatus, gate: dict) -> List[dict]:
        is_long_term = getattr(self.settings, "strategy_mode", "intraday") == "long_term"
        actions = []
        if gate["halt"] and not self.day.halted_reason:
            self.day.halted_reason = "; ".join(gate["reasons"])
            actions.append({"action": "HALT", "reason": self.day.halted_reason})
        elif gate.get("flatten"):
            actions.append({"action": "FLATTEN_ALL", "reason": "; ".join(gate.get("reasons", ["Resguardo de capital"]))})
        if not is_long_term and session.must_flatten:
            actions.append({"action": "FLATTEN_ALL", "reason": session.reason})
        regime = self.mood.get("regime")
        index_z = self.mood.get("index_z") or 0.0
        spread_ratio = self.mood.get("spread_ratio") or 1.0
        # En largo plazo NUNCA liquidar por ruido de 1 minuto; en intradiario solo liquidar en desplome bajista o retiro extremo de liquidez
        if not is_long_term and regime == Regime.CHAOTIC.value:
            severe_drop = index_z <= -self.settings.mood.chaotic_index_z
            liquidity_crash = spread_ratio > self.settings.mood.spread_widening_ratio * 1.5
            if severe_drop or liquidity_crash:
                actions.append({"action": "FLATTEN_ALL", "reason": "Régimen CAÓTICO bajista: " + "; ".join(self.mood.get("anomalies", []))})
            else:
                actions.append({"action": "TIGHTEN_STOPS", "reason": "Volatilidad elevada (protege ganancias sobre break-even)"})
        elif regime in (Regime.UNCERTAIN.value, Regime.TRENDING_DOWN.value) or gate["profit_locked"]:
            actions.append({"action": "TIGHTEN_STOPS", "reason": f"Proteger ganancias ({regime})"})
        return actions

    def on_trade_closed(self, trade: Trade, minute: int) -> None:
        d, r = self.day, self.settings.risk
        d.trades += 1
        d.gross_total += trade.gross_pnl
        d.realized += trade.net_pnl
        d.daily_fees += trade.fees
        d.trade_minutes.append(minute)
        if trade.net_pnl > 0:
            d.wins += 1
            d.gross_win += trade.net_pnl
            d.consecutive_losses = 0
        else:
            d.gross_loss += -trade.net_pnl
            d.consecutive_losses += 1
            d.symbol_cooldown[trade.symbol] = minute + r.symbol_cooldown_minutes
            if d.consecutive_losses >= r.max_consecutive_losses:
                d.cooldown_until_minute = minute + r.cooldown_minutes_after_losses
                self.log(f"{d.consecutive_losses} pérdidas consecutivas: enfriamiento de "
                         f"{r.cooldown_minutes_after_losses} min", "warning")
                d.consecutive_losses = 0
