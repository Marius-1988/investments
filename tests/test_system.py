import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.config import load_settings
from app.agents.chief import ChiefMarketAnalyst
from app.agents.portfolio_manager import MultiPortfolioManager
from app.market_hours import MarketCalendar
from app.models import OrderProposal, RiskLevel, Side, Signal, Position, Quote
from app.orchestrator import TradingSystem

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
S = load_settings()
noop = lambda *a, **k: None  # noqa: E731


def sig(symbol="GGAL", level=RiskLevel.MEDIUM, entry=1000.0, atr=5.0, conf=0.8):
    stop = entry - S.risk.stop_atr_mult * atr
    target = entry + S.risk.take_profit_rr * (entry - stop)
    return Signal(symbol, Side.BUY, entry, stop, target, 3, conf, level, 30, atr, 0.002, [],
                  {"stretch_atr": 0.5, "last_bar_ret": 0.001, "atr_pct": atr / entry})


# ---------------------------------------------------------------- horario
def test_market_phases():
    cal = MarketCalendar(S.market_hours)
    wed = lambda h, m: datetime(2026, 10, 14, h, m, tzinfo=TZ)  # noqa: E731
    assert cal.status(wed(9, 0)).phase == "PRE_MARKET"
    assert cal.status(wed(10, 40)).phase == "OPENING_RISK"
    assert cal.status(wed(13, 0)).entries_allowed
    assert cal.status(wed(16, 45)).phase == "CLOSING_RISK"
    assert cal.status(wed(16, 55)).must_flatten
    assert cal.status(wed(18, 0)).phase == "CLOSED"
    assert cal.status(datetime(2026, 10, 17, 12, 0, tzinfo=TZ)).phase == "WEEKEND"


def test_holiday_blocks_trading():
    cal = MarketCalendar(S.market_hours)
    assert cal.status(datetime(2026, 5, 25, 12, 0, tzinfo=TZ)).phase == "HOLIDAY"   # Revolución de Mayo


# ---------------------------------------------------------------- carteras
def test_sleeve_split_and_sizing():
    pm = MultiPortfolioManager(S, noop)
    assert pm.sleeves["conservative"].capital == pytest.approx(S.capital_ars * 0.8)
    assert pm.sleeves["aggressive"].capital == pytest.approx(S.capital_ars * 0.2)
    prop, _ = pm.build_proposal(sig(level=RiskLevel.HIGH), [])
    assert prop.sleeve == "aggressive"
    max_risk = pm.sleeves["aggressive"].capital * S.risk.risk_per_trade_pct
    assert prop.quantity * (prop.signal.entry - prop.signal.stop) <= max_risk
    assert prop.notional <= pm.sleeves["aggressive"].capital * S.risk.max_position_pct_of_sleeve


# ---------------------------------------------------------------- jefe
def _chief_ready():
    c = ChiefMarketAnalyst(S, noop, MarketCalendar(S.market_hours))
    c.mood = {"regime": "CALM", "entries_allowed": True, "size_multiplier": 1.0, "reason": "ok"}
    return c


def _validate(c, p, **over):
    session = c.session(simulated=True)
    gate = c.risk_gate(S.capital_ars)
    kw = dict(minute=100, session=session, gate=gate, equity=S.capital_ars, exposure=0, entries_enabled=True)
    kw.update(over)
    return c.validate(p, **kw)


def test_chief_approves_good_setup():
    c = _chief_ready()
    p = OrderProposal(sig(atr=5.0), "conservative", 10, 10000, 50)
    assert _validate(c, p).approved


def test_chief_rejects_when_costs_eat_target():
    c = _chief_ready()
    p = OrderProposal(sig(atr=0.5), "conservative", 10, 10000, 50)   # objetivo diminuto
    d = _validate(c, p)
    assert not d.approved and any("costos" in r for r in d.reasons)


def test_chief_rejects_chaotic_market():
    c = _chief_ready()
    c.mood = {"regime": "CHAOTIC", "entries_allowed": False, "size_multiplier": 0, "reason": "anomalía"}
    assert not _validate(c, OrderProposal(sig(), "conservative", 10, 10000, 50)).approved


def test_circuit_breaker_daily_loss():
    c = _chief_ready()
    gate = c.risk_gate(S.capital_ars * (1 - S.risk.daily_max_loss_pct - 0.001))
    assert gate["halt"] and gate["flatten"]


