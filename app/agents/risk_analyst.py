"""Subagente: Analista de Riesgo de la Operación (ventana corta 1-5 minutos)."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..indicators import atr, ema, returns, rsi, stdev, vwap, zscore
from ..market_state import MarketState
from ..models import RiskLevel, Side, Signal
from .base import Agent

MIN_BARS = 30


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class ShortTermRiskAnalyst(Agent):
    name = "risk_analyst"
    title = "Analista de Riesgo (1-5 min)"
    mission = ("Medir el riesgo de cada activo en ventana de 1 a 5 minutos, clasificarlo (LOW/MEDIUM/HIGH) "
               "y proponer sólo setups con ventaja estadística después de costos.")
    skills = ["short-term-risk-analyst"]

    # umbrales de volatilidad por minuto (desvío de retornos 1m)
    VOL_LOW = 0.0012
    VOL_HIGH = 0.0028

    def __init__(self, settings, log_fn, static_risk: Dict[str, str]):
        super().__init__(settings, log_fn)
        if getattr(settings, "strategy_mode", "intraday") == "long_term":
            self.title = "Analista de Oportunidades (Largo Plazo · Compra en Mínimos)"
            self.mission = ("Buscar día a día puntas bajas y retrocesos a descuento en líderes del S&P 500 "
                            "para comprar barato y retener días o semanas hasta capturar una gran diferencia de precio.")
        else:
            min_m, max_m = settings.risk.min_holding_minutes, settings.risk.max_holding_minutes
            self.title = f"Analista de Riesgo ({min_m}-{max_m} min)"
            self.mission = (f"Medir el riesgo de cada activo en ventana intradiaria de {min_m} a {max_m} minutos, "
                            "clasificarlo (LOW/MEDIUM/HIGH) y proponer sólo setups que superen ampliamente los costos.")
        self.static_risk = {s: RiskLevel(r) for s, r in static_risk.items()}
        self.last_assessments: List[dict] = []

    def _dynamic_level(self, vol: float) -> RiskLevel:
        if vol < self.VOL_LOW:
            return RiskLevel.LOW
        if vol < self.VOL_HIGH:
            return RiskLevel.MEDIUM
        return RiskLevel.HIGH

    def assess(self, symbol: str, market: MarketState) -> Tuple[Optional[dict], Optional[Signal]]:
        bars = list(market.bars[symbol])
        q = market.quotes.get(symbol)
        if len(bars) < MIN_BARS or q is None:
            return None, None
        r = self.settings.risk
        closes = [b.close for b in bars]
        rets = returns(closes[-61:])
        vol = stdev(rets[-30:])
        vol_long = stdev(rets) or vol or 1e-9
        vol_ratio = (stdev(rets[-10:]) / vol_long) if vol_long else 1.0
        a = atr(bars[-16:], 14) or closes[-1] * 0.001
        atr_pct = a / closes[-1]
        static = self.static_risk.get(symbol, RiskLevel.MEDIUM)
        dynamic = self._dynamic_level(vol)
        level = static if static.rank >= dynamic.rank else dynamic   # el más conservador de ambos

        ef, es = ema(closes[-40:], 5), ema(closes[-40:], 20)
        rsi_v = rsi(closes, 14)
        vw = vwap(bars[-60:])
        mom3 = closes[-1] / closes[-4] - 1
        vol_z = zscore(bars[-1].volume, [b.volume for b in bars[-30:-1]])
        spread = q.spread_pct
        stretch = (q.ask - vw) / a if a else 0.0         # cuántos ATR por encima del VWAP (anti-persecución)

        risk_score = (_clamp(vol / 0.004, 0, 1) * 45 + _clamp(spread / r.max_spread_pct, 0, 1) * 20
                      + _clamp((vol_ratio - 1) / 1.5, 0, 1) * 20 + (15 if vol_z < -1 else 0))

        is_long_term = getattr(self.settings, "strategy_mode", "intraday") == "long_term"
        entry = q.ask
        min_target_pct = getattr(r, "min_target_pct", 0.020)
        cost = self.settings.costs.round_trip
        signal: Optional[Signal] = None

        if is_long_term:
            # Estrategia LARGO PLAZO (S&P 500): buscar puntas bajas / retrocesos a descuento para acumular
            highs_w = [b.high for b in bars[-90:]]
            lows_w = [b.low for b in bars[-90:]]
            hi_w, lo_w = max(highs_w), min(lows_w)
            rng_w = max(hi_w - lo_w, 1e-9)
            range_pos = (closes[-1] - lo_w) / rng_w          # 0.0 = mínimo del rango, 1.0 = máximo
            pullback_pct = (hi_w - closes[-1]) / hi_w if hi_w else 0.0
            rebound_ok = closes[-1] >= min(closes[-4:]) and closes[-1] >= bars[-1].open * 0.9985

            conds = [
                ("Cerca de punta baja del rango (≤ 38%)", range_pos <= 0.38, 0.26),
                ("Precio a descuento respecto al VWAP", closes[-1] <= vw * 1.002, 0.20),
                ("RSI en zona de sobreventa / valor (≤ 46)", rsi_v <= 46, 0.20),
                ("Estabilización / piso en mínimo local", rebound_ok or mom3 > -0.001, 0.14),
                ("Volatilidad controlada (sin pánico extremo)", vol_ratio < 2.2, 0.10),
                ("Spread aceptable", spread <= r.max_spread_pct, 0.10),
            ]
            confidence = sum(w for _, ok, w in conds if ok)
            rationale = [("✔ " if ok else "✘ ") + label for label, ok, _ in conds]

            stop_dist = max(r.stop_atr_mult * a, entry * 0.020)
            stop = entry - stop_dist
            target_dist = max(entry * min_target_pct, r.take_profit_rr * stop_dist)
            target = entry + target_dist
            target_pct = (target - entry) / entry
            edge_vs_cost = target_pct / cost if cost else 99
            horizon = 0  # sin límite de tiempo: retiene días o semanas

            if confidence >= r.min_confidence and range_pos <= 0.45 and closes[-1] <= vw * 1.005 and target_pct >= min_target_pct:
                signal = Signal(symbol, Side.BUY, entry, stop, target, horizon, round(confidence, 3), level,
                                round(risk_score, 1), a, spread, rationale,
                                {"rsi": rsi_v, "vol_1m": vol, "vol_ratio": vol_ratio, "atr_pct": atr_pct,
                                 "vwap": vw, "stretch_atr": stretch, "mom3": mom3, "vol_z": vol_z,
                                 "range_pos": range_pos, "pullback_pct": pullback_pct,
                                 "last_bar_ret": rets[-1] if rets else 0.0})
            trend_label = "DIP_LOW" if range_pos <= 0.38 else ("UP" if ef > es else "DOWN")
        else:
            # Estrategia INTRADIARIA (BYMA): ventana 30-120 min con filtro estricto de tendencia y costos
            conds = [
                ("Tendencia EMA5 > EMA20", ef > es, 0.22),
                ("Precio sobre VWAP", closes[-1] > vw, 0.18),
                ("RSI en zona de impulso (52-70)", 52 <= rsi_v <= 70, 0.15),
                ("Momentum 3m positivo", mom3 > 0, 0.15),
                ("Volumen acompaña", vol_z > 0, 0.10),
                ("Volatilidad estable", vol_ratio < 1.6, 0.10),
                ("Spread aceptable", spread <= r.max_spread_pct, 0.10),
            ]
            confidence = sum(w for _, ok, w in conds if ok)
            rationale = [("✔ " if ok else "✘ ") + label for label, ok, _ in conds]

            stop_dist = max(r.stop_atr_mult * a, entry * 0.008)
            stop = entry - stop_dist
            target_dist = max(entry * min_target_pct, r.take_profit_rr * stop_dist)
            target = entry + target_dist
            target_pct = (target - entry) / entry
            edge_vs_cost = target_pct / cost if cost else 99
            horizon = int(_clamp(round(((target - entry) / a) ** 2 / 2), r.min_holding_minutes, r.max_holding_minutes or 120))

            if confidence >= r.min_confidence and ef > es and mom3 > 0 and target_pct >= min_target_pct:
                signal = Signal(symbol, Side.BUY, entry, stop, target, horizon, round(confidence, 3), level,
                                round(risk_score, 1), a, spread, rationale,
                                {"rsi": rsi_v, "vol_1m": vol, "vol_ratio": vol_ratio, "atr_pct": atr_pct,
                                 "vwap": vw, "stretch_atr": stretch, "mom3": mom3, "vol_z": vol_z,
                                 "last_bar_ret": rets[-1] if rets else 0.0})
            trend_label = "UP" if ef > es else "DOWN"

        opportunity = confidence * min(3.0, edge_vs_cost) / (1 + risk_score / 50) if signal else 0.0
        assessment = {
            "symbol": symbol, "price": q.last, "bid": q.bid, "ask": q.ask,
            "risk_level": level.value, "static_risk": static.value, "dynamic_risk": dynamic.value,
            "risk_score": round(risk_score, 1), "vol_1m_pct": round(vol * 100, 3), "atr_pct": round(atr_pct * 100, 3),
            "spread_pct": round(spread * 100, 3), "rsi": round(rsi_v, 1), "vol_ratio": round(vol_ratio, 2),
            "trend": trend_label, "signal": signal.side.value if signal else "—",
            "confidence": round(confidence, 2), "edge_vs_cost": round(edge_vs_cost, 2),
            "opportunity": round(opportunity, 3), "horizon_min": horizon,
        }
        return assessment, signal

    def analyze(self, market: MarketState, allowed_symbols: Optional[List[str]] = None) -> List[Signal]:
        allowed_set = set(allowed_symbols) if allowed_symbols is not None else None
        assessments, signals = [], []
        for s in market.symbols:
            a, sig = self.assess(s, market)
            if a:
                is_selected = allowed_set is None or s in allowed_set
                a["selected_today"] = is_selected
                if not is_selected:
                    a["signal"] = "EXCLUIDO"
                    a["opportunity"] = 0.0
                assessments.append(a)
            if sig and (allowed_set is None or s in allowed_set):
                signals.append((a["opportunity"], sig))
        assessments.sort(key=lambda x: (x.get("selected_today", True), x["opportunity"]), reverse=True)
        self.last_assessments = assessments
        signals.sort(key=lambda t: t[0], reverse=True)
        return [s for _, s in signals]
