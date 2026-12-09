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


def test_forward_bond_pricing_modulator_single_and_multi_channel_resonance():
    """Round 03 债市前瞻定价调节器验收：支持 DGS2 单通道预警与 DGS2+DFII10+OAS 多维共振分级封顶。"""
    from src.strategy.signals.macro_valuation import BondPricingModulator, BondPricingModulatorConfig

    dt = date(2022, 5, 10)
    provider = MagicMock()

    def _side(indicator, start_date, end_date):
        if indicator == "DGS2":
            return [
                MacroData(indicator="DGS2", date=dt - timedelta(days=70 - i), value=1.5 + i * 0.025, close=1.5 + i * 0.025)
                for i in range(70)
            ]
        if indicator == "DFII10":
            return [
                MacroData(indicator="DFII10", date=dt - timedelta(days=70 - i), value=0.2 + i * 0.018, close=0.2 + i * 0.018)
                for i in range(70)
            ]
        if indicator == "T10YIE":
            return [
                MacroData(indicator="T10YIE", date=dt - timedelta(days=70 - i), value=2.1, close=2.1)
                for i in range(70)
            ]
        if indicator == "BAA10Y":
            return [
                MacroData(indicator="BAA10Y", date=dt - timedelta(days=70 - i), value=2.0 + i * 0.012, close=2.0 + i * 0.012)
                for i in range(70)
            ]
        return []

    provider.get_macro_data.side_effect = _side
    market = MarketSnapshot(date=dt, prices={"QQQ": 310.0}, vix=24.0)

    # 1) 单通道 DGS2: 触发 1 条 -> mild_cap = 2.0x
    m_single = BondPricingModulator(
        BondPricingModulatorConfig(enabled=True, use_dgs2=True, mild_cap=2.0, severe_cap=1.5)
    )
    d1 = m_single.evaluate(market, provider, current_target=2.5, symbol="QQQ")
    assert d1.cap == 2.0
    assert "dgs2" in d1.regime

    # 2) 多通道共振 (DGS2 + DFII10 + Credit 同时报警, T10YIE 平稳): >=2 条触发 -> severe_cap = 1.5x
    m_multi = BondPricingModulator(
        BondPricingModulatorConfig(
            enabled=True,
            use_dgs2=True,
            use_real_rate=True,
            use_breakeven=True,
            use_credit_spread=True,
            min_signals_for_mild=1,
            min_signals_for_severe=2,
            mild_cap=2.0,
            severe_cap=1.5,
        )
    )
    d2 = m_multi.evaluate(market, provider, current_target=3.0, symbol="QQQ")
    assert d2.cap == 1.5
    assert d2.regime.startswith("severe_bond_pricing")
    assert set(d2.detail["fired_channels"]) == {"dgs2", "dfii10", "credit_oas"}


def test_leaps_smartrisk_real_rate_live_registration_and_risk_config():
    """Round 03 优胜策略实盘验收：leaps_smartrisk_real_rate 无参实例化 + 对应风控 YAML 加载。"""
    from src.business.trading.config.risk_config import RiskConfig
    from src.strategy.versions.leaps_smartrisk_real_rate import LeapsSmartRiskRealRateStrategy

    strat = StrategyRegistry.create("leaps_smartrisk_real_rate")
    assert isinstance(strat, LeapsSmartRiskRealRateStrategy)
    assert strat.name == "leaps_smartrisk_real_rate"
    assert strat._execution_guard.enabled is True
    assert strat._execution_guard.fast_derisk_bypass_cooldown is True
    assert strat._execution_guard.add_cooldown_days == 5
    fb = strat._macro_cfg.forward_bond
    assert fb.enabled is True
    assert fb.use_real_rate is True
    assert fb.use_dgs2 is False and fb.use_breakeven is False and fb.use_credit_spread is False
    assert fb.real_rate_min_level == 1.0 and fb.real_rate_hike_bps == 0.35
    assert fb.mild_cap == 2.0 and fb.max_momentum_score == 6

    rc = RiskConfig.load("leaps_smartrisk_real_rate")
    assert rc.max_order_value_pct == 0.50
    assert rc.max_margin_utilization == 0.90


