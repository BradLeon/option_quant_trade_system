"""RSI 本机免部署交互驾驶舱服务（基于 Python 标准库 ThreadingHTTPServer）。

使用方式：
    .venv/bin/python -m src.rsi.cli studio --port 8765

在浏览器打开 http://127.0.0.1:8765 即可与大脑、体检仪、监考官、错题本和保险柜全程可视化交互。
每次状态变更后，自动同步更新离线单文件快照 `data/rsi/rsi_studio.html`。
"""

from __future__ import annotations

import json
import logging
import threading
import webbrowser
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.rsi.dashboard_html import render_cockpit_html, write_cockpit_html
from src.rsi.evaluator import DiagnosticEvaluator
from src.rsi.gatekeeper import AntiOverfitGatekeeper
from src.rsi.generator import HypothesisGenerator, PlaybookCurator
from src.rsi.memory import ExperimentMemory
from src.rsi.models import (
    EVOLUTION_END_DATE,
    EVOLUTION_START_DATE,
    GateCheck,
    GateReport,
    HypothesisSpec,
)

logger = logging.getLogger(__name__)


class StudioService:
    """封装本机 HTML 交互后端的所有业务动作与后台任务队列。"""

    def __init__(
        self,
        rsi_dir: Path | str = "data/rsi",
        data_dir: str = "data/backtest",
        symbol: str = "QQQ",
    ) -> None:
        self.memory = ExperimentMemory(base_dir=rsi_dir)
        self.memory.ensure_playbook_seeded()
        self.evaluator = DiagnosticEvaluator(data_dir=data_dir)
        self.gatekeeper = AntiOverfitGatekeeper(evaluator=self.evaluator, memory=self.memory)
        self.generator = HypothesisGenerator(memory=self.memory)
        self.curator = PlaybookCurator(memory=self.memory)
        self.symbol = symbol

        self._lock = threading.Lock()
        self._job_state: dict[str, Any] = {
            "running": False,
            "message": "",
            "last_message": "",
            "last_error": "",
        }

    def get_state(self) -> dict[str, Any]:
        return self.memory.export_cockpit_state()

    def get_job_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._job_state)

    def _sync_static_snapshot(self) -> None:
        write_cockpit_html(self.memory, live_mode=False)

    def _next_round_num(self) -> int:
        props = self.memory.list_proposals()
        exps = self.memory.list_experiments(limit=50)
        max_r = max(
            [0] + [p["round_num"] for p in props] + [e.round_num for e in exps]
        )
        return max_r + 1

    def _latest_reference_diag_dict(self) -> dict[str, Any] | None:
        exps = self.memory.list_experiments_full(limit=50)
        if not exps:
            return None
        passed = [e for e in exps if e["status"] in ("GATE_PASSED", "LOCKBOX_PASSED")]
        target = max(passed, key=lambda x: x["calmar"]) if passed else exps[0]
        return target.get("diagnostic")

    def propose_new_round(self, max_candidates: int = 5) -> list[dict[str, Any]]:
        round_num = self._next_round_num()
        ref_dict = self._latest_reference_diag_dict()

        # 构造轻量参考上下文（复用已落盘的体检单痛点，秒级返回无需重跑回测）
        ctx = self.generator.build_proposal_context(round_num=round_num)
        if ref_dict:
            ctx["reference_summary"] = ref_dict.get("human_summary", "")
            ctx["worst_macro_regimes"] = ref_dict.get("worst_macro_regimes", [])

        prompt = self.generator.build_proposal_prompt(ctx, max_candidates=max_candidates)
        raw_items = self.generator._adapter.propose_candidates(prompt, ctx, max_candidates=max_candidates)
        specs = self.generator.parse_candidates(raw_items, round_num=round_num)
        self._last_propose_meta = {
            "brain_source": getattr(self.generator._adapter, "last_source", "heuristic"),
            "llm_error": getattr(self.generator._adapter, "last_error", ""),
            "count": len(specs),
        }
        if specs:
            self.memory.save_proposals(specs, proposal_status="PENDING")
            self._sync_static_snapshot()
        return [s.to_dict() for s in specs]

    def add_custom_proposal(self, payload: dict[str, Any]) -> dict[str, Any]:
        round_num = self._next_round_num()
        spec = HypothesisSpec(
            candidate_id=payload["candidate_id"],
            title=payload["title"],
            hypothesis=payload["hypothesis"],
            expected_effect=payload["expected_effect"],
            strategy_kwargs=dict(payload["strategy_kwargs"]),
            parent_id=payload.get("parent_id", "leaps_smartrisk"),
            round_num=round_num,
            referenced_lessons=list(payload.get("referenced_lessons") or ["人工直觉提案"]),
        )
        self.memory.save_proposals([spec], proposal_status="PENDING")
        self._sync_static_snapshot()
        return spec.to_dict()

    def skip_proposals(self, candidate_ids: list[str]) -> None:
        for cid in candidate_ids:
            self.memory.update_proposal_status(cid, "SKIPPED")
        self._sync_static_snapshot()

    def add_playbook_lesson(self, heading: str, body: str) -> None:
        self.memory.append_playbook_lesson(heading, body)
        self._sync_static_snapshot()

    def record_promotion_decision(self, candidate_id: str, decision: str, note: str = "") -> int:
        did = self.memory.record_promotion_decision(candidate_id, decision, note)
        self._sync_static_snapshot()
        return did

    def _start_background(self, initial_msg: str, target_fn) -> None:
        with self._lock:
            if self._job_state["running"]:
                raise RuntimeError("当前已有回测任务正在运行，请等待完成后再触发新任务。")
            self._job_state = {
                "running": True,
                "message": initial_msg,
                "last_message": "",
                "last_error": "",
            }

        def _runner() -> None:
            try:
                final_msg = target_fn()
                self._sync_static_snapshot()
                with self._lock:
                    self._job_state = {
                        "running": False,
                        "message": "",
                        "last_message": final_msg,
                        "last_error": "",
                    }
            except Exception as exc:
                logger.exception("Studio background job failed")
                with self._lock:
                    self._job_state = {
                        "running": False,
                        "message": "",
                        "last_message": "",
                        "last_error": str(exc),
                    }

        threading.Thread(target=_runner, daemon=True).start()

    def start_run_selected(self, candidate_ids: list[str]) -> None:
        specs: list[HypothesisSpec] = []
        for cid in candidate_ids:
            spec = self.memory.get_proposal_spec(cid)
            if spec is None:
                raise ValueError(f"未找到提案: {cid}")
            specs.append(spec)

        def _work() -> str:
            outcomes = []
            round_num = specs[0].round_num if specs else 1
            for idx, spec in enumerate(specs, 1):
                with self._lock:
                    self._job_state["message"] = (
                        f"正在评估 ({idx}/{len(specs)})：{spec.candidate_id}（含体检 + Gate 1~3）..."
                    )
                diag = self.evaluator.evaluate(
                    spec,
                    symbol=self.symbol,
                    start_date=EVOLUTION_START_DATE,
                    end_date=EVOLUTION_END_DATE,
                    allow_lockbox=False,
                )
                gate = self.gatekeeper.screen_candidate(
                    spec,
                    diag,
                    primary_symbol=self.symbol,
                    start_date=EVOLUTION_START_DATE,
                    end_date=EVOLUTION_END_DATE,
                )
                self.memory.record_experiment(spec, diag, gate)
                self.memory.update_proposal_status(spec.candidate_id, "EVALUATED")
                outcomes.append((spec, diag, gate))
                self._sync_static_snapshot()

            if outcomes:
                self.curator.distill_round(round_num, outcomes, write_to_playbook=True)
            passed_cnt = sum(1 for _, _, g in outcomes if g.passed_all)
            return f"已完成 {len(outcomes)} 个候选的体检与三关考核（通过 {passed_cnt} 个），已自动更新《错题本》。"

        self._start_background(f"启动评估 {len(specs)} 个勾选候选...", _work)

    def start_lockbox_verify(self, candidate_id: str) -> None:
        exp = self.memory.get_experiment(candidate_id)
        if exp is None:
            raise ValueError(f"未找到已评估实验: {candidate_id}")
        gr_dict = exp.get("gate_report") or {}
        prior_checks = [GateCheck(**c) for c in gr_dict.get("checks", [])]
        prior_gate = GateReport(
            candidate_id=candidate_id,
            passed_all=bool(gr_dict.get("passed_all")),
            failed_gate=gr_dict.get("failed_gate"),
            checks=prior_checks,
            eligible_for_lockbox=bool(gr_dict.get("eligible_for_lockbox")),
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

        def _work() -> str:
            lb_gate = self.gatekeeper.verify_lockbox(spec, prior_gate, symbol=self.symbol, lockbox_end_date=date.today())
            status = "LOCKBOX_PASSED" if lb_gate.passed_all else "LOCKBOX_FAILED"
            # 保留研发期完整体检曲线与宏观归因，并将含完整 Lockbox 复盘图的 gate_report 写回
            diag_prev = self.evaluator.evaluate(
                spec,
                symbol=self.symbol,
                start_date=EVOLUTION_START_DATE,
                end_date=EVOLUTION_END_DATE,
                allow_lockbox=False,
                include_regime_attribution=True,
            )
            self.memory.record_experiment(spec, diag_prev, lb_gate, status=status)
            return f"保险柜终极盲测完成：{candidate_id} → {'✅ 通过（可查看完整样本外复盘图并审批）' if lb_gate.passed_all else '❌ 未通过'}"

        self._start_background(f"正在开启保险柜执行 {candidate_id} 的 2025+ 终极盲测...", _work)


def run_studio_server(
    rsi_dir: Path | str = "data/rsi",
    data_dir: str = "data/backtest",
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """启动本机免部署 RSI HTML 交互驾驶舱服务。"""
    service = StudioService(rsi_dir=rsi_dir, data_dir=data_dir)
    static_path = write_cockpit_html(service.memory, live_mode=False)

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:
            logger.debug(format, *args)

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                html = render_cockpit_html(service.get_state(), live_mode=True).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif self.path == "/api/state":
                self._send_json(HTTPStatus.OK, service.get_state())
            elif self.path == "/api/job":
                self._send_json(HTTPStatus.OK, service.get_job_state())
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:
            try:
                body = self._read_json()
                if self.path == "/api/propose":
                    items = service.propose_new_round(max_candidates=int(body.get("max_candidates", 5)))
                    meta = getattr(service, "_last_propose_meta", {}) or {}
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "proposals": items,
                            "count": len(items),
                            "brain_source": meta.get("brain_source", "heuristic"),
                            "llm_error": meta.get("llm_error", ""),
                        },
                    )
                elif self.path == "/api/add-proposal":
                    item = service.add_custom_proposal(body)
                    self._send_json(HTTPStatus.OK, {"proposal": item})
                elif self.path == "/api/skip-proposals":
                    service.skip_proposals(list(body.get("candidate_ids") or []))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                elif self.path == "/api/run-selected":
                    service.start_run_selected(list(body.get("candidate_ids") or []))
                    self._send_json(HTTPStatus.ACCEPTED, {"ok": True})
                elif self.path == "/api/playbook":
                    service.add_playbook_lesson(str(body["heading"]), str(body["body"]))
                    self._send_json(HTTPStatus.OK, {"ok": True})
                elif self.path == "/api/lockbox-verify":
                    service.start_lockbox_verify(str(body["candidate_id"]))
                    self._send_json(HTTPStatus.ACCEPTED, {"ok": True})
                elif self.path == "/api/promote-decision":
                    did = service.record_promotion_decision(
                        str(body["candidate_id"]),
                        str(body["decision"]),
                        str(body.get("note", "")),
                    )
                    self._send_json(HTTPStatus.OK, {"decision_id": did})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API"})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}"
    print(f"🚀 RSI 本机交互驾驶舱已启动: {url}")
    print(f"📄 离线单文件快照同步路径: {static_path}")
    print("按 Ctrl+C 停止服务。")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止 RSI Studio 服务。")
    finally:
        server.server_close()
