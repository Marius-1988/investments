"""Subagente: Analista de Instrumentos (primer agente del día).

Se ejecuta al iniciar cada jornada operativa para analizar el contexto económico
global y local y decidir, apoyado en 15 obras de referencia financiera, en qué
instrumentos es más conveniente invertir hoy.
"""
from __future__ import annotations

import math
import time
from typing import Dict, List, Optional, Tuple

from ..config import Instrument, Settings
from ..indicators import atr, ema, returns, rsi, stdev
from ..market_state import MarketState
from .base import Agent

# Bibliografía base completa (15 obras clásicas organizadas por pilar de análisis)
BIBLIOGRAPHY: List[dict] = [
    {"id": 1, "title": "Security Analysis (ed. 1940 o posteriores comentadas)", "author": "Benjamin Graham y David Dodd",
     "pillar": "Valor y Valuación", "application": "Margen de seguridad, valor intrínseco y filtro de solvencia."},
    {"id": 2, "title": "The Intelligent Investor (comentarios de Jason Zweig)", "author": "Benjamin Graham",
     "pillar": "Valor y Valuación", "application": "Disciplina frente a Mr. Market; evitar euforia y aprovechar desvíos."},
    {"id": 3, "title": "Common Stocks and Uncommon Profits", "author": "Philip A. Fisher",
     "pillar": "Valor y Valuación", "application": "Calidad de crecimiento, ventajas competitivas y reinversión."},
    {"id": 4, "title": "Technical Analysis of the Financial Markets", "author": "John J. Murphy",
     "pillar": "Técnico y Patrones", "application": "Análisis intermercado (bonos, tasas, acciones) y fuerza relativa."},
    {"id": 5, "title": "Technical Analysis Explained", "author": "Martin J. Pring",
     "pillar": "Técnico y Patrones", "application": "Ciclos de mercado, momentum y confirmación de amplitud."},
    {"id": 6, "title": "Technical Analysis of Stock Trends", "author": "Robert D. Edwards y John Magee",
     "pillar": "Técnico y Patrones", "application": "Estructura de tendencia, soportes/resistencias y rupturas válidas."},
    {"id": 7, "title": "The Essays of Warren Buffett (ed. Lawrence A. Cunningham)", "author": "Warren Buffett",
     "pillar": "Valor y Valuación", "application": "Foso económico (moat), previsibilidad y concentración selectiva."},
    {"id": 8, "title": "The Warren Buffett Way (ed. 30 aniversario)", "author": "Robert G. Hagstrom",
     "pillar": "Valor y Valuación", "application": "Consistencia operativa y calidad de negocios líderes."},
    {"id": 9, "title": "Options, Futures, and Other Derivatives", "author": "John C. Hull",
     "pillar": "Renta Fija y Derivados", "application": "Régimen de volatilidad, riesgo de cola (skew) y asimetría."},
    {"id": 10, "title": "Encyclopedia of Chart Patterns", "author": "Thomas N. Bulkowski",
     "pillar": "Técnico y Patrones", "application": "Detección estadística de rupturas, consolidaciones y pullbacks."},
    {"id": 11, "title": "The Handbook of Fixed Income Securities", "author": "Frank J. Fabozzi",
     "pillar": "Renta Fija y Derivados", "application": "Duración, sensibilidad a tasas y spreads soberanos/crédito."},
    {"id": 12, "title": "Investment Valuation", "author": "Aswath Damodaran",
     "pillar": "Valor y Valuación", "application": "Prima de riesgo país/equity, tasa libre de riesgo y valuación relativa."},
    {"id": 13, "title": "Trading Systems and Methods", "author": "Perry J. Kaufman",
     "pillar": "Sistemas y Cartera", "application": "Kaufman Efficiency Ratio (KER) para distinguir tendencia de ruido."},
    {"id": 14, "title": "Investments", "author": "Zvi Bodie, Alex Kane y Alan J. Marcus",
     "pillar": "Sistemas y Cartera", "application": "Ratio riesgo/retorno (Sharpe), beta y diversificación sectorial."},
    {"id": 15, "title": "Trading and Exchanges: Market Microstructure for Practitioners", "author": "Larry Harris",
     "pillar": "Microestructura", "application": "Liquidez, bid-ask spread, selección adversa y costo de impacto."},
]

