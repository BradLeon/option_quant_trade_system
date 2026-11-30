# RSI 量化策略自主进化框架设计文档 (`src/rsi/`)

> **定位**：面向个人量化研究者的、可本地持续运行的 **RSI（Recursive Self-Improvement，递归自我改进）策略进化系统**。  
> **核心铁律**：① 人类保留提案勾选、Lockbox 开柜、实盘上线三大关键节点拍板权；② 绝不自动修改 `config/trading/` 实盘配置；③ 严守防过拟合门禁与 `2025-01-01` 保险柜硬隔离。

---

## 1. 架构总览：四角色闭环 + 人类决策权

```
                       ┌──────────────────────────────────────┐
                       │   人机交互驾驶舱 (rsi studio / HTML)   │
                       │  勾选提案 · 看体检 · 管错题本 · 批上线 │
                       └────────┬────────────────────▲────────┘
                                │ 人工勾选/自定义     │ 5大面板实时渲染
                                ▼                    │
  ┌─────────────────────────────────────────────────────────────────────┐
  │ 角色 1: 出主意的大脑 (src/rsi/generator.py)                           │
  │   读取错题本 (playbook.md) + 体检痛点 + 离散参数白名单 → 生成结构化提案 │
  └─────────────────────────────┬───────────────────────────────────────┘
                                ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │ 角色 2: 体检老师 (src/rsi/evaluator.py)                              │
  │   研发期 (2016-06-01 ~ 2024-12-31) 对比基线 leaps_smartrisk          │
  │   产出: 绩效Δ · 危机/牛市切片 · 宏观×估值归因 · 净值/回撤/仓位/订单曲线 │
  │         + QQQ 真实市场催化归因（宏观/地缘/产业事件 + 量化辅助拆解）     │
  └─────────────────────────────┬───────────────────────────────────────┘
                                ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │ 角色 3: 防作弊监考官 (src/rsi/gatekeeper.py)                         │
  │   Gate 1 静态禁魔数+言行一致+防踏空 → Gate 2 滚动年度模拟考           │
  │   → Gate 3 ±15% 参数高原 + SPY 跨标的 → (人工确认后) Gate 4 Lockbox  │
  └─────────────────────────────┬───────────────────────────────────────┘
                                ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │ 角色 4: 错题本管理员 & 实验台账 (src/rsi/memory.py)                   │
  │   data/rsi/experiments.duckdb（实验/提案/审计/审批）+ playbook.md     │
  └─────────────────────────────────────────────────────────────────────┘
```

---

## 2. 数据层扩展（零未来函数 Point-in-Time）

为支持宏观流动性与估值分位数因子，数据层新增 3 个离线落盘数据管道（全部位于 `data/backtest/`）：

| 数据模块 | 下载脚本 | 输出文件 | 核心字段与防泄露设计 |
|---|---|---|---|
| **蛋卷指数估值与 ERP** | `scripts/download_danjuan_valuation.py` | `valuation_danjuan_raw.parquet`<br>`valuation_daily.parquet` | 拉取近 10 年 `NDX` / `SP500` 历史 PE-TTM（UTC+8 交易日对齐）；按日向前填充隐含 EPS 并用当日收盘价动态推算日频 `pe_ttm`、`erp = 1/pe_ttm - tnx_yield` 及严格仅用历史数据的 `pe_pct_3y/5y`、`erp_pct_3y/5y`。`DuckDBProvider.get_valuation_data()` 强制 `date <= as_of_date`。 |
| **宏观流动性代理** | `scripts/download_macro_liquidity.py` | `macro_daily.parquet` | 补充 Yahoo `^TNX`（10Y 美债）、`^IRX`（13 周国债政策利率代理）、`HYG`/`TLT`（信用利差代理）、`^VIX`/`^VIX3M` 及可选 FRED `DFF`/`DFII10`/`T10Y2Y`（FRED 不可达时自动平滑回退 `^IRX`）。 |
| **市场事件与雪球归因** | `scripts/download_xueqiu_attribution.py` | `xueqiu_attribution_events.parquet`<br>`xueqiu_attribution_events.json` | 免登录拉取雪球 `QQQ` 每日异动归因（`2024-06` 起），融合 `2016~2026` 已核验宏观/地缘/产业波段催化库与里程碑库，严格区分**真实市场因果**与**PE/EPS/美债数学拆解**。 |

