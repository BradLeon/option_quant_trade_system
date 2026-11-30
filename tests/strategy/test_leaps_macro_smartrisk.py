"""Phase 1 + Phase 2 验收测试：
1. DuckDBProvider Point-in-Time 估值 & ERP 查询无未来函数泄露；
2. LiquidityModulator / ValuationModulator / ERPModulator 逻辑正确性；
3. LeapsMacroSmartRiskStrategy 关闭全部 Tier 4 调节器时与原版 LeapsSmartRiskStrategy 完全一致；
4. RegimeAnalyzer 宏观流动性 / 估值 / ERP 环境归因正常产出且向后兼容。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pyarrow as pa
import pyarrow.parquet as pq

from src.backtest.attribution.models import DailyAttribution
from src.backtest.attribution.regime_analyzer import RegimeAnalyzer
from src.backtest.data.danjuan_valuation_downloader import (
    DanjuanValuationDownloader,
    RawValuationRecord,
)
from src.backtest.data.duckdb_provider import DuckDBProvider
from src.data.models.macro import MacroData
from src.data.models.valuation import ValuationData
from src.strategy.models import MarketSnapshot
from src.strategy.registry import StrategyRegistry
from src.strategy.signals.macro_valuation import (
    ERPModulator,
    ERPModulatorConfig,
    LiquidityModulator,
    LiquidityModulatorConfig,
    ValuationModulator,
    ValuationModulatorConfig,
)
from src.strategy.versions.leaps_macro_smartrisk import (
    LeapsMacroSmartRiskConfig,
    LeapsMacroSmartRiskStrategy,
)
from src.strategy.versions.leaps_smartrisk import (
    LeapsSmartRiskConfig,
    LeapsSmartRiskStrategy,
)


def _seed_pit_dataset(tmp_path: Path) -> None:
    """构造含股价、美债利率、蛋卷估值的本地测试目录"""
    start = date(2023, 1, 2)
    stock_rows = []
    macro_rows = []
    raw_vals = []
    for i in range(150):
        dt = start + timedelta(days=i)
        stock_rows.append({"symbol": "QQQ", "date": dt, "close": 300.0 + i * 0.5})
        macro_rows.append({
            "indicator": "^TNX",
            "date": dt,
            "open": 3.5 + i * 0.01,
            "high": 3.5 + i * 0.01,
            "low": 3.5 + i * 0.01,
            "close": 3.5 + i * 0.01,
        })
        macro_rows.append({
            "indicator": "DFII10",
            "date": dt,
            "open": 1.5,
            "high": 1.5,
            "low": 1.5,
            "close": 1.5,
        })
        if i % 7 == 0:
            raw_vals.append(
                RawValuationRecord(
                    index_code="NDX",
                    date=dt,
                    pe_ttm=25.0 + (i / 15.0),
                    pb=6.0,
                    roe=0.25,
                )
            )

    pq.write_table(pa.Table.from_pylist(stock_rows), tmp_path / "stock_daily.parquet")
    pq.write_table(pa.Table.from_pylist(macro_rows), tmp_path / "macro_daily.parquet")

    dl = DanjuanValuationDownloader(data_dir=tmp_path)
    raw_df = dl.save_raw_records(raw_vals)
    dl.build_point_in_time_daily(raw_df)


def test_duckdb_provider_valuation_enforces_as_of_date(tmp_path: Path):
    _seed_pit_dataset(tmp_path)
    cutoff = date(2023, 3, 15)
    provider = DuckDBProvider(data_dir=tmp_path, as_of_date=cutoff)

    series = provider.get_valuation_data("NDX", date(2023, 1, 1), date(2023, 12, 31))
    assert len(series) > 0
    assert all(item.date <= cutoff for item in series)
    assert series[-1].date == cutoff

    latest = provider.get_latest_valuation("NDX", as_of=date(2023, 12, 31))
    assert latest is not None
    assert latest.date == cutoff
    assert latest.tnx_yield is not None
    assert latest.erp is not None
    assert abs(latest.erp - (latest.earnings_yield - latest.tnx_yield)) < 1e-9


def test_erp_and_valuation_modulators_cap_leverage_when_overheated():
    provider = MagicMock()
    dt = date(2024, 7, 10)
    provider.get_latest_valuation.return_value = ValuationData(
        index_code="NDX",
        date=dt,
        pe_ttm=39.0,
        earnings_yield=1.0 / 39.0,
        pe_pct_5y=0.96,
        tnx_yield=0.043,
        erp=(1.0 / 39.0) - 0.043,
        erp_pct_5y=0.05,
    )
    provider.get_macro_data.return_value = [
        MacroData(indicator="^TNX", date=dt - timedelta(days=60 - i), value=4.0 + i * 0.006, close=4.0 + i * 0.006)
        for i in range(60)
    ]

    market = MarketSnapshot(date=dt, prices={"QQQ": 500.0}, vix=14.0)

    val_mod = ValuationModulator(ValuationModulatorConfig(enabled=True, extreme_high_pct=0.95, extreme_high_cap=1.5))
    val_dec = val_mod.evaluate(market, provider, current_target=3.0, symbol="QQQ")
    assert val_dec.cap == 1.5
    assert val_dec.regime == "extreme_high_valuation"

    erp_mod = ERPModulator(ERPModulatorConfig(enabled=True, severe_compressed_pct=0.10, severe_cap=1.5))
    erp_dec = erp_mod.evaluate(market, provider, current_target=3.0, symbol="QQQ")
    assert erp_dec.cap == 1.5
    assert erp_dec.regime == "severe_erp_compressed"

    # 若处于零利率时期 (TNX=0.8%) 且开启 require_rate_pressure，ERP 不应误杀牛市
    provider.get_macro_data.return_value = [
        MacroData(indicator="^TNX", date=dt - timedelta(days=60 - i), value=0.8, close=0.8)
        for i in range(60)
    ]
    erp_zero_rate = erp_mod.evaluate(market, provider, current_target=3.0, symbol="QQQ")
    assert erp_zero_rate.cap is None
    assert erp_zero_rate.regime == "no_rate_pressure"


def test_liquidity_modulator_triggers_on_dual_rate_tightening():
    provider = MagicMock()
    dt = date(2022, 6, 15)

    def _macro_side_effect(indicator, start_date, end_date):
        if indicator == "^TNX":
            return [
                MacroData(indicator="^TNX", date=dt - timedelta(days=70 - i), value=2.2 + i * 0.02, close=2.2 + i * 0.02)
                for i in range(70)
            ]
        if indicator == "DFF":
            return [
                MacroData(indicator="DFF", date=dt - timedelta(days=70 - i), value=0.5 + i * 0.015, close=0.5 + i * 0.015)
                for i in range(70)
            ]
        return []

    provider.get_macro_data.side_effect = _macro_side_effect
    market = MarketSnapshot(date=dt, prices={"QQQ": 280.0}, vix=28.0)

    liq_mod = LiquidityModulator(LiquidityModulatorConfig(enabled=True, severe_cap=1.5))
    dec = liq_mod.evaluate(market, provider, current_target=2.5, symbol="QQQ")
    assert dec.cap == 1.5
    assert dec.regime == "severe_tightening"


def test_leaps_macro_smartrisk_matches_baseline_when_tier4_disabled():
    """关键验收：Tier 4 全部关闭时，leaps_macro_smartrisk 与 leaps_smartrisk 输出完全一致。"""
    base = LeapsSmartRiskStrategy(LeapsSmartRiskConfig())
    macro = StrategyRegistry.create("leaps_macro_smartrisk")
    assert isinstance(macro, LeapsMacroSmartRiskStrategy)

    dt = date(2024, 6, 10)
    market = MarketSnapshot(date=dt, prices={"QQQ": 465.0}, vix=13.5)

    fake_result = {
        "target_pct": 2.5,
        "momentum_score": 6,
        "raw_target": 2.5,
        "vol_scalar": 1.0,
        "vix": 13.5,
        "close": 465.0,
        "sma20": 455.0,
        "sma50": 445.0,
        "sma200": 410.0,
        "symbol": "QQQ",
        "data_available": True,
        "entry_allowed": True,
    }
    base._momentum = MagicMock()
    base._momentum.compute.return_value = dict(fake_result)
    macro._momentum = MagicMock()
    macro._momentum.compute.return_value = dict(fake_result)

    provider = MagicMock()
    provider.get_macro_data.return_value = [
        MacroData(indicator="^VIX3M", date=dt, value=16.0, close=16.0)
    ]

    base._apply_smartrisk_filters(market, provider)
    macro._apply_smartrisk_filters(market, provider)

    assert macro._momentum.compute.return_value["target_pct"] == base._momentum.compute.return_value["target_pct"]


def test_regime_analyzer_populates_macro_and_valuation_labels(tmp_path: Path):
    _seed_pit_dataset(tmp_path)
    start = date(2023, 5, 1)
    end = date(2023, 5, 10)
    provider = DuckDBProvider(data_dir=tmp_path, as_of_date=end)

    daily_attrs = [
        DailyAttribution(date=start + timedelta(days=i), total_pnl=100.0 if i % 2 == 0 else -40.0)
        for i in range(6)
    ]
    analyzer = RegimeAnalyzer(
        daily_attributions=daily_attrs,
        data_provider=provider,
        start_date=start,
        end_date=end,
        valuation_index="NDX",
    )
    regimes = analyzer.label_all_days()
    assert len(regimes) == 6
    assert regimes[0].pe_ttm is not None
    assert regimes[0].tnx_close is not None
    assert regimes[0].macro_regime_label != ""

    macro_stats = analyzer.attribute_by_macro_regime()
    assert len(macro_stats) >= 1
    assert sum(s.trading_days for s in macro_stats.values()) == 6


def test_synthetic_providers_delegate_valuation_queries(tmp_path: Path):
    from src.backtest.data.synthetic_leaps_provider import SyntheticLeapsProvider
    from src.backtest.data.synthetic_option_provider import SyntheticOptionFallbackProvider

    _seed_pit_dataset(tmp_path)
    cutoff = date(2023, 4, 10)
    base = DuckDBProvider(data_dir=tmp_path, as_of_date=cutoff)

    for wrapper in (SyntheticLeapsProvider(base), SyntheticOptionFallbackProvider(base)):
        latest = wrapper.get_latest_valuation("NDX")
        assert latest is not None
        assert latest.date == cutoff
        series = wrapper.get_valuation_data("NDX", date(2023, 1, 1), date(2023, 12, 31))
        assert len(series) > 0
        assert all(x.date <= cutoff for x in series)


def test_p2_conditional_macro_brake_defers_on_full_momentum_score():
    """P2 验收：配置 max_momentum_score=6 时，动量满分(7)不逆势压仓，动量现裂痕(<=6)立刻限杠杆。"""
    dt = date(2022, 6, 15)
    provider = MagicMock()

    def _macro_side_effect(indicator, start_date, end_date):
        if indicator == "^VIX3M":
            return [MacroData(indicator="^VIX3M", date=dt, value=30.0, close=30.0)]
        if indicator == "^TNX":
            return [
                MacroData(indicator="^TNX", date=dt - timedelta(days=70 - i), value=2.2 + i * 0.02, close=2.2 + i * 0.02)
                for i in range(70)
            ]
        if indicator == "DFF":
            return [
                MacroData(indicator="DFF", date=dt - timedelta(days=70 - i), value=0.5 + i * 0.015, close=0.5 + i * 0.015)
                for i in range(70)
            ]
        return []

    provider.get_macro_data.side_effect = _macro_side_effect
    market = MarketSnapshot(date=dt, prices={"QQQ": 350.0}, vix=16.0)

    strat = StrategyRegistry.create(
        "leaps_macro_smartrisk",
        liquidity={"enabled": True, "severe_cap": 1.5, "mild_cap": 2.0, "max_momentum_score": 6},
    )
    strat._momentum = MagicMock()

    # score=7 满分强牛市 -> 宏观刹车暂缓，保持 3.0x
    res_strong = {
        "target_pct": 3.0, "momentum_score": 7, "raw_target": 3.0,
        "vol_scalar": 1.0, "vix": 16.0, "close": 350.0,
        "sma20": 340.0, "sma50": 330.0, "sma200": 310.0,
        "symbol": "QQQ", "data_available": True, "entry_allowed": True,
    }
    strat._momentum.compute.return_value = res_strong
    strat._apply_smartrisk_filters(market, provider)
    assert res_strong["target_pct"] == 3.0
    assert res_strong["macro_regimes"]["liquidity"] == "deferred_strong_trend"

    # score=6 趋势初现裂痕 -> 立刻介入压降至 1.5x
    res_crack = dict(res_strong, momentum_score=6, target_pct=2.5)
    res_crack.pop("_smartrisk_filtered", None)
    res_crack.pop("_macro_filtered", None)
    strat._momentum.compute.return_value = res_crack
    strat._apply_smartrisk_filters(market, provider)
    assert res_crack["target_pct"] == 1.5
    assert res_crack["macro_regimes"]["liquidity"] == "severe_tightening"


def test_p0_p1_execution_guard_fast_derisk_and_slow_add():
    """P0+P1 验收：冷却期内风险减仓立即放行，而加仓严格受更严门槛与冷却期约束。"""
    from src.strategy.models import Instrument, InstrumentType, OptionRight, PortfolioState, PositionView

    dt = date(2024, 8, 2)
    strat = StrategyRegistry.create(
        "leaps_macro_smartrisk",
        execution_guard={
            "enabled": True,
            "fast_derisk_bypass_cooldown": True,
            "rebalance_up_threshold": 0.50,
            "rebalance_down_threshold": 0.25,
            "add_cooldown_days": 10,
        },
    )
    # 模拟昨天刚刚调仓过（处于冷却期内）
    strat._trading_day_count = 100
    strat._last_rebalance_day = 99
    strat._last_rebalance_date = date(2024, 8, 1)
    strat._last_nlv = 300000.0

    opt = Instrument(
        type=InstrumentType.OPTION,
        underlying="QQQ",
        right=OptionRight.CALL,
        strike=400.0,
        expiry=date(2025, 6, 20),
        lot_size=100,
    )
    pos = PositionView(
        position_id="p1",
        instrument=opt,
        quantity=20,
        entry_price=60.0,
        entry_date=date(2024, 6, 1),
        current_price=60.0,
        underlying_price=450.0,
        unrealized_pnl=0.0,
        delta=0.75,
        dte=322,
    )
    portfolio = PortfolioState(date=dt, nlv=300000.0, cash=180000.0, margin_used=0.0, positions=[pos])
    market = MarketSnapshot(date=dt, prices={"QQQ": 450.0}, vix=16.0)
    provider = MagicMock()
    provider.get_macro_data.return_value = [MacroData(indicator="^VIX3M", date=dt, value=18.0, close=18.0)]

    # 当前暴露 ≈ 20 * 0.75 * 100 * 450 / 300000 = 2.25x
    # Case 1 (P0): 目标暴跌至 1.0x（delta=-1.25x），尽管昨天刚调仓，减仓应跳过冷却期立即发出减仓信号
    strat._momentum = MagicMock()
    strat._momentum.compute.return_value = {
        "target_pct": 1.0, "momentum_score": 3, "raw_target": 1.0,
        "vol_scalar": 1.0, "vix": 16.0, "close": 450.0,
        "sma20": 460.0, "sma50": 455.0, "sma200": 420.0,
        "symbol": "QQQ", "data_available": True, "entry_allowed": True,
    }
    sigs_down = strat.compute_exit_signals(market, portfolio, provider)
    assert len(sigs_down) > 0
    assert sigs_down[0].target_quantity < 0

    # Case 2 (P1): 模拟目标上升至 2.6x（delta=+0.35x < 0.50x 且仍在冷却期）-> 应被拦住不追高加仓
    strat._momentum.compute.return_value = {
        "target_pct": 2.6, "momentum_score": 6, "raw_target": 2.6,
        "vol_scalar": 1.0, "vix": 16.0, "close": 450.0,
        "sma20": 445.0, "sma50": 440.0, "sma200": 420.0,
        "symbol": "QQQ", "data_available": True, "entry_allowed": True,
    }
    strat._pending_rebalance = False
    strat._pending_leaps_topup = 0
    sigs_up = strat.compute_exit_signals(market, portfolio, provider)
    assert sigs_up == []
    assert strat._pending_leaps_topup == 0


def test_leaps_smartrisk_fast_derisk_live_registration_and_risk_config():
    """实盘注册与风控配置验收：leaps_smartrisk_fast_derisk 可被 optrade 直接无参实例化并加载对应 YAML。"""
    from src.business.trading.config.risk_config import RiskConfig

    strat = StrategyRegistry.create("leaps_smartrisk_fast_derisk")
    assert isinstance(strat, LeapsMacroSmartRiskStrategy)
    assert strat.name == "leaps_smartrisk_fast_derisk"
    assert strat._execution_guard.enabled is True
    assert strat._execution_guard.fast_derisk_bypass_cooldown is True
    assert strat._execution_guard.rebalance_up_threshold == 0.25
    assert strat._execution_guard.rebalance_down_threshold == 0.25
    assert strat._execution_guard.add_cooldown_days == 5
    # 所有 Tier 4 宏观/估值模块默认关闭（零额外外部数据源依赖）
    assert all(not m.enabled for m in strat._modulators)

    rc = RiskConfig.load("leaps_smartrisk_fast_derisk")
    assert rc.max_order_value_pct == 0.50
    assert rc.max_margin_utilization == 0.90


def test_ibkr_provider_get_macro_data_maps_vix3m_to_cboe_with_yahoo_fallback():
    """实盘在线数据验收：IBKRProvider 正确将 ^VIX3M 映射到 CBOE，并在 IBKR 无数据时回退 YahooProvider。"""
    from src.data.providers.ibkr_provider import IBKRProvider

    prov = IBKRProvider.__new__(IBKRProvider)
    prov._connected = True
    prov._ib = MagicMock()
    prov._ensure_connected = MagicMock()

    seen_contracts = []

    def _qualify(contract):
        seen_contracts.append(contract)
        return []  # 模拟 Paper 账户未订阅 CBOE VIX3M 历史，触发 Yahoo 兜底

    prov._ib.qualifyContracts.side_effect = _qualify

    dt = date(2026, 11, 27)
    mock_yahoo = MagicMock()
    mock_yahoo.get_macro_data.return_value = [
        MacroData(indicator="^VIX3M", date=dt, value=19.5, close=19.5)
    ]
    prov._yahoo_macro_fallback = mock_yahoo

    rows = prov.get_macro_data("^VIX3M", date(2026, 11, 20), dt)
    assert len(seen_contracts) == 1
    assert seen_contracts[0].symbol == "VIX3M"
    assert seen_contracts[0].exchange == "CBOE"
    assert len(rows) == 1
    assert rows[0].value == 19.5
    mock_yahoo.get_macro_data.assert_called_once_with("^VIX3M", date(2026, 11, 20), dt + timedelta(days=1))
