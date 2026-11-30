"""LEAPS + Macro SmartRisk 策略（在 leaps_smartrisk 上叠加 Tier 4 可插拔宏观与估值插槽）

设计原则:
1. 完全继承 `LeapsSmartRiskStrategy`，不改动原版 `leaps_smartrisk.py` 一行代码；
2. 默认所有 Tier 4 调节器均为 `enabled=False`，此时与原版 `leaps_smartrisk` 行为 100% 一致；
3. 支持独立或联合启用三大宏观估值调节器（供 RSI 进化框架做结构化假设验证）:
   - LiquidityModulator (方向 A: 宏观流动性刹车)
   - ValuationModulator (方向 B: 指数 P/E TTM 滚动分位数温度计)
   - ERPModulator       (方向 C: 流动性 × 估值共振 — 股权风险溢价 ERP)

Registry 名称: "leaps_macro_smartrisk"
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from src.strategy.models import MarketSnapshot
from src.strategy.signals.macro_valuation import (
    ERPModulator,
    ERPModulatorConfig,
    ExposureModulator,
    LiquidityModulator,
    LiquidityModulatorConfig,
    ValuationModulator,
    ValuationModulatorConfig,
)
from src.strategy.versions.leaps_smartrisk import (
    LeapsSmartRiskConfig,
    LeapsSmartRiskStrategy,
)

logger = logging.getLogger(__name__)


@dataclass
class ExecutionGuardConfig:
    """不对称再平衡风控执行积木（P0 减仓免冷却 + P1 慢加仓防锯齿）。

    设计原理：
    - P0 (fast_derisk_bypass_cooldown): 风险降仓（target_pct < current_pct - rebalance_down_threshold）
      绕过 min_rebalance_interval 冷却期立即执行，避免“刚加仓即遇突发利空暴跌被冷却期锁死”；
    - P1 (rebalance_up_threshold / add_cooldown_days): 提高加仓门槛并拉长加仓冷却期，
      过滤低 VIX 箱体震荡中的高频追高杀跌摩擦（LEAPS 期权买卖价差与杠杆磨损）。
    """

    enabled: bool = False
    fast_derisk_bypass_cooldown: bool = True
    rebalance_up_threshold: float = 0.25
    rebalance_down_threshold: float = 0.25
    add_cooldown_days: int = 5


@dataclass
class LeapsMacroSmartRiskConfig(LeapsSmartRiskConfig):
    """LEAPS + Macro SmartRisk 配置（兼容 LeapsSmartRiskConfig 全量字段）"""

    name: str = "leaps_macro_smartrisk"

    # Tier 4 可插拔宏观与估值调节器（默认全关，保证与基线 100% 等价）
    liquidity: LiquidityModulatorConfig = field(default_factory=LiquidityModulatorConfig)
    valuation: ValuationModulatorConfig = field(default_factory=ValuationModulatorConfig)
    erp: ERPModulatorConfig = field(default_factory=ERPModulatorConfig)

    # 执行层不对称风控积木（默认关闭，保证与基线 100% 等价）
    execution_guard: ExecutionGuardConfig = field(default_factory=ExecutionGuardConfig)


class LeapsMacroSmartRiskStrategy(LeapsSmartRiskStrategy):
    """在 LEAPS SmartRisk 3-Tier 基础上扩展 Tier 4 宏观估值与执行层不对称风控插槽。"""

    def __init__(self, config: LeapsMacroSmartRiskConfig | None = None) -> None:
        macro_cfg = config or LeapsMacroSmartRiskConfig()
        self._macro_cfg = macro_cfg
        self._execution_guard = macro_cfg.execution_guard
        self._modulators: list[ExposureModulator] = [
            LiquidityModulator(macro_cfg.liquidity),
            ValuationModulator(macro_cfg.valuation),
            ERPModulator(macro_cfg.erp),
        ]
        super().__init__(macro_cfg)

    def compute_exit_signals(
        self, market: MarketSnapshot, portfolio: Any, data_provider: Any
    ) -> list:
        # 先跑完整 SmartRisk + Tier 4 过滤，把当日 target_pct 缓存到位
        self._apply_smartrisk_filters(market, data_provider)

        eg = self._execution_guard
        if not eg.enabled:
            return super().compute_exit_signals(market, portfolio, data_provider)

        result = self._momentum.compute(market, data_provider)
        target_pct = float(result.get("target_pct", 0.0) or 0.0)
        if not result.get("data_available", True) or target_pct <= 0.0:
            return super().compute_exit_signals(market, portfolio, data_provider)

        from src.strategy.models import OptionRight

        stock_pos = [p for p in portfolio.get_stock_positions() if not p.is_cash_equivalent]
        leaps_pos = [
            p for p in portfolio.get_option_positions()
            if p.instrument.right == OptionRight.CALL and p.quantity > 0
        ]
        if not stock_pos and not leaps_pos:
            return super().compute_exit_signals(market, portfolio, data_provider)

        current_pct = self._compute_current_exposure(stock_pos, leaps_pos, market)
        delta_pct = target_pct - current_pct

        orig_threshold = self._config.rebalance_threshold
        orig_interval = self._config.min_rebalance_interval
        try:
            if delta_pct < 0.0:
                # P0: 风险降仓 — 灵敏阈值 + 跳过冷却期，绝不锁死刹车
                self._config.rebalance_threshold = eg.rebalance_down_threshold
                if eg.fast_derisk_bypass_cooldown:
                    self._config.min_rebalance_interval = 0
            else:
                # P1: 进攻加仓 — 更严格偏离门槛 + 更长加仓冷却期，过滤低VIX锯齿假突破
                self._config.rebalance_threshold = eg.rebalance_up_threshold
                self._config.min_rebalance_interval = eg.add_cooldown_days
            return super().compute_exit_signals(market, portfolio, data_provider)
        finally:
            self._config.rebalance_threshold = orig_threshold
            self._config.min_rebalance_interval = orig_interval

    def _apply_smartrisk_filters(
        self, market: MarketSnapshot, data_provider: Any
    ) -> None:
        # 1. 先完整执行原版 SmartRisk (L0 动量 + Tier 3 波动率 + Tier 1 恐慌 + Tier 2 均线慢熊)
        super()._apply_smartrisk_filters(market, data_provider)

        result = self._momentum.compute(market, data_provider)
        if result.get("_macro_filtered"):
            return
        result["_macro_filtered"] = True

        active_modulators = [m for m in self._modulators if m.enabled]
        if not active_modulators:
            return

        before_macro = result.get("target_pct", 0.0)
        if before_macro <= 0:
            return

        symbol = result.get("symbol", "")
        momentum_score = result.get("momentum_score")
        adjusted = before_macro
        regimes: dict[str, str] = {}
        details: dict[str, Any] = {}

        for mod in active_modulators:
            # P2 条件化趋势确认：若配置了 max_momentum_score 且当前动量处于满分强势，不逆势压仓
            mod_cfg = getattr(mod, "_cfg", None)
            max_score = getattr(mod_cfg, "max_momentum_score", None)
            if (
                max_score is not None
                and momentum_score is not None
                and int(momentum_score) > int(max_score)
            ):
                regimes[mod.name] = "deferred_strong_trend"
                details[mod.name] = {
                    "momentum_score": int(momentum_score),
                    "max_momentum_score": int(max_score),
                }
                continue

            decision = mod.evaluate(market, data_provider, adjusted, symbol)
            regimes[mod.name] = decision.regime
            if decision.detail:
                details[mod.name] = decision.detail
            if decision.cap is not None:
                adjusted = min(adjusted, decision.cap)
            if decision.multiplier != 1.0:
                adjusted = adjusted * decision.multiplier

        adjusted = max(0.0, min(adjusted, self._config.momentum.max_exposure))
        result["target_pct"] = adjusted
        result["macro_regimes"] = regimes
        result["macro_details"] = details

        if abs(adjusted - before_macro) > 1e-9:
            self.log(
                "macro_valuation_filter",
                "pass",
                before_target=round(before_macro, 4),
                adjusted_target=round(adjusted, 4),
                regimes=regimes,
                details=details,
            )
