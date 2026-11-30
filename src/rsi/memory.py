"""RSI 实验台账（DuckDB）与人类可读《错题本》（playbook.md）持久化管理器。

职责：
1. 在 `data/rsi/experiments.duckdb` 中记录每一次候选实验的家谱、参数、体检结果与淘汰/晋级状态；
2. 维护不可篡改的 `lockbox_audit` 表，审计每一次“打开保险柜”记录，严禁反复刷分；
3. 维护人类可直接阅读与批注的 `data/rsi/playbook.md`，预置第 0 条历史教训（`leaps_vixterm` 单看利率失败），
   并支持每轮实验结束后追加新提炼的成功规律与死胡同警告。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import duckdb

from src.rsi.models import (
    DiagnosticReport,
    ExperimentRecord,
    GateReport,
    HypothesisSpec,
)

logger = logging.getLogger(__name__)

INITIAL_PLAYBOOK_TEMPLATE = """# RSI 量化策略进化《错题本与经验手册》

> 本文件由 RSI 进化系统自动维护，你也可以随时手动补充你的投资直觉或约束规则。
> 每一轮提出新假设前，“出主意的大脑”都会先通读本手册，避免反复踩进已经被证伪的死胡同。

---

## 0. 先验基线与历史教训（Seed Knowledge）

### 基准策略：`leaps_smartrisk`（QQQ 2016-06 ~ 2024-12 研发期）
- **现有 3 层风控**：7 分动量打分 + 常态波动率缩放 (`VIX > 20` 降杠杆) + Tier 1 恐慌熔断 (`VIX/VIX3M`) + Tier 2 熊市均线限幅 (`SMA200` 斜率)。
- **研发期基线表现**：CAGR `~61.1%` / 最大回撤 `~25.2%` / Sharpe `~1.83` / Calmar `~2.42` / 交易 `161` 笔。

### 教训 #001（来自早期 `leaps_vixterm`）：严禁“只看利率上涨就一刀切砍杠杆”
- **现象**：早期尝试单用 10 年期美债收益率 (`^TNX`) 60 日涨幅来替代波动率缩放，结果在经济复苏驱动的加息期（如 2020H2~2021、2023H2）严重踏空大牛市。
- **正确方向**：区分**“政策+长端双重紧缩”**与**“利率平稳的高利率期”**；或者将利率与纳指估值分位数联合（如股权风险溢价 `ERP = 1/PE_TTM - TNX`），只在“资金紧缩 + 估值昂贵”共振时才压降高倍杠杆。

### 教训 #002（来自 Phase 2 宏观环境归因）：高估值但利率平稳的牛市依然胜率极高
- **现象**：宏观切片归因显示，当流动性处于 `NEUTRAL`（停止加息）时，即便纳指处于 `HIGH` / `EXTREME_HIGH` 估值与低 `ERP` 区间，日胜率仍达 `61% ~ 65%`；一味在牛市压死杠杆会牺牲大量复利。
- **正确方向**：估值/ERP 调节器应重点避免在利率平稳期过度限制仓位，优先搭配利率上行压力确认（`require_rate_pressure=True`）或设定温和封顶（如 `2.0x`），保住牛市跟涨率（≥ 85%）。

---

## 1. 进化轮次反思记录（Auto-Distilled Lessons）

