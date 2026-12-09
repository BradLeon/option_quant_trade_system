"""多引擎正交组合研究框架（Multi-Engine Portfolio & Synergy Framework）

目标：跳脱单策略（QQQ LEAPS）的局部参数微调，将 RSI 升级为「多策略族 + 组合级协同评估」平台。

核心能力：
1. `MULTI_ENGINE_CATALOG`：统一登记 1 号主力进攻引擎（`leaps_smartrisk_real_rate`）与
   4 条正交新方向骨架（跨资产双动量、高景气行业轮动、期权 VRP 收租、CTA 跨市场趋势）；
2. `MultiEnginePortfolioAnalyzer`：输入多个引擎的日频净值曲线与目标权重，自动输出：
   - 两两日收益率相关性矩阵（检验是否真正正交，目标 corr < 0.3）；
   - 单引擎 vs 合成组合的 CAGR / MaxDD / Sharpe / Calmar 增量对比；
   - 主力引擎回撤期（Drawdown Crisis Windows）中副引擎的协同保护贡献度。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EngineSpec:
    """单个独立策略引擎的元数据与默认配置。"""

    engine_id: str
    title: str
    family: str                         # offensive_trend | cross_asset | sector_rotation | vrp_income | cta_trend
    strategy_name: str                  # StrategyRegistry 注册名
    default_symbols: tuple[str, ...]
    default_weight: float
    status: str = "SKELETON"            # LIVE_PAPER | SKELETON | EXPLORING | PROMOTED
    description: str = ""


MULTI_ENGINE_CATALOG: dict[str, EngineSpec] = {
    "engine_1_leaps_real_rate": EngineSpec(
        engine_id="engine_1_leaps_real_rate",
        title="Engine 1：QQQ LEAPS 趋势进攻（SmartRisk + P0 快减仓 + DFII10 实际利率）",
        family="offensive_trend",
        strategy_name="leaps_smartrisk_real_rate",
        default_symbols=("QQQ", "SHV"),
        default_weight=0.50,
        status="LIVE_PAPER",
        description="主力进攻引擎：牛市高弹性主升浪 + 恐慌/实际利率急升刹车，已在 Paper 账户例行运行。",
    ),
    "engine_2_cross_asset": EngineSpec(
        engine_id="engine_2_cross_asset",
        title="Engine 2：跨资产双动量配置（股 × 金 × 债 × 商品）",
        family="cross_asset",
        strategy_name="cross_asset_dual_momentum",
        default_symbols=("QQQ", "GLD", "TLT", "XLE", "DBC", "SHV"),
        default_weight=0.20,
        status="SKELETON",
        description="解决单押 QQQ 熊市/滞胀期只能躺 SHV 的痛点，在大类资产间低频轮动。",
    ),
    "engine_3_sector_rotation": EngineSpec(
        engine_id="engine_3_sector_rotation",
        title="Engine 3：高景气行业横截面轮动（SMH/XLE/XLU/XLV/SCHD 等）",
        family="sector_rotation",
        strategy_name="sector_rotation_momentum",
        default_symbols=("SMH", "XLK", "XLE", "XLU", "XLV", "XLP", "XLF", "XLI", "SCHD", "SHV"),
        default_weight=0.10,
        status="SKELETON",
        description="免选单只个股，用风险调整横截面动量捕捉结构性景气行业周期。",
    ),
    "engine_4_vrp_income": EngineSpec(
        engine_id="engine_4_vrp_income",
        title="Engine 4：期权卖波 / PMCC 收租副引擎（VRP 波动率溢价）",
        family="vrp_income",
        strategy_name="vrp_income_engine",
        default_symbols=("QQQ", "SPY", "GLD", "SHV"),
        default_weight=0.10,
        status="SKELETON",
        description="盘活闲置 SHV 保证金，在 IV > HV 时赚取时间价值与波动率风险溢价，对冲震荡磨损。",
    ),
    "engine_5_cta_tsmom": EngineSpec(
        engine_id="engine_5_cta_tsmom",
        title="Engine 5：CTA 跨市场时间序列趋势跟踪（危机 Alpha）",
        family="cta_trend",
        strategy_name="cta_tsmom_trend",
        default_symbols=("SPY", "TLT", "GLD", "DBC", "UUP", "USO", "SHV"),
        default_weight=0.10,
        status="SKELETON",
        description="跨股指/国债/黄金/商品/美元的趋势跟踪与波动率定权（可对比 DBMF/KMLM）。",
    ),
}


@dataclass
class EnginePerfMetrics:
    name: str
    cagr: float
    max_drawdown: float
    sharpe: float
    calmar: float
    ann_vol: float
    trading_days: int


@dataclass
class PortfolioSynergyReport:
    """多引擎组合协同评估报告。"""

    weights: dict[str, float]
    engine_metrics: dict[str, EnginePerfMetrics]
    combined_metrics: EnginePerfMetrics
    correlation_matrix: dict[str, dict[str, float]]
    crisis_avg_daily_returns: dict[str, float] = field(default_factory=dict)

    def to_summary_text(self) -> str:
        lines = [
            f"=== 多引擎组合协同评估 ({', '.join(f'{k}={v:.0%}' for k, v in self.weights.items())}) ===",
            f"合成组合: CAGR={self.combined_metrics.cagr:.2%}, MaxDD={self.combined_metrics.max_drawdown:.2%}, "
            f"Sharpe={self.combined_metrics.sharpe:.2f}, Calmar={self.combined_metrics.calmar:.2f}",
        ]
        for name, m in self.engine_metrics.items():
            lines.append(
                f"  - {name}: CAGR={m.cagr:.2%}, MaxDD={m.max_drawdown:.2%}, "
                f"Sharpe={m.sharpe:.2f}, Calmar={m.calmar:.2f}"
            )
        return "\n".join(lines)


class MultiEnginePortfolioAnalyzer:
    """纯数学组合协同分析器（基于各引擎对齐后的日频净值序列）。"""

    @staticmethod
    def _calc_metrics(name: str, navs: list[float], rf_annual: float = 0.0) -> EnginePerfMetrics:
        if len(navs) < 2:
            return EnginePerfMetrics(name, 0.0, 0.0, 0.0, 0.0, 0.0, len(navs))
        rets = [navs[i] / navs[i - 1] - 1.0 for i in range(1, len(navs)) if navs[i - 1] > 0]
        n = len(rets)
        if n == 0:
            return EnginePerfMetrics(name, 0.0, 0.0, 0.0, 0.0, 0.0, len(navs))
        total_ret = navs[-1] / navs[0]
        years = max(n / 252.0, 1e-6)
        cagr = (total_ret ** (1.0 / years) - 1.0) if total_ret > 0 else -1.0

        peak = navs[0]
        max_dd = 0.0
        for v in navs:
            if v > peak:
                peak = v
            dd = (peak - v) / peak if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd

        mean_r = sum(rets) / n
        var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, n - 1)
        std_r = math.sqrt(var_r)
        ann_vol = std_r * math.sqrt(252.0)
        rf_daily = rf_annual / 252.0
        sharpe = ((mean_r - rf_daily) / std_r * math.sqrt(252.0)) if std_r > 1e-12 else 0.0
        calmar = (cagr / max_dd) if max_dd > 1e-9 else 0.0
        return EnginePerfMetrics(name, cagr, max_dd, sharpe, calmar, ann_vol, len(navs))

    @staticmethod
    def _pearson(xs: list[float], ys: list[float]) -> float:
        n = min(len(xs), len(ys))
        if n < 2:
            return 0.0
        mx = sum(xs[:n]) / n
        my = sum(ys[:n]) / n
        cov = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
        vx = sum((xs[i] - mx) ** 2 for i in range(n))
        vy = sum((ys[i] - my) ** 2 for i in range(n))
        denom = math.sqrt(vx * vy)
        return round(cov / denom, 4) if denom > 1e-12 else 0.0

    @classmethod
    def evaluate_synergy(
        cls,
        engine_nav_curves: dict[str, list[tuple[Any, float]]],
        weights: dict[str, float],
        primary_engine: str | None = None,
    ) -> PortfolioSynergyReport:
        """对齐各引擎公共交易日，计算组合净值、相关系数矩阵与主力回撤期保护表现。"""
        active_names = [k for k, w in weights.items() if w > 0 and k in engine_nav_curves]
        if not active_names:
            raise ValueError("No valid engines with positive weight in engine_nav_curves")

        total_w = sum(weights[k] for k in active_names)
        norm_w = {k: weights[k] / total_w for k in active_names}

        nav_maps = {k: {dt: float(val) for dt, val in engine_nav_curves[k]} for k in active_names}
        common_dates = sorted(set.intersection(*(set(m.keys()) for m in nav_maps.values())))
        if len(common_dates) < 2:
            raise ValueError("Insufficient overlapping dates across engines")

        # 逐引擎计算日收益率（每日再平衡近似组合净值）
        ret_series: dict[str, list[float]] = {}
        engine_metrics: dict[str, EnginePerfMetrics] = {}
        for k in active_names:
            navs = [nav_maps[k][d] for d in common_dates]
            engine_metrics[k] = cls._calc_metrics(k, navs)
            ret_series[k] = [
                (navs[i] / navs[i - 1] - 1.0) if navs[i - 1] > 0 else 0.0
                for i in range(1, len(navs))
            ]

        comb_navs = [1.0]
        for idx in range(len(common_dates) - 1):
            day_r = sum(norm_w[k] * ret_series[k][idx] for k in active_names)
            comb_navs.append(comb_navs[-1] * (1.0 + day_r))
        combined_metrics = cls._calc_metrics("combined_portfolio", comb_navs)

        corr_matrix: dict[str, dict[str, float]] = {
            a: {b: cls._pearson(ret_series[a], ret_series[b]) for b in active_names}
            for a in active_names
        }

        # 主力引擎回撤期（当日主力回撤 > 5%）各引擎平均日收益
        crisis_avg: dict[str, float] = {}
        anchor = primary_engine if primary_engine in active_names else active_names[0]
        anchor_navs = [nav_maps[anchor][d] for d in common_dates]
        peak = anchor_navs[0]
        crisis_indices: list[int] = []
        for i in range(1, len(anchor_navs)):
            if anchor_navs[i] > peak:
                peak = anchor_navs[i]
            dd = (peak - anchor_navs[i]) / peak if peak > 0 else 0.0
            if dd >= 0.05:
                crisis_indices.append(i - 1)
        if crisis_indices:
            for k in active_names:
                crisis_avg[k] = round(
                    sum(ret_series[k][ci] for ci in crisis_indices) / len(crisis_indices), 6
                )

        return PortfolioSynergyReport(
            weights=norm_w,
            engine_metrics=engine_metrics,
            combined_metrics=combined_metrics,
            correlation_matrix=corr_matrix,
            crisis_avg_daily_returns=crisis_avg,
        )
