"""RSI (Recursive Self-Improvement) Autonomous Strategy Evolution Framework.

4-Role Architecture:
1. Generator (Brain)       - Proposes economically grounded hypotheses (Phase 4)
2. DiagnosticEvaluator     - Benchmarks candidates vs baseline & emits diagnostic reports
3. AntiOverfitGatekeeper   - 4-stage anti-overfitting gate (Grid/Sign -> WF -> Plateau/Cross -> Lockbox)
4. ExperimentMemory        - DuckDB lineage archive + immutable lockbox audit + human-readable playbook.md
"""

from src.rsi.dashboard_html import render_cockpit_html, write_cockpit_html
from src.rsi.evaluator import DiagnosticEvaluator, LockboxViolationError
from src.rsi.gatekeeper import AntiOverfitGatekeeper, GatekeeperConfig
from src.rsi.generator import (
    BrainAdapter,
    DiagnosticGuidedBrainAdapter,
    EvolutionOrchestrator,
    HypothesisGenerator,
    OpenAICompatibleBrainAdapter,
    PlaybookCurator,
    RoundOutcome,
)
from src.rsi.memory import ExperimentMemory
from src.rsi.models import (
    DiagnosticReport,
    EVOLUTION_END_DATE,
    EVOLUTION_START_DATE,
    ExperimentRecord,
    GateCheck,
    GateReport,
    HypothesisSpec,
    LOCKBOX_START_DATE,
    PeriodSliceMetrics,
    WalkForwardFoldMetrics,
)

__all__ = [
    "EVOLUTION_START_DATE",
    "EVOLUTION_END_DATE",
    "LOCKBOX_START_DATE",
    "HypothesisSpec",
    "PeriodSliceMetrics",
    "WalkForwardFoldMetrics",
    "DiagnosticReport",
    "GateCheck",
    "GateReport",
    "ExperimentRecord",
    "ExperimentMemory",
    "DiagnosticEvaluator",
    "LockboxViolationError",
    "AntiOverfitGatekeeper",
    "GatekeeperConfig",
    "BrainAdapter",
    "DiagnosticGuidedBrainAdapter",
    "OpenAICompatibleBrainAdapter",
    "HypothesisGenerator",
    "PlaybookCurator",
    "EvolutionOrchestrator",
    "RoundOutcome",
    "render_cockpit_html",
    "write_cockpit_html",
]
