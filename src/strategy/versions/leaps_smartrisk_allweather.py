"""LEAPS + SmartRisk All-Weather 策略（QQQ LEAPS 实际利率版 + 25%/40% 动态全天候 3 资产多周期动量 Top-1）

在 `leaps_smartrisk_real_rate`（3-Tier SmartRisk + P0 快减仓 + DFII10 实际利率前瞻护栏）基础上，
叠加第四项**完全正交、极简低频、攻防预算联动**的全天候收益引擎（结合 10 年实测与 30 年长周期
通缩熊市压测最终定型为 **RSI Round 10 保守档 `r10_aw_bear_expand_40` / R10-A**）：

  ★ **全天候稳健层 (`SafeHavenSweep`)**：
    - **牛市/常态（`QQQ target > 0`）**：划定 **25% NLV 独立预算**（绝不侵占 QQQ LEAPS 3.0x 进攻上限，
      且当 QQQ LEAPS 急需加仓资金时自动优先卖 SHV → 再按需卖避险 ETF 让路）；
    - **熊市空仓期（`QQQ target == 0`）**：在正常 21 日月度冷却解锁后，将稳健层预算从 **25% 温和扩容至 40% NLV**
      （盘活滞胀熊市如 2022 的闲置资金，同时保留 **60% SHV/现金** 防御 2000–2001 / 2008 雷曼式通缩流动性通杀，
      避免将过高比例压在泡沫末期单一高波大宗资产上；严守 21 日冷却不接熊市初期飞刀）；
    - 从与纳指科技股宏观逻辑最正交的 **3 大非股抗滞胀/紧缩资产**（`GLD` 黄金 / `XLE` 能源 / `UUP` 美元）中，
      挑选同时满足 `现价 > SMA200` 且 **多周期等权动量 `[63d, 126d, 252d] > 0`** 的 **唯一最强资产 (`Top-1`)**；
    - 配合 **`8%` 偏离死区** 与 **21 交易日冷却锁**（每月最多调仓 1 次，满 21 日后逐日检视、满足条件立即响应）；
    - 3 者均未通过绝对趋势过滤时，稳健预算自动退回 `SHV` 拿无风险利息。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
一、核心金融逻辑（为什么定型在 40% 而非 60%？）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

1. **兼顾「滞胀红利（2022）」与「通缩流动性通杀防御（2000–2001 / 2008 / 2020-03）」**：
   - 30 年长周期压测（`1996 ~ 2026`）清晰暴露了无条件 `60%` 扩容的尾部隐患：在 2008 上半年股市走弱但原油/能源仍处泡沫末期时，
     `60%` 重仓单一高波 `XLE` 撞上下半年雷曼冲击，导致 2008 亏损翻倍、30 年 MaxDD 由 `-64.67%` 拉深至 `-68.77%`；
   - 将熊市扩容档位收敛至 **`40%`（R10-A 保守档）**，既保留了 10 年期/Lockbox 的显著 Sharpe 提升（Lockbox `54.82% / 1.58` vs R9-A `52.46% / 1.54`），
     又把通缩危机下单一商品的尾部暴露砍掉一半以上，始终留存 `≥60%` 现金/SHV 护城河。
2. **守住纯非股 3 资产（`GLD / XLE / UUP`）+ `Top-1` + `[63/126/252]` + `SMA200`**：
   - Round 08~10 系统性实证表明：混入美股高股息/防御股（`SCHD/XLV/XLP/XLI`）会污染低相关性（`+0.20 → +0.46`）并拖累 Sharpe；
     缩短 `SMA200` 或加 `3×ATR/4×ATR` 吊灯止损易被商品牛市中途洗盘震下车；
     只有 **纯非股 3 选 1 + `[63, 126, 252]` 严格等权平滑 + `SMA200` 宽高原 + 空仓温和扩容 40%** 实现了收益、回撤与极简度的最佳平衡。
3. **四层正交互补，零重叠**：
   - **层 1（方向与波动）**：3-Tier SmartRisk（动量 + Vol Target + VIX/VIX3M 恐慌熔断 + SMA200 熊市限幅）；
   - **层 2（执行速度）**：P0 不对称冷却期（减仓 0 天免冷却，加仓 5 个工作日防锯齿）；
   - **层 3（无风险实际贴现率）**：FRED `DFII10` 10Y TIPS 实际利率前瞻护栏（动量现裂痕 `score ≤ 6` 时封顶 2.0x）；
   - **层 4（跨资产全天候 + 熊市温和扩容引擎）**：`25% / 40%` 动态预算 `GLD/XLE/UUP` Top-1 多周期等权动量（极低换手、零魔法参数）。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
二、完整架构图
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌─────────────────────────────────────────────────────────────────────────┐
│ 【进攻引擎 · 主力 QQQ LEAPS Call（上限 3.0x，享有资金第一优先级）】       │
│   L0 7分动量 → Tier 3 Vol Target → Tier 1 VIX/VIX3M → Tier 2 SMA200     │
│   → Tier 4 FRED DFII10 实际利率刹车(≤6分封顶2.0x) → Vega Guard          │
│   → P0 不对称冷却期（减仓 0 天免冷却 / 加仓 5 个交易日）                 │
├─────────────────────────────────────────────────────────────────────────┤
│ 【稳健引擎 · 动态 25%→40% 预算全天候 3 资产（GLD / XLE / UUP）】          │
│   • 预算联动 : QQQ > 0x → 25% NLV；QQQ == 0x(熊市空仓) → 40% NLV         │
│   • 冷却约束 : 每次实际下单后锁 21 交易日（严守不破，防熊市初期接飞刀）   │
│   • 入选规则 : 现价 > SMA200  AND  等权[63/126/252日]动量 > 0 → Top-1    │
│   • 降频死区 : 偏离目标 ≥ 8% NLV 或目标归零时才下单（8.5年仅~69笔非QQQ） │
│   • 资金让路 : 仅当 QQQ LEAPS 当日有真实买单且现金+SHV耗尽时才让路       │
├─────────────────────────────────────────────────────────────────────────┤
│ 【现金锚 · SHV 短期美债 + ≥8% 现金缓冲】                                 │
│   牛市吸收闲置保证金，熊市保留 ≥60% SHV 兼顾通缩防御与 QQQ 反转子弹      │
└─────────────────────────────────────────────────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
三、六代进化全链路成绩对比（QQQ，同口径回测 & 终极盲测）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

┌──────────────────────┬───────────────┬──────────────┬──────────────┬─────────────────┬─────────────────┬────────────────────────────┐
│ 维度                 │ leaps_smartrisk│ fast_derisk │ real_rate    │ R8 (126d, 25%)  │ R9-A (多周期25%)│ R10-A (本版, 空仓扩容40%)  │
├──────────────────────┼───────────────┼──────────────┼──────────────┼─────────────────┼─────────────────┼────────────────────────────┤
│ 研发期 CAGR (16~24)* │ 61.11%        │ 62.11%       │ 62.38%       │ 64.63%          │ 64.47%          │ **67.16% (+6.05%)**        │
│ 研发期 MaxDD*        │ 25.21%        │ 24.32%       │ 24.32%       │ 22.58%          │ **21.82%**      │ 22.13% (-3.08%)            │
│ 研发期 Sharpe/Calmar*│ 1.83 / 2.42   │ 1.91 / 2.55  │ 1.92 / 2.56  │ 1.94 / 2.86     │ 1.94 / 2.95     │ **1.98 / 3.03**            │
│ Lockbox CAGR (25~26) │ 39.95%        │ 40.79%       │ 41.30%       │ 51.28%          │ 52.46%          │ **54.82% (+14.87%)**       │
│ Lockbox MaxDD        │ 22.53%        │ 23.71%       │ 23.18%       │ 23.53%          │ **21.71%**      │ 22.81% (+0.28%)            │
│ Lockbox Sharpe/Calmar│ 1.19 / 1.77   │ 1.28 / 1.72  │ 1.29 / 1.78  │ 1.52 / 2.18     │ 1.54 / 2.42     │ **1.58 (+0.39) / 2.40**    │
└──────────────────────┴───────────────┴──────────────┴──────────────┴─────────────────┴─────────────────┴────────────────────────────┘
*注：R8 / R9-A / R10-A 研发期口径均为 `lot_size=1` 修复后的同台实测口径；选择 40% 而非 60% 系基于 30 年长周期通缩危机回撤优先考量。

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
   - 风控配置: config/trading/leaps_smartrisk_allweather.yaml（单笔 50% / 单日总额 90%，完整覆盖 40%→40% 同日切换）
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
    """Round 10 稳健定型版全天候 3 资产 Top-1 动态预算配置（r10_aw_bear_expand_40 / R10-A）。"""
    return SafeHavenSweepConfig(
        enabled=True,
        mode="cross_asset",
        universe=["GLD", "XLE", "UUP"],
        dedicated_budget_pct=0.25,          # 常态/牛市：25% NLV 独立预算槽位（不压低 QQQ 3.0x 上限）
        bear_budget_pct=0.40,               # 熊市空仓期（QQQ==0）：月度温和扩容至 40% NLV（保留 60% SHV 防通缩通杀）
        bear_budget_qqq_threshold=0.0,      # 仅当 QQQ 完全空仓 (target_pct == 0.0) 时扩容
        bear_trigger_rebalance=False,       # 严守 21 日月度冷却，防止熊市初期流动性通杀接飞刀
        only_when_qqq_defensive=False,      # 全天候常驻，避免防御切换两头打脸
        momentum_lookback=126,              # 兜底字段（启用 momentum_lookbacks 后按多周期等权计算）
        momentum_lookbacks=[63, 126, 252],  # 季+半年+年严格等权平滑动量（消除单点基期噪音，零魔法权重）
        trend_sma_period=200,               # SMA200 宽高原年线绝对趋势滤网（跌破自动转 SHV）
        top_k=1,                            # 极简 Top-1 单持仓（杜绝低波 UUP 稀释 #1 主升浪）
        vol_lookback=60,
        rebalance_frequency=21,             # 月度冷却锁（每次实际下单后至少间隔 21 交易日，满后逐日检视）
        min_trade_pct=0.08,                 # 8% NLV 调仓死区（极低频换手）
    )


@dataclass
class LeapsSmartRiskAllWeatherConfig(LeapsSmartRiskRealRateConfig):
    """LEAPS SmartRisk All-Weather 配置（继承 Real-Rate 全量配置并固化 25%/40% 动态全天候稳健层）。"""

    name: str = "leaps_smartrisk_allweather"
    safe_haven_sweep: SafeHavenSweepConfig = field(
        default_factory=_default_allweather_safe_haven
    )


class LeapsSmartRiskAllWeatherStrategy(LeapsSmartRiskRealRateStrategy):
    """LEAPS SmartRisk All-Weather 实盘策略（对应 RSI Round 10 稳健定型版 r10_aw_bear_expand_40）。"""

    def __init__(self, config: LeapsSmartRiskAllWeatherConfig | None = None) -> None:
        super().__init__(config or LeapsSmartRiskAllWeatherConfig())
