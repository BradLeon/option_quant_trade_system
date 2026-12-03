"""Strategy Registry — maps strategy names to factory functions.

All strategies are V2 implementations using the generate_signals()
single entry point. Used by both backtest and live trading.
"""

from __future__ import annotations

import logging
from typing import Any

from src.strategy.protocol import StrategyProtocol
from src.strategy.signals.sma import SmaComparison
from src.strategy.signals.momentum import MomentumConfig

logger = logging.getLogger(__name__)


def _create_sma_stock_buy_and_hold(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.sma_stock import SmaStockStrategy, SmaStockConfig
    config = SmaStockConfig(
        name="spy_buy_and_hold_sma_timing",
        sma_period=200,
        comparison=SmaComparison.PRICE_VS_SMA,
        decision_frequency=1,
        **kwargs,
    )
    return SmaStockStrategy(config)


def _create_sma_stock_freq5(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.sma_stock import SmaStockStrategy, SmaStockConfig
    config = SmaStockConfig(
        name="spy_sma200_freq5_timing",
        sma_period=200,
        short_period=50,
        comparison=SmaComparison.SMA_CROSS,
        decision_frequency=5,
        **kwargs,
    )
    return SmaStockStrategy(config)


def _create_sma_leaps(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.sma_leaps import SmaLeapsStrategy, SmaLeapsConfig
    config = SmaLeapsConfig(name="long_leaps_call_sma_timing", **kwargs)
    return SmaLeapsStrategy(config)


def _create_momentum_lev(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.momentum_mixed import MomentumMixedStrategy, MomentumMixedConfig
    config = MomentumMixedConfig(
        name="spy_momentum_lev_vol_target",
        use_stock_component=True,
        cash_interest_enabled=False,
        **kwargs,
    )
    return MomentumMixedStrategy(config)


def _create_leaps_only(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.momentum_mixed import MomentumMixedStrategy, MomentumMixedConfig
    config = MomentumMixedConfig(
        name="spy_leaps_only_vol_target",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return MomentumMixedStrategy(config)


def _create_leaps_baseline(**kwargs) -> StrategyProtocol:
    """Baseline LEAPS (identical to leaps_only, for A/B comparison)."""
    from src.strategy.versions.momentum_mixed import MomentumMixedStrategy, MomentumMixedConfig
    config = MomentumMixedConfig(
        name="leaps_baseline",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return MomentumMixedStrategy(config)


def _create_leaps_theta_guard(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.leaps_variants import LeapsThetaGuardStrategy
    from src.strategy.versions.momentum_mixed import MomentumMixedConfig
    config = MomentumMixedConfig(
        name="leaps_theta_guard",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return LeapsThetaGuardStrategy(config)


def _create_leaps_vega_guard(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.leaps_variants import LeapsVegaGuardStrategy
    from src.strategy.versions.momentum_mixed import MomentumMixedConfig
    config = MomentumMixedConfig(
        name="leaps_vega_guard",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return LeapsVegaGuardStrategy(config)


def _create_leaps_rebal_down_only(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.leaps_variants import LeapsRebalDownOnlyStrategy
    from src.strategy.versions.momentum_mixed import MomentumMixedConfig
    config = MomentumMixedConfig(
        name="leaps_rebal_down_only",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return LeapsRebalDownOnlyStrategy(config)


def _create_leaps_stop_loss(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.leaps_variants import LeapsStopLossStrategy
    from src.strategy.versions.momentum_mixed import MomentumMixedConfig
    config = MomentumMixedConfig(
        name="leaps_stop_loss",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return LeapsStopLossStrategy(config)


def _create_leaps_dd_deleverage(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.leaps_variants import LeapsDrawdownDeleverageStrategy
    from src.strategy.versions.momentum_mixed import MomentumMixedConfig
    config = MomentumMixedConfig(
        name="leaps_dd_deleverage",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return LeapsDrawdownDeleverageStrategy(config)


def _create_momentum_mixed_v2(**kwargs) -> StrategyProtocol:
    """LEAPS V2: Theta Guard (roll_dte=90) + Vega Guard (VIX spike reduce)."""
    from src.strategy.versions.momentum_mixed_v2 import (
        MomentumMixedV2Strategy,
        MomentumMixedV2Config,
    )
    config = MomentumMixedV2Config(
        name="momentum_mixed_v2",
        use_stock_component=False,
        cash_interest_enabled=True,
        **kwargs,
    )
    return MomentumMixedV2Strategy(config)


def _create_leaps_only_cash_sweep(**kwargs) -> StrategyProtocol:
    """LEAPS-only with active SGOV cash sweep (replaces passive interest)."""
    from src.strategy.versions.momentum_mixed import MomentumMixedStrategy, MomentumMixedConfig
    from src.strategy.cash_sweep import CashSweepConfig
    config = MomentumMixedConfig(
        name="spy_leaps_only_cash_sweep",
        use_stock_component=False,
        cash_interest_enabled=False,
        cash_sweep_config=CashSweepConfig(enabled=True, instrument_symbol="SHV"),
        **kwargs,
    )
    return MomentumMixedStrategy(config)


def _create_leaps_v2_cash_sweep(**kwargs) -> StrategyProtocol:
    """LEAPS V2 with active cash sweep.

    Backtest uses SHV (full history since 2007, ~$110 price range).
    Live trading uses SGOV (better liquidity, ~$100 price range).
    The instrument can be overridden via kwargs.
    """
    from src.strategy.versions.momentum_mixed_v2 import (
        MomentumMixedV2Strategy,
        MomentumMixedV2Config,
    )
    from src.strategy.cash_sweep import CashSweepConfig
    config = MomentumMixedV2Config(
        name="leaps_v2_cash_sweep",
        use_stock_component=False,
        cash_interest_enabled=False,
        cash_sweep_config=CashSweepConfig(
            enabled=True,
            instrument_symbol="SHV",  # Backtest: SHV (full history); live: override to SGOV
        ),
        **kwargs,
    )
    return MomentumMixedV2Strategy(config)


def _create_leaps_v2_no_sweep(**kwargs) -> StrategyProtocol:
    """LEAPS V2 baseline: no cash sweep, no passive interest. Cash sits idle."""
    from src.strategy.versions.momentum_mixed_v2 import (
        MomentumMixedV2Strategy,
        MomentumMixedV2Config,
    )
    config = MomentumMixedV2Config(
        name="leaps_v2_no_sweep",
        use_stock_component=False,
        cash_interest_enabled=False,
        **kwargs,
    )
    return MomentumMixedV2Strategy(config)


def _create_leaps_vixterm(**kwargs) -> StrategyProtocol:
    """LEAPS + VIX term structure timing + SHV cash sweep."""
    from src.strategy.versions.leaps_vixterm import (
        LeapsVIXTermStrategy,
        LeapsVIXTermConfig,
    )
    config = LeapsVIXTermConfig(name="leaps_vixterm", **kwargs)
    return LeapsVIXTermStrategy(config)


def _create_leaps_vixterm_no_rate(**kwargs) -> StrategyProtocol:
    """LEAPS VIXTerm without rate momentum (A/B: isolate VIXTerm effect)."""
    from src.strategy.versions.leaps_vixterm import (
        LeapsVIXTermStrategy,
        LeapsVIXTermConfig,
        RateMomentumConfig,
    )
    config = LeapsVIXTermConfig(
        name="leaps_vixterm_no_rate",
        rate_momentum=RateMomentumConfig(enabled=False),
        **kwargs,
    )
    return LeapsVIXTermStrategy(config)


def _create_leaps_vixterm_rate_only(**kwargs) -> StrategyProtocol:
    """LEAPS with rate momentum only, no VIXTerm (A/B: isolate rate effect)."""
    from src.strategy.versions.leaps_vixterm import (
        LeapsVIXTermStrategy,
        LeapsVIXTermConfig,
        VIXTermConfig,
    )
    # Set VIXTerm thresholds impossibly high → effectively disabled
    config = LeapsVIXTermConfig(
        name="leaps_vixterm_rate_only",
        vixterm=VIXTermConfig(
            severe_backwardation=99.0,
            mild_backwardation=99.0,
            near_flat=99.0,
        ),
        **kwargs,
    )
    return LeapsVIXTermStrategy(config)


def _create_leaps_smartrisk(**kwargs) -> StrategyProtocol:
    """LEAPS + SmartRisk 3-tier: panic + bear limiter + vol target."""
    from src.strategy.versions.leaps_smartrisk import (
        LeapsSmartRiskStrategy,
        LeapsSmartRiskConfig,
    )
    config = LeapsSmartRiskConfig(name="leaps_smartrisk", **kwargs)
    return LeapsSmartRiskStrategy(config)


_MACRO_SMARTRISK_FIELD_ALIASES: dict[str, dict[str, str]] = {
    "execution_guard": {
        "bypass_cooldown_on_derisk": "fast_derisk_bypass_cooldown",
        "bypass_derisk_cooldown": "fast_derisk_bypass_cooldown",
        "derisk_bypass_cooldown": "fast_derisk_bypass_cooldown",
        "add_rebalance_threshold": "rebalance_up_threshold",
        "up_rebalance_threshold": "rebalance_up_threshold",
        "derisk_rebalance_threshold": "rebalance_down_threshold",
        "down_rebalance_threshold": "rebalance_down_threshold",
    },
}


def get_macro_smartrisk_block_fields() -> dict[str, list[str]]:
    """返回 leaps_macro_smartrisk 各可插拔配置块的精确字段名（供 LLM 提示词与清洗器共享）。"""
    from dataclasses import fields

    from src.strategy.signals.macro_valuation import (
        BondPricingModulatorConfig,
        ERPModulatorConfig,
        LiquidityModulatorConfig,
        ValuationModulatorConfig,
    )
    from src.strategy.versions.leaps_macro_smartrisk import (
        ExecutionGuardConfig,
        SafeHavenSweepConfig,
    )

    return {
        "liquidity": [f.name for f in fields(LiquidityModulatorConfig)],
        "valuation": [f.name for f in fields(ValuationModulatorConfig)],
        "erp": [f.name for f in fields(ERPModulatorConfig)],
        "forward_bond": [f.name for f in fields(BondPricingModulatorConfig)],
        "execution_guard": [f.name for f in fields(ExecutionGuardConfig)],
        "safe_haven_sweep": [f.name for f in fields(SafeHavenSweepConfig)],
    }


def normalize_macro_smartrisk_kwargs(raw_kwargs: dict[str, Any]) -> dict[str, Any]:
    """将 LLM 生成的 strategy_kwargs 规范化为合法 dataclass 字段（映射常见别名并剔除未知键）。"""
    from dataclasses import fields

    from src.strategy.signals.macro_valuation import (
        BondPricingModulatorConfig,
        ERPModulatorConfig,
        LiquidityModulatorConfig,
        ValuationModulatorConfig,
    )
    from src.strategy.versions.leaps_macro_smartrisk import (
        ExecutionGuardConfig,
        SafeHavenSweepConfig,
    )
    from src.strategy.versions.leaps_smartrisk import BearLimiterConfig, PanicBreakerConfig

    block_cls_map = {
        "liquidity": LiquidityModulatorConfig,
        "valuation": ValuationModulatorConfig,
        "erp": ERPModulatorConfig,
        "forward_bond": BondPricingModulatorConfig,
        "execution_guard": ExecutionGuardConfig,
        "safe_haven_sweep": SafeHavenSweepConfig,
        "panic": PanicBreakerConfig,
        "bear": BearLimiterConfig,
    }
    cleaned: dict[str, Any] = {}
    for block_key, block_val in (raw_kwargs or {}).items():
        if block_key in block_cls_map and isinstance(block_val, dict):
            valid_names = {f.name for f in fields(block_cls_map[block_key])}
            aliases = _MACRO_SMARTRISK_FIELD_ALIASES.get(block_key, {})
            norm_block: dict[str, Any] = {}
            for k, v in block_val.items():
                canonical = aliases.get(k, k)
                if canonical in valid_names:
                    # 显式标准键优先于别名键
                    if canonical not in norm_block or k == canonical:
                        norm_block[canonical] = v
                else:
                    logger.warning(
                        f"Ignoring unknown field '{k}' in {block_key} config (valid={sorted(valid_names)})"
                    )
            cleaned[block_key] = norm_block
        else:
            cleaned[block_key] = block_val
    return cleaned


def _create_leaps_macro_smartrisk(**kwargs) -> StrategyProtocol:
    """LEAPS + Macro SmartRisk: 3-tier SmartRisk + pluggable Tier 4 liquidity/valuation/ERP/forward_bond."""
    from src.strategy.signals.macro_valuation import (
        BondPricingModulatorConfig,
        ERPModulatorConfig,
        LiquidityModulatorConfig,
        ValuationModulatorConfig,
    )
    from src.strategy.versions.leaps_macro_smartrisk import (
        ExecutionGuardConfig,
        LeapsMacroSmartRiskConfig,
        LeapsMacroSmartRiskStrategy,
        SafeHavenSweepConfig,
    )
    from src.strategy.versions.leaps_smartrisk import (
        BearLimiterConfig,
        PanicBreakerConfig,
    )

    cfg_kwargs = normalize_macro_smartrisk_kwargs(dict(kwargs))
    for key, cls in (
        ("liquidity", LiquidityModulatorConfig),
        ("valuation", ValuationModulatorConfig),
        ("erp", ERPModulatorConfig),
        ("forward_bond", BondPricingModulatorConfig),
        ("execution_guard", ExecutionGuardConfig),
        ("safe_haven_sweep", SafeHavenSweepConfig),
        ("panic", PanicBreakerConfig),
        ("bear", BearLimiterConfig),
    ):
        if key in cfg_kwargs and isinstance(cfg_kwargs[key], dict):
            cfg_kwargs[key] = cls(**cfg_kwargs[key])

    cfg_kwargs.setdefault("name", "leaps_macro_smartrisk")
    config = LeapsMacroSmartRiskConfig(**cfg_kwargs)
    return LeapsMacroSmartRiskStrategy(config)


def _create_leaps_smartrisk_fast_derisk(**kwargs) -> StrategyProtocol:
    """RSI Round 02 优胜策略 (r02_p0_fast_derisk): 3-Tier SmartRisk + 不对称冷却期（减仓免冷却，加仓保留5日冷却）。"""
    from src.strategy.signals.macro_valuation import (
        BondPricingModulatorConfig,
        ERPModulatorConfig,
        LiquidityModulatorConfig,
        ValuationModulatorConfig,
    )
    from src.strategy.versions.leaps_macro_smartrisk import ExecutionGuardConfig
    from src.strategy.versions.leaps_smartrisk import (
        BearLimiterConfig,
        PanicBreakerConfig,
    )
    from src.strategy.versions.leaps_smartrisk_fast_derisk import (
        LeapsSmartRiskFastDeriskConfig,
        LeapsSmartRiskFastDeriskStrategy,
    )

    cfg_kwargs = dict(kwargs)
    for key, cls in (
        ("execution_guard", ExecutionGuardConfig),
        ("liquidity", LiquidityModulatorConfig),
        ("valuation", ValuationModulatorConfig),
        ("erp", ERPModulatorConfig),
        ("forward_bond", BondPricingModulatorConfig),
        ("panic", PanicBreakerConfig),
        ("bear", BearLimiterConfig),
    ):
        if key in cfg_kwargs and isinstance(cfg_kwargs[key], dict):
            cfg_kwargs[key] = cls(**cfg_kwargs[key])

    cfg_kwargs.setdefault("name", "leaps_smartrisk_fast_derisk")
    config = LeapsSmartRiskFastDeriskConfig(**cfg_kwargs)
    return LeapsSmartRiskFastDeriskStrategy(config)


def _create_leaps_smartrisk_real_rate(**kwargs) -> StrategyProtocol:
    """RSI Round 03 优胜策略 (r03_real_rate_dfii10_p0): 3-Tier SmartRisk + P0 快减仓 + 10Y 实际利率 (DFII10) 前瞻护栏。"""
    from src.strategy.signals.macro_valuation import (
        BondPricingModulatorConfig,
        ERPModulatorConfig,
        LiquidityModulatorConfig,
        ValuationModulatorConfig,
    )
    from src.strategy.versions.leaps_macro_smartrisk import (
        ExecutionGuardConfig,
        SafeHavenSweepConfig,
    )
    from src.strategy.versions.leaps_smartrisk import (
        BearLimiterConfig,
        PanicBreakerConfig,
    )
    from src.strategy.versions.leaps_smartrisk_real_rate import (
        LeapsSmartRiskRealRateConfig,
        LeapsSmartRiskRealRateStrategy,
    )

    cfg_kwargs = normalize_macro_smartrisk_kwargs(dict(kwargs))
    for key, cls in (
        ("execution_guard", ExecutionGuardConfig),
        ("forward_bond", BondPricingModulatorConfig),
        ("safe_haven_sweep", SafeHavenSweepConfig),
        ("liquidity", LiquidityModulatorConfig),
        ("valuation", ValuationModulatorConfig),
        ("erp", ERPModulatorConfig),
        ("panic", PanicBreakerConfig),
        ("bear", BearLimiterConfig),
    ):
        if key in cfg_kwargs and isinstance(cfg_kwargs[key], dict):
            cfg_kwargs[key] = cls(**cfg_kwargs[key])

    cfg_kwargs.setdefault("name", "leaps_smartrisk_real_rate")
    config = LeapsSmartRiskRealRateConfig(**cfg_kwargs)
    return LeapsSmartRiskRealRateStrategy(config)


def _create_leaps_smartrisk_allweather(**kwargs) -> StrategyProtocol:
    """RSI Round 10 稳健定型版 (r10_aw_bear_expand_40): QQQ LEAPS 实际利率版 + 25%/40% 熊市温和扩容全天候 3 资产多周期 Top-1。"""
    from src.strategy.signals.macro_valuation import (
        BondPricingModulatorConfig,
        ERPModulatorConfig,
        LiquidityModulatorConfig,
        ValuationModulatorConfig,
    )
    from src.strategy.versions.leaps_macro_smartrisk import (
        ExecutionGuardConfig,
        SafeHavenSweepConfig,
    )
    from src.strategy.versions.leaps_smartrisk import (
        BearLimiterConfig,
        PanicBreakerConfig,
    )
    from src.strategy.versions.leaps_smartrisk_allweather import (
        LeapsSmartRiskAllWeatherConfig,
        LeapsSmartRiskAllWeatherStrategy,
    )

    cfg_kwargs = normalize_macro_smartrisk_kwargs(dict(kwargs))
    for key, cls in (
        ("execution_guard", ExecutionGuardConfig),
        ("forward_bond", BondPricingModulatorConfig),
        ("safe_haven_sweep", SafeHavenSweepConfig),
        ("liquidity", LiquidityModulatorConfig),
        ("valuation", ValuationModulatorConfig),
        ("erp", ERPModulatorConfig),
        ("panic", PanicBreakerConfig),
        ("bear", BearLimiterConfig),
    ):
        if key in cfg_kwargs and isinstance(cfg_kwargs[key], dict):
            cfg_kwargs[key] = cls(**cfg_kwargs[key])

    cfg_kwargs.setdefault("name", "leaps_smartrisk_allweather")
    config = LeapsSmartRiskAllWeatherConfig(**cfg_kwargs)
    return LeapsSmartRiskAllWeatherStrategy(config)


def _create_leaps_short_put_v3(**kwargs) -> StrategyProtocol:
    """LEAPS V3: momentum LEAPS + short put spread overlay on idle cash."""
    from src.strategy.versions.leaps_short_put_v3 import (
        LeapsShortPutV3Strategy,
        LeapsShortPutV3Config,
    )
    config = LeapsShortPutV3Config(name="leaps_short_put_v3", **kwargs)
    return LeapsShortPutV3Strategy(config)


def _create_leaps_v3_naked(**kwargs) -> StrategyProtocol:
    """LEAPS V3 naked: single-leg short put overlay (no spread protection)."""
    from src.strategy.versions.leaps_short_put_v3 import (
        LeapsShortPutV3Strategy,
        LeapsShortPutV3Config,
    )
    from src.strategy.overlay.short_put_overlay import ShortPutOverlayConfig
    config = LeapsShortPutV3Config(
        name="leaps_v3_naked",
        overlay=ShortPutOverlayConfig(
            use_spread=False,
            max_spreads=5,         # Fewer contracts (higher margin per contract)
            max_margin_pct=0.40,   # More conservative (no defined risk)
        ),
        **kwargs,
    )
    return LeapsShortPutV3Strategy(config)


def _create_bull_put_spread(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.spread import BullPutSpreadStrategy, BullPutSpreadConfig
    config = BullPutSpreadConfig(**kwargs)
    return BullPutSpreadStrategy(config)


def _create_bull_put_spread_more(**kwargs) -> StrategyProtocol:
    """More spreads variant: 8 spreads instead of 10 default."""
    from src.strategy.versions.spread import BullPutSpreadStrategy, BullPutSpreadConfig
    overrides = dict(name="bull_put_spread_more", max_spreads=8, spread_width=10.0)
    overrides.update(kwargs)
    return BullPutSpreadStrategy(BullPutSpreadConfig(**overrides))


def _create_bull_put_spread_tight(**kwargs) -> StrategyProtocol:
    """Tighter profit target: 65% instead of 50%."""
    from src.strategy.versions.spread import BullPutSpreadStrategy, BullPutSpreadConfig
    overrides = dict(name="bull_put_spread_tight", profit_target_pct=0.65, spread_width=10.0)
    overrides.update(kwargs)
    return BullPutSpreadStrategy(BullPutSpreadConfig(**overrides))


def _create_bull_put_spread_wide(**kwargs) -> StrategyProtocol:
    """Wider spread: $15 width instead of $5."""
    from src.strategy.versions.spread import BullPutSpreadStrategy, BullPutSpreadConfig
    overrides = dict(name="bull_put_spread_wide", spread_width=15.0)
    overrides.update(kwargs)
    return BullPutSpreadStrategy(BullPutSpreadConfig(**overrides))


def _create_bull_put_spread_conservative(**kwargs) -> StrategyProtocol:
    """Conservative: fewer spreads, tighter DTE, lower delta."""
    from src.strategy.versions.spread import BullPutSpreadStrategy, BullPutSpreadConfig
    overrides = dict(
        name="bull_put_spread_conservative",
        max_spreads=3,
        spread_width=5.0,
        short_put_delta=0.20,
        target_dte_min=30,
        target_dte_max=45,
    )
    overrides.update(kwargs)
    return BullPutSpreadStrategy(BullPutSpreadConfig(**overrides))


def _create_cross_asset_dual_momentum(**kwargs) -> StrategyProtocol:
    """方向 1 骨架：跨资产双动量配置（股 × 金 × 债 × 商品）。"""
    from src.strategy.versions.cross_asset_dual_momentum import (
        CrossAssetDualMomentumConfig,
        CrossAssetDualMomentumStrategy,
    )

    config = CrossAssetDualMomentumConfig(**kwargs)
    return CrossAssetDualMomentumStrategy(config)


def _create_sector_rotation_momentum(**kwargs) -> StrategyProtocol:
    """方向 2 骨架：高景气行业横截面动量轮动。"""
    from src.strategy.versions.sector_rotation_momentum import (
        SectorRotationConfig,
        SectorRotationMomentumStrategy,
    )

    config = SectorRotationConfig(**kwargs)
    return SectorRotationMomentumStrategy(config)


def _create_vrp_income_engine(**kwargs) -> StrategyProtocol:
    """方向 3 骨架：期权卖波 / PMCC 收租副引擎（VRP）。"""
    from src.strategy.versions.vrp_income_engine import (
        VRPIncomeConfig,
        VRPIncomeEngineStrategy,
    )

    config = VRPIncomeConfig(**kwargs)
    return VRPIncomeEngineStrategy(config)


def _create_cta_tsmom_trend(**kwargs) -> StrategyProtocol:
    """方向 4 骨架：CTA 跨市场时间序列动量（TSMOM）。"""
    from src.strategy.versions.cta_tsmom_trend import (
        CTATSMOMConfig,
        CTATSMOMTrendStrategy,
    )

    config = CTATSMOMConfig(**kwargs)
    return CTATSMOMTrendStrategy(config)


def _create_short_put_with(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.short_options import ShortPutStrategy, ShortPutConfig
    return ShortPutStrategy(ShortPutConfig(
        name="short_put_with_assignment",
        allow_assignment=True,
        technical_enabled=True,
        win_probability_enabled=False,
    ))


def _create_short_put_without(**kwargs) -> StrategyProtocol:
    from src.strategy.versions.short_options import ShortPutStrategy, ShortPutConfig
    return ShortPutStrategy(ShortPutConfig(
        name="short_put_without_assignment",
        allow_assignment=False,
        technical_enabled=False,
        win_probability_enabled=True,
    ))


def _create_leverage_rotation(**kwargs) -> StrategyProtocol:
    """Leverage Rotation Strategy (论文 LRS): SMA200 二元信号 + LEAPS + SHV sweep."""
    from src.strategy.versions.leverage_rotation import LeverageRotationStrategy, LeverageRotationConfig
    config = LeverageRotationConfig(**kwargs)
    return LeverageRotationStrategy(config)


def _create_all_weather(**kwargs) -> StrategyProtocol:
    """All-Weather Multi-Asset Allocation: trend-following + inverse-vol weighting."""
    from src.strategy.versions.all_weather import AllWeatherStrategy, AllWeatherConfig
    config = AllWeatherConfig(**kwargs)
    return AllWeatherStrategy(config)


# Registry: name → factory function
_REGISTRY: dict[str, Any] = {
    # New V2 strategies (parameterized)
    "sma_stock": _create_sma_stock_buy_and_hold,
    "sma_leaps": _create_sma_leaps,
    "momentum_mixed": _create_momentum_lev,
    "momentum_leaps_only": _create_leaps_only,

    # Legacy name compatibility (map to V2)
    "spy_buy_and_hold_sma_timing": _create_sma_stock_buy_and_hold,
    "spy_sma200_freq5_timing": _create_sma_stock_freq5,
    "long_leaps_call_sma_timing": _create_sma_leaps,
    "spy_momentum_lev_vol_target": _create_momentum_lev,
    "spy_leaps_only_vol_target": _create_leaps_only,

    # LEAPS risk improvement variants (A/B testing)
    "leaps_baseline": _create_leaps_baseline,
    "leaps_theta_guard": _create_leaps_theta_guard,
    "leaps_vega_guard": _create_leaps_vega_guard,
    "leaps_rebal_down_only": _create_leaps_rebal_down_only,
    "leaps_stop_loss": _create_leaps_stop_loss,
    "leaps_dd_deleverage": _create_leaps_dd_deleverage,

    # LEAPS V2 (combined V1+V2 improvements)
    "momentum_mixed_v2": _create_momentum_mixed_v2,
    "leaps_v2": _create_momentum_mixed_v2,

    # LEAPS with active cash sweep (SGOV ETF)
    "leaps_cash_sweep": _create_leaps_only_cash_sweep,
    "leaps_v2_cash_sweep": _create_leaps_v2_cash_sweep,
    "leaps_v2_no_sweep": _create_leaps_v2_no_sweep,

    # LEAPS VIXTerm (VIX term structure timing + SHV sweep)
    "leaps_vixterm": _create_leaps_vixterm,
    "leaps_vixterm_no_rate": _create_leaps_vixterm_no_rate,
    "leaps_vixterm_rate_only": _create_leaps_vixterm_rate_only,

    # LEAPS SmartRisk (3-tier: panic + bear + vol target)
    "leaps_smartrisk": _create_leaps_smartrisk,
    "leaps_macro_smartrisk": _create_leaps_macro_smartrisk,
    "leaps_smartrisk_fast_derisk": _create_leaps_smartrisk_fast_derisk,
    "leaps_smartrisk_real_rate": _create_leaps_smartrisk_real_rate,
    "leaps_smartrisk_allweather": _create_leaps_smartrisk_allweather,

    # LEAPS V3 (LEAPS + short put overlay)
    "leaps_short_put_v3": _create_leaps_short_put_v3,
    "leaps_v3": _create_leaps_short_put_v3,
    "leaps_v3_naked": _create_leaps_v3_naked,

    # Multi-leg combo strategies
    "bull_put_spread": _create_bull_put_spread,
    "bull_put_spread_more": _create_bull_put_spread_more,
    "bull_put_spread_tight": _create_bull_put_spread_tight,
    "bull_put_spread_wide": _create_bull_put_spread_wide,
    "bull_put_spread_conservative": _create_bull_put_spread_conservative,

    # Leverage Rotation Strategy (论文 LRS: SMA200 binary + LEAPS + SHV)
    "leverage_rotation": _create_leverage_rotation,
    "lrs": _create_leverage_rotation,

    # All-Weather Multi-Asset Allocation
    "all_weather": _create_all_weather,
    "aw": _create_all_weather,
    "all_weather_equal": lambda **kw: _create_all_weather(use_inverse_vol=False, **kw),
    "all_weather_no_trend": lambda **kw: _create_all_weather(use_trend_filter=False, **kw),

    # Multi-Engine Orthogonal Strategy Skeletons (Engine 2 ~ Engine 5)
    "cross_asset_dual_momentum": _create_cross_asset_dual_momentum,
    "sector_rotation_momentum": _create_sector_rotation_momentum,
    "vrp_income_engine": _create_vrp_income_engine,
    "cta_tsmom_trend": _create_cta_tsmom_trend,

    # Short put (native V2)
    "short_put_with_assignment": _create_short_put_with,
    "short_put_without_assignment": _create_short_put_without,
    "short_options_with_expire_itm_stock_trade": _create_short_put_with,
    "short_options_without_expire_itm_stock_trade": _create_short_put_without,
    "short_options_with_assignment": _create_short_put_with,
    "short_options_without_assignment": _create_short_put_without,
}


class StrategyRegistry:
    """Registry for strategies (backtest & live).

    Usage:
        strategy = StrategyRegistry.create("sma_stock")
        strategy = StrategyRegistry.create("leaps_v2_cash_sweep")
    """

    @classmethod
    def create(cls, name: str, **kwargs) -> StrategyProtocol:
        factory = _REGISTRY.get(name.lower())
        if factory is None:
            available = cls.get_available_strategies()
            raise ValueError(
                f"Unknown strategy: '{name}'. Available: {available}"
            )
        return factory(**kwargs)

    @classmethod
    def get_available_strategies(cls) -> list[str]:
        return sorted(_REGISTRY.keys())

    @classmethod
    def register(cls, name: str, factory) -> None:
        _REGISTRY[name.lower()] = factory


# Backward-compat alias
BacktestStrategyRegistry = StrategyRegistry
