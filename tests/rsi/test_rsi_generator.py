"""Task 3.4 单元测试：HypothesisGenerator（双模式大脑）、PlaybookCurator（错题本蒸馏）与 EvolutionOrchestrator。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

from src.rsi import (
    AntiOverfitGatekeeper,
    DiagnosticEvaluator,
    DiagnosticGuidedBrainAdapter,
    DiagnosticReport,
    EvolutionOrchestrator,
    ExperimentMemory,
    HypothesisGenerator,
    HypothesisSpec,
    PlaybookCurator,
    WalkForwardFoldMetrics,
)


def _mock_diag(candidate_id: str, sharpe: float = 1.92, calmar: float = 2.60, fail_sign: bool = False) -> DiagnosticReport:
    folds = [
        WalkForwardFoldMetrics(
            year=yr,
            trading_days=250,
            candidate_return=0.35 if yr != 2022 else -0.10,
            baseline_return=0.32 if yr != 2022 else -0.15,
            candidate_max_dd=0.14,
            baseline_max_dd=0.16,
            candidate_sharpe=sharpe,
            baseline_sharpe=1.83,
            beat_or_match=True,
        )
        for yr in range(2017, 2025)
    ]
    return DiagnosticReport(
        candidate_id=candidate_id,
        symbol="QQQ",
        start_date=date(2016, 6, 1),
        end_date=date(2024, 12, 31),
        cagr=0.63,
        total_return=62.0,
        max_drawdown=0.24,
        sharpe=sharpe,
        calmar=calmar,
        total_trades=156,
        final_nlv=64_000_000.0,
        baseline_cagr=0.61,
        baseline_max_drawdown=0.25,
        baseline_sharpe=1.83,
        baseline_calmar=2.42,
        baseline_trades=161,
        cagr_delta=0.02,
        max_dd_delta=-0.01 if not fail_sign else 0.02,
        sharpe_delta=(sharpe - 1.83) if not fail_sign else -0.10,
        calmar_delta=(calmar - 2.42) if not fail_sign else -0.20,
        trades_delta=-5,
        bull_upside_retention=0.98,
        worst_macro_regimes=[
            {
                "regime": "TIGHTENING_HIGH_COMPRESSED",
                "trading_days": 42,
                "avg_daily_pnl": -130388.0,
                "win_rate": 0.381,
            }
        ],
        yearly_folds=folds,
        half1_sharpe=2.10,
        half2_sharpe=1.75,
        human_summary="模拟体检摘要",
    )


def test_generator_prioritizes_pain_regime_and_deduplicates(tmp_path: Path):
    mem = ExperimentMemory(base_dir=tmp_path)
    gen = HypothesisGenerator(memory=mem, adapter=DiagnosticGuidedBrainAdapter())

    ref_diag = _mock_diag("baseline")
    round1 = gen.propose(round_num=1, reference_diag=ref_diag, max_candidates=2)
    assert len(round1) == 2
    # 针对 TIGHTENING_HIGH_COMPRESSED 痛点，应该优先提出含紧缩+ERP 共振的候选
    assert any("erp" in s.strategy_kwargs and "liquidity" in s.strategy_kwargs for s in round1)

    # 记录第 1 轮已试验后，第 2 轮不得重复提出相同参数组合
    for s in round1:
        mem.record_experiment(s, _mock_diag(s.candidate_id))
    round2 = gen.propose(round_num=2, reference_diag=ref_diag, max_candidates=2)
    r1_ids = {s.title for s in round1}
    r2_ids = {s.title for s in round2}
    assert r1_ids.isdisjoint(r2_ids)


def test_generator_builds_agent_prompt_and_parses_json(tmp_path: Path):
    mem = ExperimentMemory(base_dir=tmp_path)
    gen = HypothesisGenerator(memory=mem)
    ctx = gen.build_proposal_context(round_num=1, reference_diag=_mock_diag("base"))
    prompt = gen.build_proposal_prompt(ctx, max_candidates=2)
    assert "白名单" in prompt
    assert "leaps_vixterm" in prompt

    parsed = gen.parse_candidates(
        [
            {
                "candidate_id": "agent_01",
                "title": "Agent 提案",
                "hypothesis": "测试",
                "expected_effect": "improve_sharpe",
                "strategy_kwargs": {"valuation": {"enabled": True, "high_pct": 0.90, "high_cap": 2.0}},
            }
        ],
        round_num=3,
    )
    assert len(parsed) == 1
    assert parsed[0].round_num == 3
    assert parsed[0].candidate_id == "agent_01"


def test_orchestrator_end_to_end_round_updates_memory_and_playbook(tmp_path: Path):
    mem = ExperimentMemory(base_dir=tmp_path)
    mock_eval = MagicMock(spec=DiagnosticEvaluator)

    def _eval_side(spec: HypothesisSpec, symbol="QQQ", **kwargs):
        # 让第 1 个候选通过，第 2 个候选触发言行不一致淘汰
        if "val_pe90" in spec.candidate_id or "bad" in spec.candidate_id:
            return _mock_diag(spec.candidate_id, sharpe=1.70, calmar=2.10, fail_sign=True)
        return _mock_diag(spec.candidate_id, sharpe=1.95, calmar=2.65, fail_sign=False)

    mock_eval.evaluate.side_effect = _eval_side

    gk = AntiOverfitGatekeeper(evaluator=mock_eval, memory=mem)
    gen = HypothesisGenerator(memory=mem, adapter=DiagnosticGuidedBrainAdapter())
    curator = PlaybookCurator(memory=mem)
    orch = EvolutionOrchestrator(
        evaluator=mock_eval,
        gatekeeper=gk,
        memory=mem,
        generator=gen,
        curator=curator,
    )

    custom_specs = [
        HypothesisSpec(
            candidate_id="r01_good_liq",
            title="双利率刹车",
            hypothesis="提升卡玛",
            expected_effect="improve_calmar",
            strategy_kwargs={"liquidity": {"enabled": True, "lookback_days": 60, "mild_cap": 2.0, "severe_cap": 1.5}},
            round_num=1,
        ),
        HypothesisSpec(
            candidate_id="r01_bad_val",
            title="失效估值测试",
            hypothesis="预期提升夏普但实测下降",
            expected_effect="improve_sharpe",
            strategy_kwargs={"valuation": {"enabled": True, "high_pct": 0.90, "high_cap": 2.0}},
            round_num=1,
        ),
    ]

    summary = orch.run_round(round_num=1, candidates=custom_specs)
    assert summary.candidates_evaluated == 2
    assert summary.passed_ids == ["r01_good_liq"]
    assert summary.failed_ids == ["r01_bad_val"]
    assert mem.get_trial_count() == 2
    assert mem.get_lockbox_open_count() == 0  # 严守研发轮次不碰保险柜

    playbook_text = mem.read_playbook()
    assert "Round 01 反思总结" in playbook_text
    assert "r01_good_liq" in playbook_text
    assert "r01_bad_val" in playbook_text


def test_resolve_default_brain_adapter_supports_gemini_api_key(tmp_path: Path, monkeypatch):
    from src.rsi.generator import (
        DEFAULT_GEMINI_MODEL,
        DEFAULT_GEMINI_THINKING_LEVEL,
        DiagnosticGuidedBrainAdapter,
        GEMINI_INTERACTIONS_URL,
        GeminiInteractionsBrainAdapter,
        resolve_default_brain_adapter,
    )

    # 隔离项目根目录 .env，避免用户本机自定义 GEMINI_MODEL/KEY 影响单元测试
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RSI_LLM_API_KEY", raising=False)
    monkeypatch.delenv("RSI_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("RSI_LLM_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_THINKING_LEVEL", raising=False)
    monkeypatch.setenv("RSI_BRAIN_MODE", "auto")

    # 占位符不应触发联网，应安全回退离线启发式大脑
    monkeypatch.setenv("GEMINI_API_KEY", "your-gemini-api-key")
    assert isinstance(resolve_default_brain_adapter(), DiagnosticGuidedBrainAdapter)

    # 真实 Key 自动切换到 Google 官方 Interactions API (/v1beta/interactions)
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeTestKey123456")
    monkeypatch.delenv("GEMINI_BASE_URL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    adp = resolve_default_brain_adapter()
    assert isinstance(adp, GeminiInteractionsBrainAdapter)
    assert adp._endpoint == GEMINI_INTERACTIONS_URL
    assert adp._model == DEFAULT_GEMINI_MODEL
    assert adp._thinking_level == DEFAULT_GEMINI_THINKING_LEVEL

    # 验证 SSE 流式解析严格过滤 thought/signature/心跳，只保留 delta.type == "text"
    class _FakeSSEResp:
        headers = {"Content-Type": "text/event-stream"}

        def __iter__(self):
            return iter([
                b": keep-alive\n",
                b"event: step.start\n",
                b'data: {"index":0,"step":{"type":"thought"},"event_type":"step.start"}\n',
                b"event: step.delta\n",
                b'data: {"index":0,"delta":{"signature":"SECRET_THOUGHT"},"event_type":"step.delta"}\n',
                b"event: step.delta\n",
                b'data: {"index":1,"delta":{"type":"text","text":"{\\"candidates\\": "},"event_type":"step.delta"}\n',
                b"event: step.delta\n",
                b'data: {"index":1,"delta":{"type":"text","text":"[1, 2]}"},"event_type":"step.delta"}\n',
                b"event: done\n",
                b"data: [DONE]\n",
            ])

    parsed_text = GeminiInteractionsBrainAdapter._read_interactions_stream(_FakeSSEResp())
    assert parsed_text == '{"candidates": [1, 2]}'

    # RSI_BRAIN_MODE=heuristic 可随时强制切回离线模式
    monkeypatch.setenv("RSI_BRAIN_MODE", "heuristic")
    assert isinstance(resolve_default_brain_adapter(), DiagnosticGuidedBrainAdapter)


def test_parse_candidates_and_registry_sanitize_llm_execution_guard_aliases(tmp_path: Path):
    """回归测试：提示词白名单显式暴露精确字段名，且解析/实例化层自动映射常见 LLM 别名并过滤未知键。"""
    from src.strategy.registry import StrategyRegistry

    schema = HypothesisGenerator.allowed_grid_schema()
    assert "fast_derisk_bypass_cooldown" in schema["block_fields"]["execution_guard"]
    assert "rebalance_up_threshold" in schema["block_fields"]["execution_guard"]
    assert "rebalance_down_threshold" in schema["block_fields"]["execution_guard"]

    specs = HypothesisGenerator.parse_candidates(
        [
            {
                "candidate_id": "r04_alias_test",
                "title": "别名清洗测试",
                "hypothesis": "验证 execution_guard 别名字段不会导致回测崩溃",
                "expected_effect": "improve_sharpe",
                "strategy_kwargs": {
                    "execution_guard": {
                        "enabled": True,
                        "bypass_cooldown_on_derisk": True,
                        "add_rebalance_threshold": 0.35,
                        "derisk_rebalance_threshold": 0.25,
                        "add_cooldown_days": 10,
                        "unknown_hallucinated_flag": 999,
                    }
                },
            }
        ],
        round_num=4,
    )
    eg = specs[0].strategy_kwargs["execution_guard"]
    assert eg == {
        "enabled": True,
        "fast_derisk_bypass_cooldown": True,
        "rebalance_up_threshold": 0.35,
        "rebalance_down_threshold": 0.25,
        "add_cooldown_days": 10,
    }
    strat = StrategyRegistry.create("leaps_macro_smartrisk", **specs[0].strategy_kwargs)
    assert strat._execution_guard.fast_derisk_bypass_cooldown is True
    assert strat._execution_guard.rebalance_up_threshold == 0.35
    assert strat._execution_guard.add_cooldown_days == 10