def test_live_strategy_context_snapshot_and_feishu_card_explain_decisions():
    """实盘上下文闭环验收：空仓观望/加仓冷却/P0快速减仓均在日志、快照和飞书卡片中完整解释缘由。"""
    from datetime import datetime
    from types import SimpleNamespace

    from src.business.notification.formatters.strategy_formatter import StrategyFormatter
    from src.business.trading.live_executor import LiveExecutionResult, LiveStrategyExecutor
    from src.business.trading.models.snapshot import LiveDailySnapshot
    from src.strategy.execution_log import ExecutionLog

    # 1) 验证 BondPricingModulator 输出 dfii10_sma 与 inspect()
    dt = date(2026, 11, 27)
    vals = [1.80] * 60 + [2.30] * 30
    dfii_bars = [
        MacroData(indicator="DFII10", date=dt - timedelta(days=len(vals) - 1 - i), value=v, close=v)
        for i, v in enumerate(vals)
    ]
    provider = MagicMock()
    provider.get_macro_data.side_effect = lambda ind, s, e: dfii_bars if ind == "DFII10" else []
    market = MarketSnapshot(date=dt, prices={"QQQ": 638.0}, vix=26.8)
    strat = StrategyRegistry.create("leaps_smartrisk_real_rate")
    strat._live_context_mode = True
    # 模拟空仓观望日（target_pct=0），验证仍记录 DFII10 状态
    cached_result = {
        "symbol": "QQQ",
        "target_pct": 0.0,
        "raw_target": 0.0,
        "momentum_score": 1,
        "score_detail": "C>SMA20✗ C>SMA50✗ C>SMA200✗ SMA20>50✗ SMA50>200✓ MOM20d✗ MOM60d✗",
        "data_available": True,
        "entry_allowed": False,
        "vix": 26.8,
        "_smartrisk_filtered": True,
    }
    strat._momentum.compute = lambda m, dp: cached_result
    strat._apply_smartrisk_filters(market, provider)
    detail = cached_result
    assert detail["macro_regimes"]["forward_bond"].startswith("skipped_zero_target(")
    fb_detail = detail["macro_details"]["forward_bond"]
    assert fb_detail["dfii10"] == 2.3
    assert fb_detail["dfii10_sma"] is not None
    assert fb_detail["dfii10_chg"] == 0.5

    # 2) 验证决策缘由总结：空仓观望 vs 加仓冷却拦截 vs P0 快速减仓
    s_flat = LiveStrategyExecutor._summarize_decision(
        ctx={"target_pct": 0.0, "momentum_score": 1, "execution_guard": {"mode": "flat"}},
        signals_generated=0, final_signals=[], orders_planned=0, risk_filtered_reasons=[],
    )
    assert "动量分 1/7" in s_flat and "空仓观望" in s_flat

    s_cool = LiveStrategyExecutor._summarize_decision(
        ctx={
            "target_pct": 2.0,
            "execution_guard": {
                "mode": "slow_add",
                "current_pct": 1.2,
                "target_pct": 2.0,
                "delta_pct": 0.8,
                "effective_threshold": 0.25,
                "effective_cooldown_days": 5,
                "busdays_since_rebalance": 2,
                "threshold_triggered": True,
                "cooldown_passed": False,
            },
        },
        signals_generated=0, final_signals=[], orders_planned=0, risk_filtered_reasons=[],
    )
    assert "冷却期未满" in s_cool and "2/5" in s_cool

    # 3) 验证 LiveDailySnapshot 持久化 roundtrip 与 Feishu 卡片渲染
    full_ctx = {
        "momentum_score": 5,
        "score_detail": "C>SMA20✓ C>SMA50✓ C>SMA200✓ SMA20>50✓ SMA50>200✓ MOM20d✗ MOM60d✗",
        "raw_target": 2.5,
        "before_macro_target": 2.5,
        "target_pct": 2.0,
        "current_pct": 2.4,
        "vix3m": 20.0,
        "vixterm_ratio": 0.92,
        "panic_regime": "normal",
        "bear_regime": "normal",
        "macro_regimes": {"forward_bond": "mild_bond_pricing(dfii10)"},
        "macro_details": {
            "forward_bond": {"dfii10": 2.3, "dfii10_sma": 2.05, "dfii10_chg": 0.5}
        },
        "execution_guard": {
            "mode": "fast_derisk",
            "delta_pct": -0.4,
            "effective_threshold": 0.25,
            "effective_cooldown_days": 0,
            "cooldown_bypassed": True,
        },
        "decision_summary": "P0 快速减仓(免冷却)触发；触发 DFII10 刹车封顶至 2.00x",
    }
    exec_result = LiveExecutionResult(
        timestamp=datetime(2026, 11, 27, 23, 0, 0),
        signals_generated=1,
        signals_after_risk=1,
        orders_planned=1,
        market_snapshot=market,
        portfolio_state=SimpleNamespace(nlv=1_000_000.0, cash=200_000.0, margin_used=100_000.0, position_count=0, positions=[]),
        trace=ExecutionLog(),
        strategy_context=full_ctx,
    )
    snap = LiveDailySnapshot.from_execution_result(exec_result, "leaps_smartrisk_real_rate", ["QQQ"], "paper")
    restored = LiveDailySnapshot.from_dict(snap.to_dict())
    assert restored.strategy_context["macro_details"]["forward_bond"]["dfii10"] == 2.3
    assert "P0 快速减仓" in restored.strategy_context["decision_summary"]

    card = StrategyFormatter().format_strategy_result(
        exec_result, "leaps_smartrisk_real_rate", ["QQQ"], "paper", dry_run=True
    )
    card_text = "\n".join(str(el) for el in card["elements"])
    assert "策略决策上下文" in card_text
    assert "DFII10=2.30%" in card_text
    assert "P0 快速减仓(免冷却)" in card_text
    assert "Tier4压仓 2.50x→**2.00x**" in card_text


