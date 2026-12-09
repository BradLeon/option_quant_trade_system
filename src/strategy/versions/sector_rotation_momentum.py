"""方向 2 策略骨架：高景气行业横截面轮动（Sector Rotation Momentum）

核心定位（Engine 3 — 免选个股的行业景气度横截面轮动引擎）：
- 覆盖美股核心高流动性行业与红利 ETF（半导体 SMH / 科技 XLK / 能源 XLE / 公用事业 XLU /
  医疗 XLV / 必选消费 XLP / 金融 XLF / 工业 XLI / 红利 SCHD），避免单只个股暴雷风险；
- 用中期风险调整动量（return / realized_vol）挑选 Top-K 景气行业，并叠加绝对均线趋势滤网；
- 下行期自动退出弱势行业并转入防御资产（SHV 或 GLD）。

当前状态：骨架已可注册、可回测，细节（相关性去重、景气度指标、VIX 熔断）留白待探索。
Registry 名称: "sector_rotation_momentum"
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
class SectorRotationConfig:
    """行业轮动策略配置（核心细节留白供后续 RSI 探索）。"""

    name: str = "sector_rotation_momentum"

    sectors: list[str] = field(
        default_factory=lambda: ["SMH", "XLK", "XLE", "XLU", "XLV", "XLP", "XLF", "XLI", "SCHD"]
    )
    defensive_symbol: str = "SHV"       # TODO: 可探索在通胀期切换 GLD / 正常期 SHV

    # 横截面打分与绝对趋势滤网
    momentum_lookback: int = 63         # ~3 个月动量窗口
    vol_lookback: int = 63              # 风险调整波动率窗口
    trend_sma_period: int = 200         # 绝对趋势滤网（跌破 SMA200 不持有）
    top_k: int = 3                      # 每期精选前 K 个强势行业
    use_risk_adjusted_score: bool = True
    use_inverse_vol_weight: bool = True

    # 调仓频率与仓位控制
    rebalance_frequency: int = 10       # ~双周调仓（交易日）
    capital_allocation: float = 0.94    # 预留 6% 现金缓冲，满足 AccountRiskGuard >= 5% 现金底线
    min_trade_pct: float = 0.02

    # TODO(探索留白):
    # - max_pairwise_corr: 行业间相关性去重（避免同时选 SMH + XLK 过度集中科技）
    # - market_panic_guard: 结合 ^VIX / ^VIX3M 倒挂做全行业降仓保护


class SectorRotationMomentumStrategy(BacktestStrategy):
    """高景气行业横截面动量轮动骨架策略。"""

    def __init__(self, config: SectorRotationConfig | None = None) -> None:
        super().__init__()
        self._config = config or SectorRotationConfig()
        self._last_rebalance_day: int = 0
        self._target_weights: dict[str, float] = {}

    @property
    def name(self) -> str:
        return self._config.name

    def on_day_start(self, market: MarketSnapshot, portfolio: PortfolioState) -> None:
        self._target_weights = {}

    def _score_sectors(self, market: MarketSnapshot, data_provider: Any) -> dict[str, float]:
        cfg = self._config
        need = max(cfg.trend_sma_period, cfg.momentum_lookback + 1, cfg.vol_lookback + 1)
        start = market.date - timedelta(days=int(need * 1.6) + 30)

        ranked: list[tuple[str, float, float]] = []
        for sym in cfg.sectors:
            try:
                bars = data_provider.get_history_kline(sym, KlineType.DAY, start, market.date)
            except Exception:
                bars = []
            closes = [float(b.close) for b in (bars or []) if b.close and b.close > 0]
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
            if len(rets) < 10:
                continue
            mean_r = sum(rets) / len(rets)
            var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
            ann_vol = max(math.sqrt(var_r) * math.sqrt(252.0), 0.05)

            score = (mom_ret / ann_vol) if cfg.use_risk_adjusted_score else mom_ret
            ranked.append((sym, score, ann_vol))

        ranked.sort(key=lambda x: x[1], reverse=True)
        selected = ranked[: cfg.top_k]

        weights: dict[str, float] = {}
        if not selected:
            weights[cfg.defensive_symbol] = 1.0
        else:
            invest_ratio = len(selected) / float(max(1, cfg.top_k))
            if cfg.use_inverse_vol_weight:
                inv_vols = [1.0 / v for _, _, v in selected]
                total_iv = sum(inv_vols)
                for (sym, _, _), iv in zip(selected, inv_vols):
                    weights[sym] = invest_ratio * (iv / total_iv)
            else:
                for sym, _, _ in selected:
                    weights[sym] = invest_ratio / len(selected)
            if invest_ratio < 1.0:
                weights[cfg.defensive_symbol] = 1.0 - invest_ratio

        self._last_signal_detail = {
            "target_weights": {k: round(v, 4) for k, v in weights.items()},
            "top_sectors": [(s, round(sc, 3)) for s, sc, _ in selected],
        }
        return weights

    def _should_rebalance(self) -> bool:
        return self._last_rebalance_day == 0 or self._rebalance_cooldown_ok(
            self._last_rebalance_day, self._config.rebalance_frequency
        )

    def compute_exit_signals(
        self, market: MarketSnapshot, portfolio: PortfolioState, data_provider: Any
    ) -> list[Signal]:
        if not self._should_rebalance():
            return []
        self._target_weights = self._score_sectors(market, data_provider)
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
            diff_val = pos.quantity * price - target_val
            if diff_val / nlv >= self._config.min_trade_pct:
                sell_qty = min(pos.quantity, int(math.floor(diff_val / price)))
                if sell_qty > 0:
                    signals.append(
                        Signal(
                            type=SignalType.EXIT,
                            instrument=pos.instrument,
                            target_quantity=-sell_qty,
                            reason=f"SectorRotation exit/trim {sym} -> {self._target_weights.get(sym, 0.0):.1%}",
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
            self._target_weights = self._score_sectors(market, data_provider)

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
                            reason=f"SectorRotation buy {sym} -> {w:.1%}",
                            quote_price=price,
                            priority=3,
                            metadata={"is_cash_equivalent": sym == self._config.defensive_symbol},
                        )
                    )
        if signals or self._target_weights:
            self._last_rebalance_day = self._trading_day_count
        return signals