def test_chief_rejects_sector_correlation():
    c = _chief_ready()
    pos_ggal = Position(symbol="GGAL", side=Side.BUY, quantity=10, entry_price=1000.0,
                        stop=987.5, target=1025.0, initial_stop=987.5, sleeve="conservative",
                        risk_level=RiskLevel.MEDIUM, atr=5.0, opened_minute=10, entry_fees=10.0,
                        last_price=1000.0, max_favorable=1000.0)
    p_bma = OrderProposal(sig(symbol="BMA", atr=5.0), "conservative", 10, 10000, 50)
    d = _validate(c, p_bma, open_positions=[pos_ggal])
    assert not d.approved
    assert any("filtro anti-correlación" in r for r in d.reasons)


def test_execution_trailing_and_breakeven():
    from app.brokers.paper import PaperBroker
    from app.agents.execution import ExecutionAnalyst
    broker = PaperBroker(S.costs, S.capital_ars)
    exec_analyst = ExecutionAnalyst(S, noop, broker)

    pos = Position(symbol="GGAL", side=Side.BUY, quantity=10, entry_price=1000.0,
                   stop=975.0, target=1050.0, initial_stop=975.0, sleeve="conservative",
                   risk_level=RiskLevel.MEDIUM, atr=10.0, opened_minute=10, entry_fees=10.0,
                   last_price=1000.0, max_favorable=1000.0)

    # precio sube a 1025 (+1.0R): stop se mueve a breakeven (+15% sobre costos round-trip)
    # pero trailing stop NO debe activarse aún porque trailing_activation_r = 1.6
    q1 = Quote(symbol="GGAL", bid=1025.0, ask=1026.0, last=1025.0, volume=100, ts=1000.0)
    exec_analyst.update_position(pos, q1)
    expected_breakeven = 1000.0 * (1 + S.costs.round_trip * 1.15)
    assert pos.stop == pytest.approx(expected_breakeven)

    # precio sube a 1045 (+1.8R >= 1.6R): se activa trailing stop: max_favorable - trailing_atr_mult * atr
    q2 = Quote(symbol="GGAL", bid=1045.0, ask=1046.0, last=1045.0, volume=100, ts=1010.0)
    exec_analyst.update_position(pos, q2)
    assert pos.stop == pytest.approx(1045.0 - S.risk.trailing_atr_mult * 10.0)

    # tighten=True NUNCA debe subir el stop cuando la posición está en pérdida o debajo de breakeven
    pos_loss = Position(symbol="GGAL", side=Side.BUY, quantity=10, entry_price=1000.0,
                        stop=970.0, target=1060.0, initial_stop=970.0, sleeve="conservative",
                        risk_level=RiskLevel.MEDIUM, atr=10.0, opened_minute=10, entry_fees=10.0,
                        last_price=995.0, max_favorable=1000.0)
    q_dip = Quote(symbol="GGAL", bid=995.0, ask=996.0, last=995.0, volume=100, ts=1020.0)
    exec_analyst.update_position(pos_loss, q_dip, tighten=True)
    assert pos_loss.stop == pytest.approx(970.0)


# ---------------------------------------------------------------- integración (simulador)
def test_simulation_runs_and_respects_limits():
    async def run():
        sysm = TradingSystem(S)
        await sysm.start()
        sysm.loop_task.cancel()
        for _ in range(300):
            await sysm.tick()
            if sysm.state.value == "HALTED":
                break
        return sysm
    s = asyncio.run(run())
    snap = s.snapshot()
    assert snap["kpis"]["equity"] > 0
    # nunca superar la exposición máxima
    assert snap["kpis"]["exposure_pct"] <= S.risk.max_total_exposure_pct + 1e-6
    # la pérdida diaria nunca excede el límite + una operación de margen
    assert snap["kpis"]["pnl_pct"] > -(S.risk.daily_max_loss_pct + 0.01)


def test_system_reset():
    async def run():
        sysm = TradingSystem(S)
        await sysm.start()
        sysm.loop_task.cancel()
        for _ in range(50):
            await sysm.tick()
        await sysm.reset()
        return sysm
    s = asyncio.run(run())
    snap = s.snapshot()
    assert snap["kpis"]["equity"] == pytest.approx(S.capital_ars)
    assert snap["kpis"]["day_pnl"] == pytest.approx(0.0)
    assert snap["kpis"]["total_pnl"] == pytest.approx(0.0)
    assert snap["kpis"]["trades"] == 0
    assert len(s.positions) == 0


