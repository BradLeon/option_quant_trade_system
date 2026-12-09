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


def test_safe_haven_sweep_never_bleeds_on_non_rebalance_days_when_cash_at_5pct():
    """回归测试：当现金被 SHV 扫至 5% 且当日无 QQQ LEAPS 买入需求时，绝不得每天误触发 SafeHaven 碎单卖出。"""
    from unittest.mock import MagicMock

    from src.strategy.models import Instrument, InstrumentType, PositionView

    strat = StrategyRegistry.create(
        "leaps_smartrisk_real_rate",
        safe_haven_sweep={
            "enabled": True,
            "mode": "cross_asset",
            "universe": ["GLD", "XLE", "UUP"],
            "dedicated_budget_pct": 0.30,
            "rebalance_frequency": 42,
            "min_trade_pct": 0.08,
        },
    )
    strat._sh_last_rebalance_day = 10
    strat._trading_day_count = 15  # 距上次调仓仅 5 天，远未到 42 天

    # 模拟父策略无任何 LEAPS 买入信号，但组合现金刚好 5%（SHV 扫余后的常态）
    strat._momentum.compute = lambda m, dp: {
        "symbol": "QQQ",
        "target_pct": 0.0,
        "momentum_score": 1,
        "data_available": True,
        "entry_allowed": False,
        "vix": 22.0,
        "_smartrisk_filtered": True,
        "_macro_filtered": True,
    }
    market = MarketSnapshot(
        date=date(2025, 3, 10),
        prices={"QQQ": 480.0, "SHV": 110.0, "GLD": 270.0, "XLE": 90.0, "UUP": 29.0},
        vix=22.0,
    )
    gld_pos = PositionView(
        position_id="pos_gld",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="GLD"),
        quantity=1000,
        entry_price=260.0,
        entry_date=date(2025, 1, 10),
        current_price=270.0,
        underlying_price=270.0,
        unrealized_pnl=10_000.0,
    )
    shv_pos = PositionView(
        position_id="pos_shv",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="SHV"),
        quantity=6000,
        entry_price=110.0,
        entry_date=date(2025, 1, 10),
        current_price=110.0,
        underlying_price=110.0,
        unrealized_pnl=0.0,
    )
    port = PortfolioState(
        date=date(2025, 3, 10),
        nlv=1_000_000.0,
        cash=50_000.0,  # 刚好 5.0% NLV
        margin_used=0.0,
        positions=[gld_pos, shv_pos],
    )
    dp = MagicMock()
    dp.get_macro_data.return_value = []
    dp.get_history_kline.return_value = []

    signals = strat.generate_signals(market, port, dp)
    gld_sells = [s for s in signals if s.instrument.symbol == "GLD"]
    assert gld_sells == [], f"Unexpected daily bleed sells on GLD: {gld_sells}"