# Mapeo de afinidad sectorial según postura macro
SECTOR_MACRO_AFFINITY: Dict[str, Dict[str, float]] = {
    "RISK_ON": {
        "BANCOS": 12.0, "ENERGIA": 10.0, "HOLDING": 8.0, "MATERIALES": 6.0, "AGRO_INMOB": 6.0, "UTILITIES": 4.0, "BONOS": 2.0,
        "TECNOLOGIA": 12.0, "SEMICONDUCTORES": 14.0, "COMUNICACIONES": 10.0, "CONSUMO_DISC": 9.0, "AUTOMOTRIZ_TECH": 8.0,
        "FINANCIERO": 7.0, "INDEX_SP500": 9.0, "FINANCIERO_VALUE": 5.0, "SALUD": 2.0,
    },
    "ROTATION_SELECTIVE": {
        "ENERGIA": 10.0, "MATERIALES": 9.0, "BANCOS": 6.0, "BONOS": 7.0, "UTILITIES": 5.0, "AGRO_INMOB": 6.0, "HOLDING": 2.0,
        "INDEX_SP500": 10.0, "TECNOLOGIA": 7.0, "FINANCIERO": 9.0, "FINANCIERO_VALUE": 9.0, "ENERGIA_US": 9.0, "SALUD": 7.0,
        "COMUNICACIONES": 6.0, "CONSUMO_DISC": 4.0, "SEMICONDUCTORES": 5.0, "AUTOMOTRIZ_TECH": 0.0,
    },
    "DEFENSIVE_QUALITY": {
        "BONOS": 12.0, "ENERGIA": 8.0, "MATERIALES": 7.0, "UTILITIES": 4.0, "BANCOS": -4.0, "HOLDING": -8.0, "AGRO_INMOB": -2.0,
        "INDEX_SP500": 11.0, "SALUD": 13.0, "FINANCIERO_VALUE": 12.0, "TECNOLOGIA": 6.0, "FINANCIERO": 3.0,
        "COMUNICACIONES": 2.0, "CONSUMO_DISC": -4.0, "SEMICONDUCTORES": -6.0, "AUTOMOTRIZ_TECH": -10.0,
    },
    "RISK_OFF": {
        "BONOS": 10.0, "MATERIALES": 6.0, "ENERGIA": 4.0, "UTILITIES": -4.0, "BANCOS": -10.0, "HOLDING": -14.0, "AGRO_INMOB": -8.0,
        "SALUD": 14.0, "FINANCIERO_VALUE": 12.0, "INDEX_SP500": 9.0, "ENERGIA_US": 5.0, "TECNOLOGIA": -4.0,
        "FINANCIERO": -6.0, "COMUNICACIONES": -6.0, "CONSUMO_DISC": -10.0, "SEMICONDUCTORES": -12.0, "AUTOMOTRIZ_TECH": -15.0,
    },
}


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _kaufman_er(closes: List[float], period: int = 20) -> float:
    """Kaufman Efficiency Ratio (Perry Kaufman): 0 = puro ruido, 1 = tendencia pura."""
    if len(closes) < period + 1:
        return 0.5
    window = closes[-(period + 1):]
    direction = abs(window[-1] - window[0])
    volatility = sum(abs(window[i] - window[i - 1]) for i in range(1, len(window)))
    return (direction / volatility) if volatility > 1e-12 else 0.0