---

## 3. 可插拔策略积木 (`LeapsMacroSmartRiskStrategy`)

实现在 `src/strategy/versions/leaps_macro_smartrisk.py`（注册名 `leaps_macro_smartrisk`），完全继承原版 `leaps_smartrisk.py`（**不改动基线一行代码**），默认所有插槽关闭时与基线行为 100% 一致：

1. **Tier 4 — 宏观流动性刹车 (`LiquidityModulator`)**：监控 10Y 美债 (`^TNX`) 水平、趋势均线、60 日涨幅与政策利率 (`DFF`/`^IRX`) 或高收益债信用利差 (`HYG/TLT`) 共振，收紧时压降最高杠杆上限。
2. **Tier 4 — 估值分位数温度计 (`ValuationModulator`)**：基于无未来函数的 `NDX`/`SP500` 3Y/5Y 滚动 PE-TTM 分位数，在极端泡沫区（如 ≥ 90%/95%）温和封顶杠杆。
3. **Tier 4 — 流动性 × 估值共振 (`ERPModulator`)**：基于股权风险溢价 `ERP = 1/PE_TTM - TNX` 滚动分位与利率压力确认（`require_rate_pressure=True`），防止在低利率牛市误杀上涨。
4. **条件化趋势确认 (`max_momentum_score`)**：可选为宏观/估值调节器设置趋势门槛（如 `max_momentum_score=6`），在动量满分 (`score=7`) 的强增长牛市暂缓封顶，一旦趋势出现裂痕 (`score <= 6`) 立即介入刹车。
5. **执行层不对称风控 (`ExecutionGuardConfig`)**：将加仓与减仓的再平衡死区和冷却期解耦，支持“**慢加仓**（提高加仓偏离门槛、拉长加仓冷却以过滤低 VIX 箱体锯齿磨损）+ **快减仓**（风险降仓绕过冷却期立即执行）”。

---

## 4. 四道防过拟合门禁 (`src/rsi/gatekeeper.py`)

所有候选策略在研发期（`2016-06-01 ~ 2024-12-31`）必须依次通过前三关，才有资格由人工审批开启终身唯一一次保险柜盲测：

| 关卡 | 检验内容 | 核心目的（为什么设计） |
|---|---|---|
| **Gate 1：静态参数与言行一致** | 最多启用 ≤ 2 个积木；全部参数必须落在 `src/rsi/models.py` 离散白名单网格内；交易笔数 ≥ 20；实际改善方向与假设 `expected_effect` 一致；牛市跟涨率 ≥ 85% | 杜绝凑魔数（如 `lookback=37`）、堆砌复杂规则、假装风控实则踏空牛市 |
| **Gate 2：滚动年度模拟考** | 逐年切片（2016~2024）对比基线：胜率/跑赢基准年份占比达标、单年最大回撤不得恶化超 5%、前后半段 Sharpe 衰减（`overfitting_score ≤ 0.60`） | 防止“全靠某一年运气暴富、其余年份都在拖后腿”的伪优胜策略 |
| **Gate 3：参数高原 + 跨标的** | 全部连续阈值统一施加 `±15%` 扰动后 Sharpe/Calmar 不得断崖崩塌；原参数不改直接迁移到 `SPY` 不得显著劣于基准 | 检验策略是站在宽阔的“参数高原”上（而非脆弱针尖），且具备跨指数泛化能力 |
| **Gate 4：Lockbox 终极盲测** | 封存区间 `2025-01-01 ~ 至今`；`DiagnosticEvaluator` 内置 `LockboxViolationError` 代码级硬锁；每个候选终身限开柜 **1 次**，开锁记录写入不可篡改 `lockbox_audit` 表 | 防止用近两年样本外数据反复调参导致的“隐形过拟合” |

