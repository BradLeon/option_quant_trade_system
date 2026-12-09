"""方向 3 策略骨架：期权卖波 / 收租副引擎（VRP Income Engine — Short Put / PMCC）

核心定位（Engine 4 — 与纯多头趋势正交的波动率风险溢价 VRP 收益引擎）：
- 专治「高波后横盘震荡磨损」并盘活账户闲置的 SHV 保证金；
- 支持两种结构化形态（细节留白待逐项回测验证）：
  1. `short_put`：当隐含波动率显著高于历史实现波动率（VRP = IV - HV > 阈值）且无极端恐慌倒挂时，
     在 SPY / QQQ / GLD 上卖出 30~45 DTE 虚值 Put 赚取时间价值（Theta）与波动率溢价；
  2. `pmcc`：在持有的 Long LEAPS Call 上方择机卖出低 Delta 虚值 Call 收租增强。

当前状态：完整配置、VRP 环境打分、止盈/止损/DTE 退出骨架已就绪；具体期权链筛选与腿组合逻辑留白待探索。
Registry 名称: "vrp_income_engine"
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from src.data.models.stock import KlineType
from src.strategy.models import (
    AlertType,
    MarketSnapshot,
    PortfolioState,
    Signal,
    SignalType,
)
from src.strategy.protocol import BacktestStrategy

logger = logging.getLogger(__name__)


@dataclass
class VRPIncomeConfig:
    """期权卖波 / 收租副引擎配置（细节留白供后续探索）。"""

    name: str = "vrp_income_engine"

    # 运行模式：short_put（独立现金担保/保证金卖 Put）| pmcc（LEAPS 备兑增强）
    mode: Literal["short_put", "pmcc"] = "short_put"
    underlyings: list[str] = field(default_factory=lambda: ["QQQ", "SPY", "GLD"])

    # VRP（波动率风险溢价）入场门控
    iv_proxy_indicator: str = "^VXN"    # QQQ 用 ^VXN，SPY 用 ^VIX
    hv_lookback_days: int = 20
    min_vrp_spread: float = 2.0         # IV - HV >= 2.0 波动率点才开仓卖波
    vix_min_entry: float = 15.0
    vix_max_entry: float = 35.0         # 极端恐慌期禁止裸卖 Put

    # 合约筛选与仓位上限（留白参数）
    target_dte: int = 35
    min_dte: int = 25
    max_dte: int = 50
    target_delta: float = 0.20
    max_margin_pct: float = 0.25        # 副引擎最多占用 25% 账户保证金

    # 退出与展期纪律
    take_profit_pct: float = 0.50       # 盈利达到最大权利金 50% 止盈
    stop_loss_multiple: float = 2.0     # 亏损达到权利金 2 倍止损
    roll_dte_threshold: int = 14        # DTE <= 14 天平仓/展期防 Gamma 风险


class VRPIncomeEngineStrategy(BacktestStrategy):
    """期权卖波 / VRP 收租副引擎骨架。"""

    def __init__(self, config: VRPIncomeConfig | None = None) -> None:
        super().__init__()
        self._config = config or VRPIncomeConfig()

    @property
    def name(self) -> str:
        return self._config.name

    @property
    def requires_synthetic_data(self) -> bool:
        return True

    def _compute_vrp_context(self, market: MarketSnapshot, data_provider: Any, symbol: str) -> dict[str, Any]:
        """计算标的当前的 VRP（IV 代理 - 20 日实现波动率 HV）与开仓许可状态。"""
        cfg = self._config
        iv_level = market.vix
        if cfg.iv_proxy_indicator and cfg.iv_proxy_indicator != "^VIX":
            try:
                m_bars = data_provider.get_macro_data(
                    cfg.iv_proxy_indicator, market.date - timedelta(days=15), market.date
                )
                if m_bars:
                    iv_level = float(m_bars[-1].close)
            except Exception:
                pass

        hv_pct: float | None = None
        try:
            bars = data_provider.get_history_kline(
                symbol, KlineType.DAY, market.date - timedelta(days=cfg.hv_lookback_days * 2 + 10), market.date
            )
            closes = [float(b.close) for b in (bars or []) if b.close and b.close > 0]
            if len(closes) >= cfg.hv_lookback_days + 1:
                rets = [
                    closes[i] / closes[i - 1] - 1.0
                    for i in range(len(closes) - cfg.hv_lookback_days, len(closes))
                    if closes[i - 1] > 0
                ]
                mean_r = sum(rets) / len(rets)
                var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
                hv_pct = math.sqrt(var_r) * math.sqrt(252.0) * 100.0
        except Exception:
            pass

        vrp = (float(iv_level) - hv_pct) if (iv_level is not None and hv_pct is not None) else None
        entry_ok = (
            iv_level is not None
            and cfg.vix_min_entry <= float(iv_level) <= cfg.vix_max_entry
            and vrp is not None
            and vrp >= cfg.min_vrp_spread
        )
        ctx = {
            "symbol": symbol,
            "mode": cfg.mode,
            "iv_level": round(float(iv_level), 2) if iv_level is not None else None,
            "hv_pct": round(hv_pct, 2) if hv_pct is not None else None,
            "vrp_spread": round(vrp, 2) if vrp is not None else None,
            "vrp_entry_allowed": entry_ok,
        }
        self._last_signal_detail = ctx
        return ctx

    def compute_exit_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        """止盈（50% 权利金）、止损（2x 权利金）与 Gamma 安全线（DTE <= 14）平仓骨架。"""
        cfg = self._config
        signals: list[Signal] = []
        for pos in portfolio.get_option_positions():
            if pos.quantity >= 0:
                continue  # 仅管理卖方空头期权腿
            if pos.dte is not None and pos.dte <= cfg.roll_dte_threshold:
                signals.append(
                    Signal(
                        type=SignalType.EXIT,
                        instrument=pos.instrument,
                        target_quantity=-pos.quantity,
                        reason=f"VRP DTE guard: DTE={pos.dte} <= {cfg.roll_dte_threshold}",
                        position_id=pos.position_id,
                        priority=8,
                        alert_type=AlertType.ROLL_DTE,
                    )
                )
                continue
            entry_credit = abs(pos.entry_price) * abs(pos.quantity) * pos.lot_size
            if entry_credit <= 0:
                continue
            pnl_ratio = pos.unrealized_pnl / entry_credit
            if pnl_ratio >= cfg.take_profit_pct:
                signals.append(
                    Signal(
                        type=SignalType.EXIT,
                        instrument=pos.instrument,
                        target_quantity=-pos.quantity,
                        reason=f"VRP take-profit: pnl={pnl_ratio:.1%} >= {cfg.take_profit_pct:.0%}",
                        position_id=pos.position_id,
                        priority=6,
                        alert_type=AlertType.PROFIT_TARGET,
                    )
                )
            elif pnl_ratio <= -cfg.stop_loss_multiple:
                signals.append(
                    Signal(
                        type=SignalType.EXIT,
                        instrument=pos.instrument,
                        target_quantity=-pos.quantity,
                        reason=f"VRP stop-loss: pnl={pnl_ratio:.1%} <= -{cfg.stop_loss_multiple:.1f}x",
                        position_id=pos.position_id,
                        priority=9,
                        alert_type=AlertType.STOP_LOSS,
                    )
                )
        return signals

    def compute_entry_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        """入场骨架：完成 VRP 门控计算；具体期权链合约筛选与保证金分配留白待逐项探索。"""
        if self._config.underlyings:
            self._compute_vrp_context(market, data_provider, self._config.underlyings[0])
        # TODO(探索留白):
        # 1. mode == "short_put": 从 data_provider.get_option_chain() 挑选 target_dte / target_delta 虚值 Put
        #    并按 max_margin_pct 控制合约张数（可结合 Put Credit Spread 封死尾部风险）；
        # 2. mode == "pmcc": 检测组合内已有 Long LEAPS Call，在非满分强势期卖出上方 30~45DTE 低 Delta Call。
        return []
