"""方向 1 策略骨架：跨资产双动量配置（Cross-Asset Dual Momentum）

核心定位（Engine 2 — 与 QQQ LEAPS 趋势正交的大类资产配置引擎）：
- 解决单押 QQQ 时「熊市/滞胀期只能空仓躺 SHV」的痛点；
- 在底层宏观驱动正交的大类 ETF 池（成长 QQQ / 黄金 GLD / 长债 TLT / 能源商品 XLE / DBC）中，
  先做绝对趋势过滤（不买下行趋势资产），再做相对动量优选（Top-K）与波动率倒数定权，
  未通过绝对趋势过滤的仓位自动归集到 SHV。

当前状态：骨架已可注册、可回测，核心扩展细节留白（TODO），待逐项做 RSI 探索。
Registry 名称: "cross_asset_dual_momentum"
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any

from src.strategy.models import (
    AlertType,
    Instrument,
    InstrumentType,
    MarketSnapshot,
    PortfolioState,
    Signal,
    SignalType,
)
from src.strategy.protocol import BacktestStrategy

logger = logging.getLogger(__name__)


@dataclass
class CrossAssetDualMomentumConfig:
    """跨资产双动量策略配置（留白参数供后续探索调优）。"""

    name: str = "cross_asset_dual_momentum"

    # 宏观正交大类资产池（不含现金锚）
    universe: list[str] = field(default_factory=lambda: ["QQQ", "GLD", "TLT", "XLE", "DBC"])
    cash_symbol: str = "SHV"

    # 绝对趋势 + 相对动量参数
    momentum_lookback: int = 126        # 约 6 个月交易日相对动量窗口（TODO: 可扩展多周期加权）
    trend_sma_period: int = 200         # 绝对趋势滤网均线周期
    top_k: int = 2                      # 每期精选前 K 个强势大类资产

    # 仓位定权与调仓纪律
    use_inverse_vol: bool = True
    vol_lookback: int = 60
    rebalance_frequency: int = 21       # ~月度调仓（交易日）
    drift_threshold: float = 0.05
    capital_allocation: float = 0.94    # 预留 6% 现金缓冲，满足 AccountRiskGuard >= 5% 现金底线
    min_trade_pct: float = 0.02

    # TODO(探索留白):
    # - macro_regime_tilt: 根据 DFII10 / T10YIE / 信用利差动态调整资产池偏好
    # - use_leaps_for_equity: 当 QQQ 入选 Top-K 且满足低波条件时切换 LEAPS 放大进攻


class CrossAssetDualMomentumStrategy(BacktestStrategy):
    """跨资产双动量配置骨架策略。"""

    def __init__(self, config: CrossAssetDualMomentumConfig | None = None) -> None:
        super().__init__()
        self._config = config or CrossAssetDualMomentumConfig()
        self._last_rebalance_day: int = 0
        self._target_weights: dict[str, float] = {}

    @property
    def name(self) -> str:
        return self._config.name

    def on_day_start(self, market: MarketSnapshot, portfolio: PortfolioState) -> None:
        self._target_weights = {}

    def _compute_target_weights(self, market: MarketSnapshot, data_provider: Any) -> dict[str, float]:
        """计算当期目标权重（绝对趋势过滤 → 相对动量 Top-K → 波动率倒数定权 → 剩余归集 SHV）。"""
        cfg = self._config
        need = max(cfg.trend_sma_period, cfg.momentum_lookback + 1, cfg.vol_lookback + 1)

        # 对通过绝对趋势 (close > SMA & mom_ret > 0) 的资产按中期收益率排名
        qualified: list[tuple[str, float, float]] = []
        for sym in cfg.universe:
            closes = self._fetch_recent_closes(data_provider, sym, market.date, need)
            if len(closes) < need:
                continue
            now_px = closes[-1]
            sma = sum(closes[-cfg.trend_sma_period :]) / float(cfg.trend_sma_period)
            if now_px <= sma:
                continue
            past_px = closes[-1 - cfg.momentum_lookback]
            if past_px <= 0:
                continue
            mom_ret = now_px / past_px - 1.0
            if mom_ret <= 0:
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
            qualified.append((sym, mom_ret, vol))

        qualified.sort(key=lambda x: x[1], reverse=True)
        selected = qualified[: cfg.top_k]

        weights: dict[str, float] = {}
        if not selected:
            weights[cfg.cash_symbol] = 1.0
        else:
            if cfg.use_inverse_vol:
                inv_vols = [1.0 / v for _, _, v in selected]
                total_iv = sum(inv_vols)
                # 按入选比例分配，未满 top_k 的槽位自动留给现金锚 SHV
                invest_ratio = len(selected) / float(max(1, cfg.top_k))
                for (sym, _, _), iv in zip(selected, inv_vols):
                    weights[sym] = invest_ratio * (iv / total_iv)
                if invest_ratio < 1.0:
                    weights[cfg.cash_symbol] = 1.0 - invest_ratio
            else:
                slot_w = 1.0 / float(max(1, cfg.top_k))
                for sym, _, _ in selected:
                    weights[sym] = slot_w
                rem = max(0.0, 1.0 - sum(weights.values()))
                if rem > 1e-6:
                    weights[cfg.cash_symbol] = rem

        self._last_signal_detail = {
            "target_weights": {k: round(v, 4) for k, v in weights.items()},
            "selected": [s for s, _, _ in selected],
            "qualified_scores": {s: round(m, 4) for s, m, _ in qualified},
        }
        return weights

    @staticmethod
    def _fetch_recent_closes(data_provider: Any, symbol: str, as_of: Any, lookback_bars: int) -> list[float]:
        from datetime import timedelta
        from src.data.models.stock import KlineType

        start = as_of - timedelta(days=int(lookback_bars * 1.6) + 20)
        try:
            bars = data_provider.get_history_kline(symbol, KlineType.DAY, start, as_of)
            return [float(b.close) for b in (bars or []) if b.close and b.close > 0]
        except Exception:
            return []

    def _should_rebalance(self, portfolio: PortfolioState, market: MarketSnapshot) -> bool:
        if self._last_rebalance_day == 0:
            return True
        if self._rebalance_cooldown_ok(self._last_rebalance_day, self._config.rebalance_frequency):
            return True
        return False

    def compute_exit_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        if not self._should_rebalance(portfolio, market):
            return []
        self._target_weights = self._compute_target_weights(market, data_provider)
        nlv = portfolio.nlv
        if nlv <= 0:
            return []

        deployable = nlv * self._config.capital_allocation
        signals: list[Signal] = []
        for pos in portfolio.get_stock_positions():
            sym = pos.instrument.symbol
            price = market.get_price_or_zero(sym)
            if price <= 0:
                continue
            target_val = deployable * self._target_weights.get(sym, 0.0)
            curr_val = pos.quantity * price
            diff_val = curr_val - target_val
            if diff_val / nlv >= self._config.min_trade_pct:
                sell_qty = min(pos.quantity, int(math.floor(diff_val / price)))
                if sell_qty > 0:
                    signals.append(
                        Signal(
                            type=SignalType.EXIT,
                            instrument=pos.instrument,
                            target_quantity=-sell_qty,
                            reason=f"CrossAsset reduce {sym} -> target {self._target_weights.get(sym, 0.0):.1%}",
                            position_id=pos.position_id,
                            priority=5,
                            alert_type=AlertType.REBALANCE,
                        )
                    )
        return signals

    def compute_entry_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        if not self._target_weights:
            if not self._should_rebalance(portfolio, market):
                return []
            self._target_weights = self._compute_target_weights(market, data_provider)

        nlv = portfolio.nlv
        if nlv <= 0:
            return []

        deployable = nlv * self._config.capital_allocation
        pos_map = {p.instrument.symbol: p for p in portfolio.get_stock_positions()}
        signals: list[Signal] = []
        for sym, w in self._target_weights.items():
            if w <= 0:
                continue
            price = market.get_price_or_zero(sym)
            if price <= 0:
                continue
            curr_qty = pos_map[sym].quantity if sym in pos_map else 0
            target_val = deployable * w
            diff_val = target_val - curr_qty * price
            if diff_val / nlv >= self._config.min_trade_pct:
                buy_qty = int(math.floor(diff_val / price))
                if buy_qty > 0:
                    signals.append(
                        Signal(
                            type=SignalType.ENTRY,
                            instrument=Instrument(type=InstrumentType.STOCK, underlying=sym, lot_size=1),
                            target_quantity=buy_qty,
                            reason=f"CrossAsset allocate {sym} -> target {w:.1%}",
                            quote_price=price,
                            priority=3,
                            metadata={"is_cash_equivalent": sym == self._config.cash_symbol},
                        )
                    )
        if signals or self._target_weights:
            self._last_rebalance_day = self._trading_day_count
        return signals
