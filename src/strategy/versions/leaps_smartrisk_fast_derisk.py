"""LEAPS + SmartRisk Fast-Derisk 策略（不对称冷却期增强版：慢加仓、快减仓）

在 `leaps_smartrisk`（3-Tier 风控基准）基础上，仅新增 1 项零魔数阈值的结构性执行优化：
  **Execution Guard (P0)：风险降仓跳过冷却期（Fast-Derisk Bypass Cooldown）**

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
一、为什么需要这一版（暴露的物理痛点）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

原版 `leaps_smartrisk`（继承自 `momentum_mixed_v2`）的再平衡机制存在一个对称性缺陷：
  加仓（进攻）与减仓（防守）共用同一个 `min_rebalance_interval = 5` 个交易日冷却期。

这会导致以下致命场景（在 2016–2024 研发期与 2025–2026 Lockbox 样本外均反复出现）：
  - T 日刚触发一次加仓（例如杠杆从 1.5x 加到 2.0x），刷新 `_last_rebalance_date = T`；
  - T+1 ~ T+4 日突发利空或技术破位，动量/风控模型已把 `target_pct` 骤降至 1.0x 甚至 0.5x；
  - 但由于 5 个交易日冷却期未满，**减仓刹车被强制锁死**，账户被迫顶着高杠杆硬扛整段连续急跌，
    直到 T+5 日解锁才在地板价集中割肉。

遵循机构风控公理 **"Slow to Add, Fast to Cut"（慢加仓、快减仓）**：
  - **减仓 / 降杠杆**（`target_pct < current_pct - 0.25`）：跳过冷却期限制，**当日立即执行**；
  - **加仓 / 增杠杆**（`target_pct > current_pct + 0.25`）：继续严格遵守 **5 个交易日冷却期**，
    防止刚减仓完次日反弹又立刻追高（依然防锯齿磨损）。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
二、完整风控与执行架构（3-Tier 信号层 + P0 执行层）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌─────────────────────────────────────────────────────────────┐
│ L0  7 分动量信号: SMA20/50/200 + MOM20/60 → raw_target(0-3x) │
├─────────────────────────────────────────────────────────────┤
│ Tier 3: Vol Target (Opt-C 钝化常态波动率缩放)                 │
│   vol_scalar = min(1.0, 20.0 / VIX)                          │
│   VIX ≤ 20 保持 1.0x；VIX > 20 平滑压降杠杆                  │
├─────────────────────────────────────────────────────────────┤
│ Tier 1: Panic Circuit Breaker (恐慌熔断)                     │
│   VIX / VIX3M ≥ 1.15 → target = 0 (严重倒挂，全清仓)         │
│   VIX / VIX3M ∈ [1.05, 1.15) → cap 1.0x (温和倒挂)           │
│   VIX 5日涨幅 > 10点 → cap 1.0x (闪崩急拉)                   │
├─────────────────────────────────────────────────────────────┤
│ Tier 2: Bear Market Limiter (结构性慢熊限幅)                 │
│   SMA200 下行 (vs 20日前) → cap 1.0x                         │
│   价格 < SMA200 → 在 Tier 2 cap 基础上再 × 0.5               │
├─────────────────────────────────────────────────────────────┤
│ Vega Guard (独立风控退出):                                   │
│   VIX > 1.3 × SMA20(VIX) → 立即减仓 50% 防 Vol Crush         │
├─────────────────────────────────────────────────────────────┤
│ ★ P0 Execution Guard (本版核心升级 — 不对称再平衡冷却期):    │
│   • 风险降仓 (delta_pct < -0.25): min_rebalance_interval = 0 │
│     → 绕过冷却期立即减仓，绝不锁死刹车                       │
│   • 进攻加仓 (delta_pct > +0.25): min_rebalance_interval = 5 │
│     → 保留 5 个工作日冷却期，防止震荡追高磨损                │
│   • 注: 减仓成交后仍会刷新 _last_rebalance_date，因此减仓后  │
│     5 天内不会盲目追回加仓，但若次日继续恶化仍可继续快减仓   │
└─────────────────────────────────────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
三、与原版 `leaps_smartrisk` 的差异对比
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌──────────────────────┬────────────────────┬────────────────────────────┐
│ 维度                 │ leaps_smartrisk    │ leaps_smartrisk_fast_derisk│
├──────────────────────┼────────────────────┼────────────────────────────┤
│ L0 + Tier 1/2/3 风控 │ 完全一致           │ 完全一致                   │
│ Tier 4 宏观/估值模块 │ 关闭               │ 关闭（零额外数据源依赖）   │
│ 加仓阈值 / 加仓冷却  │ +0.25x / 5 交易日  │ +0.25x / 5 交易日（不变）  │
│ 减仓阈值 / 减仓冷却  │ -0.25x / 5 交易日  │ -0.25x / 0 交易日（即时）  │
│ 实盘在线数据依赖     │ QQQ/VIX/VIX3M/SHV  │ QQQ/VIX/VIX3M/SHV（一致）  │
│ 实盘跨日冷却状态恢复 │ OrderStore 近14天  │ OrderStore 近14天（兼容）  │
│ 新增拟合参数数量     │ —                  │ 0 个连续魔数（纯布尔机制） │
└──────────────────────┴────────────────────┴────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
四、RSI 进化全链路验证成绩（候选 ID: r02_p0_fast_derisk）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- 研发期 (QQQ 2016-06-01 ~ 2024-12-31):
  CAGR 62.11% (+1.00%) | MaxDD 24.32% (回撤收窄 -0.89%) |
  Sharpe 1.91 (+0.08)  | Calmar 2.55 (+0.13) | 连过 Gate 1~3（含 ±15% 高原与 SPY 跨标的）
- 封存保险柜 Lockbox (QQQ 2025-01-01 ~ 2026-11-30，样本外一次盲测通过):
  CAGR 40.79% (+0.84%) | MaxDD 23.71% (+1.18%) | Sharpe 1.28 (+0.08) | Calmar 1.72

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
五、使用方式（回测 & Paper / 实盘）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. 回测:
   uv run backtest run -n "QQQ_fast_derisk" -s 2016-06-01 -e 2024-12-31 \
     -S QQQ -B QQQ --skip-download --strategy-version leaps_smartrisk_fast_derisk

2. Paper / 实盘（先 dry-run 核对信号与 VIX/VIX3M，再加 --execute）:
   uv run optrade strategy run -s leaps_smartrisk_fast_derisk -S QQQ -v
   uv run optrade strategy run -s leaps_smartrisk_fast_derisk -S QQQ --execute --push

3. 配套实盘风控配置:
   config/trading/leaps_smartrisk_fast_derisk.yaml

Registry 名称: "leaps_smartrisk_fast_derisk"
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.strategy.versions.leaps_macro_smartrisk import (
    ExecutionGuardConfig,
    LeapsMacroSmartRiskConfig,
    LeapsMacroSmartRiskStrategy,
)


def _default_fast_derisk_guard() -> ExecutionGuardConfig:
    """构造 P0 不对称冷却期默认配置（减仓免冷却，加仓保持 5 交易日冷却与 0.25x 死区）。"""
    return ExecutionGuardConfig(
        enabled=True,
        fast_derisk_bypass_cooldown=True,   # 核心机制：风险降仓跳过冷却期，立即执行
        rebalance_up_threshold=0.25,        # 加仓偏离阈值：与原版 leaps_smartrisk 保持一致
        rebalance_down_threshold=0.25,      # 减仓偏离阈值：与原版 leaps_smartrisk 保持一致
        add_cooldown_days=5,                # 加仓冷却期：保留 5 个交易日，防止震荡追高
    )


@dataclass
class LeapsSmartRiskFastDeriskConfig(LeapsMacroSmartRiskConfig):
    """LEAPS + SmartRisk Fast-Derisk 策略配置。

    说明：
    - 继承自 `LeapsMacroSmartRiskConfig`（进而继承 `LeapsSmartRiskConfig` 全部 3-Tier 参数）；
    - 默认仅开启 `execution_guard` 的 P0 不对称冷却期（减仓免冷却）；
    - `liquidity` / `valuation` / `erp` 三个 Tier 4 宏观估值插槽默认保持关闭，
      保证实盘零额外外部数据源依赖，且结构极简抗过拟合。
    """

    name: str = "leaps_smartrisk_fast_derisk"

    # P0 执行层不对称风控：减仓立即响应，加仓保留 5 日冷却
    execution_guard: ExecutionGuardConfig = field(
        default_factory=_default_fast_derisk_guard
    )


class LeapsSmartRiskFastDeriskStrategy(LeapsMacroSmartRiskStrategy):
    """LEAPS + SmartRisk Fast-Derisk 策略实现。

    核心执行链路（每日 `generate_signals`）：
    1. `on_day_start`: 记录当日净值、现金与 VIX 历史；
    2. `compute_exit_signals`:
       a) 执行 3-Tier SmartRisk 过滤（L0 动量 → Tier 3 波动率缩放 → Tier 1 恐慌熔断 → Tier 2 SMA200 慢熊）
          得到当日目标杠杆 `target_pct`；
       b) 依次检查全退出（`target == 0`）、LEAPS DTE 滚仓（`<= 90` 天）与 Vega Guard（VIX 脉冲减仓 50%）；
       c) 进入再平衡判定时，由 `ExecutionGuardConfig` 按方向动态切换冷却期：
          - 当 `target_pct < current_pct`（风险降仓）：临时将 `min_rebalance_interval` 置为 `0`，
            即使昨天刚加仓过，只要偏离超过 `0.25x` 就立即卖出多余 LEAPS 合约降杠杆；
          - 当 `target_pct >= current_pct`（进攻加仓）：沿用 `add_cooldown_days = 5` 个工作日冷却期，
            在实盘无状态每日运行模式下，通过 `LiveStrategyExecutor._restore_strategy_state()`
            从 `OrderStore` 近 14 天订单自动恢复上次调仓日期 `_last_rebalance_date`；
    3. `compute_entry_signals`: 处理新开仓、滚仓补仓与加仓买入信号，并由 `CashSweepMixin` 自动管理闲置资金买入/卖出 `SHV`。
    """

    def __init__(self, config: LeapsSmartRiskFastDeriskConfig | None = None) -> None:
        super().__init__(config or LeapsSmartRiskFastDeriskConfig())
