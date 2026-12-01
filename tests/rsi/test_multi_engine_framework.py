"""多引擎正交框架与四大方向策略骨架验收测试。"""

from __future__ import annotations

from datetime import date, timedelta

from src.rsi.multi_engine import MULTI_ENGINE_CATALOG, MultiEnginePortfolioAnalyzer
from src.strategy.models import MarketSnapshot, PortfolioState
from src.strategy.registry import StrategyRegistry


def test_all_five_engines_registered_and_instantiable():
    """验证 Engine 1 主力引擎 + 4 大正交方向骨架均可从 StrategyRegistry 实例化。"""
    assert len(MULTI_ENGINE_CATALOG) == 5
    for spec in MULTI_ENGINE_CATALOG.values():
        strat = StrategyRegistry.create(spec.strategy_name)
        assert strat.name == spec.strategy_name


def test_multi_engine_portfolio_synergy_analyzer():
    """验证两两低相关收益流合成组合后，相关性矩阵、夏普提升与回撤收敛计算准确。"""
    d0 = date(2024, 1, 2)
    dates = [d0 + timedelta(days=i) for i in range(60)]

    # 引擎 A（趋势进攻）先跌后涨，引擎 B（危机 Alpha）在 A 下跌段逆势上涨
    nav_a = [1.0]
    nav_b = [1.0]
    for i in range(1, len(dates)):
        if i <= 20:
            ra, rb = -0.012, 0.008
        else:
            ra, rb = 0.015, 0.002
        nav_a.append(nav_a[-1] * (1.0 + ra))
        nav_b.append(nav_b[-1] * (1.0 + rb))

    report = MultiEnginePortfolioAnalyzer.evaluate_synergy(
        engine_nav_curves={
            "engine_1": list(zip(dates, nav_a)),
            "engine_2": list(zip(dates, nav_b)),
        },
        weights={"engine_1": 0.6, "engine_2": 0.4},
        primary_engine="engine_1",
    )

    assert report.correlation_matrix["engine_1"]["engine_2"] < 0.0
    assert report.combined_metrics.max_drawdown < report.engine_metrics["engine_1"].max_drawdown
    assert report.combined_metrics.sharpe > report.engine_metrics["engine_1"].sharpe
    assert report.crisis_avg_daily_returns["engine_2"] > 0.0
    assert "合成组合" in report.to_summary_text()


def test_new_skeletons_smoke_on_local_backtest_parquet():
    """若本地已下载多引擎 ETF 数据，验证 4 个骨架在真实 DuckDBProvider 上可无错生成信号/上下文。"""
    from pathlib import Path

    if not Path("data/backtest/stock_daily.parquet").exists():
        return

    from src.backtest.data.duckdb_provider import DuckDBProvider

    dp = DuckDBProvider("data/backtest")
    as_of = date(2024, 12, 20)

    for name, syms in [
        ("cross_asset_dual_momentum", ["QQQ", "GLD", "TLT", "XLE", "DBC", "SHV"]),
        ("sector_rotation_momentum", ["SMH", "XLK", "XLE", "XLU", "XLV", "XLP", "XLF", "XLI", "SCHD", "SHV"]),
        ("cta_tsmom_trend", ["SPY", "TLT", "GLD", "DBC", "UUP", "USO", "SHV"]),
        ("vrp_income_engine", ["QQQ", "SPY", "GLD", "SHV"]),
    ]:
        strat = StrategyRegistry.create(name)
        prices = {}
        for s in syms:
            q = dp.get_stock_quote(s)
            if q and q.close:
                prices[s] = float(q.close)
        if not prices:
            continue
        market = MarketSnapshot(date=as_of, prices=prices, vix=18.5)
        port = PortfolioState(date=as_of, nlv=1_000_000.0, cash=1_000_000.0)
        signals = strat.generate_signals(market, port, dp)
        assert isinstance(signals, list)
        assert isinstance(strat.on_day_end(market, port, dp), dict)