"""


class ExperimentMemory:
    """实验血缘 DuckDB + 保险柜审计 + Playbook 管理器。"""

    def __init__(self, base_dir: Path | str = "data/rsi") -> None:
        self._base_dir = Path(base_dir)
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._base_dir / "experiments.duckdb"
        self._playbook_path = self._base_dir / "playbook.md"
        self._init_db()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def playbook_path(self) -> Path:
        return self._playbook_path

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(self._db_path))

    def _init_db(self) -> None:
        with self._connect() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS experiments (
                    candidate_id VARCHAR PRIMARY KEY,
                    parent_id VARCHAR,
                    round_num INTEGER,
                    title VARCHAR,
                    hypothesis VARCHAR,
                    expected_effect VARCHAR,
                    strategy_version VARCHAR,
                    strategy_kwargs_json VARCHAR,
                    status VARCHAR,
                    failed_gate VARCHAR,
                    cagr DOUBLE,
                    max_drawdown DOUBLE,
                    sharpe DOUBLE,
                    calmar DOUBLE,
                    trades INTEGER,
                    diagnostic_json VARCHAR,
                    gate_report_json VARCHAR,
                    created_at TIMESTAMP
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS lockbox_audit (
                    audit_id INTEGER,
                    candidate_id VARCHAR,
                    opened_at TIMESTAMP,
                    start_date DATE,
                    end_date DATE,
                    passed BOOLEAN,
                    summary_json VARCHAR
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS proposals (
                    candidate_id VARCHAR PRIMARY KEY,
                    round_num INTEGER,
                    parent_id VARCHAR,
                    title VARCHAR,
                    hypothesis VARCHAR,
                    expected_effect VARCHAR,
                    strategy_version VARCHAR,
                    strategy_kwargs_json VARCHAR,
                    referenced_lessons_json VARCHAR,
                    proposal_status VARCHAR,
                    human_note VARCHAR,
                    created_at TIMESTAMP
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS promotion_decisions (
                    decision_id INTEGER,
                    candidate_id VARCHAR,
                    decision VARCHAR,
                    note VARCHAR,
                    decided_at TIMESTAMP
                )
                """
            )
            # 兼容既有 experiments 表：补加 referenced_lessons_json 列（幂等）
            cols = {
                r[0]
                for r in con.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'experiments'"
                ).fetchall()
            }
            if "referenced_lessons_json" not in cols:
                con.execute("ALTER TABLE experiments ADD COLUMN referenced_lessons_json VARCHAR")

    def ensure_playbook_seeded(self) -> Path:
        """若错题本尚不存在，则初始化并预置先验教训。"""
        if not self._playbook_path.exists():
            self._playbook_path.write_text(INITIAL_PLAYBOOK_TEMPLATE, encoding="utf-8")
        return self._playbook_path

    def read_playbook(self) -> str:
        self.ensure_playbook_seeded()
        return self._playbook_path.read_text(encoding="utf-8")

    def append_playbook_lesson(self, heading: str, body_markdown: str) -> None:
        """向错题本追加一条结构化反思记录。"""
        self.ensure_playbook_seeded()
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        block = f"\n### {heading} ({ts})\n\n{body_markdown.strip()}\n"
        with self._playbook_path.open("a", encoding="utf-8") as f:
            f.write(block)

    def record_experiment(
        self,
        spec: HypothesisSpec,
        diag: DiagnosticReport,
        gate_report: GateReport | None = None,
        status: str = "EVALUATED",
    ) -> None:
        """写入或更新单条候选实验记录。"""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        failed_gate = gate_report.failed_gate if gate_report else None
        if gate_report is not None and status == "EVALUATED":
            status = "GATE_PASSED" if gate_report.passed_all else "GATE_FAILED"

        with self._connect() as con:
            con.execute(
                """
                INSERT OR REPLACE INTO experiments (
                    candidate_id, parent_id, round_num, title, hypothesis,
                    expected_effect, strategy_version, strategy_kwargs_json,
                    status, failed_gate, cagr, max_drawdown, sharpe, calmar, trades,
                    diagnostic_json, gate_report_json, created_at, referenced_lessons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    spec.candidate_id,
                    spec.parent_id,
                    spec.round_num,
                    spec.title,
                    spec.hypothesis,
                    spec.expected_effect,
                    spec.strategy_version,
                    json.dumps(spec.strategy_kwargs, ensure_ascii=False),
                    status,
                    failed_gate,
                    float(diag.cagr),
                    float(diag.max_drawdown),
                    float(diag.sharpe),
                    float(diag.calmar),
                    int(diag.total_trades),
                    json.dumps(diag.to_dict(), ensure_ascii=False),
                    json.dumps(gate_report.to_dict(), ensure_ascii=False) if gate_report else None,
                    now,
                    json.dumps(spec.referenced_lessons, ensure_ascii=False),
                ],
            )

    def get_experiment(self, candidate_id: str) -> dict[str, Any] | None:
        """按 candidate_id 查询完整实验详情（含诊断与门禁 JSON）。"""
        with self._connect() as con:
            row = con.execute(
                """
                SELECT candidate_id, parent_id, round_num, title, hypothesis,
                       expected_effect, strategy_version, strategy_kwargs_json,
                       status, failed_gate, cagr, max_drawdown, sharpe, calmar, trades,
                       diagnostic_json, gate_report_json, created_at, referenced_lessons_json
                FROM experiments
                WHERE candidate_id = ?
                """,
                [candidate_id],
            ).fetchone()

        if row is None:
            return None
        return {
            "candidate_id": row[0],
            "parent_id": row[1],
            "round_num": row[2],
            "title": row[3],
            "hypothesis": row[4],
            "expected_effect": row[5],
            "strategy_version": row[6],
            "strategy_kwargs": json.loads(row[7]) if row[7] else {},
            "status": row[8],
            "failed_gate": row[9],
            "cagr": row[10],
            "max_drawdown": row[11],
            "sharpe": row[12],
            "calmar": row[13],
            "trades": row[14],
            "diagnostic": json.loads(row[15]) if row[15] else None,
            "gate_report": json.loads(row[16]) if row[16] else None,
            "created_at": row[17],
            "referenced_lessons": json.loads(row[18]) if row[18] else [],
        }

    def list_experiments(self, limit: int = 50) -> list[ExperimentRecord]:
        """按创建时间倒序返回实验台账摘要。"""
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT candidate_id, parent_id, round_num, title, hypothesis,
                       expected_effect, strategy_version, strategy_kwargs_json,
                       status, failed_gate, cagr, max_drawdown, sharpe, calmar, trades, created_at
                FROM experiments
                ORDER BY created_at DESC
                LIMIT ?
                """,
                [limit],
            ).fetchall()

        return [
            ExperimentRecord(
                candidate_id=r[0],
                parent_id=r[1],
                round_num=int(r[2]),
                title=r[3],
                hypothesis=r[4],
                expected_effect=r[5],
                strategy_version=r[6],
                strategy_kwargs=json.loads(r[7]) if r[7] else {},
                status=r[8],
                failed_gate=r[9],
                cagr=float(r[10]),
                max_drawdown=float(r[11]),
                sharpe=float(r[12]),
                calmar=float(r[13]),
                trades=int(r[14]),
                created_at=r[15],
            )
            for r in rows
        ]

    def get_trial_count(self) -> int:
        """返回累计已评估的非基线候选试验次数 N（用于监控多重检验暴露）。"""
        with self._connect() as con:
            row = con.execute(
                "SELECT COUNT(*) FROM experiments WHERE status != 'BASELINE'"
            ).fetchone()
        return int(row[0]) if row else 0

    def get_lockbox_open_count(self, candidate_id: str | None = None) -> int:
        """查询保险柜开启审计次数（指定 candidate_id 或全局总次数）。"""
        with self._connect() as con:
            if candidate_id is None:
                row = con.execute("SELECT COUNT(*) FROM lockbox_audit").fetchone()
            else:
                row = con.execute(
                    "SELECT COUNT(*) FROM lockbox_audit WHERE candidate_id = ?",
                    [candidate_id],
                ).fetchone()
        return int(row[0]) if row else 0

    def record_lockbox_audit(
        self,
        candidate_id: str,
        start_date: date,
        end_date: date,
        passed: bool,
        summary: dict[str, Any],
    ) -> int:
        """写入一条不可篡改的保险柜开锁审计日志，返回 audit_id。"""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with self._connect() as con:
            row = con.execute("SELECT COALESCE(MAX(audit_id), 0) + 1 FROM lockbox_audit").fetchone()
            next_id = int(row[0])
            con.execute(
                """
                INSERT INTO lockbox_audit (
                    audit_id, candidate_id, opened_at, start_date, end_date, passed, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    next_id,
                    candidate_id,
                    now,
                    start_date,
                    end_date,
                    bool(passed),
                    json.dumps(summary, ensure_ascii=False),
                ],
            )
        return next_id

    # ============================================================
    # 提案队列（大脑出主意 + 人工勾选拍板）与上线决策审计
    # ============================================================

    def save_proposals(
        self,
        specs: list[HypothesisSpec],
        proposal_status: str = "PENDING",
    ) -> None:
        """保存大脑提出的一批待人工筛选的候选提案。"""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with self._connect() as con:
            for spec in specs:
                con.execute(
                    """
                    INSERT OR REPLACE INTO proposals (
                        candidate_id, round_num, parent_id, title, hypothesis,
                        expected_effect, strategy_version, strategy_kwargs_json,
                        referenced_lessons_json, proposal_status, human_note, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        spec.candidate_id,
                        spec.round_num,
                        spec.parent_id,
                        spec.title,
                        spec.hypothesis,
                        spec.expected_effect,
                        spec.strategy_version,
                        json.dumps(spec.strategy_kwargs, ensure_ascii=False),
                        json.dumps(spec.referenced_lessons, ensure_ascii=False),
                        proposal_status,
                        spec.notes,
                        now,
                    ],
                )

    def list_proposals(self, status: str | None = None) -> list[dict[str, Any]]:
        """返回大脑提案列表（可按 PENDING / EVALUATED / SKIPPED 过滤）。"""
        with self._connect() as con:
            if status:
                rows = con.execute(
                    """
                    SELECT candidate_id, round_num, parent_id, title, hypothesis,
                           expected_effect, strategy_version, strategy_kwargs_json,
                           referenced_lessons_json, proposal_status, human_note, created_at
                    FROM proposals
                    WHERE proposal_status = ?
                    ORDER BY round_num DESC, candidate_id ASC
                    """,
                    [status],
                ).fetchall()
            else:
                rows = con.execute(
                    """
                    SELECT candidate_id, round_num, parent_id, title, hypothesis,
                           expected_effect, strategy_version, strategy_kwargs_json,
                           referenced_lessons_json, proposal_status, human_note, created_at
                    FROM proposals
                    ORDER BY round_num DESC, candidate_id ASC
                    """
                ).fetchall()

        return [
            {
                "candidate_id": r[0],
                "round_num": int(r[1]),
                "parent_id": r[2],
                "title": r[3],
                "hypothesis": r[4],
                "expected_effect": r[5],
                "strategy_version": r[6],
                "strategy_kwargs": json.loads(r[7]) if r[7] else {},
                "referenced_lessons": json.loads(r[8]) if r[8] else [],
                "proposal_status": r[9],
                "human_note": r[10] or "",
                "created_at": r[11].isoformat() if hasattr(r[11], "isoformat") else str(r[11]),
            }
            for r in rows
        ]

    def update_proposal_status(
        self,
        candidate_id: str,
        proposal_status: str,
        human_note: str | None = None,
    ) -> None:
        with self._connect() as con:
            if human_note is not None:
                con.execute(
                    "UPDATE proposals SET proposal_status = ?, human_note = ? WHERE candidate_id = ?",
                    [proposal_status, human_note, candidate_id],
                )
            else:
                con.execute(
                    "UPDATE proposals SET proposal_status = ? WHERE candidate_id = ?",
                    [proposal_status, candidate_id],
                )

    def get_proposal_spec(self, candidate_id: str) -> HypothesisSpec | None:
        items = [p for p in self.list_proposals() if p["candidate_id"] == candidate_id]
        if not items:
            return None
        p = items[0]
        return HypothesisSpec(
            candidate_id=p["candidate_id"],
            parent_id=p["parent_id"],
            round_num=p["round_num"],
            title=p["title"],
            hypothesis=p["hypothesis"],
            expected_effect=p["expected_effect"],
            strategy_version=p["strategy_version"],
            strategy_kwargs=p["strategy_kwargs"],
            notes=p["human_note"],
            referenced_lessons=p["referenced_lessons"],
        )

    def list_experiments_full(self, limit: int = 100) -> list[dict[str, Any]]:
        """返回含完整 diagnostic / gate_report JSON 的实验详情列表（供 HTML 驾驶舱渲染）。"""
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT candidate_id, parent_id, round_num, title, hypothesis,
                       expected_effect, strategy_version, strategy_kwargs_json,
                       status, failed_gate, cagr, max_drawdown, sharpe, calmar, trades,
                       diagnostic_json, gate_report_json, created_at, referenced_lessons_json
                FROM experiments
                ORDER BY created_at DESC
                LIMIT ?
                """,
                [limit],
            ).fetchall()

        return [
            {
                "candidate_id": r[0],
                "parent_id": r[1],
                "round_num": int(r[2]),
                "title": r[3],
                "hypothesis": r[4],
                "expected_effect": r[5],
                "strategy_version": r[6],
                "strategy_kwargs": json.loads(r[7]) if r[7] else {},
                "status": r[8],
                "failed_gate": r[9],
                "cagr": float(r[10]),
                "max_drawdown": float(r[11]),
                "sharpe": float(r[12]),
                "calmar": float(r[13]),
                "trades": int(r[14]),
                "diagnostic": json.loads(r[15]) if r[15] else None,
                "gate_report": json.loads(r[16]) if r[16] else None,
                "created_at": r[17].isoformat() if hasattr(r[17], "isoformat") else str(r[17]),
                "referenced_lessons": json.loads(r[18]) if r[18] else [],
            }
            for r in rows
        ]

    def list_lockbox_audits(self) -> list[dict[str, Any]]:
        """返回所有保险柜开启审计历史记录。"""
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT audit_id, candidate_id, opened_at, start_date, end_date, passed, summary_json
                FROM lockbox_audit
                ORDER BY audit_id DESC
                """
            ).fetchall()
        return [
            {
                "audit_id": int(r[0]),
                "candidate_id": r[1],
                "opened_at": r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2]),
                "start_date": r[3].isoformat() if hasattr(r[3], "isoformat") else str(r[3]),
                "end_date": r[4].isoformat() if hasattr(r[4], "isoformat") else str(r[4]),
                "passed": bool(r[5]),
                "summary": json.loads(r[6]) if r[6] else {},
            }
            for r in rows
        ]

    def record_promotion_decision(
        self,
        candidate_id: str,
        decision: str,
        note: str = "",
    ) -> int:
        """记录人类老板的最终上线审批决定（SHADOW_APPROVED / DEFERRED / REJECTED）。"""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with self._connect() as con:
            row = con.execute("SELECT COALESCE(MAX(decision_id), 0) + 1 FROM promotion_decisions").fetchone()
            next_id = int(row[0])
            con.execute(
                """
                INSERT INTO promotion_decisions (decision_id, candidate_id, decision, note, decided_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                [next_id, candidate_id, decision, note, now],
            )
        return next_id

    def list_promotion_decisions(self) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT decision_id, candidate_id, decision, note, decided_at
                FROM promotion_decisions
                ORDER BY decision_id DESC
                """
            ).fetchall()
        return [
            {
                "decision_id": int(r[0]),
                "candidate_id": r[1],
                "decision": r[2],
                "note": r[3] or "",
                "decided_at": r[4].isoformat() if hasattr(r[4], "isoformat") else str(r[4]),
            }
            for r in rows
        ]

    def export_cockpit_state(self) -> dict[str, Any]:
        """导出供本机 HTML 驾驶舱渲染的完整状态快照。"""
        self.ensure_playbook_seeded()
        playbook_text = self.read_playbook()
        playbook_headings = [
            line.lstrip("# ").strip()
            for line in playbook_text.splitlines()
            if line.startswith("### ")
        ]
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "trial_count": self.get_trial_count(),
            "lockbox_open_count": self.get_lockbox_open_count(),
            "proposals": self.list_proposals(),
            "experiments": self.list_experiments_full(limit=100),
            "lockbox_audits": self.list_lockbox_audits(),
            "promotion_decisions": self.list_promotion_decisions(),
            "playbook_markdown": playbook_text,
            "playbook_headings": playbook_headings,
        }
