"""RSI 自主进化框架核心数据模型与防过拟合标准网格常量。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Literal

# ============================================================
# 时间边界常量（与设计文档及 OpenSpec 严格一致）
# ============================================================
EVOLUTION_START_DATE = date(2016, 6, 1)
EVOLUTION_END_DATE = date(2024, 12, 31)
LOCKBOX_START_DATE = date(2025, 1, 1)  # 保险柜终极密卷起点，研发期绝对不可触碰

# ============================================================
# 离散标准参数白名单网格（防止凑魔数过拟合，如 lookback=37, pct=0.837）
# ============================================================
ALLOWED_LOOKBACK_DAYS: frozenset[int] = frozenset({20, 60, 120})
ALLOWED_SMA_DAYS: frozenset[int] = frozenset({20, 50, 100, 200})
ALLOWED_HIGH_PERCENTILES: frozenset[float] = frozenset({0.75, 0.80, 0.85, 0.90, 0.95})
ALLOWED_LOW_PERCENTILES: frozenset[float] = frozenset({0.05, 0.10, 0.15, 0.20, 0.25})
ALLOWED_PCT_WINDOWS: frozenset[str] = frozenset({"3y", "5y"})
ALLOWED_CAPS: frozenset[float] = frozenset({0.5, 1.0, 1.5, 2.0, 2.5})
ALLOWED_MULTIPLIERS: frozenset[float] = frozenset({0.5, 0.75, 1.0, 1.1, 1.15, 1.25})
ALLOWED_RATE_BPS: frozenset[float] = frozenset({0.15, 0.20, 0.25, 0.35, 0.40, 0.50, 0.60, 0.75, 0.80, 1.00, 1.20})
ALLOWED_RATE_LEVELS: frozenset[float] = frozenset({0.5, 1.0, 1.5, 2.0, 2.3, 2.5, 3.0, 3.5, 4.0, 4.5})
ALLOWED_ERP_FLOORS: frozenset[float] = frozenset({-0.025, -0.020, -0.015, -0.010, -0.005, 0.0})
ALLOWED_REBALANCE_THRESHOLDS: frozenset[float] = frozenset({0.20, 0.25, 0.35, 0.40, 0.50, 0.75})
ALLOWED_ADD_COOLDOWN_DAYS: frozenset[int] = frozenset({5, 10, 15})
ALLOWED_MAX_MOMENTUM_SCORES: frozenset[int] = frozenset({5, 6})
ALLOWED_SIGNAL_COUNTS: frozenset[int] = frozenset({1, 2, 3})

ExpectedEffect = Literal[
    "reduce_drawdown",
    "improve_sharpe",
    "improve_calmar",
    "improve_cagr",
]


@dataclass
class HypothesisSpec:
    """结构化策略改进假设规格（由大脑或研究员提交给评估器与监考官）。"""

    candidate_id: str
    title: str
    hypothesis: str
    expected_effect: ExpectedEffect
    strategy_kwargs: dict[str, Any]
    parent_id: str = "leaps_smartrisk"
    strategy_version: str = "leaps_macro_smartrisk"
    round_num: int = 0
    notes: str = ""
    referenced_lessons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HypothesisSpec":
        return cls(
            candidate_id=data["candidate_id"],
            title=data["title"],
            hypothesis=data["hypothesis"],
            expected_effect=data["expected_effect"],
            strategy_kwargs=dict(data.get("strategy_kwargs") or {}),
            parent_id=data.get("parent_id", "leaps_smartrisk"),
            strategy_version=data.get("strategy_version", "leaps_macro_smartrisk"),
            round_num=int(data.get("round_num", 0)),
            notes=data.get("notes", ""),
            referenced_lessons=list(data.get("referenced_lessons") or []),
        )


@dataclass
class PeriodSliceMetrics:
    """关键历史切片体检结果（例如 2022 慢熊、2020 闪崩、2023-2024 AI 牛市）。"""

    slice_name: str
    label_zh: str
    category: Literal["crisis", "bull"]
    start_date: date
    end_date: date
    trading_days: int
    period_return: float
    max_drawdown: float
    sharpe: float
    baseline_return: float | None = None
    baseline_max_drawdown: float | None = None

    @property
    def return_delta(self) -> float | None:
        if self.baseline_return is None:
            return None
        return self.period_return - self.baseline_return

    @property
    def drawdown_delta(self) -> float | None:
        if self.baseline_max_drawdown is None:
            return None
        return self.max_drawdown - self.baseline_max_drawdown

    def to_dict(self) -> dict[str, Any]:
        return {
            "slice_name": self.slice_name,
            "label_zh": self.label_zh,
            "category": self.category,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "trading_days": self.trading_days,
            "period_return": round(self.period_return, 4),
            "max_drawdown": round(self.max_drawdown, 4),
            "sharpe": round(self.sharpe, 3),
            "baseline_return": round(self.baseline_return, 4) if self.baseline_return is not None else None,
            "baseline_max_drawdown": round(self.baseline_max_drawdown, 4) if self.baseline_max_drawdown is not None else None,
            "return_delta": round(self.return_delta, 4) if self.return_delta is not None else None,
            "drawdown_delta": round(self.drawdown_delta, 4) if self.drawdown_delta is not None else None,
        }


@dataclass
class WalkForwardFoldMetrics:
    """单年度滚动验证折（Fold）对比结果。"""

    year: int
    trading_days: int
    candidate_return: float
    baseline_return: float
    candidate_max_dd: float
    baseline_max_dd: float
    candidate_sharpe: float
    baseline_sharpe: float
    beat_or_match: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "year": self.year,
            "trading_days": self.trading_days,
            "candidate_return": round(self.candidate_return, 4),
            "baseline_return": round(self.baseline_return, 4),
            "candidate_max_dd": round(self.candidate_max_dd, 4),
            "baseline_max_dd": round(self.baseline_max_dd, 4),
            "candidate_sharpe": round(self.candidate_sharpe, 3),
            "baseline_sharpe": round(self.baseline_sharpe, 3),
            "beat_or_match": self.beat_or_match,
        }


@dataclass
class DiagnosticReport:
    """体检老师输出的结构化对比体检单（同时含数值指标与大白话总结）。"""

    candidate_id: str
    symbol: str
    start_date: date
    end_date: date
    is_lockbox: bool = False

    # 候选策略核心指标
    cagr: float = 0.0
    total_return: float = 0.0
    max_drawdown: float = 0.0
    sharpe: float = 0.0
    calmar: float = 0.0
    total_trades: int = 0
    final_nlv: float = 0.0

    # 相对基准 leaps_smartrisk 的变化（max_dd_delta < 0 表示回撤变浅、更好）
    baseline_cagr: float = 0.0
    baseline_max_drawdown: float = 0.0
    baseline_sharpe: float = 0.0
    baseline_calmar: float = 0.0
    baseline_trades: int = 0
    cagr_delta: float = 0.0
    max_dd_delta: float = 0.0
    sharpe_delta: float = 0.0
    calmar_delta: float = 0.0
    trades_delta: int = 0

    # 关键周期切片与牛市跟涨率
    crisis_slices: list[PeriodSliceMetrics] = field(default_factory=list)
    bull_slices: list[PeriodSliceMetrics] = field(default_factory=list)
    bull_upside_retention: float = 1.0  # 牛市收益留存率（1.0 = 完全不踏空）

    # 宏观/估值 Regime 归因摘要
    macro_regime_summary: dict[str, dict[str, Any]] = field(default_factory=dict)
    worst_macro_regimes: list[dict[str, Any]] = field(default_factory=list)

    # 年度净值切片（供 Gate 2 滚动模拟考直接复用，避免破坏 LEAPS 跨年持仓连续性）
    yearly_folds: list[WalkForwardFoldMetrics] = field(default_factory=list)

    # 前后半段 Sharpe（供衰减检查）
    half1_sharpe: float = 0.0
    half2_sharpe: float = 0.0

    # 可视化与深度复盘数据（净值/回撤/仓位暴露曲线 + 订单时序 + 分歧归因 + 标的波段归因 + 雪球事件）
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    trade_events: list[dict[str, Any]] = field(default_factory=list)
    baseline_trade_events: list[dict[str, Any]] = field(default_factory=list)
    divergence_episodes: list[dict[str, Any]] = field(default_factory=list)
    price_attribution_swings: list[dict[str, Any]] = field(default_factory=list)
    xueqiu_events: list[dict[str, Any]] = field(default_factory=list)

    # 大白话体检总结
    human_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "is_lockbox": self.is_lockbox,
            "cagr": round(self.cagr, 4),
            "total_return": round(self.total_return, 4),
            "max_drawdown": round(self.max_drawdown, 4),
            "sharpe": round(self.sharpe, 3),
            "calmar": round(self.calmar, 3),
            "total_trades": self.total_trades,
            "final_nlv": round(self.final_nlv, 2),
            "baseline_cagr": round(self.baseline_cagr, 4),
            "baseline_max_drawdown": round(self.baseline_max_drawdown, 4),
            "baseline_sharpe": round(self.baseline_sharpe, 3),
            "baseline_calmar": round(self.baseline_calmar, 3),
            "baseline_trades": self.baseline_trades,
            "cagr_delta": round(self.cagr_delta, 4),
            "max_dd_delta": round(self.max_dd_delta, 4),
            "sharpe_delta": round(self.sharpe_delta, 3),
            "calmar_delta": round(self.calmar_delta, 3),
            "trades_delta": self.trades_delta,
            "bull_upside_retention": round(self.bull_upside_retention, 4),
            "crisis_slices": [s.to_dict() for s in self.crisis_slices],
            "bull_slices": [s.to_dict() for s in self.bull_slices],
            "macro_regime_summary": self.macro_regime_summary,
            "worst_macro_regimes": self.worst_macro_regimes,
            "yearly_folds": [f.to_dict() for f in self.yearly_folds],
            "half1_sharpe": round(self.half1_sharpe, 3),
            "half2_sharpe": round(self.half2_sharpe, 3),
            "equity_curve": self.equity_curve,
            "trade_events": self.trade_events,
            "baseline_trade_events": self.baseline_trade_events,
            "divergence_episodes": self.divergence_episodes,
            "price_attribution_swings": self.price_attribution_swings,
            "xueqiu_events": self.xueqiu_events,
            "human_summary": self.human_summary,
        }


@dataclass
class GateCheck:
    """单道防作弊关卡的判定结果。"""

    gate_name: str
    passed: bool
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_name": self.gate_name,
            "passed": self.passed,
            "reason": self.reason,
            "details": self.details,
        }


@dataclass
class GateReport:
    """监考官对单个候选策略的综合考核报告。"""

    candidate_id: str
    passed_all: bool
    failed_gate: str | None = None
    checks: list[GateCheck] = field(default_factory=list)
    eligible_for_lockbox: bool = False
    lockbox_report: DiagnosticReport | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "passed_all": self.passed_all,
            "failed_gate": self.failed_gate,
            "eligible_for_lockbox": self.eligible_for_lockbox,
            "checks": [c.to_dict() for c in self.checks],
            "lockbox_report": self.lockbox_report.to_dict() if self.lockbox_report else None,
        }


@dataclass
class ExperimentRecord:
    """实验台账中的单条历史血缘记录。"""

    candidate_id: str
    parent_id: str
    round_num: int
    title: str
    hypothesis: str
    expected_effect: str
    strategy_version: str
    strategy_kwargs: dict[str, Any]
    status: str
    failed_gate: str | None
    cagr: float
    max_drawdown: float
    sharpe: float
    calmar: float
    trades: int
    created_at: datetime