def test_leaps_smartrisk_allweather_live_registration_symbols_and_risk_config():
    """Round 08 优胜策略实盘验收：leaps_smartrisk_allweather 注册、风控 YAML、自动标的追加与飞书展示。"""
    from types import SimpleNamespace

    from src.business.notification.formatters.strategy_formatter import StrategyFormatter
    from src.business.trading.config.risk_config import RiskConfig
    from src.business.trading.live_executor import LiveExecutionResult, LiveStrategyExecutor
    from src.strategy.execution_log import ExecutionLog
    from src.strategy.versions.leaps_smartrisk_allweather import LeapsSmartRiskAllWeatherStrategy

    strat = StrategyRegistry.create("leaps_smartrisk_allweather")
    assert isinstance(strat, LeapsSmartRiskAllWeatherStrategy)
    assert strat.name == "leaps_smartrisk_allweather"
    assert strat._execution_guard.fast_derisk_bypass_cooldown is True
    assert strat._macro_cfg.forward_bond.use_real_rate is True
    sh = strat._safe_haven
    assert sh.enabled is True
    assert sh.mode == "cross_asset"
    assert sh.resolved_universe() == ["GLD", "XLE", "UUP"]
    assert sh.dedicated_budget_pct == 0.25
    assert sh.bear_budget_pct == 0.40
    assert sh.bear_budget_qqq_threshold == 0.0
    assert sh.bear_trigger_rebalance is False
    assert sh.momentum_lookbacks == [63, 126, 252]
    assert sh.momentum_weights is None
    assert sh.top_k == 1
    assert sh.rebalance_frequency == 21
    assert sh.min_trade_pct == 0.08

    rc = RiskConfig.load("leaps_smartrisk_allweather")
    assert rc.max_order_value_pct == 0.50
    assert rc.daily_max_value_pct_per_underlying == 50.0
    assert rc.daily_max_total_value_pct == 90.0

    # LiveStrategyExecutor 传 ["-S QQQ"] 时应自动追加 SHV + GLD/XLE/UUP
    exec_obj = LiveStrategyExecutor(
        strategy=strat,
        data_provider=MagicMock(),
        account_aggregator=MagicMock(),
        trading_pipeline=MagicMock(),
        symbols=["QQQ"],
    )
    for expected_sym in ("QQQ", "SHV", "GLD", "XLE", "UUP"):
        assert expected_sym in exec_obj._symbols

    # 飞书卡片应包含全天候稳健层与逐标的候选评分明细
    from datetime import datetime
    res = LiveExecutionResult(
        timestamp=datetime(2026, 12, 1, 23, 0, 0),
        signals_generated=0,
        signals_after_risk=0,
        orders_planned=0,
        market_snapshot=MarketSnapshot(date=date(2026, 12, 1), prices={"QQQ": 640.0}, vix=18.0),
        portfolio_state=SimpleNamespace(nlv=1_000_000.0, cash=100_000.0, margin_used=0.0, position_count=0, positions=[]),
        trace=ExecutionLog(),
        strategy_context={
            "decision_summary": "维持持仓；稳健层(25%): 目标 GLD:100%",
            "safe_haven_sweep": {
                "mode": "cross_asset",
                "budget_pct": 0.60,
                "bear_expanded": True,
                "weights": {"GLD": 1.0},
                "rebalance_due": True,
                "candidates": [
                    {"symbol": "GLD", "close": 434.2, "sma": 370.0, "above_sma": True, "mom_ret": 0.284, "vol": 0.16, "status": "selected", "weight": 1.0},
                    {"symbol": "XLE", "close": 57.1, "sma": 52.0, "above_sma": True, "mom_ret": 0.192, "vol": 0.21, "status": "qualified_not_top"},
                    {"symbol": "UUP", "close": 26.3, "sma": 27.1, "above_sma": False, "mom_ret": -0.031, "status": "below_sma"},
                ],
            },
        },
    )
    card = StrategyFormatter().format_strategy_result(res, "leaps_smartrisk_allweather", ["QQQ"], "paper", dry_run=True)
    card_text = "\n".join(str(el) for el in card["elements"])
    assert "全天候稳健层" in card_text
    assert "60%(熊市扩容)" in card_text
    assert "GLD:100%" in card_text
    assert "候选评分" in card_text
    assert "GLD $434.2>SMA(+28.4%✓)" in card_text
    assert "UUP $26.3≤SMA(-3.1%✗)" in card_text