---

## 5. 本机交互驾驶舱与 CLI 用法

### 启动方式

```bash
# 方式 1：启动本机免部署交互网页服务（默认 127.0.0.1:8765，支持网页内一键勾选并运行）
uv run rsi studio

# 方式 2：仅生成纯离线单文件 HTML 快照（零外部 CDN/外链，可直接双击打开或分享复盘）
uv run rsi render-html
```

### 完整 CLI 命令速查

| 命令 | 说明 |
|---|---|
| `uv run rsi studio [--port 8765] [--no-browser]` | 启动本机交互驾驶舱服务 |
| `uv run rsi init-baseline` | 运行基准策略 `leaps_smartrisk` 研发期体检并初始化错题本 |
| `uv run rsi status` | 查看当前累计试验数、提案数、最佳策略与保险柜状态，并刷新 HTML |
| `uv run rsi propose [--count 4]` | 基于错题本与体检痛点生成新一轮 `PENDING` 候选提案 |
| `uv run rsi run-selected --ids <id1> <id2>` | 仅运行人工勾选的候选提案（研发期回测 + 体检 + Gate 1~3） |
| `uv run rsi evolve [--rounds 1] [--count 3]` | 自动运行指定轮次研发期进化（不触碰 Lockbox） |
| `uv run rsi lockbox-verify <candidate_id>` | 为连过 Gate 1~3 的优胜候选开启唯一一次 Lockbox 盲测 |
| `uv run rsi playbook-add --title "..." --body "..."` | 手动向 `data/rsi/playbook.md` 写入投资经验或教训 |
| `uv run rsi refresh-charts` | 为历史实验无损补齐最新净值/回撤/仓位/订单曲线与市场归因（不增开 Lockbox） |
| `uv run rsi render-html [--output path]` | 导出单文件离线 HTML 快照（默认 `data/rsi/rsi_studio.html`） |

### 持久化文件说明（均在 `data/rsi/`，已 `.gitignore` 隔离）

- `data/rsi/experiments.duckdb`：存储 `experiments`（完整体检与门禁报告）、`proposals`（待审/已跑/跳过提案）、`lockbox_audit`（不可篡改开柜日志）、`promotion_decisions`（人工上线审批记录）。
- `data/rsi/playbook.md`：人类可读、大脑每轮必读的《错题本与经验手册》。
- `data/rsi/rsi_studio.html`：单文件离线可视化驾驶舱快照。

### 接入外部大模型（可选）

默认零 API Key 使用内置 `DiagnosticGuidedBrainAdapter`（或与 Agent 交互协作）。如需接入 OpenAI 兼容 LLM 自动提出假设与总结错题本，可配置环境变量：

```env
RSI_LLM_API_KEY=your_api_key
RSI_LLM_BASE_URL=https://api.openai.com/v1
RSI_LLM_MODEL=gpt-4o-mini
```

---

## 6. 日常迭代推荐工作流（严守防过拟合纪律）

1. **看体检找痛点**：在驾驶舱「🩺 策略体检单」查看最大痛点宏观环境（如 `TIGHTENING_HIGH_COMPRESSED`）、分歧波段与真实市场归因；
2. **沉淀纯机制教训**：将普适性机制教训（**不写入任何 Lockbox 具体日期或数值**）记入 `playbook.md`；
3. **大脑提案 + 人工勾选**：在「🧠 大脑提案与人工拍板」勾选最具金融直觉的 2~4 个候选运行研发期验证；
4. **过三关再开柜**：仅对连过 Gate 1~3（含 `±15%` 高原扰动与 `SPY` 跨标的）的候选，由人工点击申请唯一一次 Lockbox 验证；
5. **人类最终审批**：结合 Lockbox 分歧波段与三档推荐评级，决定是否批准进入影子盘（Shadow / Paper Trading）观察。