def test_instrument_analyst_runs_first_and_filters_universe():
    async def run():
        sysm = TradingSystem(S, desk_id="byma")
        await sysm.start()
        sysm.loop_task.cancel()
        await sysm.tick()
        return sysm

    s = asyncio.run(run())
    snap = s.snapshot()
    ia = snap["instrument_analysis"]
    assert ia["executed"] is True
    assert len(ia["bibliography"]) == 15
    assert ia["macro"]["stance"] in ("RISK_ON", "ROTATION_SELECTIVE", "DEFENSIVE_QUALITY", "RISK_OFF")
    assert len(ia["selected_symbols"]) >= S.instrument_analyst.min_selected
    assert len(ia["selected_symbols"]) <= S.instrument_analyst.max_selected
    # Primer agente listado en la arquitectura operativa
    assert snap["agents"][0]["name"] == "instrument_analyst"
    # El Analista de Riesgo respeta la selección diaria
    sel_set = set(ia["selected_symbols"])
    for a in snap["assessments"]:
        if a["symbol"] not in sel_set:
            assert a["selected_today"] is False
            assert a["signal"] == "EXCLUIDO"


def test_sp500_separate_portfolio_budget_and_execution():
    sp_settings = S.for_sp500()
    expected_usd = round(S.sp500.capital_ars / S.sp500.fx_rate_ars_per_usd, 2)
    assert sp_settings.capital_base_ars == pytest.approx(1_000_000)
    assert sp_settings.capital_ars == pytest.approx(expected_usd)
    assert sp_settings.currency == "USD"
    assert sp_settings.allow_fractional_qty is True
    assert any(i.symbol == "SPY" for i in sp_settings.universe)

    async def run():
        sp = TradingSystem(sp_settings, desk_id="sp500")
        await sp.start()
        sp.loop_task.cancel()
        for _ in range(120):
            await sp.tick()
            if sp.state.value == "HALTED":
                break
        return sp

    sp = asyncio.run(run())
    snap = sp.snapshot()
    assert snap["desk_id"] == "sp500"
    assert snap["capital_base_ars"] == pytest.approx(1_000_000)
    assert snap["capital"] == pytest.approx(expected_usd)
    assert snap["instrument_analysis"]["executed"] is True
    assert len(snap["instrument_analysis"]["bibliography"]) == 15
    assert snap["kpis"]["equity"] > 0
    assert snap["kpis"]["equity_ars"] == pytest.approx(snap["kpis"]["equity"] * sp_settings.fx_rate_ars_per_usd, rel=1e-2)
    assert snap["kpis"]["exposure_pct"] <= sp_settings.risk.max_total_exposure_pct + 1e-6


def test_chief_positive_day_protection_and_fee_budget():
    c = _chief_ready()
    # Sube +0.80% => activa piso móvil (55% de +0.80% = +0.44%) SIN bloquear nuevas entradas
    g1 = c.risk_gate(S.capital_ars * 1.0080)
    assert g1["positive_day_protected"] is True
    assert g1["profit_locked"] is False
    assert g1["dynamic_profit_floor_pct"] == pytest.approx(0.0044)

    # Si sigue subiendo a +3.00%, el piso móvil sube a +1.65% y NO frena la racha alcista (sin techo!)
    g_up = c.risk_gate(S.capital_ars * 1.0300)
    assert g_up["profit_locked"] is False
    assert g_up["dynamic_profit_floor_pct"] == pytest.approx(0.0165)

    # Si retrocede hasta tocar el piso móvil (+1.60% <= +1.65%) => cierra y asegura el día en verde
    g2 = c.risk_gate(S.capital_ars * 1.0160)
    assert g2["profit_locked"] is True
    assert g2["flatten"] is True

    # Motor dinámico de eficiencia viva: NO frena el día tras 6 ops si es rentable;
    # si hay desgaste por costos, sube la exigencia en vez de apagar la cartera
    c2 = _chief_ready()
    c2.day.trades = 8
    c2.day.gross_total = 15000.0
    c2.day.daily_fees = 3000.0
    c2.day.realized = 12000.0
    eff_good = c2.live_cost_efficiency()
    assert eff_good["status"] == "ESTIMULADO"
    assert _validate(c2, OrderProposal(sig(atr=5.0), "conservative", 10, 10000, 50)).approved

    # Caso desgaste: bruto < costos => pasa a AJUSTADO (exige 1.4x margen y +0.05 conf, sin bloquear el día)
    c3 = _chief_ready()
    c3.day.trades = 4
    c3.day.gross_total = 1000.0
    c3.day.daily_fees = 3000.0
    c3.day.realized = -2000.0
    eff_bad = c3.live_cost_efficiency()
    assert eff_bad["status"] == "AJUSTADO"
    assert eff_bad["req_cost_ratio"] > S.risk.min_reward_cost_ratio
    assert eff_bad["conf_delta"] > 0
    # Un setup de alta calidad (conf 0.85, buen margen) SIGUE siendo aprobado para recuperar!
    assert _validate(c3, OrderProposal(sig(atr=5.0, conf=0.85), "conservative", 10, 10000, 50)).approved


