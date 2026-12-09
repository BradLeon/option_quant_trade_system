"""LEAPS + SmartRisk Real-Rate 策略（P0 快减仓 + 10Y TIPS 实际利率前瞻护栏）

在 `leaps_smartrisk`（3-Tier 风控基准）基础上，叠加两项**正交互补、零重叠**的极简结构升级
（对应 RSI Round 03 优胜策略 `r03_real_rate_dfii10_p0`）：
  1. **执行层 — P0 不对称冷却期 (`ExecutionGuard`)**：风险降仓跳过冷却期立即执行，加仓保留 5 个交易日冷却；
  2. **前瞻定价层 — 10Y TIPS 实际利率护栏 (`DFII10`)**：当真实贴现率处于高位且快速上行、
     同时股市动量出现首道裂痕（`score <= 6`）时，将最高杠杆温和封顶至 `2.0x`。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
一、核心金融逻辑（为什么“正交互补 + 极简”效果最好）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. **原版 3-Tier 风控的盲区**：
   - Tier 1 (`VIX/VIX3M`) 只管突发恐慌，Tier 2 (`SMA200`) 只管长周期深熊，Tier 3 (`20/VIX`) 在 VIX≤20 时休眠；
   - 当通胀与加息预期升温时，**10 年期 TIPS 实际利率 (`DFII10`)** 会领先于美联储议息落地数周至数月飙升。
     对长久期科技股与 LEAPS Call 而言，真正杀估值的不是名义利率本身，而是**扣掉通胀后的真实贴现率 (`DFII10`)**：
     - 2020~2021 零利率 QE 牛市：`DFII10 ≈ -1.0%`（负实际利率），护栏 **100% 休眠，零误伤**；
     - 2018 Q4 / 2022 暴力加息 / 2023 秋美债破 5%：`DFII10` 飙破 `+1.0% ~ +2.4%` 且 60 日急升 ≥ 35bps，
       护栏精准提前把杠杆从 `3.0x` 温和压至 `2.0x`；
2. **条件化趋势确认 (`max_momentum_score = 6`)**：
   - 宏观前瞻指标只负责衡量**“市场脆弱度”**，不在动量满分 (`score = 7`) 的强增长牛市中逆势封顶；
   - 一旦价格/均线出现首道裂痕（`score <= 6`），`DFII10` 护栏立刻介入；
3. **执行层与前瞻层完全正交**：
   - 前瞻层 (`DFII10`) 决定“高实际利率压力期把上限压到 2.0x”；
   - 执行层 (P0 快减仓) 决定“无论何种诱因触发减仓（含非利率类黑天鹅），绝不被 5 日冷却期锁死刹车”。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
二、完整风控与执行架构（3-Tier 基准 + 前瞻实际利率 + P0 快减仓）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌─────────────────────────────────────────────────────────────┐
│ L0  7 分动量信号: SMA20/50/200 + MOM20/60 → raw_target(0-3x) │
├─────────────────────────────────────────────────────────────┤
│ Tier 3: Vol Target (Opt-C 钝化常态波动率缩放)                 │
│   vol_scalar = min(1.0, 20.0 / VIX)                          │
├─────────────────────────────────────────────────────────────┤
│ Tier 1: Panic Circuit Breaker (恐慌熔断)                     │
│   VIX/VIX3M ≥ 1.15 → target=0；∈[1.05,1.15) 或 5日涨>10 → 1x│
├─────────────────────────────────────────────────────────────┤
│ Tier 2: Bear Market Limiter (结构性慢熊限幅)                 │
│   SMA200 下行 → cap 1.0x；价格 < SMA200 → 再 × 0.5           │
├─────────────────────────────────────────────────────────────┤
│ ★ Tier 4: Forward Bond Real-Rate Guard (10Y 实际利率前瞻):   │
│   条件: DFII10 ≥ 1.0%  AND  DFII10 > SMA50(DFII10)           │
│         AND  DFII10 60日涨幅 ≥ +35bps                        │
│         AND  动量出现裂痕 (momentum_score ≤ 6)               │
│   动作: target_pct = min(target_pct, 2.0x)                   │
│   (若在线 FRED 临时不可达，自动中性透传，绝不误清仓)          │
├─────────────────────────────────────────────────────────────┤
│ Vega Guard: VIX > 1.3 × SMA20(VIX) → 立即减仓 50%            │
├─────────────────────────────────────────────────────────────┤
│ ★ P0 Execution Guard (不对称再平衡冷却期):                   │
│   • 风险降仓 (delta < -0.25x): 冷却期 = 0（立即执行减仓）    │
│   • 进攻加仓 (delta > +0.25x): 冷却期 = 5 个工作日（防锯齿） │
└─────────────────────────────────────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
三、与原版及前代策略对比
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌──────────────────────┬────────────────┬───────────────────┬──────────────────────────┐
│ 维度                 │ leaps_smartrisk│ fast_derisk (R02) │ real_rate (本版, R03)    │
├──────────────────────┼────────────────┼───────────────────┼──────────────────────────┤
│ 研发期 CAGR (16~24)  │ 61.11%         │ 62.11% (+1.00%)   │ 62.38% (+1.28%)          │
│ 研发期 MaxDD         │ 25.21%         │ 24.32% (-0.89%)   │ 24.32% (-0.89%)          │
│ 研发期 Sharpe/Calmar │ 1.83 / 2.42    │ 1.91 / 2.55       │ 1.92 (+0.10) / 2.56      │
│ 牛市跟涨率           │ 100.0%         │ 104.7%            │ 105.7%                   │
│ Lockbox CAGR (25~26) │ 39.95%         │ 40.79% (+0.84%)   │ 41.30% (+1.35%)          │
│ Lockbox MaxDD        │ 22.53%         │ 23.71% (+1.18%)   │ 23.18% (+0.65%)          │
│ Lockbox Sharpe/Calmar│ 1.19 / 1.77    │ 1.28 / 1.72       │ 1.29 (+0.10) / 1.78 (+0.01)│
│ 在线数据源           │ IBKR (+Yahoo)  │ IBKR (+Yahoo)     │ IBKR (+Yahoo) + FRED DFII10│
└──────────────────────┴────────────────┴───────────────────┴──────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
四、使用方式（回测 & Paper / 实盘）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. 回测:
   uv run backtest run -n "QQQ_real_rate" -s 2016-06-01 -e 2024-12-31 \
     -S QQQ -B QQQ --skip-download --strategy-version leaps_smartrisk_real_rate

2. Paper / 实盘（先 dry-run 核对 VIX3M、DFII10 在线数据与目标仓位，再加 --execute）:
   uv run optrade strategy run -s leaps_smartrisk_real_rate -S QQQ -v
   uv run optrade strategy run -s leaps_smartrisk_real_rate -S QQQ --execute --push

3. 配套风控配置 & 环境变量:
   - 风控配置: config/trading/leaps_smartrisk_real_rate.yaml
   - 环境变量: `.env` 中配置 `FRED_API_KEY`（用于在线实时拉取 FRED `DFII10`）

Registry 名称: "leaps_smartrisk_real_rate"
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.strategy.signals.macro_valuation import BondPricingModulatorConfig
from src.strategy.versions.leaps_macro_smartrisk import (
    ExecutionGuardConfig,
    LeapsMacroSmartRiskConfig,
    LeapsMacroSmartRiskStrategy,
)


def _default_fast_derisk_guard() -> ExecutionGuardConfig:
    """P0 执行层不对称冷却期：减仓免冷却立即响应，加仓保留 5 个交易日冷却防锯齿。"""
    return ExecutionGuardConfig(
        enabled=True,
        fast_derisk_bypass_cooldown=True,
        rebalance_up_threshold=0.25,
        rebalance_down_threshold=0.25,
        add_cooldown_days=5,
    )


def _default_real_rate_guard() -> BondPricingModulatorConfig:
    """Tier 4 前瞻实际利率护栏：仅启用 10Y TIPS 实际利率 (DFII10) 单通道 + 趋势裂痕确认。"""
    return BondPricingModulatorConfig(
        enabled=True,
        lookback_days=60,          # 60 交易日（约 1 季度）衡量实际利率趋势性上行
        sma_days=50,               # 需站上 50 日均线确认上行趋势
        use_dgs2=False,
        use_real_rate=True,        # 仅开启 10Y 实际利率通道（简单、正交、零噪音叠加）
        real_rate_hike_bps=0.35,   # 60 日实际利率飙升 >= +35bps
        real_rate_min_level=1.0,   # 实际利率绝对水平 >= +1.0%（负实际利率牛市完全休眠）
        use_breakeven=False,
        use_credit_spread=False,
        min_signals_for_mild=1,
        min_signals_for_severe=2,
        mild_cap=2.0,              # 温和封顶 2.0x（保留大部分牛市复利，控制高位回撤）
        severe_cap=1.5,
        max_momentum_score=6,      # 动量满分 (score=7) 时暂缓封顶，趋势初现裂痕 (<=6) 才介入
    )


@dataclass
class LeapsSmartRiskRealRateConfig(LeapsMacroSmartRiskConfig):
    """LEAPS + SmartRisk Real-Rate 策略配置（R03 优胜版本 `r03_real_rate_dfii10_p0`）。"""

    name: str = "leaps_smartrisk_real_rate"

    # P0 执行层：减仓免冷却，加仓保留 5 个交易日冷却
    execution_guard: ExecutionGuardConfig = field(
        default_factory=_default_fast_derisk_guard
    )

    # Tier 4 债市前瞻定价层：10Y TIPS 实际利率 (DFII10) 单因子 + 趋势裂痕确认
    forward_bond: BondPricingModulatorConfig = field(
        default_factory=_default_real_rate_guard
    )


class LeapsSmartRiskRealRateStrategy(LeapsMacroSmartRiskStrategy):
    """LEAPS + SmartRisk Real-Rate 实盘/回测统一策略实现。

    每日执行顺序：
    1. L0 动量 + Tier 3 波动率缩放 + Tier 1 VIX/VIX3M 恐慌熔断 + Tier 2 SMA200 慢熊限幅；
    2. Tier 4 前瞻实际利率 (`DFII10`) 检查：若 `momentum_score <= 6` 且 `DFII10 >= 1.0%`、
       高于 50 日均线、60 日涨幅 `>= +35bps`，则将目标杠杆温和封顶至 `2.0x`；
       （若实盘在线拉取 FRED `DFII10` 临时失败，自动返回 `no_data` 中性透传，不误伤持仓）；
    3. P0 不对称再平衡执行：降杠杆跳过冷却期立即卖出减仓，增杠杆遵守 5 个工作日冷却期
       （实盘每日无状态运行由 `LiveStrategyExecutor._restore_strategy_state()` 从 `OrderStore` 自动恢复）。
    """

    def __init__(self, config: LeapsSmartRiskRealRateConfig | None = None) -> None:
        super().__init__(config or LeapsSmartRiskRealRateConfig())