def test_safe_haven_ibkr_2y_lookback_candidates_and_decision_summary():
    """实盘数据与日志增强验收：IBKR 2Y 回溯时长、逐标的候选评分（含非调仓日实盘可观测）与决策缘由拼接。"""
    from src.business.trading.live_executor import LiveStrategyExecutor
    from src.data.models.stock import KlineBar, KlineType
    from src.strategy.models import Instrument, InstrumentType, PortfolioState, PositionView

    dt = date(2026, 12, 1)
    strat = StrategyRegistry.create("leaps_smartrisk_allweather")

    seen_spans: list[tuple[str, int]] = []

    def _make_bars(sym: str, prices: list[float]) -> list[KlineBar]:
        start_d = dt - timedelta(days=len(prices))
        return [
            KlineBar(
                symbol=sym,
                timestamp=start_d + timedelta(days=i),
                ktype=KlineType.DAY,
                open=p,
                high=p * 1.01,
                low=p * 0.99,
                close=p,
                volume=1_000_000,
            )
            for i, p in enumerate(prices)
        ]

    # GLD 强势上涨，XLE 温和上涨，UUP 下跌破 SMA200（>= 253 bars 以覆盖 [63, 126, 252] 多周期动量）
    gld_prices = [100.0 + 0.25 * i for i in range(270)]
    xle_prices = [100.0 + 0.08 * i for i in range(270)]
    uup_prices = [100.0 - 0.05 * i for i in range(270)]
    bar_map = {
        "GLD": _make_bars("GLD", gld_prices),
        "XLE": _make_bars("XLE", xle_prices),
        "UUP": _make_bars("UUP", uup_prices),
    }

    dp = MagicMock()

    def _get_kline(sym, ktype, start_date, end_date):
        seen_spans.append((sym, (end_date - start_date).days))
        return bar_map.get(sym, [])

    dp.get_history_kline.side_effect = _get_kline

    market = MarketSnapshot(
        date=dt,
        prices={"QQQ": 640.0, "SHV": 110.0, "GLD": gld_prices[-1], "XLE": xle_prices[-1], "UUP": uup_prices[-1]},
        vix=17.0,
    )

    # 1) 验证回溯天数 > 365 天（536天 -> IBKR durationStr="2 Y"）且 3 标的候选评分准确
    weights, candidates = strat._evaluate_safe_haven_candidates(market, dp, ["GLD", "XLE", "UUP"])
    assert len(seen_spans) == 3
    for _, span_days in seen_spans:
        assert span_days >= 500  # 253 * 2 + 30 = 536 > 365 -> IBKR "2 Y"
    assert weights == {"GLD": 1.0}
    by_sym = {c["symbol"]: c for c in candidates}
    assert by_sym["GLD"]["status"] == "selected" and by_sym["GLD"]["above_sma"] is True
    assert by_sym["XLE"]["status"] == "qualified_not_top" and by_sym["XLE"]["above_sma"] is True
    assert by_sym["UUP"]["status"] == "below_sma" and by_sym["UUP"]["above_sma"] is False

    # 2) 非调仓日（冷却期内）：回测模式(_live_context_mode=False)不查 K 线，实盘模式(_live_context_mode=True)产出 candidates
    gld_pos = PositionView(
        position_id="p_gld",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="GLD"),
        quantity=500,
        entry_price=140.0,
        entry_date=date(2026, 11, 20),
        current_price=gld_prices[-1],
        underlying_price=gld_prices[-1],
        unrealized_pnl=5000.0,
    )
    portfolio = PortfolioState(date=dt, nlv=1_000_000.0, cash=100_000.0, margin_used=0.0, positions=[gld_pos])
    strat._sh_last_rebalance_date = date(2026, 11, 20)
    strat._last_signal_detail = {"target_pct": 2.5, "momentum_score": 6}
    strat.compute_exit_signals = MagicMock(return_value=[])
    strat.compute_entry_signals = MagicMock(return_value=[])

    dp.get_history_kline.reset_mock()
    strat._live_context_mode = False
    strat.generate_signals(market, portfolio, dp)
    assert dp.get_history_kline.call_count == 0

    strat._live_context_mode = True
    strat.generate_signals(market, portfolio, dp)
    assert dp.get_history_kline.call_count == 3
    sh_ctx = strat._last_signal_detail["safe_haven_sweep"]
    assert sh_ctx["rebalance_due"] is False
    assert sh_ctx["held"] == {"GLD": 500}
    assert len(sh_ctx["candidates"]) == 3
    assert sh_ctx["target_preview"] == {"GLD": 1.0}

    # 3) LiveStrategyExecutor._summarize_decision 应自动拼接稳健层状态
    summary_cool = LiveStrategyExecutor._summarize_decision(
        ctx={
            "target_pct": 2.5,
            "execution_guard": {
                "mode": "slow_add",
                "current_pct": 2.4,
                "target_pct": 2.5,
                "delta_pct": 0.1,
                "effective_threshold": 0.25,
                "threshold_triggered": False,
            },
            "safe_haven_sweep": sh_ctx,
        },
        signals_generated=0,
        final_signals=[],
        orders_planned=0,
        risk_filtered_reasons=[],
    )
    assert "维持持仓" in summary_cool
    assert "稳健层(25%): 持有 GLD×500" in summary_cool
    assert "月度冷却" in summary_cool

    summary_shv = LiveStrategyExecutor._summarize_decision(
        ctx={
            "target_pct": 0.0,
            "momentum_score": 1,
            "execution_guard": {"mode": "flat"},
            "safe_haven_sweep": {
                "mode": "cross_asset",
                "universe": ["GLD", "XLE", "UUP"],
                "budget_pct": 0.25,
                "weights": {},
                "rebalance_due": True,
                "orders": 0,
            },
        },
        signals_generated=0,
        final_signals=[],
        orders_planned=0,
        risk_filtered_reasons=[],
    )
    assert "空仓观望" in summary_shv
    assert "稳健层(25%): 3 资产均未达标，退回 SHV" in summary_shv

    # 4) 回归测试：账户同时持有 SGOV(排在前面且无 market 报价) 和 SHV 时，应正确识别 SHV 市值并发出稳健层买入 + SHV 卖出
    sgov_pos = PositionView(
        position_id="p_sgov",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="SGOV"),
        quantity=100,
        entry_price=100.0,
        entry_date=date(2026, 1, 2),
        current_price=100.0,
        underlying_price=100.0,
        unrealized_pnl=0.0,
    )
    shv_pos = PositionView(
        position_id="p_shv",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="SHV"),
        quantity=9000,
        entry_price=110.0,
        entry_date=date(2026, 1, 2),
        current_price=110.0,
        underlying_price=110.0,
        unrealized_pnl=0.0,
    )
    strat2 = StrategyRegistry.create("leaps_smartrisk_allweather")
    strat2._live_context_mode = True
    strat2._last_signal_detail = {"target_pct": 0.0, "momentum_score": 1}
    strat2.compute_exit_signals = MagicMock(return_value=[])
    strat2.compute_entry_signals = MagicMock(return_value=[])
    port_sgov_shv = PortfolioState(
        date=dt, nlv=1_050_000.0, cash=50_000.0, margin_used=0.0, positions=[sgov_pos, shv_pos]
    )
    sigs_multi_cash = strat2.generate_signals(market, port_sgov_shv, dp)
    sh_buys = [s for s in sigs_multi_cash if s.instrument.symbol == "GLD" and s.target_quantity > 0]
    shv_sells = [s for s in sigs_multi_cash if s.instrument.symbol == "SHV" and s.target_quantity < 0]
    assert len(sh_buys) == 1
    assert sh_buys[0].instrument.lot_size == 1
    assert len(shv_sells) == 1
    # QQQ target_pct == 0.0 -> 熊市温和扩容至 40% NLV
    assert abs(strat2._last_signal_detail["safe_haven_sweep"]["deployable_idle_pct"] - 0.40) < 0.01
    assert strat2._last_signal_detail["safe_haven_sweep"]["bear_expanded"] is True