def test_sp500_long_term_no_time_stop_and_no_eod_flatten():
    from app.brokers.paper import PaperBroker
    from app.agents.execution import ExecutionAnalyst

    sp_settings = S.for_sp500()
    assert sp_settings.strategy_mode == "long_term"
    assert sp_settings.risk.max_holding_minutes == 0
    assert sp_settings.market_hours.flatten_before_close_min == 0

    # El calendario NO fuerza cierre al final del día en largo plazo
    cal = MarketCalendar(sp_settings.market_hours)
    us_tz = ZoneInfo("America/New_York")
    assert cal.status(datetime(2026, 10, 14, 15, 55, tzinfo=us_tz)).must_flatten is False
    assert cal.status(datetime(2026, 10, 14, 17, 0, tzinfo=us_tz)).must_flatten is False

    # ExecutionAnalyst NO dispara TIME_STOP aunque pasen semanas (30.000 min)
    exec_sp = ExecutionAnalyst(sp_settings, noop, PaperBroker(sp_settings.costs, sp_settings.capital_ars))
    pos = Position(symbol="SPY", side=Side.BUY, quantity=10, entry_price=580.0,
                   stop=550.0, target=630.0, initial_stop=550.0, sleeve="conservative",
                   risk_level=RiskLevel.LOW, atr=5.0, opened_minute=10, entry_fees=4.0,
                   last_price=590.0, max_favorable=595.0)
    q = Quote(symbol="SPY", bid=590.0, ask=590.5, last=590.0, volume=1000, ts=2000.0)
    assert exec_sp.exit_reason(pos, q, minute=30_000) is None


def test_plazo_fijo_galicia_30d_accrual_and_projections():
    from app.plazo_fijo import FixedDepositSystem

    pf = FixedDepositSystem(S)
    asyncio.run(pf.start())
    snap = pf.snapshot()
    assert snap["desk_id"] == "plazo_fijo"
    assert snap["capital_base_ars"] == pytest.approx(1_000_000)
    fd = snap["fixed_deposit"]
    assert fd["bank"] == "Banco Galicia"
    assert fd["term_days"] == 30
    assert fd["tna_pct"] == pytest.approx(18.25)
    assert fd["daily_interest_ars"] == pytest.approx(500.0)
    assert fd["cycle_interest_ars"] == pytest.approx(15_000.0)
    assert snap["kpis"]["day_pnl_ars"] == pytest.approx(500.0)
    assert snap["kpis"]["equity_ars"] == pytest.approx(1_000_500.0)
    assert len(fd["projections"]) >= 5


def test_byma_expanded_position_cap():
    assert S.risk.max_position_pct_of_sleeve == pytest.approx(0.45)
    pm = MultiPortfolioManager(S, noop)
    # Con $800k en Conservadora y 45% tope, permite hasta $360k por operación (antes $200k)
    s = sig(symbol="GGAL", level=RiskLevel.MEDIUM, entry=1000.0, atr=3.0)
    prop, why = pm.build_proposal(s, [])
    assert prop is not None
    assert prop.notional > 200_000
    assert prop.notional <= 800_000 * 0.45 + 1e-6
