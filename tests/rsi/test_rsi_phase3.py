"""Phase 3 单元测试：体检仪、保险柜隔离锁、四道防作弊监考官与实验台账错题本。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.rsi.evaluator import DiagnosticEvaluator, LockboxViolationError
from src.rsi.gatekeeper import AntiOverfitGatekeeper, GatekeeperConfig
from src.rsi.memory import ExperimentMemory
from src.rsi.models import (
    DiagnosticReport,
    GateReport,
    HypothesisSpec,
    LOCKBOX_START_DATE,
    WalkForwardFoldMetrics,
)


def _make_healthy_diag(candidate_id: str = "exp_good", symbol: str = "QQQ") -> DiagnosticReport:
    folds = [
        WalkForwardFoldMetrics(
            year=yr,
            trading_days=250,
            candidate_return=0.35 if yr != 2022 else -0.10,
            baseline_return=0.33 if yr != 2022 else -0.15,
            candidate_max_dd=0.14,
            baseline_max_dd=0.16,
            candidate_sharpe=1.85,
            baseline_sharpe=1.78,
            beat_or_match=True,
        )
        for yr in range(2017, 2025)
    ]
    return DiagnosticReport(
        candidate_id=candidate_id,
        symbol=symbol,
        start_date=date(2016, 6, 1),
        end_date=date(2024, 12, 31),
        cagr=0.62,
        total_return=60.0,
        max_drawdown=0.23,
        sharpe=1.92,
        calmar=2.70,
        total_trades=155,
        final_nlv=62_000_000.0,
        baseline_cagr=0.61,
        baseline_max_drawdown=0.25,
        baseline_sharpe=1.83,
        baseline_calmar=2.42,
        baseline_trades=161,
        cagr_delta=0.01,
        max_dd_delta=-0.02,
        sharpe_delta=0.09,
        calmar_delta=0.28,
        trades_delta=-6,
        bull_upside_retention=0.96,
        yearly_folds=folds,
        half1_sharpe=1.95,
        half2_sharpe=1.88,
    )


def test_lockbox_hard_isolation_blocks_evolution_mode():
    """核心红线：常规研发模式下触碰 2025-01-01 及以后日期必须直接抛 LockboxViolationError。"""
    evaluator = DiagnosticEvaluator(data_dir="data/backtest")
    spec = HypothesisSpec(
        candidate_id="exp_peek",
        title="Attempt to peek lockbox",
        hypothesis="test",
        expected_effect="improve_sharpe",
        strategy_kwargs={"liquidity": {"enabled": True}},
    )
    with pytest.raises(LockboxViolationError):
        evaluator.evaluate(
            spec,
            symbol="QQQ",
            start_date=date(2016, 6, 1),
            end_date=LOCKBOX_START_DATE,
            allow_lockbox=False,
        )


def test_gate1_rejects_magic_numbers_and_sign_mismatch():
    """Gate 1 必须精准拦截魔数参数（如 lookback_days=37）以及与假设方向相反的假策略。"""
    mock_eval = MagicMock(spec=DiagnosticEvaluator)
    gk = AntiOverfitGatekeeper(evaluator=mock_eval)

    # 1. 凑魔数参数：lookback_days=37 & high_pct=0.837
    magic_spec = HypothesisSpec(
        candidate_id="exp_magic",
        title="Magic numbers",
        hypothesis="Fit magic numbers",
        expected_effect="improve_sharpe",
        strategy_kwargs={
            "liquidity": {"enabled": True, "lookback_days": 37},
            "valuation": {"enabled": True, "high_pct": 0.837},
        },
    )
    c1_magic = gk.check_gate1_static_and_sign(magic_spec, _make_healthy_diag("exp_magic"))
    assert not c1_magic.passed
    assert "lookback_days=37" in c1_magic.reason
    assert "high_pct=0.837" in c1_magic.reason

    # 2. 预期 improve_sharpe 但实测 Sharpe 反而下降（言行不一致）
    clean_spec = HypothesisSpec(
        candidate_id="exp_wrong_sign",
        title="Wrong direction",
        hypothesis="Expect higher Sharpe",
        expected_effect="improve_sharpe",
        strategy_kwargs={"liquidity": {"enabled": True, "lookback_days": 60}},
    )
    worse_diag = _make_healthy_diag("exp_wrong_sign")
    worse_diag.sharpe_delta = -0.12
    c1_sign = gk.check_gate1_static_and_sign(clean_spec, worse_diag)
    assert not c1_sign.passed
    assert "言行不一致" in c1_sign.reason

    # 3. 牛市跟涨率过低（严重踏空）
    timid_diag = _make_healthy_diag("exp_timid")
    timid_diag.bull_upside_retention = 0.65
    c1_timid = gk.check_gate1_static_and_sign(clean_spec, timid_diag)
    assert not c1_timid.passed
    assert "踏空" in c1_timid.reason


def test_gate2_walk_forward_rejects_severe_half2_decay():
    mock_eval = MagicMock(spec=DiagnosticEvaluator)
    gk = AntiOverfitGatekeeper(evaluator=mock_eval)

    good_diag = _make_healthy_diag("exp_wf_good")
    assert gk.check_gate2_walk_forward(good_diag).passed

    overfit_diag = _make_healthy_diag("exp_wf_bad")
    overfit_diag.half1_sharpe = 2.50
    overfit_diag.half2_sharpe = 0.40  # 后半段暴跌
    for f in overfit_diag.yearly_folds[4:]:
        f.beat_or_match = False
    c2_bad = gk.check_gate2_walk_forward(overfit_diag)
    assert not c2_bad.passed


def test_gate3_and_gate4_lockbox_one_shot_audit(tmp_path: Path):
    """验证 Gate 3 扰动+跨标的、Gate 4 一次性保险柜开启及防二次偷看拦截。"""
    memory = ExperimentMemory(base_dir=tmp_path)
    memory.ensure_playbook_seeded()
    assert "leaps_vixterm" in memory.read_playbook()

    mock_eval = MagicMock(spec=DiagnosticEvaluator)
    primary_diag = _make_healthy_diag("exp_winner", "QQQ")
    spy_diag = _make_healthy_diag("exp_winner", "SPY")
    lb_diag = _make_healthy_diag("exp_winner", "QQQ")
    lb_diag.is_lockbox = True
    lb_diag.start_date = LOCKBOX_START_DATE
    lb_diag.end_date = date(2026, 11, 27)

    def _eval_side_effect(spec, symbol="QQQ", allow_lockbox=False, **kwargs):
        if allow_lockbox:
            return lb_diag
        if symbol == "SPY":
            return spy_diag
        return primary_diag

    mock_eval.evaluate.side_effect = _eval_side_effect

    spec = HypothesisSpec(
        candidate_id="exp_winner",
        title="Dual Liquidity Tightening",
        hypothesis="Cap leverage on dual rate tightening",
        expected_effect="improve_calmar",
        strategy_kwargs={"liquidity": {"enabled": True, "lookback_days": 60, "mild_cap": 2.0, "severe_cap": 1.5}},
    )

    gk = AntiOverfitGatekeeper(evaluator=mock_eval, memory=memory)
    report = gk.screen_candidate(spec, primary_diag)
    assert report.passed_all
    assert report.eligible_for_lockbox

    # 记录实验并验证 DuckDB 台账
    memory.record_experiment(spec, primary_diag, report)
    assert memory.get_trial_count() == 1
    saved = memory.get_experiment("exp_winner")
    assert saved is not None and saved["status"] == "GATE_PASSED"

    # 第 1 次开启保险柜：允许并写入审计记录
    lb_report = gk.verify_lockbox(spec, report, lockbox_end_date=date(2026, 11, 27))
    assert lb_report.passed_all
    assert memory.get_lockbox_open_count("exp_winner") == 1

    # 第 2 次尝试对同一候选再开保险柜：必须严格拦截！
    with pytest.raises(PermissionError, match="严禁对同一候选反复刷保险柜密卷"):
        gk.verify_lockbox(spec, report, lockbox_end_date=date(2026, 11, 27))

    # 验证错题本追加
    memory.append_playbook_lesson("Round 1 总结", "- 双利率紧缩通过了全套门禁。")
    assert "Round 1 总结" in memory.read_playbook()