def _detect_pattern(closes: List[float], highs: List[float], lows: List[float]) -> Tuple[str, float]:
    """Detección heurística de estructura/patrón técnico (Edwards-Magee / Bulkowski)."""
    if len(closes) < 30:
        return "Formación inicial", 0.0
    c = closes[-1]
    hi20 = max(highs[-21:-1])
    lo20 = min(lows[-21:-1])
    rng20 = (hi20 - lo20) / c if c else 0.0
    ef = ema(closes[-30:], 8)
    es = ema(closes[-30:], 21)
    prev_ef = ema(closes[-31:-1], 8)
    prev_es = ema(closes[-31:-1], 21)

    if c > hi20 and ef > es:
        return "Ruptura alcista de rango (Breakout)", 14.0
    if prev_ef <= prev_es and ef > es:
        return "Cruce alcista de medias (Golden Micro-Cross)", 10.0
    if ef > es and abs(c - ef) / c < 0.004 and c > es:
        return "Pullback ordenado sobre soporte dinámico", 11.0
    if rng20 < 0.012 and c > (hi20 + lo20) / 2:
        return "Compresión alcista / Base estrecha", 8.0
    if c < lo20 and ef < es:
        return "Ruptura bajista de soporte (Breakdown)", -14.0
    if ef < es:
        return "Tendencia bajista secundaria", -8.0
    return "Consolidación lateral", 2.0


