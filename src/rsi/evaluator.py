"""RSI 角色 2：练兵场与体检老师（DiagnosticEvaluator）。

核心职责：
1. 硬性执行保险柜数据隔离：常规研发评估中只要 `end_date >= LOCKBOX_START_DATE (2025-01-01)`，
   立即抛出 `LockboxViolationError`，从代码底层杜绝偷看未来密卷；
2. 复用现有 `BacktestPipeline` 与 `RegimeAnalyzer`，自动将候选策略与基线 `leaps_smartrisk` 同台对比；
3. 计算关键危机期（2018Q4 / 2020 熔断 / 2022 慢熊）与牛市期（2020-2021 / 2023-2024）精准切片、
   牛市收益留存率、8 个年度滚动折（供 Gate 2 使用）以及宏观/估值环境归因最差 Top 3 痛点；
4. 自动生成一段小白一眼能看懂的中文《体检总结》。
"""

from __future__ import annotations

import logging
import math
from datetime import date
from typing import Any

import numpy as np

from src.backtest.attribution.models import DailyAttribution
from src.backtest.attribution.regime_analyzer import RegimeAnalyzer
from src.backtest.config.backtest_config import BacktestConfig
from src.backtest.data.duckdb_provider import DuckDBProvider
from src.backtest.pipeline import BacktestPipeline
from src.rsi.models import (
    DiagnosticReport,
    EVOLUTION_END_DATE,
    EVOLUTION_START_DATE,
    HypothesisSpec,
    LOCKBOX_START_DATE,
    PeriodSliceMetrics,
    WalkForwardFoldMetrics,
)
from src.strategy.signals.macro_valuation import resolve_index_code

logger = logging.getLogger(__name__)


class LockboxViolationError(PermissionError):
    """常规进化阶段越界访问封存金库（Lockbox >= 2025-01-01）时抛出的安全异常。"""


# 典型危机与牛市考场切片定义（均严格落在 2016-06 ~ 2024-12 研发期内）
CRISIS_SLICES: list[tuple[str, str, date, date]] = [
    ("2018Q4_rate_selloff", "2018Q4 加息尾声暴跌", date(2018, 9, 20), date(2018, 12, 24)),
    ("2020_covid_crash", "2020 疫情熔断闪崩", date(2020, 2, 19), date(2020, 3, 23)),
    ("2022_rate_hike_bear", "2022 暴力加息杀估值慢熊", date(2022, 1, 3), date(2022, 10, 14)),
]

BULL_SLICES: list[tuple[str, str, date, date]] = [
    ("2020_2021_qe_bull", "2020-2021 零利率放水牛", date(2020, 4, 1), date(2021, 11, 19)),
    ("2023_2024_ai_bull", "2023-2024 高利率 AI 牛", date(2023, 1, 3), date(2024, 12, 31)),
]


def _slice_nlv_stats(
    nlv_series: list[tuple[date, float]],
    start: date,
    end: date,
) -> tuple[int, float, float, float]:
    """从连续净值序列切片计算 (交易日数, 区间收益率, 最大回撤正值, 年化夏普)。"""
    sub = [(d, v) for d, v in nlv_series if start <= d <= end and v > 0]
    if len(sub) < 2:
        return len(sub), 0.0, 0.0, 0.0

    vals = np.array([v for _, v in sub], dtype=np.float64)
    period_ret = float(vals[-1] / vals[0] - 1.0)

    running_max = np.maximum.accumulate(vals)
    drawdowns = (running_max - vals) / running_max
    max_dd = float(np.max(drawdowns))

    daily_rets = np.diff(vals) / vals[:-1]
    std = float(np.std(daily_rets, ddof=1)) if len(daily_rets) > 1 else 0.0
    sharpe = float((np.mean(daily_rets) / std) * math.sqrt(252.0)) if std > 1e-12 else 0.0

    return len(sub), period_ret, max_dd, sharpe


