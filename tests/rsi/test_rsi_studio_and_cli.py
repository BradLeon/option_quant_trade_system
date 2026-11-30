"""Phase 4 可视化驾驶舱、本机 Studio 交互服务与 CLI 单元测试。"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from src.rsi import (
    DiagnosticReport,
    ExperimentMemory,
    GateCheck,
    GateReport,
    HypothesisSpec,
    PeriodSliceMetrics,
    WalkForwardFoldMetrics,
    render_cockpit_html,
    write_cockpit_html,
)
from src.rsi.cli import main as cli_main
from src.rsi.studio import StudioService


def test_cockpit_html_self_contained_with_all_five_panels(tmp_path: Path):
    mem = ExperimentMemory(base_dir=tmp_path)
    mem.ensure_playbook_seeded()

    spec = HypothesisSpec(
        candidate_id="r01_liq_dual",
        title="双利率紧缩刹车",
        hypothesis="在政策利率与长债齐升时温和降杠杆",
        expected_effect="improve_calmar",
        strategy_kwargs={"liquidity": {"enabled": True, "lookback_days": 60, "mild_cap": 2.0, "severe_cap": 1.5}},
        round_num=1,
        referenced_lessons=["教训 #001（来自早期 leaps_vixterm）", "体检最大痛点: TIGHTENING_HIGH_COMPRESSED"],
    )
    mem.save_proposals([spec], proposal_status="PENDING")

    diag = DiagnosticReport(
        candidate_id="r01_liq_dual",
        symbol="QQQ",
        start_date=date(2016, 6, 1),
        end_date=date(2024, 12, 31),
        cagr=0.627,
        max_drawdown=0.252,
        sharpe=1.88,
        calmar=2.49,
        total_trades=158,
        baseline_cagr=0.611,
        baseline_max_drawdown=0.252,
        baseline_sharpe=1.83,
        baseline_calmar=2.42,
        cagr_delta=0.016,
        max_dd_delta=0.0,
        sharpe_delta=0.05,
        calmar_delta=0.07,
        bull_upside_retention=1.063,
        crisis_slices=[
            PeriodSliceMetrics(
                slice_name="2022_rate_hike_bear",
                label_zh="2022 暴力加息杀估值慢熊",
                category="crisis",
                start_date=date(2022, 1, 3),
                end_date=date(2022, 10, 14),
                trading_days=198,
                period_return=-0.20,
                max_drawdown=0.206,
                sharpe=-1.1,
                baseline_return=-0.203,
                baseline_max_drawdown=0.206,
            )
        ],
        yearly_folds=[
            WalkForwardFoldMetrics(2022, 250, -0.15, -0.18, 0.20, 0.22, -0.5, -0.7, True),
            WalkForwardFoldMetrics(2023, 250, 0.85, 0.80, 0.12, 0.12, 2.5, 2.4, True),
        ],
        macro_regime_summary={
            "TIGHTENING_HIGH_COMPRESSED": {
                "trading_days": 42,
                "total_pnl": -5476296.0,
                "avg_daily_pnl": -130388.0,
                "win_rate": 0.381,
                "sharpe": -1.4,
            }
        },
        human_summary="测试体检总结",
    )
    gate = GateReport(
        candidate_id="r01_liq_dual",
        passed_all=True,
        eligible_for_lockbox=True,
        checks=[
            GateCheck("gate1_static_and_sign", True, "通过"),
            GateCheck("gate2_walk_forward", True, "通过", {"overfitting_score": 0.14}),
            GateCheck(
                "gate3_plateau_and_cross_symbol",
                True,
                "通过",
                {
                    "perturb_minus": {"sharpe": 1.88, "calmar": 2.47},
                    "perturb_plus": {"sharpe": 1.87, "calmar": 2.49},
                    "cross_symbol": "SPY",
                    "cross_sharpe": 2.23,
                    "cross_sharpe_delta": 0.04,
                    "cross_calmar": 1.97,
                    "cross_calmar_delta": 0.02,
                },
            ),
        ],
    )
    mem.record_experiment(spec, diag, gate)
    mem.record_promotion_decision("r01_liq_dual", "SHADOW_APPROVED", "先挂影子盘观察1个月")

    out_file = write_cockpit_html(mem, live_mode=False)
    html = out_file.read_text(encoding="utf-8")

    # 100% 本地自包含，无外部 CDN 脚本依赖
    assert "http://" not in html and "https://" not in html
    # 包含用户要求的全部 5 大交互面板及数据
    for token in (
        "tab-proposals",
        "tab-diagnostics",
        "tab-gatekeeper",
        "tab-playbook",
        "tab-lockbox",
        "toggleLockboxCard",
        "setAllLockboxExpanded",
        "r01_liq_dual",
        "TIGHTENING_HIGH_COMPRESSED",
        "SHADOW_APPROVED",
        "leaps_vixterm",
    ):
        assert token in html

    live_html = render_cockpit_html(mem.export_cockpit_state(), live_mode=True)
    assert "const LIVE_MODE = true;" in live_html


def test_studio_service_interactive_proposals_playbook_and_decisions(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("RSI_BRAIN_MODE", "heuristic")
    svc = StudioService(rsi_dir=tmp_path, data_dir="data/backtest")
    proposed = svc.propose_new_round(max_candidates=3)
    assert len(proposed) == 3
    assert all(p["referenced_lessons"] for p in proposed)

    custom = svc.add_custom_proposal(
        {
            "candidate_id": "human_01",
            "title": "人工提案测试",
            "hypothesis": "测试人工介入",
            "expected_effect": "improve_sharpe",
            "strategy_kwargs": {"valuation": {"enabled": True, "high_pct": 0.90, "high_cap": 2.0}},
        }
    )
    assert custom["candidate_id"] == "human_01"

    svc.skip_proposals([proposed[0]["candidate_id"]])
    skipped = [p for p in svc.get_state()["proposals"] if p["proposal_status"] == "SKIPPED"]
    assert len(skipped) == 1

    svc.add_playbook_lesson("人工直觉 #01", "高利率 AI 牛市避免过早封顶。")
    assert "人工直觉 #01" in svc.get_state()["playbook_markdown"]

    did = svc.record_promotion_decision("human_01", "DEFERRED", "继续观察")
    assert did == 1
    assert (tmp_path / "rsi_studio.html").exists()


def test_cli_propose_playbook_and_render(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("RSI_BRAIN_MODE", "heuristic")
    cli_main(["--rsi-dir", str(tmp_path), "propose", "--count", "2"])
    cli_main(["--rsi-dir", str(tmp_path), "playbook-add", "--title", "CLI 测试经验", "--body", "验证写入"])
    cli_main(["--rsi-dir", str(tmp_path), "status"])
    out = tmp_path / "custom_report.html"
    cli_main(["--rsi-dir", str(tmp_path), "render-html", "--output", str(out)])
    assert out.exists()
    content = out.read_text(encoding="utf-8")
    assert "CLI 测试经验" in content


def test_real_market_swing_attribution_2016_to_2026_and_unverified_fallback():
    from src.backtest.data.xueqiu_attribution_downloader import (
        build_swing_market_attribution,
        get_all_verified_milestones,
    )

    # 1. 2025-01 ~ 2025-04 下跌：应归因为 DeepSeek Shock + 关税冲击，而非 PE/TNX 倒推
    r_25 = build_swing_market_attribution("QQQ", "2025-01-02", "2025-04-08", "down", [])
    assert "DeepSeek" in r_25["summary_zh"]
    assert "关税" in r_25["summary_zh"]
    assert r_25["source"] == "verified_history"

    # 2. 2026-06 ~ 2026-07 下跌：美伊冲突拉升油价
    r_2607 = build_swing_market_attribution("QQQ", "2026-06-02", "2026-07-29", "down", [])
    assert "美伊" in r_2607["summary_zh"] and "油" in r_2607["summary_zh"]

    # 3. 2026-10 ~ 2026-11 下跌：中期选举数据中心放缓 + 黄仁勋风波 + BIS 芯片出口新规
    r_2611 = build_swing_market_attribution("QQQ", "2026-10-06", "2026-11-20", "down", [])
    assert "中期选举" in r_2611["summary_zh"]
    assert "黄仁勋" in r_2611["summary_zh"]
    assert "BIS" in r_2611["summary_zh"]

    # 4. 2024-06 之前（雪球无数据）的经典历史波段：2022 杰克逊霍尔 + 2018Q4 缩表贸易战
    r_22 = build_swing_market_attribution("QQQ", "2022-08-15", "2022-11-03", "down", [])
    assert "杰克逊霍尔" in r_22["summary_zh"]
    r_18 = build_swing_market_attribution("QQQ", "2018-08-29", "2018-12-24", "down", [])
    assert "缩表" in r_18["summary_zh"] and "贸易" in r_18["summary_zh"]

    # 5. 未收录的未来区间必须诚实标注 unverified，绝不编造新闻
    r_future = build_swing_market_attribution("QQQ", "2030-01-01", "2030-06-01", "down", [])
    assert r_future["source"] == "unverified"
    assert "暂无已核验" in r_future["headline_zh"]

    # 6. 里程碑库不含外链 URL，确保离线 HTML 零外链约束
    ms = get_all_verified_milestones("QQQ")
    assert len(ms) >= 25
    assert all("http://" not in m["reason"] and "https://" not in m["reason"] for m in ms)
