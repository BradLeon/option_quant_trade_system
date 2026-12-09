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
import math
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any, Literal

from src.data.models.stock import KlineType
from src.strategy.models import (
    AlertType,
    Instrument,
    InstrumentType,
    MarketSnapshot,
    PortfolioState,
    Signal,
    SignalType,
)
from src.strategy.signals.macro_valuation import (
    BondPricingModulator,
    BondPricingModulatorConfig,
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
class SafeHavenSweepConfig:
    """闲置资金动态避险 / CTA 轮动插槽（方式 B：与 QQQ LEAPS 融合，升级死板的纯 SHV 现金管理）。

    核心原理：
    - QQQ LEAPS 永远享有资金第一优先级（开仓/加仓时自动优先卖出避险 ETF 腾出资金）；
    - 当 QQQ LEAPS 未占满账户现金（尤其在 2022 熊市/降仓期或高波震荡期），不再把闲置资金全停在 SHV，
      而是自动按以下两种已通过 1x 体检的正交范式之一进行动态配置：
      1) mode="cross_asset"（方向 1）：非美股大类双动量（GLD/TLT/XLE/DBC/UUP），绝对趋势 + 相对动量 Top-K + 波动率倒数定权；
      2) mode="cta_tsmom"（方向 4）：跨市场非股时间序列动量（TLT/GLD/DBC/UUP/USO），多周期（21/63/126/252日）趋势 + 目标波动率定权；
    - 无上升趋势时自动退回 SHV/现金，并硬保留 >= 8% 现金缓冲满足 AccountRiskGuard 底线。
    """

    enabled: bool = False
    mode: Literal["cross_asset", "cta_tsmom"] = "cross_asset"
    universe: list[str] = field(default_factory=list)   # 留空时按 mode 自动选非股正交池
    max_idle_allocation: float = 0.70                   # 非独立预算模式：闲置资金投入比例上限
    dedicated_budget_pct: float | None = None           # 独立预算占比（如 0.30 = 固定给稳健层 30% NLV 独立槽位，大幅降低与 QQQ 互抢导致的换手）
    only_when_qqq_defensive: bool = False               # True=仅当 QQQ target_pct < 1.5 时激活；False=全天候激活
    # 方向 1 (cross_asset) 参数
    momentum_lookback: int = 126
    trend_sma_period: int = 200
    top_k: int = 2
    vol_lookback: int = 60
    # 方向 4 (cta_tsmom) 参数
    target_vol: float = 0.20
    # 调仓频率与死区（交易日）
    rebalance_frequency: int = 21
    min_trade_pct: float = 0.06                         # 偏离超过账户 NLV 6% 才调仓，过滤琐碎小单
    # Round 09 精简增强（默认全部关闭，保持 leaps_smartrisk_allweather 100% 等价）
    momentum_lookbacks: list[int] | None = None         # 多周期动量窗口（如 [63, 126, 252]，消除单点基期效应）
    momentum_weights: list[float] | None = None         # 对应权重（默认 None = 严格等权，零魔法参数）
    chandelier_atr_mult: float | None = None            # 无状态波动率自适应吊灯止损倍数（如 3.0 = 63日高点回撤 >= 3×ATR20 立即免冷却快出）
    chandelier_high_lookback: int = 63                  # 吊灯止损滚动高点窗口（默认 63 交易日 ≈ 1 季度，完全无状态）
    chandelier_atr_period: int = 20                     # 吊灯止损 ATR 周期（默认 20 交易日）
    # Round 10 熊市预算动态扩容（默认关闭，保持 leaps_smartrisk_allweather 100% 等价）
    bear_budget_pct: float | None = None                # 当 QQQ target_pct <= bear_budget_qqq_threshold 时，稳健层预算自动扩容至此比例（如 0.50/0.60）
    bear_budget_qqq_threshold: float = 0.0              # 触发熊市扩容的 QQQ 目标杠杆阈值（默认 0.0 = QQQ 完全空仓时扩容）
    bear_trigger_rebalance: bool = False                # True=切入熊市扩容日免等待21日冷却立即触发一次调仓；False=仅在正常月度调仓日生效

    def resolved_universe(self) -> list[str]:
        if self.universe:
            return [str(s).upper() for s in self.universe]
        if self.mode == "cta_tsmom":
            return ["GLD", "TLT", "UUP"]
        return ["GLD", "XLE", "UUP"]


@dataclass
class LeapsMacroSmartRiskConfig(LeapsSmartRiskConfig):
    """LEAPS + Macro SmartRisk 配置（兼容 LeapsSmartRiskConfig 全量字段）"""

    name: str = "leaps_macro_smartrisk"

    # Tier 4 可插拔宏观与估值调节器（默认全关，保证与基线 100% 等价）
    liquidity: LiquidityModulatorConfig = field(default_factory=LiquidityModulatorConfig)
    valuation: ValuationModulatorConfig = field(default_factory=ValuationModulatorConfig)
    erp: ERPModulatorConfig = field(default_factory=ERPModulatorConfig)
    forward_bond: BondPricingModulatorConfig = field(default_factory=BondPricingModulatorConfig)

    # 执行层不对称风控积木（默认关闭，保证与基线 100% 等价）
    execution_guard: ExecutionGuardConfig = field(default_factory=ExecutionGuardConfig)

    # 闲置资金跨资产 / CTA 轮动插槽（默认关闭，保证与基线 100% 等价）
    safe_haven_sweep: SafeHavenSweepConfig = field(default_factory=SafeHavenSweepConfig)


class LeapsMacroSmartRiskStrategy(LeapsSmartRiskStrategy):
    """在 LEAPS SmartRisk 3-Tier 基础上扩展 Tier 4 宏观估值、债市前瞻定价、执行护栏与闲置资金轮动插槽。"""

    def __init__(self, config: LeapsMacroSmartRiskConfig | None = None) -> None:
        macro_cfg = config or LeapsMacroSmartRiskConfig()
        self._macro_cfg = macro_cfg
        self._execution_guard = macro_cfg.execution_guard
        self._safe_haven = macro_cfg.safe_haven_sweep
        self._sh_last_rebalance_day: int = 0
        self._sh_last_rebalance_date: Any = None
        self._sh_was_defensive: bool = False
        self._sh_was_bear_budget: bool = False
        self._live_context_mode: bool = False
        self._modulators: list[ExposureModulator] = [
            LiquidityModulator(macro_cfg.liquidity),
            ValuationModulator(macro_cfg.valuation),
            ERPModulator(macro_cfg.erp),
            BondPricingModulator(macro_cfg.forward_bond),
        ]
        super().__init__(macro_cfg)

    def generate_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        """若启用 safe_haven_sweep，隔离避险 ETF 持仓以免干扰 QQQ LEAPS 逻辑，并在 LEAPS 后动态配置闲置资金。"""
        sh_cfg = self._safe_haven
        if not sh_cfg.enabled:
            return super().generate_signals(market, portfolio, data_provider)

        sh_universe = sh_cfg.resolved_universe()
        sh_set = set(sh_universe)
        sh_positions = [
            p for p in portfolio.get_stock_positions()
            if p.instrument.symbol.upper() in sh_set and p.quantity > 0
        ]
        core_positions = [
            p for p in portfolio.positions
            if not (p.instrument.is_stock and p.instrument.symbol.upper() in sh_set)
        ]
        sh_mv = sum(
            p.quantity * market.get_price_or_zero(p.instrument.symbol)
            for p in sh_positions
            if market.get_price_or_zero(p.instrument.symbol) > 0
        )

        # 构造隔离后的组合与市场视图供 QQQ LEAPS 核心策略使用（隐藏避险 ETF，防止核心引擎误对 GLD/DBC 开 LEAPS）
        core_prices = {k: v for k, v in market.prices.items() if k.upper() not in sh_set}
        core_market = replace(market, prices=core_prices)
        core_portfolio = replace(portfolio, positions=core_positions)
        core_signals = super().generate_signals(core_market, core_portfolio, data_provider)

        # 拆分核心信号（LEAPS 退出 / SHV 退出 / LEAPS 入场 / SHV 入场）
        core_exits = [
            s for s in core_signals
            if s.type == SignalType.EXIT and not s.metadata.get("is_cash_equivalent")
        ]
        shv_exits = [
            s for s in core_signals
            if s.type == SignalType.EXIT and s.metadata.get("is_cash_equivalent")
        ]
        core_entries = [
            s for s in core_signals
            if s.type == SignalType.ENTRY and not s.metadata.get("is_cash_equivalent")
        ]
        shv_entries = [
            s for s in core_signals
            if s.type == SignalType.ENTRY and s.metadata.get("is_cash_equivalent")
        ]

        nlv = portfolio.nlv
        if nlv <= 0:
            return core_signals

        # 计算 LEAPS 当日净资金需求（优先由现金 + SHV + 避险 ETF 腾挪满足）
        leaps_cash_needed = 0.0
        for s in core_entries:
            px = s.quote_price or market.get_price_or_zero(s.instrument.underlying)
            if px > 0:
                leaps_cash_needed += abs(s.target_quantity) * px * s.instrument.lot_size

        # 优先匹配策略自身配置的现金等价物标的（如 SHV），避免账户同时持有少量 SGOV 时
        # next(...) 误选中未拉取报价的 SGOV 导致 shv_mv=0、稳健层预算被误判为 0%！
        cash_sym = (
            str(getattr(self._cash_sweep_config, "instrument_symbol", "SHV")).upper()
            if getattr(self, "_cash_sweep_config", None) is not None
            else "SHV"
        )
        cash_equiv_positions = [
            p for p in core_positions if p.instrument.is_stock and p.is_cash_equivalent
        ]
        shv_pos = next(
            (p for p in cash_equiv_positions if p.instrument.symbol.upper() == cash_sym),
            None,
        )
        if shv_pos is None and cash_equiv_positions:
            shv_pos = max(
                cash_equiv_positions,
                key=lambda p: p.quantity * (market.get_price_or_zero(p.instrument.symbol) or p.current_price or 0.0),
            )
        shv_px = (
            (market.get_price_or_zero(shv_pos.instrument.symbol) or shv_pos.current_price or 0.0)
            if shv_pos
            else 0.0
        )
        shv_mv = (shv_pos.quantity * shv_px) if (shv_pos and shv_px > 0) else 0.0
        shv_sell_already = sum(
            abs(s.target_quantity) * shv_px for s in shv_exits if shv_px > 0
        )
        free_cash_before_sh = portfolio.cash + shv_sell_already

        sh_exits: list[Signal] = []
        sh_entries: list[Signal] = []
        extra_shv_exits: list[Signal] = []

        # 1) 仅当 QQQ LEAPS 当日确有买入需求（leaps_cash_needed > 0）且现金+SHV全部用完仍不足时，才按比例卖出避险 ETF 让路
        #    注意：严禁在 leaps_cash_needed == 0 时因 SHV 将现金扫至 5% 而每日误触发 0.06*nlv 缺口，造成日频碎单失血！
        if leaps_cash_needed > 0:
            shortfall = leaps_cash_needed + 0.055 * nlv - free_cash_before_sh
            if shortfall > 0 and shv_pos and shv_px > 0:
                rem_shv_qty = shv_pos.quantity - sum(abs(s.target_quantity) for s in shv_exits)
                if rem_shv_qty > 0:
                    extra_shv_qty = min(rem_shv_qty, int(math.ceil(shortfall / shv_px)))
                    if extra_shv_qty > 0:
                        extra_shv_exits.append(
                            Signal(
                                type=SignalType.EXIT,
                                instrument=shv_pos.instrument,
                                target_quantity=-extra_shv_qty,
                                reason="SHV extra exit to fund QQQ LEAPS before touching SafeHaven",
                                position_id=shv_pos.position_id,
                                priority=8,
                                metadata={"is_cash_equivalent": True},
                            )
                        )
                        shortfall -= extra_shv_qty * shv_px
            if shortfall > 0 and sh_mv > 0 and sh_positions:
                sell_ratio = min(1.0, shortfall / sh_mv)
                for p in sh_positions:
                    sell_qty = min(p.quantity, max(1, int(math.ceil(p.quantity * sell_ratio))))
                    if sell_qty > 0:
                        sh_exits.append(
                            Signal(
                                type=SignalType.EXIT,
                                instrument=p.instrument,
                                target_quantity=-sell_qty,
                                reason=f"SafeHaven fund QQQ LEAPS ({p.instrument.symbol} -{sell_qty})",
                                position_id=p.position_id,
                                priority=9,
                                alert_type=AlertType.REBALANCE,
                            )
                        )
                if self._live_context_mode and isinstance(self._last_signal_detail, dict):
                    self._last_signal_detail["safe_haven_sweep"] = {
                        "mode": sh_cfg.mode,
                        "universe": sh_universe,
                        "budget_pct": sh_cfg.dedicated_budget_pct or sh_cfg.max_idle_allocation,
                        "held": {p.instrument.symbol.upper(): p.quantity for p in sh_positions},
                        "rebalance_due": False,
                        "funded_core_leaps": True,
                        "orders": len(sh_exits),
                    }
                return core_exits + sh_exits + shv_exits + extra_shv_exits + core_entries + shv_entries

        # 2) 判断是否触发避险/CTA 闲置资金再平衡
        qqq_detail = self._last_signal_detail or {}
        qqq_target = float(qqq_detail.get("target_pct", 0.0) or 0.0)
        is_defensive = qqq_target < 1.5

        need_liquidate_all = sh_cfg.only_when_qqq_defensive and (not is_defensive)
        regime_flipped = sh_cfg.only_when_qqq_defensive and (is_defensive != self._sh_was_defensive)
        self._sh_was_defensive = is_defensive

        is_bear_budget = (
            sh_cfg.bear_budget_pct is not None
            and sh_cfg.bear_budget_pct > 0
            and qqq_target <= sh_cfg.bear_budget_qqq_threshold
        )
        bear_budget_flipped = (
            sh_cfg.bear_trigger_rebalance
            and is_bear_budget
            and (not self._sh_was_bear_budget)
        )
        self._sh_was_bear_budget = is_bear_budget
        effective_budget_pct = (
            float(sh_cfg.bear_budget_pct)
            if is_bear_budget and sh_cfg.bear_budget_pct is not None
            else sh_cfg.dedicated_budget_pct
        )

        if need_liquidate_all:
            for p in sh_positions:
                sh_exits.append(
                    Signal(
                        type=SignalType.EXIT,
                        instrument=p.instrument,
                        target_quantity=-p.quantity,
                        reason=f"SafeHaven exit on QQQ bull ({p.instrument.symbol})",
                        position_id=p.position_id,
                        priority=6,
                        alert_type=AlertType.REBALANCE,
                    )
                )
            return core_exits + sh_exits + shv_exits + core_entries + shv_entries

        sh_busdays: int | None = None
        if self._sh_last_rebalance_date is not None:
            try:
                import numpy as np

                sh_busdays = int(
                    np.busday_count(
                        self._sh_last_rebalance_date.isoformat(),
                        market.date.isoformat(),
                    )
                )
            except Exception:
                sh_busdays = None

        # 无状态波动率自适应吊灯止损（Chandelier Exit）：
        # 仅当显式配置 chandelier_atr_mult 时生效，对当前持仓按过去 chandelier_high_lookback 日滚动高点
        # 回撤 >= mult × ATR(chandelier_atr_period) 立即免 21 日冷却触发离场/切换，重启零丢失。
        fast_exit_syms: set[str] = set()
        if sh_positions and sh_cfg.chandelier_atr_mult is not None and sh_cfg.chandelier_atr_mult > 0:
            for p in sh_positions:
                sym = p.instrument.symbol.upper()
                if self._is_chandelier_stopped(sym, market, data_provider):
                    fast_exit_syms.add(sym)

        if sh_busdays is not None:
            due_rebal = (
                regime_flipped
                or bear_budget_flipped
                or bool(fast_exit_syms)
                or (sh_busdays >= sh_cfg.rebalance_frequency)
            )
        else:
            due_rebal = (
                self._sh_last_rebalance_day == 0
                or regime_flipped
                or bear_budget_flipped
                or bool(fast_exit_syms)
                or (self._trading_day_count - self._sh_last_rebalance_day) >= sh_cfg.rebalance_frequency
            )
        if not due_rebal:
            if self._live_context_mode and isinstance(self._last_signal_detail, dict):
                held_map = {p.instrument.symbol.upper(): p.quantity for p in sh_positions}
                obs_weights, obs_candidates = self._evaluate_safe_haven_candidates(
                    market, data_provider, sh_universe
                )
                self._last_signal_detail["safe_haven_sweep"] = {
                    "mode": sh_cfg.mode,
                    "universe": sh_universe,
                    "budget_pct": effective_budget_pct or sh_cfg.max_idle_allocation,
                    "bear_expanded": is_bear_budget,
                    "held": held_map,
                    "target_preview": {k: round(v, 4) for k, v in obs_weights.items()},
                    "candidates": obs_candidates,
                    "rebalance_due": False,
                    "busdays_since_rebalance": sh_busdays,
                    "rebalance_frequency": sh_cfg.rebalance_frequency,
                }
                self.log(
                    "safe_haven_sweep",
                    "skip",
                    mode=sh_cfg.mode,
                    held=held_map,
                    busdays_since_rebalance=sh_busdays,
                    rebalance_frequency=sh_cfg.rebalance_frequency,
                    candidates=obs_candidates,
                )
            return core_exits + shv_exits + extra_shv_exits + core_entries + shv_entries

        # 3) 计算稳健层预算池（独立预算模式按固定 NLV 比例分配，熊市空仓期可选动态扩容；仍保留 >= 8% 现金缓冲）
        total_liquid = portfolio.cash + shv_mv + sh_mv - leaps_cash_needed
        max_safe_liquid = max(0.0, total_liquid - 0.08 * nlv)
        if effective_budget_pct is not None and effective_budget_pct > 0:
            deployable_idle = min(max_safe_liquid, nlv * float(effective_budget_pct))
        else:
            deployable_idle = max_safe_liquid * sh_cfg.max_idle_allocation
        target_weights, sh_candidates = self._evaluate_safe_haven_candidates(
            market, data_provider, sh_universe, exclude_symbols=fast_exit_syms or None
        )

        # 生成避险 ETF 卖出（减仓/清仓）与买入信号（严格遵守 min_trade_pct 死区降频）
        sh_pos_map = {p.instrument.symbol.upper(): p for p in sh_positions}
        sh_sell_proceeds = 0.0
        for sym, pos in sh_pos_map.items():
            px = market.get_price_or_zero(sym)
            if px <= 0:
                continue
            target_val = deployable_idle * target_weights.get(sym, 0.0)
            curr_val = pos.quantity * px
            diff_val = curr_val - target_val
            # 只有完全退出（target_val<=1）或超配偏离达到死区阈值 min_trade_pct 时才卖出
            if (target_val <= 1.0 and curr_val / nlv >= 0.01) or (diff_val / nlv >= sh_cfg.min_trade_pct):
                sell_qty = pos.quantity if target_val <= 1.0 else min(pos.quantity, int(math.floor(diff_val / px)))
                if sell_qty > 0:
                    sh_exits.append(
                        Signal(
                            type=SignalType.EXIT,
                            instrument=pos.instrument,
                            target_quantity=-sell_qty,
                            reason=f"SafeHaven({sh_cfg.mode}) trim {sym} -> {target_weights.get(sym, 0.0):.0%}",
                            position_id=pos.position_id,
                            priority=6,
                            alert_type=AlertType.REBALANCE,
                        )
                    )
                    sh_sell_proceeds += sell_qty * px

        sh_buy_needed = 0.0
        for sym, w in target_weights.items():
            if w <= 0:
                continue
            px = market.get_price_or_zero(sym)
            if px <= 0:
                continue
            curr_qty = sh_pos_map[sym].quantity if sym in sh_pos_map else 0
            diff_val = deployable_idle * w - curr_qty * px
            if diff_val / nlv >= sh_cfg.min_trade_pct:
                buy_qty = int(math.floor(diff_val / px))
                if buy_qty > 0:
                    sh_entries.append(
                        Signal(
                            type=SignalType.ENTRY,
                            instrument=Instrument(type=InstrumentType.STOCK, underlying=sym, lot_size=1),
                            target_quantity=buy_qty,
                            reason=f"SafeHaven({sh_cfg.mode}) buy {sym} -> {w:.0%} of budget",
                            quote_price=px,
                            priority=2,
                        )
                    )
                    sh_buy_needed += buy_qty * px

        # 若买入避险 ETF 需要从 SHV 腾出资金，补发 SHV 卖出（合并已有 SHV 卖出防拆单）并抑制同日 SHV 买入防对倒
        if sh_buy_needed > 0:
            cash_after_core = portfolio.cash + shv_sell_already + sh_sell_proceeds - leaps_cash_needed
            shv_need = sh_buy_needed + 0.07 * nlv - cash_after_core
            if shv_need > 0 and shv_pos and shv_px > 0:
                rem_shv_qty = shv_pos.quantity - sum(abs(s.target_quantity) for s in shv_exits)
                sell_shv_qty = min(rem_shv_qty, int(math.ceil(shv_need / shv_px)))
                if sell_shv_qty > 0:
                    existing_idx = next(
                        (
                            i for i, s in enumerate(shv_exits)
                            if s.instrument.symbol.upper() == shv_pos.instrument.symbol.upper()
                        ),
                        None,
                    )
                    if existing_idx is not None:
                        prev = shv_exits[existing_idx]
                        shv_exits[existing_idx] = replace(
                            prev,
                            target_quantity=prev.target_quantity - sell_shv_qty,
                            priority=max(prev.priority, 7),
                            reason=f"{prev.reason} + fund SafeHaven({sh_cfg.mode})",
                        )
                    else:
                        extra_shv_exits.append(
                            Signal(
                                type=SignalType.EXIT,
                                instrument=shv_pos.instrument,
                                target_quantity=-sell_shv_qty,
                                reason=f"SHV exit to fund SafeHaven({sh_cfg.mode})",
                                position_id=shv_pos.position_id,
                                priority=7,
                                metadata={"is_cash_equivalent": True},
                            )
                        )
            # 当日已有避险 ETF 买入，跳过同日 SHV 买入避免资金争夺
            shv_entries = []

        self._sh_last_rebalance_day = self._trading_day_count
        if sh_exits or sh_entries:
            self._sh_last_rebalance_date = market.date
        held_map = {p.instrument.symbol.upper(): p.quantity for p in sh_positions}
        if isinstance(self._last_signal_detail, dict):
            self._last_signal_detail["safe_haven_sweep"] = {
                "mode": sh_cfg.mode,
                "universe": sh_universe,
                "budget_pct": effective_budget_pct or sh_cfg.max_idle_allocation,
                "bear_expanded": is_bear_budget,
                "deployable_idle_pct": round(deployable_idle / nlv, 4),
                "held": held_map,
                "weights": {k: round(v, 4) for k, v in target_weights.items()},
                "candidates": sh_candidates,
                "orders": len(sh_exits) + len(sh_entries),
                "rebalance_due": True,
                "busdays_since_rebalance": sh_busdays,
                "rebalance_frequency": sh_cfg.rebalance_frequency,
            }
        if self._live_context_mode:
            self.log(
                "safe_haven_sweep",
                "pass" if (sh_exits or sh_entries) else "info",
                mode=sh_cfg.mode,
                budget_pct=round(deployable_idle / nlv, 4),
                held=held_map,
                target_weights={k: round(v, 3) for k, v in target_weights.items()},
                orders=len(sh_exits) + len(sh_entries),
                candidates=sh_candidates,
            )

        return core_exits + sh_exits + shv_exits + extra_shv_exits + core_entries + sh_entries + shv_entries

    def _compute_safe_haven_weights(
        self, market: MarketSnapshot, data_provider: Any, universe: list[str]
    ) -> dict[str, float]:
        """按方向 1 (cross_asset) 或方向 4 (cta_tsmom) 计算非股避险资产目标权重（和 <= 1.0）。"""
        weights, _ = self._evaluate_safe_haven_candidates(market, data_provider, universe)
        return weights

    def _evaluate_safe_haven_candidates(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        universe: list[str],
        exclude_symbols: set[str] | None = None,
    ) -> tuple[dict[str, float], list[dict[str, Any]]]:
        """评估全天候稳健层候选池，返回 (目标权重字典, 逐标的评分明细列表)。

        回溯窗口采用 ``need * 2 + 30`` 自然日（如 SMA200 对应 430 天 > 365 天），
        与 ``src/strategy/signals/momentum.py`` 一致，在 IBKR TWS 中直接映射为
        ``durationStr="2 Y"``，规避 IBKR 对 ``> 11 M`` 月份字符串的 Error 321 限制。
        """
        cfg = self._safe_haven
        candidates: list[dict[str, Any]] = []
        if cfg.mode == "cta_tsmom":
            lookbacks = (21, 63, 126, 252)
            need = max(max(lookbacks) + 1, cfg.vol_lookback + 1)
            start = market.date - timedelta(days=need * 2 + 30)
            raw: dict[str, float] = {}
            cand_by_sym: dict[str, dict[str, Any]] = {}
            n_assets = max(1, len(universe))
            for sym in universe:
                try:
                    bars = data_provider.get_history_kline(sym, KlineType.DAY, start, market.date)
                except Exception:
                    bars = []
                closes = [float(b.close) for b in (bars or []) if b.close and b.close > 0]
                if len(closes) < need:
                    candidates.append(
                        {"symbol": sym, "bars": len(closes), "need": need, "status": "insufficient_data"}
                    )
                    continue
                votes = [1.0 if closes[-1] > closes[-1 - lb] else -1.0 for lb in lookbacks if closes[-1 - lb] > 0]
                if not votes:
                    candidates.append(
                        {"symbol": sym, "close": round(closes[-1], 2), "status": "insufficient_data"}
                    )
                    continue
                strength = sum(votes) / float(len(votes))
                if strength <= 0:
                    candidates.append(
                        {
                            "symbol": sym,
                            "close": round(closes[-1], 2),
                            "strength": round(strength, 3),
                            "status": "non_positive_trend",
                        }
                    )
                    continue
                rets = [
                    closes[i] / closes[i - 1] - 1.0
                    for i in range(len(closes) - cfg.vol_lookback, len(closes))
                    if closes[i - 1] > 0
                ]
                if len(rets) < 10:
                    candidates.append(
                        {
                            "symbol": sym,
                            "close": round(closes[-1], 2),
                            "strength": round(strength, 3),
                            "status": "insufficient_data",
                        }
                    )
                    continue
                mean_r = sum(rets) / len(rets)
                var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
                ann_vol = max(math.sqrt(var_r) * math.sqrt(252.0), 0.05)
                w = min(0.45, strength * (cfg.target_vol / ann_vol) / float(n_assets) * 1.5)
                entry: dict[str, Any] = {
                    "symbol": sym,
                    "close": round(closes[-1], 2),
                    "strength": round(strength, 3),
                    "ann_vol": round(ann_vol, 4),
                    "status": "selected" if w > 1e-4 else "zero_weight",
                }
                candidates.append(entry)
                if w > 1e-4:
                    raw[sym] = w
                    cand_by_sym[sym] = entry
            gross = sum(raw.values())
            if gross > 1.0:
                raw = {k: v / gross for k, v in raw.items()}
            for sym, w in raw.items():
                if sym in cand_by_sym:
                    cand_by_sym[sym]["weight"] = round(w, 4)
            return raw, candidates

        # mode == "cross_asset"（方向 1：绝对趋势 + 相对动量 Top-K + 波动率倒数定权）
        if cfg.momentum_lookbacks:
            mom_lbs = [int(lb) for lb in cfg.momentum_lookbacks if int(lb) > 0]
            if cfg.momentum_weights and len(cfg.momentum_weights) == len(mom_lbs):
                w_sum = sum(float(w) for w in cfg.momentum_weights) or 1.0
                mom_ws = [float(w) / w_sum for w in cfg.momentum_weights]
            else:
                mom_ws = [1.0 / float(len(mom_lbs))] * len(mom_lbs)
            max_mom_lb = max(mom_lbs)
        else:
            mom_lbs = [int(cfg.momentum_lookback)]
            mom_ws = [1.0]
            max_mom_lb = int(cfg.momentum_lookback)

        need = max(cfg.trend_sma_period, max_mom_lb + 1, cfg.vol_lookback + 1)
        start = market.date - timedelta(days=need * 2 + 30)
        qualified: list[tuple[str, float, float]] = []
        cand_by_sym = {}
        for sym in universe:
            if exclude_symbols and sym.upper() in exclude_symbols:
                candidates.append({"symbol": sym, "status": "chandelier_stopped"})
                continue
            try:
                bars = data_provider.get_history_kline(sym, KlineType.DAY, start, market.date)
            except Exception:
                bars = []
            closes = [float(b.close) for b in (bars or []) if b.close and b.close > 0]
            if len(closes) < need:
                candidates.append(
                    {"symbol": sym, "bars": len(closes), "need": need, "status": "insufficient_data"}
                )
                continue
            now_px = closes[-1]
            sma = sum(closes[-cfg.trend_sma_period :]) / float(cfg.trend_sma_period)
            above_sma = now_px > sma
            mom_terms: list[float] = []
            for lb, w_lb in zip(mom_lbs, mom_ws):
                past_px = closes[-1 - lb]
                if past_px > 0:
                    mom_terms.append(w_lb * (now_px / past_px - 1.0))
            mom_ret = sum(mom_terms) if len(mom_terms) == len(mom_lbs) else None
            entry = {
                "symbol": sym,
                "close": round(now_px, 2),
                "sma": round(sma, 2),
                "above_sma": above_sma,
                "mom_ret": round(mom_ret, 4) if mom_ret is not None else None,
            }
            if not above_sma:
                entry["status"] = "below_sma"
                candidates.append(entry)
                continue
            if mom_ret is None or mom_ret <= 0:
                entry["status"] = "neg_momentum"
                candidates.append(entry)
                continue
            rets = [
                closes[i] / closes[i - 1] - 1.0
                for i in range(len(closes) - cfg.vol_lookback, len(closes))
                if closes[i - 1] > 0
            ]
            if len(rets) >= 10:
                mean_r = sum(rets) / len(rets)
                var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
                vol = max(math.sqrt(var_r) * math.sqrt(252.0), 0.05)
            else:
                vol = 0.15
            entry["vol"] = round(vol, 4)
            entry["status"] = "qualified_not_top"
            candidates.append(entry)
            cand_by_sym[sym] = entry
            qualified.append((sym, mom_ret, vol))

        qualified.sort(key=lambda x: x[1], reverse=True)
        selected = qualified[: cfg.top_k]
        if not selected:
            return {}, candidates
        invest_ratio = len(selected) / float(max(1, cfg.top_k))
        inv_vols = [1.0 / v for _, _, v in selected]
        total_iv = sum(inv_vols)
        weights = {sym: invest_ratio * (iv / total_iv) for (sym, _, _), iv in zip(selected, inv_vols)}
        for sym, w in weights.items():
            if sym in cand_by_sym:
                cand_by_sym[sym]["status"] = "selected"
                cand_by_sym[sym]["weight"] = round(w, 4)
        return weights, candidates

    def _is_chandelier_stopped(
        self, symbol: str, market: MarketSnapshot, data_provider: Any
    ) -> bool:
        """无状态波动率自适应吊灯止损：收盘价 < 近 N 日最高收盘价 - mult × ATR(P) 时返回 True。"""
        cfg = self._safe_haven
        mult = cfg.chandelier_atr_mult
        if mult is None or mult <= 0:
            return False
        high_lb = max(5, int(cfg.chandelier_high_lookback))
        atr_p = max(5, int(cfg.chandelier_atr_period))
        need = max(high_lb, atr_p + 1)
        start = market.date - timedelta(days=need * 2 + 30)
        try:
            bars = data_provider.get_history_kline(symbol, KlineType.DAY, start, market.date)
        except Exception:
            return False
        valid = [b for b in (bars or []) if getattr(b, "close", None) and float(b.close) > 0]
        if len(valid) < need:
            return False

        closes = [float(b.close) for b in valid]
        trs: list[float] = []
        for i in range(len(valid) - atr_p, len(valid)):
            b = valid[i]
            c = float(b.close)
            prev_c = float(valid[i - 1].close)
            h = float(b.high) if (getattr(b, "high", None) and float(b.high) > 0) else c
            lo = float(b.low) if (getattr(b, "low", None) and float(b.low) > 0) else c
            trs.append(max(h - lo, abs(h - prev_c), abs(lo - prev_c)))
        if len(trs) < atr_p:
            return False
        atr = sum(trs) / float(len(trs))
        if atr <= 0:
            return False
        rolling_high = max(closes[-high_lb:])
        stop_level = rolling_high - float(mult) * atr
        return closes[-1] < stop_level

    def _busdays_since_last_rebalance(self, current_date: Any) -> int | None:
        if self._last_rebalance_date is None:
            return None
        try:
            import numpy as np

            return int(
                np.busday_count(
                    self._last_rebalance_date.isoformat(),
                    current_date.isoformat(),
                )
            )
        except Exception:
            return None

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
        if not result.get("data_available", True):
            return super().compute_exit_signals(market, portfolio, data_provider)

        from src.strategy.models import OptionRight

        stock_pos = [p for p in portfolio.get_stock_positions() if not p.is_cash_equivalent]
        leaps_pos = [
            p for p in portfolio.get_option_positions()
            if p.instrument.right == OptionRight.CALL and p.quantity > 0
        ]
        if not stock_pos and not leaps_pos:
            if self._live_context_mode:
                result["execution_guard"] = {
                    "mode": "flat",
                    "current_pct": 0.0,
                    "target_pct": round(target_pct, 4),
                    "delta_pct": round(target_pct, 4),
                    "fast_derisk_bypass_cooldown": eg.fast_derisk_bypass_cooldown,
                    "add_cooldown_days": eg.add_cooldown_days,
                    "last_rebalance_date": (
                        self._last_rebalance_date.isoformat()
                        if self._last_rebalance_date
                        else None
                    ),
                    "busdays_since_rebalance": self._busdays_since_last_rebalance(market.date),
                }
            return super().compute_exit_signals(market, portfolio, data_provider)

        current_pct = self._compute_current_exposure(stock_pos, leaps_pos, market)
        delta_pct = target_pct - current_pct

        if target_pct <= 0.0:
            if self._live_context_mode:
                result["execution_guard"] = {
                    "mode": "full_exit",
                    "current_pct": round(current_pct, 4),
                    "target_pct": 0.0,
                    "delta_pct": round(-current_pct, 4),
                    "cooldown_bypassed": True,
                    "last_rebalance_date": (
                        self._last_rebalance_date.isoformat()
                        if self._last_rebalance_date
                        else None
                    ),
                    "busdays_since_rebalance": self._busdays_since_last_rebalance(market.date),
                }
            return super().compute_exit_signals(market, portfolio, data_provider)

        orig_threshold = self._config.rebalance_threshold
        orig_interval = self._config.min_rebalance_interval
        try:
            is_derisk = delta_pct < 0.0
            if is_derisk:
                # P0: 风险降仓 — 灵敏阈值 + 跳过冷却期，绝不锁死刹车
                eff_threshold = eg.rebalance_down_threshold
                eff_interval = 0 if eg.fast_derisk_bypass_cooldown else orig_interval
                mode = "fast_derisk"
            else:
                # P1: 进攻加仓 — 更严格偏离门槛 + 更长加仓冷却期，过滤低VIX锯齿假突破
                eff_threshold = eg.rebalance_up_threshold
                eff_interval = eg.add_cooldown_days
                mode = "slow_add"

            self._config.rebalance_threshold = eff_threshold
            self._config.min_rebalance_interval = eff_interval

            threshold_triggered = abs(delta_pct) > eff_threshold
            cooldown_passed = self._is_rebalance_cooldown_ok(market.date, eff_interval)
            guard_ctx = {
                "mode": mode,
                "current_pct": round(current_pct, 4),
                "target_pct": round(target_pct, 4),
                "delta_pct": round(delta_pct, 4),
                "effective_threshold": eff_threshold,
                "effective_cooldown_days": eff_interval,
                "cooldown_bypassed": bool(is_derisk and eg.fast_derisk_bypass_cooldown),
                "last_rebalance_date": (
                    self._last_rebalance_date.isoformat()
                    if self._last_rebalance_date
                    else None
                ),
                "busdays_since_rebalance": self._busdays_since_last_rebalance(market.date),
                "threshold_triggered": threshold_triggered,
                "cooldown_passed": cooldown_passed,
            }
            result["execution_guard"] = guard_ctx
            if self._live_context_mode:
                self.log(
                    "execution_guard",
                    "pass" if (threshold_triggered and cooldown_passed) else "skip",
                    mode=mode,
                    current_pct=round(current_pct, 4),
                    target_pct=round(target_pct, 4),
                    delta_pct=round(delta_pct, 4),
                    threshold=eff_threshold,
                    cooldown_days=eff_interval,
                    cooldown_bypassed=guard_ctx["cooldown_bypassed"],
                    busdays_since_rebalance=guard_ctx["busdays_since_rebalance"],
                )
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
        symbol = result.get("symbol", "")
        result["before_macro_target"] = round(float(before_macro), 4)

        if before_macro <= 0:
            regimes_zero: dict[str, str] = {}
            details_zero: dict[str, Any] = {}
            for mod in active_modulators:
                if self._live_context_mode and hasattr(mod, "inspect"):
                    insp = mod.inspect(market, data_provider, symbol)
                    regimes_zero[mod.name] = f"skipped_zero_target({insp.regime})"
                    if insp.detail:
                        details_zero[mod.name] = insp.detail
                else:
                    regimes_zero[mod.name] = "skipped_zero_target"
            result["macro_regimes"] = regimes_zero
            result["macro_details"] = details_zero
            if self._live_context_mode:
                self.log(
                    "macro_valuation_filter",
                    "skip",
                    reason="前置目标仓位为0%",
                    regimes=regimes_zero,
                    details=details_zero,
                )
            return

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
                deferred_detail: dict[str, Any] = {
                    "momentum_score": int(momentum_score),
                    "max_momentum_score": int(max_score),
                }
                if self._live_context_mode and hasattr(mod, "inspect"):
                    insp = mod.inspect(market, data_provider, symbol)
                    if insp.detail:
                        deferred_detail.update(insp.detail)
                    deferred_detail["raw_regime"] = insp.regime
                details[mod.name] = deferred_detail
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
        elif self._live_context_mode:
            self.log(
                "macro_valuation_filter",
                "info",
                before_target=round(before_macro, 4),
                adjusted_target=round(adjusted, 4),
                regimes=regimes,
                details=details,
            )