def test_round09_multi_horizon_momentum_and_stateless_chandelier_exit():
    """Round 09 验收：多周期等权动量 [63,126,252]、无状态 Chandelier ATR 吊灯止损免冷却与 Gate3 ±15% 扰动。"""
    from src.data.models.stock import KlineBar, KlineType
    from src.rsi.gatekeeper import _perturb_strategy_kwargs
    from src.strategy.models import Instrument, InstrumentType, PortfolioState, PositionView

    dt = date(2026, 12, 1)

    def _make_bars(sym: str, prices: list[float], spread: float = 0.005) -> list[KlineBar]:
        start_d = dt - timedelta(days=len(prices))
        return [
            KlineBar(
                symbol=sym,
                timestamp=start_d + timedelta(days=i),
                ktype=KlineType.DAY,
                open=p,
                high=p * (1.0 + spread),
                low=p * (1.0 - spread),
                close=p,
                volume=1_000_000,
            )
            for i, p in enumerate(prices)
        ]

    # 1) 多周期动量 [63, 126, 252] 选出趋势更稳健的资产（需要 >= 253 bars）
    gld_up = [100.0 + 0.30 * i for i in range(270)]
    xle_flat = [100.0 + 0.05 * i for i in range(270)]
    uup_down = [100.0 - 0.02 * i for i in range(270)]
    dp = MagicMock()
    dp.get_history_kline.side_effect = lambda sym, ktype, s, e: {
        "GLD": _make_bars("GLD", gld_up),
        "XLE": _make_bars("XLE", xle_flat),
        "UUP": _make_bars("UUP", uup_down),
    }.get(sym, [])

    strat = StrategyRegistry.create(
        "leaps_smartrisk_real_rate",
        safe_haven_sweep={
            "enabled": True,
            "mode": "cross_asset",
            "universe": ["GLD", "XLE", "UUP"],
            "dedicated_budget_pct": 0.25,
            "momentum_lookbacks": [63, 126, 252],
            "trend_sma_period": 200,
            "top_k": 1,
            "rebalance_frequency": 21,
            "min_trade_pct": 0.08,
            "chandelier_atr_mult": 3.0,
            "chandelier_high_lookback": 63,
            "chandelier_atr_period": 20,
        },
    )
    market = MarketSnapshot(
        date=dt,
        prices={"QQQ": 640.0, "SHV": 110.0, "GLD": gld_up[-1], "XLE": xle_flat[-1], "UUP": uup_down[-1]},
        vix=18.0,
    )
    weights, cands = strat._evaluate_safe_haven_candidates(market, dp, ["GLD", "XLE", "UUP"])
    assert weights == {"GLD": 1.0}
    assert {c["symbol"]: c["status"] for c in cands}["GLD"] == "selected"

    # 2) 无状态吊灯止损：持仓 GLD 刚买入 3 天（仍在 21 天冷却期内），但突发回撤超过 3×ATR(20) -> 绕过冷却立即清仓并切换
    gld_drop = [100.0 + 0.30 * i for i in range(260)] + [178.0] * 9 + [160.0]  # 近高 178 -> 160，远超 3×ATR
    dp_drop = MagicMock()
    dp_drop.get_history_kline.side_effect = lambda sym, ktype, s, e: {
        "GLD": _make_bars("GLD", gld_drop, spread=0.005),
        "XLE": _make_bars("XLE", xle_flat),
        "UUP": _make_bars("UUP", uup_down),
    }.get(sym, [])
    assert strat._is_chandelier_stopped("GLD", market, dp_drop) is True
    assert strat._is_chandelier_stopped("XLE", market, dp_drop) is False

    gld_pos = PositionView(
        position_id="p_gld",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="GLD", lot_size=1),
        quantity=1500,
        entry_price=175.0,
        entry_date=date(2026, 11, 25),
        current_price=160.0,
        underlying_price=160.0,
        unrealized_pnl=-22500.0,
    )
    portfolio = PortfolioState(date=dt, nlv=1_000_000.0, cash=200_000.0, margin_used=0.0, positions=[gld_pos])
    market_drop = MarketSnapshot(
        date=dt,
        prices={"QQQ": 640.0, "SHV": 110.0, "GLD": 160.0, "XLE": xle_flat[-1], "UUP": uup_down[-1]},
        vix=18.0,
    )
    strat._sh_last_rebalance_date = date(2026, 11, 25)  # 仅过 4 交易日 < 21 冷却
    strat._last_signal_detail = {"target_pct": 0.0, "momentum_score": 1}
    strat.compute_exit_signals = MagicMock(return_value=[])
    strat.compute_entry_signals = MagicMock(return_value=[])

    sigs = strat.generate_signals(market_drop, portfolio, dp_drop)
    gld_exits = [s for s in sigs if s.instrument.symbol == "GLD" and s.target_quantity < 0]
    xle_entries = [s for s in sigs if s.instrument.symbol == "XLE" and s.target_quantity > 0]
    assert len(gld_exits) == 1 and gld_exits[0].target_quantity == -1500
    assert len(xle_entries) == 1 and xle_entries[0].instrument.lot_size == 1

    # 3) Gate 3 ±15% 高原扰动同时覆盖 momentum_lookbacks、chandelier_atr_mult 与 bear_budget_pct
    p_tight = _perturb_strategy_kwargs(
        {
            "safe_haven_sweep": {
                "enabled": True,
                "momentum_lookbacks": [63, 126, 252],
                "chandelier_atr_mult": 3.0,
                "bear_budget_pct": 0.50,
            }
        },
        0.85,
    )["safe_haven_sweep"]
    assert p_tight["momentum_lookbacks"] == [54, 107, 214]
    assert p_tight["chandelier_atr_mult"] == 2.55
    assert p_tight["bear_budget_pct"] == 0.425

    # 4) Round 10 熊市预算动态扩容：QQQ target=0 时预算从 25% 扩至 50%，QQQ target=2.0 时保持 25%
    strat_bear = StrategyRegistry.create(
        "leaps_smartrisk_real_rate",
        safe_haven_sweep={
            "enabled": True,
            "mode": "cross_asset",
            "universe": ["GLD", "XLE", "UUP"],
            "dedicated_budget_pct": 0.25,
            "bear_budget_pct": 0.50,
            "bear_budget_qqq_threshold": 0.0,
            "momentum_lookbacks": [63, 126, 252],
            "trend_sma_period": 200,
            "top_k": 1,
            "rebalance_frequency": 21,
            "min_trade_pct": 0.08,
        },
    )
    strat_bear._live_context_mode = True
    strat_bear.compute_exit_signals = MagicMock(return_value=[])
    strat_bear.compute_entry_signals = MagicMock(return_value=[])
    shv_pos = PositionView(
        position_id="p_shv_bear",
        instrument=Instrument(type=InstrumentType.STOCK, underlying="SHV", lot_size=1),
        quantity=8000,
        entry_price=110.0,
        entry_date=date(2026, 1, 2),
        current_price=110.0,
        underlying_price=110.0,
        unrealized_pnl=0.0,
    )
    port_cash_rich = PortfolioState(date=dt, nlv=1_000_000.0, cash=120_000.0, margin_used=0.0, positions=[shv_pos])

    # Case A: QQQ 牛市 (target=2.0) -> 仅分配 25% 预算
    strat_bear._last_signal_detail = {"target_pct": 2.0, "momentum_score": 6}
    strat_bear.generate_signals(market, port_cash_rich, dp)
    assert abs(strat_bear._last_signal_detail["safe_haven_sweep"]["deployable_idle_pct"] - 0.25) < 0.01

    # Case B: QQQ 熊市空仓 (target=0.0) 且到月度调仓日 -> 自动扩容至 50% 预算
    strat_bear._sh_last_rebalance_day = 0
    strat_bear._sh_last_rebalance_date = None
    strat_bear._last_signal_detail = {"target_pct": 0.0, "momentum_score": 0}
    strat_bear.generate_signals(market, port_cash_rich, dp)
    assert abs(strat_bear._last_signal_detail["safe_haven_sweep"]["deployable_idle_pct"] - 0.50) < 0.01
