"""Carga y validación de configuración (settings.yaml + .env)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


class MarketHours(BaseModel):
    timezone: str = "America/Argentina/Buenos_Aires"
    open: str = "10:30"
    close: str = "17:00"
    no_entry_after_open_min: int = 30
    no_entry_before_close_min: int = 30
    flatten_before_close_min: int = 10
    auto_start: bool = True
    ignore_schedule_in_simulation: bool = True


class SleeveCfg(BaseModel):
    weight: float
    allowed_risk: List[Literal["LOW", "MEDIUM", "HIGH"]]
    max_open_positions: int = 3


class Portfolios(BaseModel):
    conservative: SleeveCfg = SleeveCfg(weight=0.8, allowed_risk=["LOW", "MEDIUM"], max_open_positions=2)
    aggressive: SleeveCfg = SleeveCfg(weight=0.2, allowed_risk=["HIGH"], max_open_positions=1)


class RiskCfg(BaseModel):
    risk_per_trade_pct: float = 0.0055
    max_position_pct_of_sleeve: float = 0.45
    stop_atr_mult: float = 3.0
    take_profit_rr: float = 2.5
    trailing_atr_mult: float = 2.2
    breakeven_at_r: float = 1.0
    trailing_activation_r: float = 1.6
    min_target_pct: float = 0.020
    max_holding_minutes: int = 120     # 0 = sin límite de tiempo (largo plazo)
    min_holding_minutes: int = 30
    daily_max_loss_pct: float = 0.010
    daily_profit_lock_pct: float = 0.0                # 0 = sin techo fijo (usa piso móvil de ganancia)
    positive_day_protect_trigger_pct: float = 0.007   # al ganar +0.70% neto, activa piso móvil (da aire a días fuertes)
    positive_day_floor_pct: float = 0.0020            # piso mínimo protegido (+0.20%)
    trailing_profit_keep_ratio: float = 0.55          # retiene dinámicamente el 55% del pico de ganancia (sin techo)
    max_daily_fees_pct: float = 0.0                   # 0 = sin tope fijo absoluto (control vivo por eficiencia)
    max_trades_per_day: int = 0                       # 0 = sin tope rígido diario (deja correr los días buenos)
    cost_efficiency_min_trades: int = 3               # desde 3 trades evalúa ratio bruto/costos en vivo
    max_drawdown_pct: float = 0.022
    max_consecutive_losses: int = 2
    cooldown_minutes_after_losses: int = 20
    symbol_cooldown_minutes: int = 20
    max_trades_per_hour: int = 3
    min_reward_cost_ratio: float = 5.0
    min_reward_risk: float = 2.0
    max_spread_pct: float = 0.006
    max_slippage_pct: float = 0.002
    min_confidence: float = 0.72
    max_total_exposure_pct: float = 0.85


class CostsCfg(BaseModel):
    commission_pct_per_side: float = 0.005
    vat_on_commission: float = 0.21
    market_fees_pct_per_side: float = 0.0008

    @property
    def per_side(self) -> float:
        return self.commission_pct_per_side * (1 + self.vat_on_commission) + self.market_fees_pct_per_side

    @property
    def round_trip(self) -> float:
        return 2 * self.per_side

    def fee(self, notional: float) -> float:
        return abs(notional) * self.per_side


class MoodCfg(BaseModel):
    chaotic_index_z: float = 3.0
    volatile_vol_ratio: float = 1.8
    chaotic_vol_ratio: float = 2.8
    spread_widening_ratio: float = 2.0
    min_breadth_for_longs: float = 0.35
    regime_flip_limit: int = 4


class InstrumentAnalystCfg(BaseModel):
    min_score: float = 55.0
    max_selected: int = 7
    min_selected: int = 3
    max_per_sector: int = 2


class Instrument(BaseModel):
    symbol: str
    sector: str = "GENERAL"
    asset_class: Literal["EQUITY", "ETF", "BOND"] = "EQUITY"
    static_risk: Literal["LOW", "MEDIUM", "HIGH"] = "MEDIUM"
    sim_price: float = 1000.0
    sim_vol: float = 0.002
    moat_score: float = 65.0
    valuation_score: float = 65.0


class SP500Cfg(BaseModel):
    name: str = "Cartera S&P 500 (Largo Plazo)"
    strategy_mode: Literal["intraday", "long_term"] = "long_term"
    currency: str = "USD"
    capital_ars: float = 1_000_000          # presupuesto inicial en PESOS argentinos
    fx_rate_ars_per_usd: float = 1665.0     # tipo de cambio MEP ARS/USD para convertir el $1M ARS a dólares
    allow_fractional_qty: bool = True       # permite fracciones de acciones/ETF en USD (ej. 0.2850 SPY)
    ticker_suffix: str = ""
    market_hours: MarketHours = Field(
        default_factory=lambda: MarketHours(
            timezone="America/New_York",
            open="09:30",
            close="16:00",
            no_entry_after_open_min=15,
            no_entry_before_close_min=10,
            flatten_before_close_min=0,
            auto_start=True,
            ignore_schedule_in_simulation=True,
        )
    )
    portfolios: Portfolios = Field(
        default_factory=lambda: Portfolios(
            conservative=SleeveCfg(weight=0.8, allowed_risk=["LOW", "MEDIUM"], max_open_positions=5),
            aggressive=SleeveCfg(weight=0.2, allowed_risk=["HIGH"], max_open_positions=2),
        )
    )
    risk: RiskCfg = Field(
        default_factory=lambda: RiskCfg(
            risk_per_trade_pct=0.010,
            max_position_pct_of_sleeve=0.25,
            stop_atr_mult=5.0,
            take_profit_rr=3.0,
            trailing_atr_mult=3.5,
            breakeven_at_r=1.2,
            trailing_activation_r=2.0,
            min_target_pct=0.060,
            max_holding_minutes=0,          # 0 = sin salida por tiempo (retiene días/semanas)
            min_holding_minutes=1440,       # horizonte mínimo referencial: 1+ día
            daily_max_loss_pct=0.030,
            daily_profit_lock_pct=0.0,      # 0 = sin techo fijo de ganancia en largo plazo
            positive_day_protect_trigger_pct=0.030,
            positive_day_floor_pct=0.010,
            trailing_profit_keep_ratio=0.60,
            max_daily_fees_pct=0.0,         # 0 = sin tope rígido absoluto
            max_trades_per_day=0,           # 0 = sin límite rígido diario (acumula dips disponibles)
            cost_efficiency_min_trades=3,
            max_drawdown_pct=0.060,
            max_consecutive_losses=3,
            cooldown_minutes_after_losses=20,
            symbol_cooldown_minutes=30,
            max_trades_per_hour=0,          # 0 = permite comprar múltiples puntas bajas si el mercado corrige
            min_reward_cost_ratio=15.0,
            min_reward_risk=2.5,
            max_spread_pct=0.006,
            max_slippage_pct=0.003,
            min_confidence=0.65,
            max_total_exposure_pct=0.90,
        )
    )
    costs: CostsCfg = Field(
        default_factory=lambda: CostsCfg(
            commission_pct_per_side=0.0005,
            vat_on_commission=0.0,
            market_fees_pct_per_side=0.0002,
        )
    )
    universe: List[Instrument] = Field(
        default_factory=lambda: [
            Instrument(symbol="SPY", sector="INDEX_SP500", asset_class="ETF", static_risk="LOW", sim_price=590.0, sim_vol=0.0011, moat_score=92, valuation_score=74),
            Instrument(symbol="BRK-B", sector="FINANCIERO_VALUE", asset_class="EQUITY", static_risk="LOW", sim_price=465.0, sim_vol=0.0012, moat_score=94, valuation_score=84),
            Instrument(symbol="JNJ", sector="SALUD", asset_class="EQUITY", static_risk="LOW", sim_price=158.0, sim_vol=0.0011, moat_score=86, valuation_score=82),
            Instrument(symbol="MSFT", sector="TECNOLOGIA", asset_class="EQUITY", static_risk="MEDIUM", sim_price=435.0, sim_vol=0.0019, moat_score=95, valuation_score=72),
            Instrument(symbol="AAPL", sector="TECNOLOGIA", asset_class="EQUITY", static_risk="MEDIUM", sim_price=232.0, sim_vol=0.0018, moat_score=94, valuation_score=70),
            Instrument(symbol="AMZN", sector="CONSUMO_DISC", asset_class="EQUITY", static_risk="MEDIUM", sim_price=215.0, sim_vol=0.0022, moat_score=90, valuation_score=73),
            Instrument(symbol="GOOGL", sector="COMUNICACIONES", asset_class="EQUITY", static_risk="MEDIUM", sim_price=182.0, sim_vol=0.0021, moat_score=90, valuation_score=80),
            Instrument(symbol="JPM", sector="FINANCIERO", asset_class="EQUITY", static_risk="MEDIUM", sim_price=240.0, sim_vol=0.0019, moat_score=84, valuation_score=79),
            Instrument(symbol="XOM", sector="ENERGIA", asset_class="EQUITY", static_risk="MEDIUM", sim_price=118.0, sim_vol=0.0020, moat_score=78, valuation_score=81),
            Instrument(symbol="NVDA", sector="SEMICONDUCTORES", asset_class="EQUITY", static_risk="HIGH", sim_price=138.0, sim_vol=0.0034, moat_score=92, valuation_score=64),
            Instrument(symbol="META", sector="COMUNICACIONES", asset_class="EQUITY", static_risk="HIGH", sim_price=595.0, sim_vol=0.0029, moat_score=88, valuation_score=75),
            Instrument(symbol="TSLA", sector="AUTOMOTRIZ_TECH", asset_class="EQUITY", static_risk="HIGH", sim_price=340.0, sim_vol=0.0039, moat_score=76, valuation_score=55),
        ]
    )


class PlazoFijoCfg(BaseModel):
    name: str = "Plazo Fijo 30d · Banco Galicia"
    bank: str = "Banco Galicia"
    capital_ars: float = 1_000_000
    tna: float = 0.1825          # 18.25% TNA vigente canales digitales Banco Galicia (30 días)
    term_days: int = 30
    auto_renew: bool = True


class Settings(BaseModel):
    desk_name: str = "Cartera BYMA (Argentina)"
    strategy_mode: Literal["intraday", "long_term"] = "intraday"
    currency: str = "ARS"
    ticker_suffix: str = ".BA"
    mode: Literal["paper", "live"] = "paper"
    data_feed: Literal["simulator", "yfinance", "broker"] = "simulator"
    broker: Literal["paper", "iol", "primary"] = "paper"
    capital_ars: float = 1_000_000
    capital_base_ars: float = 1_000_000
    fx_rate_ars_per_usd: float = 1.0
    allow_fractional_qty: bool = False
    tick_seconds: float = 2
    allow_short: bool = False
    market_hours: MarketHours = MarketHours()
    portfolios: Portfolios = Portfolios()
    risk: RiskCfg = RiskCfg()
    costs: CostsCfg = CostsCfg()
    mood: MoodCfg = MoodCfg()
    instrument_analyst: InstrumentAnalystCfg = InstrumentAnalystCfg()
    universe: List[Instrument] = Field(default_factory=list)
    sp500: SP500Cfg = Field(default_factory=SP500Cfg)
    plazo_fijo: PlazoFijoCfg = Field(default_factory=PlazoFijoCfg)

    @property
    def live_allowed_by_env(self) -> bool:
        return os.getenv("ALLOW_LIVE_TRADING", "false").lower() == "true"

    def for_sp500(self) -> "Settings":
        """Construye un Settings independiente dedicado al S&P 500 ($1M ARS convertido a USD MEP)."""
        sp = self.sp500
        cap_usd = round(sp.capital_ars / sp.fx_rate_ars_per_usd, 2)
        return Settings(
            desk_name=sp.name,
            strategy_mode=sp.strategy_mode,
            currency=sp.currency,
            ticker_suffix=sp.ticker_suffix,
            mode=self.mode,
            data_feed=self.data_feed,
            broker=self.broker,
            capital_ars=cap_usd,                 # capital operativo en moneda nativa del desk (USD)
            capital_base_ars=sp.capital_ars,     # presupuesto original en ARS ($1.000.000)
            fx_rate_ars_per_usd=sp.fx_rate_ars_per_usd,
            allow_fractional_qty=sp.allow_fractional_qty,
            tick_seconds=self.tick_seconds,
            allow_short=self.allow_short,
            market_hours=sp.market_hours.model_copy(deep=True),
            portfolios=sp.portfolios.model_copy(deep=True),
            risk=sp.risk.model_copy(deep=True),
            costs=sp.costs.model_copy(deep=True),
            mood=self.mood.model_copy(deep=True),
            instrument_analyst=self.instrument_analyst.model_copy(deep=True),
            universe=[i.model_copy(deep=True) for i in sp.universe],
            sp500=sp.model_copy(deep=True),
            plazo_fijo=self.plazo_fijo.model_copy(deep=True),
        )


def load_settings(path: str | Path | None = None) -> Settings:
    path = Path(path or os.getenv("INVESTMENTS_CONFIG", ROOT / "config" / "settings.yaml"))
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return Settings(**raw)
