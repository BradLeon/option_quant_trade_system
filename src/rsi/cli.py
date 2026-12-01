"""RSI 自主进化系统统一命令行入口 (`rsi` / `python -m src.rsi.cli`).

核心命令:
- `status`         查看当前试验进度、领先策略与错题本摘要，并刷新静态 HTML
- `init-baseline`  运行基准策略 leaps_smartrisk 体检并存档，初始化错题本与 HTML
- `propose`        让大脑读取错题本与体检痛点，产出新一轮待人工挑选的候选提案并刷新 HTML
- `run-selected`   只执行人工勾选确认的候选 ID（体检 + Gate 1~3 + 自动更新错题本 + 刷新 HTML）
- `evolve`         自动运行 N 轮研发期进化（绝不碰保险柜与实盘配置）
- `lockbox-verify` 对通过 Gate 1~3 的优胜者开启唯一一次保险柜盲测 (2025-01-01 起)
- `playbook-add`   人工向《错题本》追加一条投资直觉或约束规则
- `render-html`    随时重新生成单文件离线 HTML (`data/rsi/rsi_studio.html`)
- `studio`         启动本机免部署交互网页驾驶舱 (`http://127.0.0.1:8765`)
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from src.rsi.dashboard_html import write_cockpit_html
from src.rsi.evaluator import DiagnosticEvaluator
from src.rsi.gatekeeper import AntiOverfitGatekeeper
from src.rsi.generator import EvolutionOrchestrator, HypothesisGenerator, PlaybookCurator
from src.rsi.memory import ExperimentMemory
from src.rsi.models import (
    EVOLUTION_END_DATE,
    EVOLUTION_START_DATE,
    GateCheck,
    GateReport,
    HypothesisSpec,
)
from src.rsi.studio import run_studio_server


def _build_components(args: argparse.Namespace):
    memory = ExperimentMemory(base_dir=args.rsi_dir)
    memory.ensure_playbook_seeded()
    evaluator = DiagnosticEvaluator(data_dir=args.data_dir)
    gatekeeper = AntiOverfitGatekeeper(evaluator=evaluator, memory=memory)
    generator = HypothesisGenerator(memory=memory)
    curator = PlaybookCurator(memory=memory)
    return memory, evaluator, gatekeeper, generator, curator


def cmd_status(args: argparse.Namespace) -> None:
    memory, *_ = _build_components(args)
    exps = memory.list_experiments(limit=20)
    pending = memory.list_proposals(status="PENDING")
    html_path = write_cockpit_html(memory, live_mode=False)

    print("=== RSI 进化系统当前状态 ===")
    print(f"累计研发试验: {memory.get_trial_count()} 次 | 待人工拍板提案: {len(pending)} 个 | 保险柜开锁审计: {memory.get_lockbox_open_count()} 次")
    print(f"错题本路径  : {memory.playbook_path}")
    print(f"可视化 HTML : {html_path}")
    if exps:
        print("\n最近实验记录:")
        for e in exps[:10]:
            print(
                f"  - {e.candidate_id:28s} | {e.status:14s} | CAGR={e.cagr:.2%} | "
                f"MaxDD={e.max_drawdown:.2%} | Sharpe={e.sharpe:.2f} | Calmar={e.calmar:.2f}"
            )


def cmd_init_baseline(args: argparse.Namespace) -> None:
    memory, evaluator, *_ = _build_components(args)
    spec = HypothesisSpec(
        candidate_id="baseline_leaps_smartrisk",
        parent_id="root",
        round_num=0,
        title="原版基准 leaps_smartrisk (3-Tier)",
        hypothesis="现有基线：动量打分 + Vol Target + VIX/VIX3M 恐慌熔断 + SMA200 慢熊限幅",
        expected_effect="improve_calmar",
        strategy_version="leaps_smartrisk",
        strategy_kwargs={},
        referenced_lessons=["基线对照组"],
    )
    diag = evaluator.evaluate(
        spec,
        symbol=args.symbol,
        start_date=EVOLUTION_START_DATE,
        end_date=EVOLUTION_END_DATE,
        allow_lockbox=False,
    )
    memory.record_experiment(spec, diag, gate_report=None, status="BASELINE")
    html_path = write_cockpit_html(memory, live_mode=False)
    print(diag.human_summary)
    print(f"\n✅ 基准体检已存档，HTML 已刷新: {html_path}")


def cmd_propose(args: argparse.Namespace) -> None:
    memory, _, _, generator, _ = _build_components(args)
    props = memory.list_proposals()
    exps = memory.list_experiments_full(limit=50)
    next_round = max([0] + [p["round_num"] for p in props] + [e["round_num"] for e in exps]) + 1

    ctx = generator.build_proposal_context(round_num=next_round)
    if exps:
        passed = [e for e in exps if e["status"] in ("GATE_PASSED", "LOCKBOX_PASSED")]
        ref = max(passed, key=lambda x: x["calmar"]) if passed else exps[0]
        if ref.get("diagnostic"):
            ctx["reference_summary"] = ref["diagnostic"].get("human_summary", "")
            ctx["worst_macro_regimes"] = ref["diagnostic"].get("worst_macro_regimes", [])

    prompt = generator.build_proposal_prompt(
        ctx,
        max_candidates=args.count,
        focus_directive=getattr(args, "focus", "") or "",
    )
    raw = generator._adapter.propose_candidates(prompt, ctx, max_candidates=args.count)
    specs = generator.parse_candidates(raw, round_num=next_round)
    if not specs:
        print("暂无新的未重复提案可生成。")
        return

    memory.save_proposals(specs, proposal_status="PENDING")
    html_path = write_cockpit_html(memory, live_mode=False)
    print(f"🧠 已生成 Round {next_round:02d} 的 {len(specs)} 个待人工拍板候选：")
    for s in specs:
        print(f"  - [{s.candidate_id}] {s.title} ({s.expected_effect})")
        print(f"    参考经验: {', '.join(s.referenced_lessons)}")
    print(f"\n请打开 HTML 勾选想要执行的候选: {html_path}")


def cmd_run_selected(args: argparse.Namespace) -> None:
    memory, evaluator, gatekeeper, _, curator = _build_components(args)
    if args.all_pending:
        ids = [p["candidate_id"] for p in memory.list_proposals(status="PENDING")]
    else:
        ids = list(args.ids or [])

    if not ids:
        print("未指定要运行的候选 ID（请传 --ids ... 或 --all-pending）。")
        return

    specs: list[HypothesisSpec] = []
    for cid in ids:
        s = memory.get_proposal_spec(cid)
        if s is None:
            raise SystemExit(f"错误：提案队列中找不到 {cid}")
        specs.append(s)

    outcomes = []
    round_num = specs[0].round_num
    for spec in specs:
        print(f"\n▶ 正在体检与考核: {spec.candidate_id} ({spec.title})...")
        diag = evaluator.evaluate(spec, symbol=args.symbol, allow_lockbox=False)
        gate = gatekeeper.screen_candidate(spec, diag, primary_symbol=args.symbol)
        memory.record_experiment(spec, diag, gate)
        memory.update_proposal_status(spec.candidate_id, "EVALUATED")
        outcomes.append((spec, diag, gate))
        print(diag.human_summary)
        for chk in gate.checks:
            print(f"  [{'PASS' if chk.passed else 'FAIL'}] {chk.gate_name}: {chk.reason}")

    reflection = curator.distill_round(round_num, outcomes, write_to_playbook=True)
    html_path = write_cockpit_html(memory, live_mode=False)
    print("\n=== 错题本自动反思总结 ===")
    print(reflection)
    print(f"\n✅ HTML 驾驶舱已刷新: {html_path}")


def cmd_evolve(args: argparse.Namespace) -> None:
    memory, evaluator, gatekeeper, generator, curator = _build_components(args)
    orch = EvolutionOrchestrator(evaluator, gatekeeper, memory, generator, curator)
    for r in range(1, args.rounds + 1):
        res = orch.run_round(round_num=r, symbol=args.symbol, max_candidates=args.count)
        print(f"Round {r:02d} 完成: 评估 {res.candidates_evaluated} 个，通过 {len(res.passed_ids)} 个 ({res.passed_ids})")
    html_path = write_cockpit_html(memory, live_mode=False)
    print(f"✅ HTML 驾驶舱已刷新: {html_path}")


def cmd_lockbox_verify(args: argparse.Namespace) -> None:
    memory, evaluator, gatekeeper, *_ = _build_components(args)
    exp = memory.get_experiment(args.candidate_id)
    if exp is None:
        raise SystemExit(f"未找到实验记录: {args.candidate_id}")

    gr = exp.get("gate_report") or {}
    prior_gate = GateReport(
        candidate_id=args.candidate_id,
        passed_all=bool(gr.get("passed_all")),
        failed_gate=gr.get("failed_gate"),
        checks=[GateCheck(**c) for c in gr.get("checks", [])],
        eligible_for_lockbox=bool(gr.get("eligible_for_lockbox")),
    )
    spec = HypothesisSpec(
        candidate_id=exp["candidate_id"],
        parent_id=exp["parent_id"],
        round_num=exp["round_num"],
        title=exp["title"],
        hypothesis=exp["hypothesis"],
        expected_effect=exp["expected_effect"],
        strategy_version=exp["strategy_version"],
        strategy_kwargs=exp["strategy_kwargs"],
        referenced_lessons=exp.get("referenced_lessons") or [],
    )
    lb_gate = gatekeeper.verify_lockbox(spec, prior_gate, symbol=args.symbol, lockbox_end_date=date.today())
    status = "LOCKBOX_PASSED" if lb_gate.passed_all else "LOCKBOX_FAILED"
    diag_dev = evaluator.evaluate(spec, symbol=args.symbol, allow_lockbox=False, include_regime_attribution=True)
    memory.record_experiment(spec, diag_dev, lb_gate, status=status)
    html_path = write_cockpit_html(memory, live_mode=False)
    print(lb_gate.lockbox_report.human_summary if lb_gate.lockbox_report else "")
    print(f"\n最终 Lockbox 结论: {status} | HTML 已刷新: {html_path}")


def cmd_refresh_charts(args: argparse.Namespace) -> None:
    """为 experiments.duckdb 中所有已有实验无损补齐最新可视化曲线、订单、分歧归因与 QQQ 波段归因。

    注意：对于已开启过保险柜的实验，仅按既有 lockbox_audit 日期重渲染图表，绝不新增审计次数。
    """
    memory, evaluator, *_ = _build_components(args)
    exps = memory.list_experiments_full(limit=200)
    audits = {a["candidate_id"]: a for a in memory.list_lockbox_audits()}

    for exp in exps:
        cid = exp["candidate_id"]
        print(f"🔄 补全可视化曲线与归因: {cid} ({exp['status']})...")
        spec = HypothesisSpec(
            candidate_id=cid,
            parent_id=exp["parent_id"],
            round_num=exp["round_num"],
            title=exp["title"],
            hypothesis=exp["hypothesis"],
            expected_effect=exp["expected_effect"],
            strategy_version=exp["strategy_version"],
            strategy_kwargs=exp["strategy_kwargs"],
            referenced_lessons=exp.get("referenced_lessons") or [],
        )
        diag_dev = evaluator.evaluate(
            spec,
            symbol=args.symbol,
            start_date=EVOLUTION_START_DATE,
            end_date=EVOLUTION_END_DATE,
            allow_lockbox=False,
            include_regime_attribution=True,
        )

        gate_report = None
        gr_dict = exp.get("gate_report")
        if gr_dict:
            checks = [GateCheck(**c) for c in gr_dict.get("checks", [])]
            lb_report = None
            if cid in audits and gr_dict.get("lockbox_report"):
                audit = audits[cid]
                lb_s = date.fromisoformat(audit["start_date"])
                lb_e = date.fromisoformat(audit["end_date"])
                lb_report = evaluator.evaluate(
                    spec,
                    symbol=args.symbol,
                    start_date=lb_s,
                    end_date=lb_e,
                    allow_lockbox=True,
                    include_regime_attribution=True,
                )
            gate_report = GateReport(
                candidate_id=cid,
                passed_all=bool(gr_dict.get("passed_all")),
                failed_gate=gr_dict.get("failed_gate"),
                checks=checks,
                eligible_for_lockbox=bool(gr_dict.get("eligible_for_lockbox")),
                lockbox_report=lb_report,
            )

        memory.record_experiment(spec, diag_dev, gate_report, status=exp["status"])

    html_path = write_cockpit_html(memory, live_mode=False)
    print(f"✅ 已为 {len(exps)} 个历史实验补齐完整曲线与归因，HTML 已更新: {html_path}")


def cmd_playbook_add(args: argparse.Namespace) -> None:
    memory, *_ = _build_components(args)
    memory.append_playbook_lesson(args.title, args.body)
    html_path = write_cockpit_html(memory, live_mode=False)
    print(f"✅ 已写入错题本并刷新 HTML: {html_path}")


def cmd_render_html(args: argparse.Namespace) -> None:
    memory, *_ = _build_components(args)
    out = write_cockpit_html(memory, output_path=args.output, live_mode=False)
    print(f"✅ 单文件离线 HTML 驾驶舱已生成: {out}")


def cmd_studio(args: argparse.Namespace) -> None:
    run_studio_server(
        rsi_dir=args.rsi_dir,
        data_dir=args.data_dir,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rsi", description="RSI 量化策略自主进化框架 CLI")
    parser.add_argument("--rsi-dir", default="data/rsi", help="实验台账、错题本与 HTML 输出目录")
    parser.add_argument("--data-dir", default="data/backtest", help="本地行情/宏观/估值 Parquet 目录")
    parser.add_argument("--symbol", default="QQQ", help="主交易标的（默认 QQQ）")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="查看当前进度并刷新 HTML").set_defaults(func=cmd_status)
    sub.add_parser("init-baseline", help="跑基准策略 leaps_smartrisk 体检并初始化错题本").set_defaults(func=cmd_init_baseline)

    p_prop = sub.add_parser("propose", help="让大脑生成新一轮待人工拍板的候选提案")
    p_prop.add_argument("--count", type=int, default=5, help="本轮提案数量上限（默认 5）")
    p_prop.add_argument("--focus", default="", help="本轮定向研究主线说明（传递给 LLM 大脑）")
    p_prop.set_defaults(func=cmd_propose)

    p_run = sub.add_parser("run-selected", help="运行人工勾选的候选提案")
    p_run.add_argument("--ids", nargs="+", help="要运行的 candidate_id 列表")
    p_run.add_argument("--all-pending", action="store_true", help="运行所有待审提案")
    p_run.set_defaults(func=cmd_run_selected)

    p_evo = sub.add_parser("evolve", help="全自动运行指定轮次研发进化")
    p_evo.add_argument("--rounds", type=int, default=1)
    p_evo.add_argument("--count", type=int, default=5)
    p_evo.set_defaults(func=cmd_evolve)

    p_lb = sub.add_parser("lockbox-verify", help="对通过前三关的候选开启唯一一次保险柜盲测")
    p_lb.add_argument("candidate_id")
    p_lb.set_defaults(func=cmd_lockbox_verify)

    p_pb = sub.add_parser("playbook-add", help="人工向错题本追加投资经验")
    p_pb.add_argument("--title", required=True)
    p_pb.add_argument("--body", required=True)
    p_pb.set_defaults(func=cmd_playbook_add)

    p_html = sub.add_parser("render-html", help="重新生成离线单文件 HTML")
    p_html.add_argument("--output", default=None)
    p_html.set_defaults(func=cmd_render_html)

    sub.add_parser("refresh-charts", help="为已有实验无损补齐收益/回撤/仓位/订单与QQQ波段归因曲线").set_defaults(func=cmd_refresh_charts)

    p_st = sub.add_parser("studio", help="启动本机免部署交互网页驾驶舱")
    p_st.add_argument("--host", default="127.0.0.1")
    p_st.add_argument("--port", type=int, default=8765)
    p_st.add_argument("--no-browser", action="store_true")
    p_st.set_defaults(func=cmd_studio)

    return parser


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