class InstrumentAnalyst(Agent):
    name = "instrument_analyst"
    title = "Analista de Instrumentos (Apertura del Día)"
    mission = ("Primer agente en ejecutarse al abrir el día: analiza el contexto macroeconómico global y local "
               "junto con 15 obras clave de finanzas para decidir en qué instrumentos conviene invertir hoy.")
    skills = ["instrument-analyst"]

    def __init__(self, settings: Settings, log_fn, desk_id: str = "byma"):
        super().__init__(settings, log_fn)
        self.desk_id = desk_id
        self.instruments: Dict[str, Instrument] = {i.symbol: i for i in settings.universe}
        self.selected_symbols: List[str] = [i.symbol for i in settings.universe]
        self.last_run_ts: float = 0.0
        self.last_run_day: Optional[str] = None
        self.last_report: dict = self._empty_report()

    def _empty_report(self) -> dict:
        return {
            "executed": False,
            "desk_id": self.desk_id,
            "ts": 0.0,
            "day": None,
            "macro": {
                "stance": "WARMUP",
                "stance_label": "Pendiente de apertura",
                "global_context": "Aún no se ejecutó el diagnóstico diario.",
                "local_context": "Se ejecutará automáticamente al iniciar la jornada.",
                "direction_thesis": "Esperando datos iniciales de mercado.",
                "bullish_drivers": [],
                "bearish_risks": [],
                "favored_sectors": [],
                "avoid_sectors": [],
                "metrics": {},
            },
            "selected_symbols": list(self.selected_symbols),
            "rejected_symbols": [],
            "rankings": [],
            "bibliography": BIBLIOGRAPHY,
        }

    def reset(self) -> None:
        self.selected_symbols = [i.symbol for i in self.settings.universe]
        self.last_run_ts = 0.0
        self.last_run_day = None
        self.last_report = self._empty_report()

    def _evaluate_macro(self, market: MarketState) -> dict:
        """Evalúa contexto económico global y local a partir de la amplitud, volatilidad,
        bonos/defensivos vs cíclicos y dinámica intermercado (Murphy / Fabozzi / Damodaran / Hull).
        """
        ups, total = 0, 0
        trend_vals: List[float] = []
        vol_vals: List[float] = []
        spread_vals: List[float] = []
        sector_trends: Dict[str, List[float]] = {}

        for sym, inst in self.instruments.items():
            closes = market.closes(sym)
            if len(closes) >= 20:
                total += 1
                tr = closes[-1] / closes[-20] - 1
                trend_vals.append(tr)
                if tr > 0:
                    ups += 1
                sector_trends.setdefault(inst.sector, []).append(tr)
                rets = returns(closes[-40:])
                if rets:
                    vol_vals.append(stdev(rets))
            q = market.quotes.get(sym)
            if q:
                spread_vals.append(q.spread_pct)

        breadth = (ups / total) if total else 0.5
        avg_trend = (sum(trend_vals) / len(trend_vals)) if trend_vals else 0.0
        avg_vol = (sum(vol_vals) / len(vol_vals)) if vol_vals else 0.0018
        avg_spread = (sum(spread_vals) / len(spread_vals)) if spread_vals else 0.002

        # Proxy intermercado: defensivos/bonos vs cíclicos (Murphy & Fabozzi)
        bond_or_def_sectors = ("BONOS", "SALUD", "FINANCIERO_VALUE")
        cyclical_sectors = ("BANCOS", "ENERGIA", "HOLDING", "TECNOLOGIA", "SEMICONDUCTORES", "CONSUMO_DISC")
        def_rets = [v for sec in bond_or_def_sectors for v in sector_trends.get(sec, [])]
        cyc_rets = [v for sec in cyclical_sectors for v in sector_trends.get(sec, [])]
        def_avg = (sum(def_rets) / len(def_rets)) if def_rets else 0.0
        cyc_avg = (sum(cyc_rets) / len(cyc_rets)) if cyc_rets else 0.0
        risk_spread = cyc_avg - def_avg  # positivo = apetito de riesgo; negativo = vuelo a calidad

        # Determinar postura macro
        if avg_vol > 0.0032 or (breadth < 0.35 and avg_trend < -0.004):
            stance = "RISK_OFF"
            stance_label = "Aversión al Riesgo (Defensivo Estricto)"
        elif breadth >= 0.58 and avg_trend > 0.0015 and risk_spread >= -0.001:
            stance = "RISK_ON"
            stance_label = "Apetito por Riesgo (Expansivo)"
        elif breadth < 0.45 or risk_spread < -0.0025:
            stance = "DEFENSIVE_QUALITY"
            stance_label = "Calidad Defensiva (Margen de Seguridad)"
        else:
            stance = "ROTATION_SELECTIVE"
            stance_label = "Rotación Sectorial Selectiva"

        # Ranking de sectores observados en la apertura
        sec_avg = {sec: (sum(vals) / len(vals)) for sec, vals in sector_trends.items() if vals}
        sec_sorted = sorted(sec_avg.items(), key=lambda kv: kv[1], reverse=True)
        favored = [s for s, v in sec_sorted[:3] if v >= -0.002]
        avoid = [s for s, v in sec_sorted[-2:] if v < -0.002]

        is_sp500 = self.desk_id == "sp500"
        if is_sp500:
            global_ctx = (
                f"Contexto Global / EE.UU. (Damodaran · Murphy · Hull): Amplitud S&P 500 en {breadth:.0%}, "
                f"volatilidad intradiaria promedio {avg_vol * 100:.2f}% y diferencial cíclicos vs defensivos de "
                f"{risk_spread * 100:+.2f}%. Se monitorea sensibilidad de valuación a tasas (US10Y/Fed) y régimen de volatilidad."
            )
            local_ctx = (
                f"Dinámica Interna S&P 500 (Pring · Bodie-Kane-Marcus): El índice y sus líderes muestran retorno base "
                f"{avg_trend * 100:+.2f}% con spreads promedio de {avg_spread * 100:.2f}%. "
                f"{'Predomina rotación hacia líderes de calidad y crecimiento.' if stance in ('RISK_ON', 'ROTATION_SELECTIVE') else 'Predomina cobertura hacia activos defensivos (Salud / Value / ETF SPY).'}"
            )
        else:
            global_ctx = (
                f"Contexto Global (Murphy · Damodaran · Hull): Apetito por riesgo emergente calibrado con amplitud "
                f"{breadth:.0%} y volatilidad media de {avg_vol * 100:.2f}%. Tasas globales y flujo a commodities/emergentes "
                f"condicionan la prima de riesgo equity y la demanda de ADRs argentinos."
            )
            local_ctx = (
                f"Contexto Local Argentina / BYMA (Fabozzi · Graham-Dodd · Harris): Paridad y dinámica de renta fija "
                f"soberana ({def_avg * 100:+.2f}%) frente a renta variable cíclica ({cyc_avg * 100:+.2f}%), "
                f"con spreads de liquidez promedio de {avg_spread * 100:.2f}%."
            )

        if stance == "RISK_ON":
            thesis = (
                "Sesgo alcista constructivo: las principales subas tienden a concentrarse en líderes con tendencia eficiente "
                "(Murphy / Kaufman) y ventajas competitivas (Fisher / Buffett). Conviene priorizar rupturas limpias con volumen."
            )
            bullish = [
                f"Amplitud favorable ({breadth:.0%} de activos en terreno positivo)",
                f"Sectores liderando la apertura: {', '.join(favored) or 'panel amplio'}",
                "Flujo favorable hacia activos cíclicos/crecimiento sobre defensivos (análisis intermercado)",
            ]
            bearish = [
                "Riesgo de sobreextensión respecto al VWAP (evitar perseguir euforia de Mr. Market)",
                "Posible toma de ganancias intradiaria si la volatilidad se expande > 1.8x",
            ]
        elif stance == "ROTATION_SELECTIVE":
            thesis = (
                "Mercado selectivo y de rotación: subas focalizadas en sectores con mejor fuerza relativa y calidad fundamental "
                "(Graham-Dodd / Damodaran), mientras los rezagados pueden sufrir caídas rápidas. Ser altamente selectivo."
            )
            bullish = [
                f"Fuerza relativa concentrada en {', '.join(favored) or 'activos de mayor calidad'}",
                "Spreads controlados que permiten ejecución disciplinada (Larry Harris)",
            ]
            bearish = [
                f"Debilidad relativa en {', '.join(avoid) or 'activos de beta alta sin tendencia'}",
                "Ruido intradiario moderado: descartar activos con baja eficiencia direccional (Kaufman)",
            ]
        elif stance == "DEFENSIVE_QUALITY":
            thesis = (
                "Sesgo defensivo y búsqueda de calidad: las caídas suelen golpear primero a activos especulativos de alta beta. "
                "Priorizar margen de seguridad, baja volatilidad y renta fija / líderes con foso económico (Graham / Buffett / Fabozzi)."
            )
            bullish = [
                "Resiliencia en instrumentos de menor volatilidad y mayor margen de seguridad",
                f"Soporte relativo en {', '.join(favored) or 'activos defensivos'}",
            ]
            bearish = [
                f"Amplitud débil ({breadth:.0%}) y rotación fuera de cíclicos ({risk_spread * 100:+.2f}%)",
                "Mayor riesgo de falsas rupturas en activos de alta beta (Bulkowski)",
            ]
        else:
            thesis = (
                "Entorno de aversión al riesgo: elevada probabilidad de caídas abruptas y ensanche de spreads. "
                "Reducir drásticamente el universo a los pocos instrumentos con mejor liquidez, calidad y control de cola (Hull / Harris)."
            )
            bullish = [
                "Oportunidades puntuales únicamente en refugios líquidos o rebotes de calidad con margen de seguridad",
            ]
            bearish = [
                f"Volatilidad elevada ({avg_vol * 100:.2f}% por barra) y amplitud contractiva ({breadth:.0%})",
                "Riesgo de selección adversa y deslizamiento (slippage) en activos ilíquidos (Larry Harris)",
            ]

        return {
            "stance": stance,
            "stance_label": stance_label,
            "global_context": global_ctx,
            "local_context": local_ctx,
            "direction_thesis": thesis,
            "bullish_drivers": bullish,
            "bearish_risks": bearish,
            "favored_sectors": favored,
            "avoid_sectors": avoid,
            "metrics": {
                "breadth_pct": round(breadth * 100, 1),
                "avg_trend_pct": round(avg_trend * 100, 3),
                "avg_vol_pct": round(avg_vol * 100, 3),
                "avg_spread_pct": round(avg_spread * 100, 3),
                "cyclical_vs_defensive_pct": round(risk_spread * 100, 3),
            },
        }

    def select_daily_instruments(self, market: MarketState, day_label: Optional[str] = None) -> dict:
        """Ejecuta el análisis integral de apertura del día y decide el universo operable de hoy."""
        macro = self._evaluate_macro(market)
        stance = macro["stance"]
        affinity_map = SECTOR_MACRO_AFFINITY.get(stance, {})
        max_selected = self.settings.instrument_analyst.max_selected
        min_score = self.settings.instrument_analyst.min_score
        max_per_sector = self.settings.instrument_analyst.max_per_sector

        rankings: List[dict] = []
        for sym, inst in self.instruments.items():
            bars = list(market.bars[sym])
            q = market.quotes.get(sym)
            closes = [b.close for b in bars]
            highs = [b.high for b in bars]
            lows = [b.low for b in bars]

            # 1) Pilar Valor, Calidad y Valuación (Graham-Dodd, Fisher, Buffett, Hagstrom, Damodaran)
            val_score = _clamp(
                0.45 * inst.valuation_score + 0.45 * inst.moat_score
                + (8.0 if stance in ("DEFENSIVE_QUALITY", "RISK_OFF") and inst.static_risk == "LOW" else 0.0)
                - (6.0 if stance == "RISK_OFF" and inst.static_risk == "HIGH" else 0.0),
                0.0, 100.0,
            )

            # 2) Pilar Técnico, Tendencia y Patrones (Murphy, Pring, Edwards-Magee, Bulkowski)
            if len(closes) >= 25:
                ef, es = ema(closes[-40:], 8), ema(closes[-40:], 21)
                r_val = rsi(closes, 14)
                ret20 = closes[-1] / closes[-20] - 1
                pattern_name, pattern_pts = _detect_pattern(closes, highs, lows)
                tech_raw = 50.0
                tech_raw += 14.0 if ef > es else -12.0
                tech_raw += _clamp(ret20 * 1200.0, -18.0, 18.0)
                tech_raw += 10.0 if 48.0 <= r_val <= 68.0 else (-8.0 if r_val > 76.0 or r_val < 32.0 else 0.0)
                tech_raw += pattern_pts
                tech_score = _clamp(tech_raw, 0.0, 100.0)
            else:
                r_val, ret20 = 50.0, 0.0
                pattern_name = "Historial corto"
                tech_score = 52.0

            # 3) Pilar Macro, Renta Fija y Derivados (Fabozzi, Hull, Damodaran)
            rets = returns(closes[-40:]) if len(closes) >= 10 else []
            vol = stdev(rets) if rets else inst.sim_vol
            # Penalización por riesgo de cola/volatilidad excesiva (Hull) y afinidad sectorial (Fabozzi/Murphy)
            vol_penalty = _clamp((vol - 0.0022) / 0.0025, 0.0, 1.0) * (22.0 if stance in ("DEFENSIVE_QUALITY", "RISK_OFF") else 10.0)
            macro_bonus = affinity_map.get(inst.sector, 0.0)
            macro_rf_score = _clamp(62.0 + macro_bonus - vol_penalty + (6.0 if inst.asset_class == "BOND" and stance in ("DEFENSIVE_QUALITY", "RISK_OFF") else 0.0), 0.0, 100.0)

            # 4) Pilar Sistemas Cuantitativos y Cartera (Perry Kaufman KER, Bodie-Kane-Marcus Sharpe proxy)
            ker = _kaufman_er(closes, 20)
            sharpe_proxy = (ret20 / (vol * math.sqrt(20))) if vol > 1e-9 else 0.0
            quant_score = _clamp(42.0 + ker * 38.0 + _clamp(sharpe_proxy * 10.0, -18.0, 20.0), 0.0, 100.0)

            # 5) Pilar Microestructura y Liquidez (Larry Harris)
            spread = q.spread_pct if q else 0.002
            a = atr(bars[-16:], 14) if len(bars) >= 16 else ((closes[-1] * inst.sim_vol) if closes else 1.0)
            atr_pct = (a / closes[-1]) if closes and closes[-1] else inst.sim_vol
            # Relación movimiento aprovechable vs costo/spread (Harris)
            spread_ratio = spread / max(self.settings.risk.max_spread_pct, 1e-6)
            cost_cover = (atr_pct * self.settings.risk.stop_atr_mult * self.settings.risk.take_profit_rr) / max(self.settings.costs.round_trip, 1e-6)
            micro_score = _clamp(88.0 - spread_ratio * 42.0 + _clamp((cost_cover - 2.0) * 6.0, -15.0, 12.0), 0.0, 100.0)

            # Score compuesto ponderado por los 5 pilares bibliográficos
            total_score = (
                0.24 * val_score
                + 0.24 * tech_score
                + 0.20 * macro_rf_score
                + 0.16 * quant_score
                + 0.16 * micro_score
            )

            # Razón principal legible en español
            pillars = [
                ("Valor/Moat (Graham-Buffett-Damodaran)", val_score),
                ("Técnico/Patrón (Murphy-Bulkowski)", tech_score),
                ("Macro/Renta Fija (Fabozzi-Hull)", macro_rf_score),
                ("Eficiencia/Sharpe (Kaufman-Bodie)", quant_score),
                ("Liquidez/Spread (Larry Harris)", micro_score),
            ]
            best_pillar = max(pillars, key=lambda kv: kv[1])
            worst_pillar = min(pillars, key=lambda kv: kv[1])

            rankings.append({
                "symbol": sym,
                "sector": inst.sector,
                "asset_class": inst.asset_class,
                "static_risk": inst.static_risk,
                "price": round(q.last if q else inst.sim_price, 2),
                "total_score": round(total_score, 1),
                "scores": {
                    "value": round(val_score, 1),
                    "technical": round(tech_score, 1),
                    "macro_fi": round(macro_rf_score, 1),
                    "quant": round(quant_score, 1),
                    "micro": round(micro_score, 1),
                },
                "ker": round(ker, 2),
                "rsi": round(r_val, 1),
                "ret_20m_pct": round(ret20 * 100, 2),
                "spread_pct": round(spread * 100, 3),
                "pattern": pattern_name,
                "selected": False,
                "verdict": "DESCARTADO",
                "rationale": f"Fortaleza: {best_pillar[0]} ({best_pillar[1]:.0f}) · Debilidad: {worst_pillar[0]} ({worst_pillar[1]:.0f}) · {pattern_name}.",
            })

        rankings.sort(key=lambda x: x["total_score"], reverse=True)

        # Selección final con diversificación sectorial (Bodie, Kane & Marcus)
        selected: List[str] = []
        sector_counts: Dict[str, int] = {}
        for item in rankings:
            if len(selected) >= max_selected:
                item["verdict"] = "EN OBSERVACIÓN"
                continue
            if item["total_score"] < min_score:
                item["verdict"] = "DESCARTADO"
                item["rationale"] = f"Score {item['total_score']:.1f} < {min_score:.0f} mínimo. " + item["rationale"]
                continue
            sec = item["sector"]
            if sector_counts.get(sec, 0) >= max_per_sector:
                item["verdict"] = "CUPO SECTORIAL"
                item["rationale"] = f"Límite de diversificación sectorial ({max_per_sector} en {sec}, Bodie-Kane-Marcus). " + item["rationale"]
                continue
            item["selected"] = True
            item["verdict"] = "SELECCIONADO"
            selected.append(item["symbol"])
            sector_counts[sec] = sector_counts.get(sec, 0) + 1

        # Garantizar al menos los 2 mejores instrumentos para que el sistema nunca quede completamente ciego
        # salvo que no haya instrumentos en el universo
        min_active = min(self.settings.instrument_analyst.min_selected, len(rankings))
        if len(selected) < min_active:
            for item in rankings:
                if item["symbol"] not in selected:
                    item["selected"] = True
                    item["verdict"] = "SELECCIONADO"
                    item["rationale"] = "Incluido por piso mínimo de diversificación operativa. " + item["rationale"]
                    selected.append(item["symbol"])
                    if len(selected) >= min_active:
                        break

        rejected = [item["symbol"] for item in rankings if not item["selected"]]
        self.selected_symbols = selected
        self.last_run_ts = time.time()
        self.last_run_day = day_label or time.strftime("%Y-%m-%d")

        self.last_report = {
            "executed": True,
            "desk_id": self.desk_id,
            "ts": self.last_run_ts,
            "day": self.last_run_day,
            "macro": macro,
            "selected_symbols": selected,
            "rejected_symbols": rejected,
            "rankings": rankings,
            "bibliography": BIBLIOGRAPHY,
        }

        self.log(
            f"Selección diaria [{self.desk_id.upper()}] ({macro['stance_label']}): "
            f"{len(selected)}/{len(rankings)} instrumentos habilitados hoy → {', '.join(selected)}",
            "success",
            selected=selected,
            stance=stance,
        )
        return self.last_report
