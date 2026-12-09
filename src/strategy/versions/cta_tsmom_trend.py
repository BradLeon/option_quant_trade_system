"""方向 4 策略骨架：CTA 跨市场时间序列动量趋势跟踪（CTA TSMOM Trend）

核心定位（Engine 5 — 危机 Alpha / 跨资产类别趋势跟踪引擎）：
- 参考经典 Moskowitz-Ooi-Pedersen 时间序列动量（TSMOM）范式，覆盖五大宏观资产类别的 ETF 代理：
  股指 (SPY)、国债 (TLT)、黄金 (GLD)、大宗商品 (DBC / USO)、美元外汇 (UUP)；
- 每个品种独立计算多周期趋势信号，并按「目标波动率 / 品种实现波动率」定权；
- 当前默认纯多头 + 现金兜底（SHV），同时预留 `allow_short` 与期货换月接口，后续可无缝升级
  双向趋势或直接对接 IBKR 微型期货（MES / MNQ / MGC / MCL / ZN）；
- 也支持直接与 `DBMF` / `KMLM` 成熟 CTA ETF 做基准对比。

当前状态：骨架已可注册、可回测，细节（多周期合成权重、做空保证金、相关性缩放）留白待探索。
Registry 名称: "cta_tsmom_trend"
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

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
from src.strategy.protocol import BacktestStrategy

logger = logging.getLogger(__name__)


@dataclass
class CTATSMOMConfig:
    """CTA 跨市场时间序列动量策略配置（细节留白供后续探索）。"""

    name: str = "cta_tsmom_trend"

    # 五大宏观资产类别代理篮子（2014~2026 全周期数据齐全）
    universe: list[str] = field(default_factory=lambda: ["SPY", "TLT", "GLD", "DBC", "UUP", "USO"])
    cash_symbol: str = "SHV"

    # 多周期趋势回看窗口（交易日：1M / 3M / 6M / 12M）
    lookback_windows: list[int] = field(default_factory=lambda: [21, 63, 126, 252])
    vol_lookback: int = 60
    target_portfolio_vol: float = 0.12  # 目标组合年化波动率 12%
    max_single_asset_weight: float = 0.35
    allow_short: bool = False           # TODO(探索留白): 开启双向做空以释放完整危机 Alpha

    # 调仓频率
    rebalance_frequency: int = 10       # ~双周调仓
    capital_allocation: float = 0.94    # 预留 6% 现金缓冲，满足 AccountRiskGuard >= 5% 现金底线
    min_trade_pct: float = 0.02


class CTATSMOMTrendStrategy(BacktestStrategy):
    """CTA 跨市场时间序列动量（TSMOM）骨架策略。"""

    def __init__(self, config: CTATSMOMConfig | None = None) -> None:
        super().__init__()
        self._config = config or CTATSMOMConfig()
        self._last_rebalance_day: int = 0
        self._target_weights: dict[str, float] = {}

    @property
    def name(self) -> str:
        return self._config.name

    def on_day_start(self, market: MarketSnapshot, portfolio: PortfolioState) -> None:
        self._target_weights = {}

    def _compute_tsmom_weights(self, market: MarketSnapshot, data_provider: Any) -> dict[str, float]:
        cfg = self._config
        need = max(max(cfg.lookback_windows) + 1, cfg.vol_lookback + 1)
        start = market.date - timedelta(days=int(need * 1.6) + 30)

        raw_weights: dict[str, float] = {}
        signals_map: dict[str, float] = {}
        n_assets = max(1, len(cfg.universe))

        for sym in cfg.universe:
            try:
                bars = data_provider.get_history_kline(sym, KlineType.DAY, start, market.date)
            except Exception:
                bars = []
            closes = [float(b.close) for b in (bars or []) if b.close and b.close > 0]
            if len(closes) < need:
                continue

            # 多周期时间序列动量信号合成（等权平均 +1 / -1，TODO: 可探索 EWMA / 衰减权重）
            votes = []
            for lb in cfg.lookback_windows:
                if closes[-1 - lb] > 0:
                    votes.append(1.0 if closes[-1] > closes[-1 - lb] else -1.0)
            if not votes:
                continue
            trend_strength = sum(votes) / float(len(votes))
            signals_map[sym] = round(trend_strength, 3)

            if trend_strength <= 0 and not cfg.allow_short:
                continue

            rets = [
                closes[i] / closes[i - 1] - 1.0
                for i in range(len(closes) - cfg.vol_lookback, len(closes))
                if closes[i - 1] > 0
            ]
            if len(rets) < 10:
                continue
            mean_r = sum(rets) / len(rets)
            var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
            ann_vol = max(math.sqrt(var_r) * math.sqrt(252.0), 0.05)

            # 单品种波动率目标仓位
            w = trend_strength * (cfg.target_portfolio_vol / ann_vol) / float(n_assets)
            w = max(-cfg.max_single_asset_weight, min(cfg.max_single_asset_weight, w))
            if abs(w) > 1e-4:
                raw_weights[sym] = w

        # 若总多头权重超过 1.0，则等比例缩放（纯多头模式下剩余资金归集 SHV）
        gross = sum(abs(v) for v in raw_weights.values())
        if gross > 1.0:
            raw_weights = {k: v / gross for k, v in raw_weights.items()}
            gross = 1.0

        if not cfg.allow_short and gross < 1.0:
            raw_weights[cfg.cash_symbol] = 1.0 - gross

        self._last_signal_detail = {
            "tsmom_signals": signals_map,
            "target_weights": {k: round(v, 4) for k, v in raw_weights.items()},
        }
        return raw_weights

    def _should_rebalance(self) -> bool:
        return self._last_rebalance_day == 0 or self._rebalance_cooldown_ok(
            self._last_rebalance_day, self._config.rebalance_frequency
        )

    def compute_exit_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        if not self._should_rebalance():
            return []
        self._target_weights = self._compute_tsmom_weights(market, data_provider)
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
            target_val = deployable * max(0.0, self._target_weights.get(sym, 0.0))
            diff_val = pos.quantity * price - target_val
            if diff_val / nlv >= self._config.min_trade_pct:
                sell_qty = min(pos.quantity, int(math.floor(diff_val / price)))
                if sell_qty > 0:
                    signals.append(
                        Signal(
                            type=SignalType.EXIT,
                            instrument=pos.instrument,
                            target_quantity=-sell_qty,
                            reason=f"CTA TSMOM trim {sym} -> {self._target_weights.get(sym, 0.0):.1%}",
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
            if not self._should_rebalance():
                return []
            self._target_weights = self._compute_tsmom_weights(market, data_provider)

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
            diff_val = deployable * w - curr_qty * price
            if diff_val / nlv >= self._config.min_trade_pct:
                buy_qty = int(math.floor(diff_val / price))
                if buy_qty > 0:
                    signals.append(
                        Signal(
                            type=SignalType.ENTRY,
                            instrument=Instrument(type=InstrumentType.STOCK, underlying=sym, lot_size=1),
                            target_quantity=buy_qty,
                            reason=f"CTA TSMOM allocate {sym} -> {w:.1%}",
                            quote_price=price,
                            priority=3,
                            metadata={"is_cash_equivalent": sym == self._config.cash_symbol},
                        )
                    )
        if signals or self._target_weights:
            self._last_rebalance_day = self._trading_day_count
        return signals