class DiagnosticEvaluator:
    """策略对比回测与诊断体检仪。"""

    def __init__(
        self,
        data_dir: str = "data/backtest",
        initial_capital: float = 1_000_000.0,
        baseline_strategy: str = "leaps_smartrisk",
        lockbox_start_date: date = LOCKBOX_START_DATE,
    ) -> None:
        self._data_dir = data_dir
        self._initial_capital = initial_capital
        self._baseline_strategy = baseline_strategy
        self._lockbox_start = lockbox_start_date
        # 缓存基准回测结果: (baseline_strategy, symbol, start_date, end_date) -> raw_run dict
        self._baseline_cache: dict[tuple[str, str, date, date], dict[str, Any]] = {}

    @staticmethod
    def _resolve_backtest_symbols(
        strategy_version: str,
        strategy_kwargs: dict[str, Any],
        primary_symbol: str,
    ) -> list[str]:
        """为多资产/行业/CTA 策略解析完整交易标的池；单资产 LEAPS 策略保持 [primary_symbol]。"""
        multi_asset_defaults: dict[str, tuple[str, ...]] = {
            "cross_asset_dual_momentum": ("QQQ", "GLD", "TLT", "XLE", "DBC", "SHV"),
            "sector_rotation_momentum": ("SMH", "XLK", "XLE", "XLU", "XLV", "XLP", "XLF", "XLI", "SCHD", "SHV"),
            "cta_tsmom_trend": ("SPY", "TLT", "GLD", "DBC", "UUP", "USO", "SHV"),
            "vrp_income_engine": ("QQQ", "SPY", "GLD", "SHV"),
            "all_weather": ("SPY", "TLT", "GLD", "DBC", "TIP", "HYG", "SHV"),
        }
        if strategy_version not in multi_asset_defaults:
            # 若 LEAPS 策略启用了 safe_haven_sweep（闲置资金跨资产/CTA 轮动），把对应非股 ETF 池一并注入行情
            sh = strategy_kwargs.get("safe_haven_sweep")
            if isinstance(sh, dict) and sh.get("enabled"):
                mode = str(sh.get("mode") or "cross_asset")
                sh_univ = list(sh.get("universe") or []) or (
                    ["TLT", "GLD", "DBC", "UUP", "USO"]
                    if mode == "cta_tsmom"
                    else ["GLD", "TLT", "XLE", "DBC", "UUP"]
                )
                out = [primary_symbol]
                for s in sh_univ:
                    sym = str(s).upper()
                    if sym and sym not in out:
                        out.append(sym)
                return out
            return [primary_symbol]

        raw_list = (
            list(strategy_kwargs.get("universe") or [])
            or list(strategy_kwargs.get("sectors") or [])
            or list(strategy_kwargs.get("underlyings") or [])
            or list(multi_asset_defaults[strategy_version])
        )
        cash_sym = strategy_kwargs.get("cash_symbol") or strategy_kwargs.get("defensive_symbol") or "SHV"
        symbols: list[str] = []
        for s in raw_list + [cash_sym]:
            sym = str(s).upper()
            # Gate 3 跨标的检验传 primary_symbol="SPY" 时，把权益腿 QQQ 替换为 SPY 做样本外普适性验证
            if primary_symbol.upper() == "SPY" and sym == "QQQ":
                sym = "SPY"
            if sym and sym not in symbols:
                symbols.append(sym)
        return symbols

    def _run_raw_backtest(
        self,
        name: str,
        strategy_version: str,
        strategy_kwargs: dict[str, Any],
        symbol: str,
        start_date: date,
        end_date: date,
    ) -> dict[str, Any]:
        symbols = self._resolve_backtest_symbols(strategy_version, strategy_kwargs, symbol)
        run_kwargs = dict(strategy_kwargs)
        # 若 Gate 3 跨标的检验将 QQQ 替换为 SPY，同步替换 universe 中的 QQQ
        if symbol.upper() == "SPY" and isinstance(run_kwargs.get("universe"), list):
            run_kwargs["universe"] = [
                ("SPY" if str(s).upper() == "QQQ" else s) for s in run_kwargs["universe"]
            ]

        cfg = BacktestConfig(
            name=name,
            start_date=start_date,
            end_date=end_date,
            symbols=symbols,
            initial_capital=self._initial_capital,
            strategy_version=strategy_version,
            strategy_kwargs=run_kwargs,
            use_synthetic_fallback=True,
            data_dir=self._data_dir,
            benchmark_symbol=symbol,
        )
        pipe = BacktestPipeline(cfg)
        res = pipe.run(skip_data_check=True, generate_report=False)
        m = res.metrics
        max_dd = abs(float(m.max_drawdown or 0.0))
        cagr = float(m.annualized_return or 0.0)
        calmar = (cagr / max_dd) if max_dd > 1e-9 else 0.0

        snapshots = res.backtest_result.daily_snapshots
        nlv_series = [(s.date, float(s.nlv)) for s in snapshots if getattr(s, "nlv", None)]
        trade_records = list(getattr(res.backtest_result, "trade_records", []) or [])

        return {
            "cagr": cagr,
            "total_return": float(m.total_return_pct or 0.0),
            "max_drawdown": max_dd,
            "sharpe": float(m.sharpe_ratio or 0.0),
            "calmar": calmar,
            "total_trades": int(m.total_trades or 0),
            "final_nlv": float(res.backtest_result.final_nlv or 0.0),
            "snapshots": snapshots,
            "nlv_series": nlv_series,
            "trade_records": trade_records,
        }

    def _get_baseline(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        baseline_strategy: str | None = None,
    ) -> dict[str, Any]:
        b_strat = baseline_strategy or self._baseline_strategy
        key = (b_strat, symbol.upper(), start_date, end_date)
        if key not in self._baseline_cache:
            self._baseline_cache[key] = self._run_raw_backtest(
                name=f"baseline_{b_strat}_{symbol}",
                strategy_version=b_strat,
                strategy_kwargs={},
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
            )
        return self._baseline_cache[key]

    def evaluate(
        self,
        spec: HypothesisSpec,
        symbol: str = "QQQ",
        start_date: date = EVOLUTION_START_DATE,
        end_date: date = EVOLUTION_END_DATE,
        allow_lockbox: bool = False,
        include_regime_attribution: bool = True,
    ) -> DiagnosticReport:
        """执行候选策略与基准对比体检。

        Args:
            spec: 候选假设规格
            symbol: 标的（默认 QQQ，跨标的门禁时传 SPY）
            start_date: 回测起始日
            end_date: 回测截止日
            allow_lockbox: 必须显式为 True（仅 Gate 4 终极盲测允许）才能访问 >= 2025-01-01 数据
            include_regime_attribution: 是否计算宏观/估值环境切片归因
        """
        is_lockbox = end_date >= self._lockbox_start or start_date >= self._lockbox_start
        if is_lockbox and not allow_lockbox:
            raise LockboxViolationError(
                f"禁止在常规进化模式下访问封存金库数据（{start_date} ~ {end_date} 触及 "
                f"Lockbox 起点 {self._lockbox_start}）。仅允许通过 Gate 4 终极盲测通道开启。"
            )

        multi_engine_families = {
            "cross_asset_dual_momentum",
            "sector_rotation_momentum",
            "cta_tsmom_trend",
            "vrp_income_engine",
        }
        effective_baseline = (
            spec.strategy_version
            if spec.strategy_version in multi_engine_families
            else self._baseline_strategy
        )
        base = self._get_baseline(symbol, start_date, end_date, baseline_strategy=effective_baseline)
        cand = self._run_raw_backtest(
            name=f"{spec.candidate_id}_{symbol}",
            strategy_version=spec.strategy_version,
            strategy_kwargs=spec.strategy_kwargs,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
        )

        # 1. 危机期与牛市期切片对比
        crisis_slices: list[PeriodSliceMetrics] = []
        bull_slices: list[PeriodSliceMetrics] = []
        if not is_lockbox:
            for sname, label_zh, s_dt, e_dt in CRISIS_SLICES:
                if e_dt < start_date or s_dt > end_date:
                    continue
                days, ret, dd, sh = _slice_nlv_stats(cand["nlv_series"], s_dt, e_dt)
                _, b_ret, b_dd, _ = _slice_nlv_stats(base["nlv_series"], s_dt, e_dt)
                if days >= 5:
                    crisis_slices.append(
                        PeriodSliceMetrics(
                            slice_name=sname,
                            label_zh=label_zh,
                            category="crisis",
                            start_date=s_dt,
                            end_date=e_dt,
                            trading_days=days,
                            period_return=ret,
                            max_drawdown=dd,
                            sharpe=sh,
                            baseline_return=b_ret,
                            baseline_max_drawdown=b_dd,
                        )
                    )

            bull_ratios: list[float] = []
            for sname, label_zh, s_dt, e_dt in BULL_SLICES:
                if e_dt < start_date or s_dt > end_date:
                    continue
                days, ret, dd, sh = _slice_nlv_stats(cand["nlv_series"], s_dt, e_dt)
                _, b_ret, b_dd, _ = _slice_nlv_stats(base["nlv_series"], s_dt, e_dt)
                if days >= 10:
                    bull_slices.append(
                        PeriodSliceMetrics(
                            slice_name=sname,
                            label_zh=label_zh,
                            category="bull",
                            start_date=s_dt,
                            end_date=e_dt,
                            trading_days=days,
                            period_return=ret,
                            max_drawdown=dd,
                            sharpe=sh,
                            baseline_return=b_ret,
                            baseline_max_drawdown=b_dd,
                        )
                    )
                    if b_ret > 0.05:
                        bull_ratios.append(ret / b_ret)
            bull_upside_retention = float(np.mean(bull_ratios)) if bull_ratios else 1.0
        else:
            bull_upside_retention = (
                cand["total_return"] / base["total_return"]
                if base["total_return"] > 0.05
                else 1.0
            )

        # 2. 年度滚动折（Walk-Forward Folds）与前后半段 Sharpe
        yearly_folds: list[WalkForwardFoldMetrics] = []
        years = sorted({d.year for d, _ in cand["nlv_series"]})
        for yr in years:
            y_start, y_end = date(yr, 1, 1), date(yr, 12, 31)
            days, c_ret, c_dd, c_sh = _slice_nlv_stats(cand["nlv_series"], y_start, y_end)
            _, b_ret, b_dd, b_sh = _slice_nlv_stats(base["nlv_series"], y_start, y_end)
            if days < 40:  # 跳过不足约 2 个月的不完整年份
                continue
            # 判定该年度是否“跑赢或稳健持平基准”（允许极小波动误差）
            beat_or_match = (c_sh >= b_sh - 0.05) or (c_dd <= b_dd - 0.015 and c_ret >= b_ret - 0.05)
            yearly_folds.append(
                WalkForwardFoldMetrics(
                    year=yr,
                    trading_days=days,
                    candidate_return=c_ret,
                    baseline_return=b_ret,
                    candidate_max_dd=c_dd,
                    baseline_max_dd=b_dd,
                    candidate_sharpe=c_sh,
                    baseline_sharpe=b_sh,
                    beat_or_match=beat_or_match,
                )
            )

        mid_idx = len(cand["nlv_series"]) // 2
        half1_sharpe, half2_sharpe = 0.0, 0.0
        if mid_idx >= 20:
            mid_date = cand["nlv_series"][mid_idx][0]
            _, _, _, half1_sharpe = _slice_nlv_stats(cand["nlv_series"], start_date, mid_date)
            _, _, _, half2_sharpe = _slice_nlv_stats(cand["nlv_series"], mid_date, end_date)

        # 3. 宏观流动性 / 估值 / ERP 环境归因
        macro_regime_summary: dict[str, dict[str, Any]] = {}
        worst_macro_regimes: list[dict[str, Any]] = []
        if include_regime_attribution and cand["snapshots"]:
            daily_attrs = [
                DailyAttribution(date=s.date, total_pnl=getattr(s, "daily_pnl", 0.0) or 0.0)
                for s in cand["snapshots"]
            ]
            provider = DuckDBProvider(data_dir=self._data_dir, as_of_date=end_date)
            analyzer = RegimeAnalyzer(
                daily_attributions=daily_attrs,
                data_provider=provider,
                start_date=start_date,
                end_date=end_date,
                valuation_index=resolve_index_code(symbol),
            )
            stats_map = analyzer.attribute_by_macro_regime()
            for label, st in stats_map.items():
                if st.trading_days < 10:
                    continue
                macro_regime_summary[label] = {
                    "trading_days": st.trading_days,
                    "total_pnl": round(st.total_pnl, 2),
                    "avg_daily_pnl": round(st.avg_daily_pnl, 2),
                    "win_rate": round(st.win_rate, 4),
                    "sharpe": round(st.sharpe_ratio, 3) if st.sharpe_ratio is not None else None,
                }
            sorted_worst = sorted(
                [{"regime": k, **v} for k, v in macro_regime_summary.items()],
                key=lambda x: x["avg_daily_pnl"],
            )
            worst_macro_regimes = sorted_worst[:3]

        # 4. 完整收益/回撤/仓位曲线 + 执行订单 + 分歧自动归因 + 雪球风格 QQQ 波段归因
        equity_curve: list[dict[str, Any]] = []
        trade_events: list[dict[str, Any]] = []
        baseline_trade_events: list[dict[str, Any]] = []
        divergence_episodes: list[dict[str, Any]] = []
        price_attribution_swings: list[dict[str, Any]] = []
        xueqiu_events: list[dict[str, Any]] = []
        if include_regime_attribution and cand["snapshots"]:
            (
                equity_curve,
                trade_events,
                baseline_trade_events,
                divergence_episodes,
                price_attribution_swings,
                xueqiu_events,
            ) = self._build_rich_visual_analytics(
                cand=cand,
                base=base,
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
                is_lockbox=is_lockbox,
            )

        report = DiagnosticReport(
            candidate_id=spec.candidate_id,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            is_lockbox=is_lockbox,
            cagr=cand["cagr"],
            total_return=cand["total_return"],
            max_drawdown=cand["max_drawdown"],
            sharpe=cand["sharpe"],
            calmar=cand["calmar"],
            total_trades=cand["total_trades"],
            final_nlv=cand["final_nlv"],
            baseline_cagr=base["cagr"],
            baseline_max_drawdown=base["max_drawdown"],
            baseline_sharpe=base["sharpe"],
            baseline_calmar=base["calmar"],
            baseline_trades=base["total_trades"],
            cagr_delta=cand["cagr"] - base["cagr"],
            max_dd_delta=cand["max_drawdown"] - base["max_drawdown"],
            sharpe_delta=cand["sharpe"] - base["sharpe"],
            calmar_delta=cand["calmar"] - base["calmar"],
            trades_delta=cand["total_trades"] - base["total_trades"],
            crisis_slices=crisis_slices,
            bull_slices=bull_slices,
            bull_upside_retention=bull_upside_retention,
            macro_regime_summary=macro_regime_summary,
            worst_macro_regimes=worst_macro_regimes,
            yearly_folds=yearly_folds,
            half1_sharpe=half1_sharpe,
            half2_sharpe=half2_sharpe,
            equity_curve=equity_curve,
            trade_events=trade_events,
            baseline_trade_events=baseline_trade_events,
            divergence_episodes=divergence_episodes,
            price_attribution_swings=price_attribution_swings,
            xueqiu_events=xueqiu_events,
        )
        report.human_summary = self._build_human_summary(spec, report)
        return report

    def _build_rich_visual_analytics(
        self,
        cand: dict[str, Any],
        base: dict[str, Any],
        symbol: str,
        start_date: date,
        end_date: date,
        is_lockbox: bool,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
    ]:
        """构建高信息密度复盘序列：收益/回撤/仓位暴露、订单、分歧归因与雪球式标的涨跌归因。"""
        provider = DuckDBProvider(data_dir=self._data_dir, as_of_date=end_date)

        # 拉取标的价格、PE、TNX、VIX 序列（严格 <= end_date）
        from src.data.models.stock import KlineType

        px_map: dict[date, float] = {}
        try:
            for bar in provider.get_history_kline(symbol, KlineType.DAY, start_date, end_date):
                if bar.close and bar.close > 0:
                    bar_dt = bar.timestamp.date() if hasattr(bar.timestamp, "date") else bar.timestamp
                    px_map[bar_dt] = float(bar.close)
        except Exception as exc:
            logger.warning(f"Failed to load price series for {symbol}: {exc}")

        tnx_map: dict[date, float] = {}
        vix_map: dict[date, float] = {}
        try:
            for item in provider.get_macro_data("^TNX", start_date, end_date):
                if item.close is not None:
                    tnx_map[item.date] = float(item.close)
            for item in provider.get_macro_data("^VIX", start_date, end_date):
                if item.close is not None:
                    vix_map[item.date] = float(item.close)
        except Exception:
            pass

        pe_map: dict[date, float] = {}
        try:
            idx_code = resolve_index_code(symbol)
            for vp in provider.get_valuation_data(idx_code, start_date, end_date):
                pe_map[vp.date] = float(vp.pe_ttm)
        except Exception:
            pass

        cand_snaps = {s.date: s for s in cand["snapshots"] if getattr(s, "nlv", 0) > 0}
        base_snaps = {s.date: s for s in base["snapshots"] if getattr(s, "nlv", 0) > 0}
        dates = sorted(cand_snaps.keys())
        if not dates:
            return [], [], [], [], [], []

        c0 = float(cand_snaps[dates[0]].nlv)
        b0 = float(base_snaps[dates[0]].nlv) if dates[0] in base_snaps else c0
        p0 = next((px_map[d] for d in dates if d in px_map), None)

        c_peak, b_peak, p_peak = c0, b0, (p0 or 1.0)
        last_px, last_pe, last_tnx, last_vix = p0, None, None, None
        full_rows: list[dict[str, Any]] = []

        def _extract_exp(snap: Any) -> tuple[float, float, str]:
            sm = getattr(snap, "strategy_metrics", None) or {}
            tgt = float(sm.get("target_pct", 0.0) or 0.0)
            cur = sm.get("current_pct")
            if cur is None:
                nlv = float(getattr(snap, "nlv", 0.0) or 0.0)
                pv = float(getattr(snap, "positions_value", 0.0) or 0.0)
                cur = (pv / nlv) if nlv > 0 else tgt
            else:
                cur = float(cur)
            mreg = sm.get("macro_regimes") or {}
            active_tags = [
                f"{k}:{v}"
                for k, v in mreg.items()
                if v not in (
                    "normal",
                    "disabled",
                    "no_data",
                    "no_rate_pressure",
                    "warmup",
                    "no_provider",
                    "deferred_strong_trend",
                )
            ]
            return cur, tgt, ",".join(active_tags)

        for d in dates:
            cs = cand_snaps[d]
            bs = base_snaps.get(d)
            cnlv = float(cs.nlv)
            bnlv = float(bs.nlv) if bs else cnlv
            c_peak = max(c_peak, cnlv)
            b_peak = max(b_peak, bnlv)

            if d in px_map:
                last_px = px_map[d]
            if d in pe_map:
                last_pe = pe_map[d]
            if d in tnx_map:
                last_tnx = tnx_map[d]
            if d in vix_map:
                last_vix = vix_map[d]

            if last_px and p0:
                p_peak = max(p_peak, last_px)
                mr = last_px / p0 - 1.0
                mdd = last_px / p_peak - 1.0
            else:
                mr, mdd = 0.0, 0.0

            ce, ct, m4 = _extract_exp(cs)
            be, bt, _ = _extract_exp(bs) if bs else (ce, ct, "")

            full_rows.append({
                "d": d.isoformat(),
                "cr": round(cnlv / c0 - 1.0, 4),
                "br": round(bnlv / b0 - 1.0, 4),
                "mr": round(mr, 4),
                "cdd": round(cnlv / c_peak - 1.0, 4),
                "bdd": round(bnlv / b_peak - 1.0, 4),
                "mdd": round(mdd, 4),
                "ce": round(ce, 3),
                "be": round(be, 3),
                "ct": round(ct, 3),
                "bt": round(bt, 3),
                "m4": m4,
                "px": round(last_px, 2) if last_px is not None else None,
                "pe": round(last_pe, 2) if last_pe is not None else None,
                "tnx": round(last_tnx, 2) if last_tnx is not None else None,
                "vix": round(last_vix, 1) if last_vix is not None else None,
            })

        # 提取 LEAPS 期权执行订单（过滤掉 SHV 现金管理噪声）
        def _pack_trades(records: list[Any]) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for r in records:
                sym = str(getattr(r, "symbol", ""))
                if sym.upper() in ("SHV", "SGOV", "BIL", "SCHO"):
                    continue
                act = getattr(r, "action", "")
                act_str = act.value if hasattr(act, "value") else str(act)
                td = getattr(r, "trade_date", None)
                if td is None:
                    continue
                exp_dt = getattr(r, "expiration", None)
                out.append({
                    "d": td.isoformat(),
                    "action": act_str,
                    "symbol": sym,
                    "strike": float(r.strike) if getattr(r, "strike", None) is not None else None,
                    "exp": exp_dt.isoformat() if exp_dt else None,
                    "qty": int(getattr(r, "quantity", 0)),
                    "price": round(float(getattr(r, "price", 0.0)), 2),
                    "pnl": round(float(r.pnl), 0) if getattr(r, "pnl", None) is not None else None,
                    "reason": str(getattr(r, "reason", "") or ""),
                    "px": round(px_map[td], 2) if td in px_map else None,
                })
            return out

        trade_events = _pack_trades(cand.get("trade_records") or [])
        base_trade_events = _pack_trades(base.get("trade_records") or [])

        # 自动归因：找出候选与基准仓位/收益产生分歧的前 N 个关键波段
        divergence_episodes = self._detect_divergence_episodes(full_rows)

        # 标的价格 ZigZag 波段检测 + 真实市场/新闻事件归因（主） + 盈利/估值/美债量化拆解（辅）
        from src.backtest.data.xueqiu_attribution_downloader import (
            build_swing_market_attribution,
            load_local_attribution_events,
        )

        xueqiu_events = load_local_attribution_events(self._data_dir, symbol, start_date, end_date)
        swing_threshold = 0.08 if is_lockbox else 0.14
        price_swings = self._detect_price_attribution_swings(
            full_rows, symbol=symbol, threshold=swing_threshold
        )
        for sw in price_swings:
            mkt_attr = build_swing_market_attribution(
                symbol=symbol,
                swing_start=sw["start_date"],
                swing_end=sw["end_date"],
                direction=sw["direction"],
                xueqiu_events=xueqiu_events,
            )
            sw["market_headline_zh"] = mkt_attr["headline_zh"]
            sw["attribution_zh"] = mkt_attr["summary_zh"]
            sw["attribution_source"] = mkt_attr["source"]
            sw["news_events"] = mkt_attr["events"]

        # 曲线采样：2 年以内全量日频，长周期保留全部极值点与触发点 + 等距抽样（控制在 ~420 点内，页面丝滑）
        if len(full_rows) <= 520:
            sampled_curve = full_rows
        else:
            keep_idx: set[int] = {0, len(full_rows) - 1}
            # 保留最大回撤点、Tier 4 触发边界、波段拐点
            min_cdd_i = min(range(len(full_rows)), key=lambda i: full_rows[i]["cdd"])
            min_bdd_i = min(range(len(full_rows)), key=lambda i: full_rows[i]["bdd"])
            min_mdd_i = min(range(len(full_rows)), key=lambda i: full_rows[i]["mdd"])
            keep_idx.update({min_cdd_i, min_bdd_i, min_mdd_i})
            swing_dates = {s["start_date"] for s in price_swings} | {s["end_date"] for s in price_swings}
            step = max(1, len(full_rows) // 360)
            for i, row in enumerate(full_rows):
                if i % step == 0 or row["d"] in swing_dates:
                    keep_idx.add(i)
                elif i > 0 and (row["m4"] != full_rows[i - 1]["m4"]):
                    keep_idx.add(i)
                    keep_idx.add(i - 1)
            sampled_curve = [full_rows[i] for i in sorted(keep_idx)]

        return sampled_curve, trade_events, base_trade_events, divergence_episodes, price_swings, xueqiu_events

    @staticmethod
    def _detect_divergence_episodes(full_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """自动识别候选与基准产生显著仓位/超额收益分歧的关键时间段，并用大白话解释原因。"""
        if len(full_rows) < 5:
            return []

        episodes: list[dict[str, Any]] = []
        n = len(full_rows)
        i = 0
        while i < n:
            row = full_rows[i]
            has_diff = abs(row["ce"] - row["be"]) >= 0.15 or abs(row["ct"] - row["bt"]) >= 0.15 or bool(row["m4"])
            if not has_diff:
                i += 1
                continue
            start_i = i
            gap = 0
            j = i + 1
            while j < n:
                rj = full_rows[j]
                dj = abs(rj["ce"] - rj["be"]) >= 0.15 or abs(rj["ct"] - rj["bt"]) >= 0.15 or bool(rj["m4"])
                if dj:
                    gap = 0
                else:
                    gap += 1
                    if gap > 5:  # 允许最多 5 个交易日的短暂收敛
                        break
                j += 1
            end_i = min(n - 1, j - gap)
            if end_i - start_i >= 2:
                seg = full_rows[start_i : end_i + 1]
                prev_i = max(0, start_i - 1)
                c_ret = (1.0 + full_rows[end_i]["cr"]) / (1.0 + full_rows[prev_i]["cr"]) - 1.0
                b_ret = (1.0 + full_rows[end_i]["br"]) / (1.0 + full_rows[prev_i]["br"]) - 1.0
                excess = c_ret - b_ret
                px_s, px_e = full_rows[prev_i]["px"], full_rows[end_i]["px"]
                m_ret = (px_e / px_s - 1.0) if (px_s and px_e) else 0.0
                avg_ce = float(np.mean([r["ce"] for r in seg]))
                avg_be = float(np.mean([r["be"] for r in seg]))
                m4_days = [r["m4"] for r in seg if r["m4"]]
                m4_tag = m4_days[0] if m4_days else "仓位滞后/冷却期差异"
                tnx_vals = [r["tnx"] for r in seg if r["tnx"] is not None]
                pe_vals = [r["pe"] for r in seg if r["pe"] is not None]

                if abs(excess) >= 0.008 or len(m4_days) >= 3:
                    if avg_ce < avg_be - 0.08:
                        if m_ret >= 0:
                            verdict = f"新策略提前降杠杆（平均 {avg_ce:.2f}x vs 基准 {avg_be:.2f}x），但期间标的上涨 {m_ret:+.1%}，导致反弹/上涨阶段少赚"
                        else:
                            verdict = f"新策略提前降杠杆（平均 {avg_ce:.2f}x vs 基准 {avg_be:.2f}x），成功躲过标的下跌 {m_ret:+.1%}"
                    elif avg_ce > avg_be + 0.08:
                        if m_ret >= 0:
                            verdict = f"新策略仓位更高（平均 {avg_ce:.2f}x vs 基准 {avg_be:.2f}x），在标的上涨 {m_ret:+.1%} 中多赚超额"
                        else:
                            verdict = f"新策略仓位偏高（平均 {avg_ce:.2f}x vs 基准 {avg_be:.2f}x），在标的回调 {m_ret:+.1%} 中多亏"
                    else:
                        verdict = f"调仓/换合约时点差异（触发 {m4_tag} 共 {len(m4_days)} 天），期间标的 {m_ret:+.1%}"

                    episodes.append({
                        "start_date": seg[0]["d"],
                        "end_date": seg[-1]["d"],
                        "trading_days": len(seg),
                        "cand_ret": round(c_ret, 4),
                        "base_ret": round(b_ret, 4),
                        "excess_ret": round(excess, 4),
                        "underlying_ret": round(m_ret, 4),
                        "avg_cand_exp": round(avg_ce, 2),
                        "avg_base_exp": round(avg_be, 2),
                        "trigger_days": len(m4_days),
                        "trigger_tag": m4_tag,
                        "tnx_peak": round(max(tnx_vals), 2) if tnx_vals else None,
                        "pe_peak": round(max(pe_vals), 1) if pe_vals else None,
                        "explanation_zh": verdict,
                    })
            i = max(end_i + 1, i + 1)

        episodes.sort(key=lambda x: abs(x["excess_ret"]), reverse=True)
        return episodes[:6]

    @staticmethod
    def _detect_price_attribution_swings(
        full_rows: list[dict[str, Any]],
        symbol: str,
        threshold: float = 0.12,
    ) -> list[dict[str, Any]]:
        """雪球风格 ZigZag 区间检测 + 盈利增长 vs PE 估值双因素涨跌归因。"""
        pts = [(i, r["px"]) for i, r in enumerate(full_rows) if r["px"] is not None and r["px"] > 0]
        if len(pts) < 10:
            return []

        # 标准 Peak-Trough ZigZag 拐点识别
        pivots: list[tuple[int, float, str]] = [(pts[0][0], pts[0][1], "start")]
        trend = 0  # 1=up, -1=down
        ext_idx, ext_px = pts[0]

        for idx, px in pts[1:]:
            if trend == 0:
                if px >= ext_px * (1.0 + threshold):
                    trend = 1
                    ext_idx, ext_px = idx, px
                elif px <= ext_px * (1.0 - threshold):
                    trend = -1
                    ext_idx, ext_px = idx, px
            elif trend == 1:
                if px > ext_px:
                    ext_idx, ext_px = idx, px
                elif px <= ext_px * (1.0 - threshold):
                    pivots.append((ext_idx, ext_px, "peak"))
                    trend = -1
                    ext_idx, ext_px = idx, px
            else:
                if px < ext_px:
                    ext_idx, ext_px = idx, px
                elif px >= ext_px * (1.0 + threshold):
                    pivots.append((ext_idx, ext_px, "trough"))
                    trend = 1
                    ext_idx, ext_px = idx, px

        if pivots[-1][0] != ext_idx:
            pivots.append((ext_idx, ext_px, "peak" if trend == 1 else "trough"))
        if pivots[-1][0] != pts[-1][0]:
            pivots.append((pts[-1][0], pts[-1][1], "end"))

        swings: list[dict[str, Any]] = []
        for k in range(len(pivots) - 1):
            i1, p1, _ = pivots[k]
            i2, p2, _ = pivots[k + 1]
            if i2 <= i1:
                continue
            r1, r2 = full_rows[i1], full_rows[i2]
            seg = full_rows[i1 : i2 + 1]
            price_ret = p2 / p1 - 1.0
            direction = "up" if price_ret >= 0 else "down"

            pe1, pe2 = r1.get("pe"), r2.get("pe")
            pe_contrib = (pe2 / pe1 - 1.0) if (pe1 and pe2 and pe1 > 0) else None
            eps_contrib = (
                ((1.0 + price_ret) / (1.0 + pe_contrib) - 1.0)
                if (pe_contrib is not None and (1.0 + pe_contrib) > 0.05)
                else None
            )

            tnx1, tnx2 = r1.get("tnx"), r2.get("tnx")
            tnx_bps = round((tnx2 - tnx1) * 100.0, 0) if (tnx1 is not None and tnx2 is not None) else None
            vix_vals = [r["vix"] for r in seg if r.get("vix") is not None]
            vix_peak = round(max(vix_vals), 1) if vix_vals else None

            cand_ret = (1.0 + r2["cr"]) / (1.0 + r1["cr"]) - 1.0
            base_ret = (1.0 + r2["br"]) / (1.0 + r1["br"]) - 1.0

            # 生成同期量化指标数学拆解（明确作为辅助统计，而非消息面因果）
            if pe_contrib is not None and eps_contrib is not None:
                quant_driver = (
                    f"隐含盈利变动 {eps_contrib:+.1%}、PE-TTM 变动 {pe_contrib:+.1%}"
                    f"（{pe1:.1f}x→{pe2:.1f}x）"
                )
            else:
                quant_driver = "暂无完整 PE 估值拆分数据"

            rate_note = f"；10Y 美债 {int(tnx_bps):+d}bps" if tnx_bps is not None else ""
            vix_note = f"；期间 VIX 峰值 {vix_peak:.1f}" if vix_peak is not None else ""
            quant_breakdown_zh = (
                f"{symbol} 区间 {price_ret:+.1%}（{p1:.2f}→{p2:.2f}）数学拆分："
                f"{quant_driver}{rate_note}{vix_note}。"
            )

            swings.append({
                "start_date": r1["d"],
                "end_date": r2["d"],
                "direction": direction,
                "start_price": round(p1, 2),
                "end_price": round(p2, 2),
                "price_ret": round(price_ret, 4),
                "pe_start": pe1,
                "pe_end": pe2,
                "pe_contrib": round(pe_contrib, 4) if pe_contrib is not None else None,
                "eps_contrib": round(eps_contrib, 4) if eps_contrib is not None else None,
                "tnx_delta_bps": int(tnx_bps) if tnx_bps is not None else None,
                "vix_peak": vix_peak,
                "cand_ret": round(cand_ret, 4),
                "base_ret": round(base_ret, 4),
                "excess_ret": round(cand_ret - base_ret, 4),
                "quant_breakdown_zh": quant_breakdown_zh,
                "market_headline_zh": "",
                "attribution_zh": "",
                "attribution_source": "unverified",
            })

        return swings

    @staticmethod
    def _build_human_summary(spec: HypothesisSpec, r: DiagnosticReport) -> str:
        dd_word = "回撤收窄" if r.max_dd_delta < -1e-4 else ("回撤扩大" if r.max_dd_delta > 1e-4 else "回撤持平")
        lines = [
            f"【{spec.candidate_id} | {r.symbol} ({r.start_date}~{r.end_date})】",
            (
                f"- 整体对比基准：年化 {r.cagr:.2%} ({r.cagr_delta:+.2%})，"
                f"最大回撤 {r.max_drawdown:.2%} ({dd_word} {r.max_dd_delta:+.2%})，"
                f"Sharpe {r.sharpe:.2f} ({r.sharpe_delta:+.2f})，"
                f"Calmar {r.calmar:.2f} ({r.calmar_delta:+.2f})，"
                f"交易 {r.total_trades} 笔 ({r.trades_delta:+d})。"
            ),
            f"- 牛市跟涨率：{r.bull_upside_retention:.1%}（>=85% 视为未明显踏空）。",
        ]
        for s in r.crisis_slices:
            if s.drawdown_delta is not None:
                lines.append(
                    f"- 危机考场 [{s.label_zh}]：收益 {s.period_return:+.1%} (基准 {s.baseline_return:+.1%})，"
                    f"最大回撤 {s.max_drawdown:.1%} ({s.drawdown_delta:+.1%})。"
                )
        if r.worst_macro_regimes:
            top_pain = r.worst_macro_regimes[0]
            lines.append(
                f"- 当前最大痛点环境：{top_pain['regime']}（共 {top_pain['trading_days']} 天，"
                f"日均盈亏 {top_pain['avg_daily_pnl']:,.0f}，胜率 {top_pain['win_rate']:.1%}）。"
            )
        return "\n".join(lines)
