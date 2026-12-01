"""LEAPS + SmartRisk All-Weather 策略（QQQ LEAPS 实际利率版 + 25% 独立全天候 3 资产 Top-1 稳健层）

在 `leaps_smartrisk_real_rate`（3-Tier SmartRisk + P0 快减仓 + DFII10 实际利率前瞻护栏）基础上，
叠加第四项**完全正交、极简低频**的全天候收益引擎（对应 RSI Round 08 优胜策略
`r08_clean_gld_xle_uup_top1_bud25`）：

  ★ **全天候稳健层 (`SafeHavenSweep`)**：
    - 为非美股正交资产划定固定 **25% NLV 独立预算**（绝不侵占 QQQ LEAPS 3.0x 进攻上限，
      且当 QQQ LEAPS 急需加仓资金时自动优先卖 SHV → 再按需卖避险 ETF 让路）；
    - 从与纳指科技股宏观逻辑最正交的 **3 大抗滞胀/紧缩资产**（`GLD` 黄金 / `XLE` 能源 / `UUP` 美元）中，
      每月（21 交易日）挑选同时满足 `现价 > SMA200` 且 `126日动量 > 0` 的 **唯一最强资产 (`Top-1`)**；
    - 配合 **`8%` 偏离死区**，彻底消除碎片调仓（8.5 年非 QQQ 仅 ~48 笔，2025~2026 Lockbox 仅 4 笔！）；
    - 3 者均未通过绝对趋势过滤时，25% 预算自动退回 `SHV` 拿无风险利息。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
一、核心金融逻辑（为什么是「极简 Top-1」而不是 Top-2 / 多通道？）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. **彻底盘活 LEAPS 天然闲置现金，不牺牲 QQQ 牛市弹性**：
   - QQQ LEAPS Call 通常仅占用 30%~60% 保证金即可撬动 2.0x~3.0x 敞口，账户长期留存 40%~100% 闲置资金；
   - 原版策略把这部分钱全部静态停在 `SHV`（仅吃无风险利息）；本版划出 **25% NLV 独立预算** 常驻非股强趋势资产，
     其余闲置资金继续留在 `SHV` + ≥8% 现金缓冲，既不抢 QQQ 的钱，又在 2022 熊市与 2025~2026 黄金/能源大周期创造独立 Alpha。
2. **为什么选 `GLD / XLE / UUP` 的 `Top-1`（而非 `Top-2` + 波动率倒数）**：
   - 美元指数 `UUP` 年化波动率仅 ~6%，而黄金/能源波动率 ~15%~20%；若用 `Top-2` 波动率倒数加权，
     只要 `UUP` 排进第 2 名就会抢走 70%~81% 的稳健预算，严重稀释第 1 名黄金/能源主升浪；
   - `Top-1` 极简集中范式彻底避开了低波稀释陷阱，且账户最多只同时持有 `QQQ LEAPS + 1 只非股 ETF + SHV`，
     实盘管理最省心、2 年 Lockbox 非 QQQ 仅交易 4 笔（精准拿满 15 个月黄金主升浪 +77%，再无缝切换能源 `XLE`）。
3. **四层正交互补，零重叠**：
   - **层 1（方向与波动）**：3-Tier SmartRisk（动量 + Vol Target + VIX/VIX3M 恐慌熔断 + SMA200 熊市限幅）；
   - **层 2（执行速度）**：P0 不对称冷却期（减仓 0 天免冷却，加仓 5 个工作日防锯齿）；
   - **层 3（无风险实际贴现率）**：FRED `DFII10` 10Y TIPS 实际利率前瞻护栏（动量现裂痕 `score ≤ 6` 时封顶 2.0x）；
   - **层 4（跨资产全天候第二收益源）**：25% 独立预算 `GLD/XLE/UUP` Top-1 慢动量（与 QQQ 低相关、极低换手）。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
二、完整架构图
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌─────────────────────────────────────────────────────────────────────┐
│ 【进攻引擎 · 主力 QQQ LEAPS Call（上限 3.0x，享有资金第一优先级）】   │
│   L0 7分动量 → Tier 3 Vol Target → Tier 1 VIX/VIX3M → Tier 2 SMA200 │
│   → Tier 4 FRED DFII10 实际利率刹车(≤6分封顶2.0x) → Vega Guard      │
│   → P0 不对称冷却期（减仓 0 天免冷却 / 加仓 5 个交易日）             │
├─────────────────────────────────────────────────────────────────────┤
│ 【稳健引擎 · 25% NLV 独立预算全天候 3 资产（GLD / XLE / UUP）】      │
│   • 调仓周期 : 每 21 个交易日（实盘按 OrderStore 跨日恢复冷却）       │
│   • 入选规则 : 现价 > SMA200  AND  126日收益率 > 0 → 取 Top-1 最强   │
│   • 降频死区 : 偏离目标 ≥ 8% NLV 或目标归零时才下单（年均 ~2~6 笔）  │
│   • 资金让路 : 仅当 QQQ LEAPS 当日有真实买单且现金+SHV耗尽时才让路   │
├─────────────────────────────────────────────────────────────────────┤
│ 【现金锚 · SHV 短期美债 + ≥8% 现金缓冲】                             │
│   吸收剩余闲置现金与无趋势期稳健预算，满足 AccountRiskGuard 底线     │
└─────────────────────────────────────────────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
三、四代进化全链路成绩对比（QQQ，同口径回测 & 终极盲测）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌──────────────────────┬────────────────┬───────────────┬───────────────┬─────────────────────────────┐
│ 维度                 │ leaps_smartrisk│ fast_derisk   │ real_rate     │ allweather (本版, Round 08) │
├──────────────────────┼────────────────┼───────────────┼───────────────┼─────────────────────────────┤
│ 研发期 CAGR (16~24)  │ 61.11%         │ 62.11%        │ 62.38%        │ **66.76% (+5.65%)**         │
│ 研发期 MaxDD         │ 25.21%         │ 24.32%        │ 24.32%        │ **21.81% (-3.40%)**         │
│ 研发期 Sharpe/Calmar │ 1.83 / 2.42    │ 1.91 / 2.55   │ 1.92 / 2.56   │ **1.99 (+0.16) / 3.06**     │
│ Lockbox CAGR (25~26) │ 39.95%         │ 40.79%        │ 41.30%        │ **51.28% (+11.42%)**        │
│ Lockbox MaxDD        │ 22.53%         │ 23.71%        │ 23.18%        │ 23.53% (+1.00%)             │
│ Lockbox Sharpe/Calmar│ 1.19 / 1.77    │ 1.28 / 1.72   │ 1.29 / 1.78   │ **1.52 (+0.33) / 2.18**     │
│ 2年非QQQ稳健订单数   │ 0              │ 0             │ 0             │ **仅 4 笔（GLD 2 + XLE 2）**│
└──────────────────────┴────────────────┴───────────────┴───────────────┴─────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
四、使用方式（回测 & Paper / 实盘）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. 回测:
   uv run backtest run -n "QQQ_allweather" -s 2016-06-01 -e 2024-12-31 \
     -S QQQ -S GLD -S XLE -S UUP -B QQQ --skip-download \
     --strategy-version leaps_smartrisk_allweather

2. Paper / 实盘（LiveStrategyExecutor 会自动追加 SHV/GLD/XLE/UUP 行情，只需传 -S QQQ）:
   uv run optrade strategy run -s leaps_smartrisk_allweather -S QQQ -v
   uv run optrade strategy run -s leaps_smartrisk_allweather -S QQQ --execute --push

3. 配套风控配置 & 环境变量:
   - 风控配置: config/trading/leaps_smartrisk_allweather.yaml
   - 环境变量: `.env` 中配置 `FRED_API_KEY`（用于在线实时拉取 FRED `DFII10`）

Registry 名称: "leaps_smartrisk_allweather"
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.strategy.versions.leaps_macro_smartrisk import SafeHavenSweepConfig
from src.strategy.versions.leaps_smartrisk_real_rate import (
    LeapsSmartRiskRealRateConfig,
    LeapsSmartRiskRealRateStrategy,
)


def _default_allweather_safe_haven() -> SafeHavenSweepConfig:
    """Round 08 优胜全天候 3 资产 Top-1 稳健层配置（r08_clean_gld_xle_uup_top1_bud25）。"""
    return SafeHavenSweepConfig(
        enabled=True,
        mode="cross_asset",
        universe=["GLD", "XLE", "UUP"],
        dedicated_budget_pct=0.25,          # 25% NLV 独立预算槽位（不压低 QQQ 3.0x 上限）
        only_when_qqq_defensive=False,      # 全天候常驻，避免防御切换两头打脸
        momentum_lookback=126,              # ~6 个月慢动量排名（低噪音）
        trend_sma_period=200,               # SMA200 绝对趋势滤网（跌破自动转 SHV）
        top_k=1,                            # 极简 Top-1 单持仓（杜绝低波 UUP 稀释 #1 主升浪）
        vol_lookback=60,
        rebalance_frequency=21,             # 月度调仓（21 交易日，实盘跨日持久化恢复）
        min_trade_pct=0.08,                 # 8% NLV 调仓死区（年均仅 ~2~6 笔）
    )


@dataclass
class LeapsSmartRiskAllWeatherConfig(LeapsSmartRiskRealRateConfig):
    """LEAPS SmartRisk All-Weather 配置（继承 Real-Rate 全量配置并固化 25% 全天候 3 资产稳健层）。"""

    name: str = "leaps_smartrisk_allweather"
    safe_haven_sweep: SafeHavenSweepConfig = field(
        default_factory=_default_allweather_safe_haven
    )


class LeapsSmartRiskAllWeatherStrategy(LeapsSmartRiskRealRateStrategy):
    """LEAPS SmartRisk All-Weather 实盘策略（对应 RSI Round 08 优胜候选 r08_clean_gld_xle_uup_top1_bud25）。"""

    def __init__(self, config: LeapsSmartRiskAllWeatherConfig | None = None) -> None:
        super().__init__(config or LeapsSmartRiskAllWeatherConfig())
