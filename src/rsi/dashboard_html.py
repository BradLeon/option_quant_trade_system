"""RSI 自主进化可视化驾驶舱（单文件免部署本机 HTML 生成器 — 专业复盘增强版）。

核心升级（100% 离线单文件，纯内置 CSS/JS/交互式 SVG，零外部 CDN 依赖）：
1. 策略体检与 Lockbox 均内置完整【累计收益曲线（支持线性/对数坐标切换）】+【水下回撤填充图（标出各自最大回撤点）】；
2. 内置【每日仓位暴露对比图（含 Tier 4 触发高亮带）】+【LEAPS 执行订单时序图与差异订单对比表】；
3. 宏观环境标签（流动性_估值_ERP）保留简洁代码标识的同时，附带悬停中文阈值解释、行内中文副标题及可折叠标签字典；
4. Lockbox 保险柜面板内置三档严谨上线推荐评级 +【为什么近两年跑赢/跑输基准】自动分歧波段归因 + 全套收益/回撤/仓位/订单对比图；
5. 内置【雪球风格 QQQ 价格走势 + 区间涨跌归因图】（自动拆解盈利增长贡献 vs PE 估值变化 + 美债/VIX + 支持点击波段或任选自定义区间即时归因）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.backtest.data.xueqiu_attribution_downloader import get_all_verified_milestones
from src.rsi.memory import ExperimentMemory


def _safe_json_for_script(obj: Any) -> str:
    """防止 JSON 内出现 `</script>` 破坏 HTML 标签。"""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_cockpit_html(state: dict[str, Any], live_mode: bool = False) -> str:
    """渲染完整的单文件 HTML 驾驶舱。"""
    state_json = _safe_json_for_script(state)
    milestones_json = _safe_json_for_script(get_all_verified_milestones("QQQ"))
    live_flag = "true" if live_mode else "false"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>RSI 量化策略自主进化驾驶舱</title>
<style>
  :root {{
    --bg: #0f172a;
    --panel: #1e293b;
    --panel-alt: #162033;
    --border: #334155;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent-soft: rgba(56, 189, 248, 0.14);
    --green: #22c55e;
    --green-soft: rgba(34, 197, 94, 0.15);
    --red: #ef4444;
    --red-soft: rgba(239, 68, 68, 0.15);
    --amber: #f59e0b;
    --amber-soft: rgba(245, 158, 11, 0.16);
    --purple: #a78bfa;
    --purple-soft: rgba(167, 139, 250, 0.16);
    --radius: 12px;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.55;
  }}
  header {{
    background: linear-gradient(135deg, #0b1325 0%, #172554 100%);
    border-bottom: 1px solid var(--border);
    padding: 18px 28px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
  }}
  .brand h1 {{ margin: 0; font-size: 20px; font-weight: 700; letter-spacing: 0.3px; }}
  .brand p {{ margin: 4px 0 0; font-size: 13px; color: var(--muted); }}
  .mode-pill {{
    display: inline-flex; align-items: center; gap: 8px;
    padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600;
    border: 1px solid var(--border); background: rgba(15, 23, 42, 0.7);
  }}
  .dot {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}
  .dot.live {{ background: var(--green); box-shadow: 0 0 8px var(--green); }}
  .dot.static {{ background: var(--amber); }}

  .container {{ max-width: 1420px; margin: 0 auto; padding: 20px 24px 60px; }}

  .kpi-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
    gap: 12px; margin-bottom: 18px;
  }}
  .kpi {{
    background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 14px 16px;
  }}
  .kpi .label {{ font-size: 12px; color: var(--muted); }}
  .kpi .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
  .kpi .sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}

  .job-banner {{
    display: none; align-items: center; justify-content: space-between; gap: 12px;
    background: var(--accent-soft); border: 1px solid var(--accent);
    border-radius: var(--radius); padding: 12px 16px; margin-bottom: 16px; font-size: 13px;
  }}
  .job-banner.show {{ display: flex; }}

  .tabs {{
    display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px;
    border-bottom: 1px solid var(--border); padding-bottom: 10px;
  }}
  .tab-btn {{
    background: var(--panel); color: var(--muted); border: 1px solid var(--border);
    padding: 9px 15px; border-radius: 10px; font-size: 13.5px; font-weight: 600;
    cursor: pointer; transition: all 0.15s ease;
  }}
  .tab-btn:hover {{ color: var(--text); border-color: var(--accent); }}
  .tab-btn.active {{
    background: var(--accent-soft); color: var(--accent); border-color: var(--accent);
  }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}

  .card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 18px; margin-bottom: 16px;
  }}
  .card h2 {{ margin: 0 0 10px; font-size: 16px; display: flex; align-items: center; gap: 8px; }}
  .card h3 {{ margin: 18px 0 8px; font-size: 14px; color: var(--accent); display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }}

  .toolbar {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 14px;
  }}
  .btn {{
    background: var(--accent); color: #0b1325; border: none; border-radius: 8px;
    padding: 8px 14px; font-size: 13px; font-weight: 700; cursor: pointer;
  }}
  .btn.sm {{ padding: 4px 10px; font-size: 12px; font-weight: 600; }}
  .btn:hover {{ filter: brightness(1.08); }}
  .btn:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  .btn.secondary {{ background: var(--panel-alt); color: var(--text); border: 1px solid var(--border); }}
  .btn.secondary.active {{ background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }}
  .btn.danger {{ background: var(--red); color: #fff; }}
  .btn.success {{ background: var(--green); color: #052e16; }}
  .btn.amber {{ background: var(--amber); color: #1c1917; }}

  .badge {{
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11.5px; font-weight: 600;
  }}
  .badge.green {{ background: var(--green-soft); color: var(--green); }}
  .badge.red {{ background: var(--red-soft); color: var(--red); }}
  .badge.amber {{ background: var(--amber-soft); color: var(--amber); }}
  .badge.blue {{ background: var(--accent-soft); color: var(--accent); }}
  .badge.purple {{ background: var(--purple-soft); color: var(--purple); }}

  .proposal-grid {{
    display: grid; grid-template-columns: repeat(auto-fill, minmax(390px, 1fr)); gap: 14px;
  }}
  .proposal-card {{
    background: var(--panel-alt); border: 1px solid var(--border); border-radius: 12px;
    padding: 15px; display: flex; flex-direction: column; gap: 8px;
    transition: border-color 0.15s;
  }}
  .proposal-card.selected {{ border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }}
  .proposal-head {{ display: flex; align-items: flex-start; gap: 10px; }}
  .proposal-head input[type="checkbox"] {{ width: 18px; height: 18px; margin-top: 2px; cursor: pointer; }}
  .proposal-title {{ font-weight: 700; font-size: 14.5px; }}
  .proposal-id {{ font-size: 12px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .ref-list {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 2px; }}
  .ref-pill {{
    font-size: 11.5px; background: rgba(167, 139, 250, 0.14); color: #ddd6fe;
    border: 1px solid rgba(167, 139, 250, 0.35); border-radius: 6px; padding: 2px 7px;
  }}

  pre.json-box {{
    background: #0b1120; border: 1px solid var(--border); border-radius: 8px;
    padding: 10px 12px; font-size: 12px; overflow-x: auto; margin: 6px 0 0; color: #bae6fd;
  }}
  .cmd-box {{
    background: #0b1120; border: 1px dashed var(--accent); border-radius: 8px;
    padding: 10px 12px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12.5px; color: #7dd3fc; display: flex; align-items: center; justify-content: space-between; gap: 10px;
    margin-top: 10px;
  }}

  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
  th {{ color: var(--muted); font-weight: 600; font-size: 12px; background: rgba(15, 23, 42, 0.45); }}
  tr.clickable {{ cursor: pointer; }}
  tr.clickable:hover {{ background: rgba(56, 189, 248, 0.08); }}
  tr.selected-row {{ background: rgba(56, 189, 248, 0.15); }}

  .num-pos {{ color: var(--green); font-weight: 600; }}
  .num-neg {{ color: var(--red); font-weight: 600; }}
  .muted {{ color: var(--muted); }}

  .two-col {{ display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px; }}
  @media (max-width: 960px) {{ .two-col {{ grid-template-columns: 1fr; }} }}

  .gate-flow {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 12px; }}
  .gate-box {{
    background: var(--panel-alt); border: 1px solid var(--border); border-radius: 10px; padding: 14px;
  }}
  .gate-box.pass {{ border-color: var(--green); }}
  .gate-box.fail {{ border-color: var(--red); }}
  .gate-box.wait {{ border-color: var(--amber); }}

  .meter {{ height: 8px; background: #0b1120; border-radius: 999px; overflow: hidden; margin-top: 6px; }}
  .meter-fill {{ height: 100%; background: var(--green); }}

  .playbook-render {{
    background: #0b1120; border: 1px solid var(--border); border-radius: 10px;
    padding: 16px 18px; max-height: 620px; overflow-y: auto; font-size: 13.5px;
  }}
  .playbook-render h1 {{ font-size: 17px; margin-top: 0; color: #f8fafc; }}
  .playbook-render h2 {{ font-size: 15px; margin-top: 16px; color: var(--accent); border-bottom: 1px solid var(--border); padding-bottom: 4px; }}
  .playbook-render h3 {{ font-size: 14px; margin-top: 14px; color: var(--purple); }}
  .playbook-render blockquote {{ margin: 8px 0; padding: 8px 12px; border-left: 3px solid var(--accent); background: rgba(56,189,248,0.08); color: var(--muted); }}
  .playbook-render code {{ background: #1e293b; padding: 1px 5px; border-radius: 4px; font-size: 12px; color: #7dd3fc; }}

  textarea, input[type="text"], input[type="date"], select {{
    width: 100%; background: #0b1120; color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 10px; font-size: 13px; font-family: inherit;
  }}
  .form-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-top: 10px; }}
  .summary-pre {{
    white-space: pre-wrap; background: #0b1120; border: 1px solid var(--border);
    border-radius: 8px; padding: 12px 14px; font-size: 13px; margin: 8px 0 0;
  }}
  .svg-wrap {{
    position: relative; width: 100%; overflow-x: auto; background: #0b1120;
    border: 1px solid var(--border); border-radius: 10px; padding: 12px;
  }}
  .chart-legend {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 14px; font-size: 12px; color: var(--muted); margin-bottom: 6px;
  }}
  .leg-item {{ display: inline-flex; align-items: center; gap: 6px; }}
  .leg-line {{ width: 16px; height: 3px; border-radius: 2px; display: inline-block; }}
  .hover-tip {{
    font-size: 12px; color: #e2e8f0; background: rgba(15, 23, 42, 0.92);
    border: 1px solid var(--accent); border-radius: 8px; padding: 6px 10px;
    margin-bottom: 6px; display: flex; flex-wrap: wrap; gap: 12px; min-height: 30px; align-items: center;
  }}
  .tag-zh {{
    display: block; font-size: 11.5px; color: var(--muted); margin-top: 2px;
  }}
  .dict-box {{
    background: #0b1120; border: 1px solid var(--border); border-radius: 8px;
    padding: 10px 14px; margin-bottom: 10px; font-size: 12.5px;
  }}
  .swing-callout {{
    background: rgba(15, 23, 42, 0.92); border: 1px solid var(--accent); border-radius: 10px;
    padding: 12px 14px; margin-top: 10px; font-size: 13px;
  }}
  .swing-pills {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
  .swing-pill {{
    cursor: pointer; font-size: 11.5px; padding: 4px 8px; border-radius: 6px;
    border: 1px solid var(--border); background: var(--panel-alt); color: var(--text);
  }}
  .swing-pill.up {{ border-color: rgba(239, 68, 68, 0.55); background: rgba(239, 68, 68, 0.10); }}
  .swing-pill.down {{ border-color: rgba(34, 197, 94, 0.55); background: rgba(34, 197, 94, 0.10); }}
  .swing-pill.active {{ box-shadow: 0 0 0 1.5px var(--accent); }}
  .scroll-table {{ max-height: 290px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; margin-top: 8px; }}
  .empty {{ padding: 26px; text-align: center; color: var(--muted); font-size: 13.5px; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>🧬 RSI 量化策略自主进化驾驶舱</h1>
    <p>大脑出主意 + 人工关键拍板 · 全程收益/回撤/仓位/订单可视化 · 严守 2025+ 保险柜隔离</p>
  </div>
  <div class="mode-pill" id="modePill"></div>
</header>

<div class="container">
  <div class="kpi-grid" id="kpiGrid"></div>

  <div class="job-banner" id="jobBanner">
    <div id="jobText">正在后台执行回测评估...</div>
    <button class="btn secondary" onclick="refreshState()">刷新状态</button>
  </div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="tab-proposals">1. 🧠 大脑提案 & 人工拍板</button>
    <button class="tab-btn" data-tab="tab-diagnostics">2. 🩺 策略体检单 & 走势归因</button>
    <button class="tab-btn" data-tab="tab-gatekeeper">3. 🛡️ Gatekeeper 监考官评语</button>
    <button class="tab-btn" data-tab="tab-playbook">4. 📘 经验库《错题本》与溯源</button>
    <button class="tab-btn" data-tab="tab-lockbox">5. 🔒 Lockbox 保险柜 & 上线决策</button>
  </div>

  <!-- TAB 1: PROPOSALS -->
  <section class="tab-panel active" id="tab-proposals">
    <div class="card">
      <h2>🧠 大脑候选提案队列（你来决定跑哪几个方向）</h2>
      <div class="toolbar">
        <button class="btn" id="btnPropose" onclick="triggerPropose()">✨ 让大脑生成新一轮候选</button>
        <button class="btn success" id="btnRunSelected" onclick="runSelectedProposals()">▶ 运行我勾选的候选 (0)</button>
        <button class="btn secondary" onclick="selectAllPending(true)">全选待审</button>
        <button class="btn secondary" onclick="selectAllPending(false)">取消全选</button>
        <button class="btn secondary" id="btnSkipUnselected" onclick="skipUnselected()">⏭️ 标记未勾选为跳过</button>
        <button class="btn secondary" onclick="toggleCustomForm()">➕ 手工添加我的想法</button>
      </div>
      <div id="customProposalWrap" style="display:none; margin-bottom:14px; padding:14px; background:#0b1120; border:1px solid var(--border); border-radius:10px;">
        <h3 style="margin-top:0;">手工添加标准网格候选（人类直觉直接进入考场）</h3>
        <div class="form-grid">
          <div><label class="muted">候选 ID</label><input type="text" id="cpId" placeholder="如 human_01_erp_guard" /></div>
          <div><label class="muted">标题</label><input type="text" id="cpTitle" placeholder="如 人工提案：高估+高息温和降杠" /></div>
          <div>
            <label class="muted">预期改进目标（言行一致校验）</label>
            <select id="cpEffect">
              <option value="improve_calmar">improve_calmar (提升卡玛比率)</option>
              <option value="improve_sharpe">improve_sharpe (提升夏普比率)</option>
              <option value="reduce_drawdown">reduce_drawdown (降低最大回撤)</option>
              <option value="improve_cagr">improve_cagr (提升年化收益)</option>
            </select>
          </div>
          <div>
            <label class="muted">快速积木模板</label>
            <select id="cpPreset" onchange="applyPreset()">
              <option value="liq">方向A：双利率紧缩刹车</option>
              <option value="val">方向B：PE 90%/95% 估值限幅</option>
              <option value="erp">方向C：高利率 ERP 共振防线</option>
              <option value="combo">组合：流动性 + ERP 双保险</option>
            </select>
          </div>
        </div>
        <div style="margin-top:8px;"><label class="muted">金融逻辑假设</label><input type="text" id="cpHyp" placeholder="说明为什么这个改动在经济学上成立..." /></div>
        <div style="margin-top:8px;"><label class="muted">strategy_kwargs (JSON)</label><textarea id="cpKwargs" rows="4"></textarea></div>
        <div class="toolbar" style="margin-top:10px; margin-bottom:0;">
          <button class="btn" onclick="submitCustomProposal()">加入提案队列</button>
          <button class="btn secondary" onclick="toggleCustomForm()">收起</button>
        </div>
      </div>

      <div id="staticCmdBanner" style="display:none;"></div>
      <div class="proposal-grid" id="proposalGrid"></div>
    </div>
  </section>

  <!-- TAB 2: DIAGNOSTICS -->
  <section class="tab-panel" id="tab-diagnostics">
    <div class="card">
      <h2>🩺 全部已评估策略体检总榜（点击任意行展开完整曲线、仓位、订单与归因）</h2>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>策略 ID / 标题</th>
              <th>轮次</th>
              <th>年化 CAGR</th>
              <th>最大回撤</th>
              <th>Sharpe</th>
              <th>Calmar</th>
              <th>牛市跟涨率</th>
              <th>交易笔数</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody id="expTableBody"></tbody>
        </table>
      </div>
    </div>
    <div id="diagDetailArea"></div>
  </section>

  <!-- TAB 3: GATEKEEPER -->
  <section class="tab-panel" id="tab-gatekeeper">
    <div class="card">
      <h2>🛡️ Gatekeeper 四关防作弊全景矩阵</h2>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>候选策略</th>
              <th>Gate 1 网格与言行一致</th>
              <th>Gate 2 滚动年度模拟考</th>
              <th>Gate 3 高原扰动 + SPY跨标的</th>
              <th>Gate 4 Lockbox保险柜</th>
              <th>综合结论</th>
            </tr>
          </thead>
          <tbody id="gateMatrixBody"></tbody>
        </table>
      </div>
    </div>
    <div id="gateDetailArea"></div>
  </section>

  <!-- TAB 4: PLAYBOOK -->
  <section class="tab-panel" id="tab-playbook">
    <div class="two-col">
      <div class="card">
        <h2>📘 已沉淀经验库（data/rsi/playbook.md）</h2>
        <div class="playbook-render" id="playbookRender"></div>
      </div>
      <div>
        <div class="card">
          <h2>🔍 下轮优化参考溯源（大脑每条主意读了哪条经验）</h2>
          <div id="traceabilityArea"></div>
        </div>
        <div class="card">
          <h2>✍️ 人类老板手动写入经验 / 投资直觉</h2>
          <p class="muted" style="font-size:12.5px; margin-top:0;">你写进《错题本》的每一条直觉，下一轮大脑提案时都会优先阅读并遵守。</p>
          <input type="text" id="noteHeading" placeholder="经验标题，如：人工直觉 #01 - 2023 AI 牛市不要在 PE 85% 过早砍仓" />
          <textarea id="noteBody" rows="4" style="margin-top:8px;" placeholder="写下你的观察或约束条件..."></textarea>
          <div class="toolbar" style="margin-top:10px; margin-bottom:0;">
            <button class="btn" onclick="submitHumanLesson()">写入《错题本》</button>
          </div>
          <div id="noteCmdOut"></div>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 5: LOCKBOX & PROMOTION -->
  <section class="tab-panel" id="tab-lockbox">
    <div class="card" style="border-color: var(--amber);">
      <h2>🔒 封存金库 Lockbox（2025-01-01 ~ 至今）与上线审批台</h2>
      <p class="muted" style="font-size:13px; margin:0;">
        铁律：① 只有连过 Gate 1~3 的优胜策略才有资格申请开柜；② 每个候选策略<strong>终身仅允许开启 1 次</strong>保险柜盲测；③ 开启后系统将呈现与原版 <code>leaps_smartrisk</code> 基准的完整收益、回撤、仓位暴露、订单时序与自动分歧归因，最终是否进入影子盘观察完全由你拍板。
      </p>
    </div>
    <div id="lockboxCandidatesArea"></div>
    <div class="two-col">
      <div class="card">
        <h2>📜 保险柜开锁审计日志 (lockbox_audit)</h2>
        <div id="lockboxAuditTable"></div>
      </div>
      <div class="card">
        <h2>✅ 人类老板上线审批历史 (promotion_decisions)</h2>
        <div id="promotionHistoryTable"></div>
      </div>
    </div>
  </section>
</div>

<script>
const LIVE_MODE = {live_flag};
let STATE = {state_json};
const MARKET_MILESTONES = {milestones_json};
let SELECTED_PROPOSALS = new Set();
let ACTIVE_EXP_ID = null;
let EXPANDED_LOCKBOX_IDS = new Set();
let LOCKBOX_INIT_DONE = false;
let POLL_TIMER = null;
const CHART_STORE = {{}}; // chartKey -> {{ diag, scaleMode, tradeFilter, activeSwingIdx }}

// === 宏观标签中文字典（保留 Tag1_Tag2_Tag3，同时给出直观中文解释与阈值） ===
const MACRO_TAG_DICT = {{
  liq: {{
    "TIGHTENING": ["💧流动性紧缩", "过去约2个月 10Y美债飙升≥50bps 或政策利率抬升≥25bps（加息/抽水压力）"],
    "EASING": ["💧流动性宽松", "过去约2个月 10Y美债回落≥35bps 或政策利率下调≥25bps（降息/放水环境）"],
    "NEUTRAL": ["💧流动性平稳", "利率温和波动，无明显加息抽水或急降息冲击"],
    "UNKNOWN": ["💧流动性未知", "早期数据预热期或暂无利率数据"],
  }},
  val: {{
    "EXTREME_HIGH": ["🌡️极度高估", "指数 PE-TTM 处于过去 5 年滚动 ≥90% 分位（极度拥挤泡沫区）"],
    "HIGH": ["🌡️偏高估值", "指数 PE-TTM 处于过去 5 年滚动 75%~90% 分位（偏贵区间）"],
    "NORMAL": ["🌡️正常估值", "指数 PE-TTM 处于过去 5 年滚动 20%~75% 分位（合理区间）"],
    "DEEP_VALUE": ["🌡️深度低估", "指数 PE-TTM 处于过去 5 年滚动 ≤20% 分位（黄金坑低估区）"],
    "UNKNOWN": ["🌡️估值预热", "历史滚动窗口尚不满预热天数，暂不分级"],
  }},
  erp: {{
    "COMPRESSED": ["⚖️ERP压缩(股贵债香)", "股权风险溢价 ERP=1/PE-TNX ≤ 过去5年20%分位或 ≤0%（相对无风险美债性价比极低）"],
    "NORMAL": ["⚖️ERP正常", "股权风险溢价处于历史 20%~80% 正常补偿区间"],
    "ATTRACTIVE": ["⚖️ERP极具吸引力", "股权风险溢价 ≥ 过去5年 80% 分位（股市相对美债性价比极高）"],
    "UNKNOWN": ["⚖️ERP预热", "暂无完整估值或利率数据"],
  }},
}};

function parseMacroRegimeLabel(label) {{
  const parts = String(label || "").split("_");
  // 处理双词 token: EXTREME_HIGH / DEEP_VALUE
  const liq = parts[0] || "UNKNOWN";
  let idx = 1;
  let val = parts[idx] || "UNKNOWN";
  if ((val === "EXTREME" && parts[idx+1] === "HIGH") || (val === "DEEP" && parts[idx+1] === "VALUE")) {{
    val = val + "_" + parts[idx+1];
    idx += 2;
  }} else {{
    idx += 1;
  }}
  const erp = parts.slice(idx).join("_") || "UNKNOWN";
  const lInfo = MACRO_TAG_DICT.liq[liq] || [liq, liq];
  const vInfo = MACRO_TAG_DICT.val[val] || [val, val];
  const eInfo = MACRO_TAG_DICT.erp[erp] || [erp, erp];
  return {{
    shortZh: `${{lInfo[0]}} · ${{vInfo[0]}} · ${{eInfo[0]}}`,
    tooltip: `【流动性】${{lInfo[0]}}：${{lInfo[1]}}\\n【估值】${{vInfo[0]}}：${{vInfo[1]}}\\n【性价比】${{eInfo[0]}}：${{eInfo[1]}}`,
  }};
}}

function esc(str) {{
  return String(str ?? "").replace(/[&<>"]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[c]));
}}
function fmtPct(v, signed=false, digits=2) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  const s = (v * 100).toFixed(digits) + "%";
  return signed && v > 0 ? "+" + s : s;
}}
function fmtNum(v, d=2, signed=false) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  const s = Number(v).toFixed(d);
  return signed && v > 0 ? "+" + s : s;
}}
function deltaSpan(v, invert=false, isPct=false) {{
  if (v === null || v === undefined) return "";
  const good = invert ? v < -1e-5 : v > 1e-5;
  const bad = invert ? v > 1e-5 : v < -1e-5;
  const cls = good ? "num-pos" : (bad ? "num-neg" : "muted");
  const txt = isPct ? fmtPct(v, true) : fmtNum(v, 2, true);
  return `<span class="${{cls}}">(${{txt}})</span>`;
}}
function statusBadge(status) {{
  const map = {{
    "BASELINE": ["blue", "基准 Baseline"],
    "GATE_PASSED": ["green", "✅ 连过三关 · 可开保险柜"],
    "GATE_FAILED": ["red", "❌ 门禁淘汰"],
    "LOCKBOX_PASSED": ["green", "🏆 保险柜通过"],
    "LOCKBOX_FAILED": ["red", "⚠️ 保险柜未通过"],
    "PENDING": ["amber", "⏳ 待人工勾选"],
    "EVALUATED": ["blue", "已评估"],
    "SKIPPED": ["purple", "⏭️ 已跳过"],
  }};
  const [c, label] = map[status] || ["blue", status];
  return `<span class="badge ${{c}}">${{label}}</span>`;
}}
function effectLabel(e) {{
  return ({{
    "improve_calmar": "🎯 预期提升 Calmar",
    "improve_sharpe": "🎯 预期提升 Sharpe",
    "reduce_drawdown": "🎯 预期降低最大回撤",
    "improve_cagr": "🎯 预期提升年化收益",
  }}[e] || e);
}}
function modPills(kw) {{
  const pills = [];
  if (kw?.execution_guard?.enabled) pills.push('<span class="badge green">⚡ 不对称风控执行(慢加仓/快减仓)</span>');
  if (kw?.forward_bond?.enabled) pills.push('<span class="badge blue">🏦 债市前瞻定价刹车(DGS2/实际利率/通胀/OAS)</span>');
  if (kw?.safe_haven_sweep?.enabled) {{
    const shMode = kw.safe_haven_sweep.mode === 'cta_tsmom' ? '🌊 CTA跨市场趋势轮动' : '🛡️ 跨资产双动量避险';
    pills.push(`<span class="badge green">${{shMode}}</span>`);
  }}
  if (kw?.liquidity?.enabled) pills.push('<span class="badge blue">💧 宏观流动性刹车</span>');
  if (kw?.valuation?.enabled) pills.push('<span class="badge purple">🌡️ 纳指估值分位</span>');
  if (kw?.erp?.enabled) pills.push('<span class="badge amber">⚖️ 流动性×估值 ERP</span>');
  if (!pills.length) pills.push('<span class="badge blue">基准 3-Tier (无Tier4)</span>');
  return pills.join(" ");
}}

function renderAll() {{
  renderHeaderAndKpis();
  renderProposals();
  renderDiagnostics();
  renderGatekeeper();
  renderPlaybook();
  renderLockbox();
}}

function renderHeaderAndKpis() {{
  const pill = document.getElementById("modePill");
  pill.innerHTML = LIVE_MODE
    ? `<span class="dot live"></span>本机交互模式 (rsi studio 在线 · 按钮可直接执行)`
    : `<span class="dot static"></span>单文件离线快照模式（运行 <code>rsi studio</code> 开启网页一键执行）`;

  const exps = STATE.experiments || [];
  const pending = (STATE.proposals || []).filter(p => p.proposal_status === "PENDING");
  const passed = exps.filter(e => e.status === "GATE_PASSED" || e.status === "LOCKBOX_PASSED");
  const best = exps.filter(e => e.status !== "BASELINE").sort((a,b) => (b.calmar||0) - (a.calmar||0))[0] || exps[0];

  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi"><div class="label">待人工拍板提案</div><div class="val">${{pending.length}}</div><div class="sub">总提案数 ${{(STATE.proposals||[]).length}}</div></div>
    <div class="kpi"><div class="label">累计研发试验 (N)</div><div class="val">${{STATE.trial_count || 0}}</div><div class="sub">通过三关优胜者: ${{passed.length}} 个</div></div>
    <div class="kpi"><div class="label">当前最高 Calmar</div><div class="val">${{best ? fmtNum(best.calmar, 2) : "-"}}</div><div class="sub">${{best ? esc(best.candidate_id) : "暂无"}}</div></div>
    <div class="kpi"><div class="label">已沉淀《错题本》条目</div><div class="val">${{(STATE.playbook_headings||[]).length}}</div><div class="sub">下轮提案自动引用</div></div>
    <div class="kpi"><div class="label">🔒 保险柜开锁审计</div><div class="val">${{STATE.lockbox_open_count || 0}} 次</div><div class="sub">2025-01-01 起硬隔离</div></div>
  `;
}}

function renderProposals() {{
  const props = STATE.proposals || [];
  if (SELECTED_PROPOSALS.size === 0 && !window._userTouchedSelection) {{
    props.filter(p => p.proposal_status === "PENDING").forEach(p => SELECTED_PROPOSALS.add(p.candidate_id));
  }}
  const grid = document.getElementById("proposalGrid");
  const btnRun = document.getElementById("btnRunSelected");
  const selectedIds = [...SELECTED_PROPOSALS].filter(id => props.some(p => p.candidate_id === id && p.proposal_status === "PENDING"));
  btnRun.textContent = `▶ 运行我勾选的候选 (${{selectedIds.length}})`;
  btnRun.disabled = selectedIds.length === 0;

  if (!LIVE_MODE) {{
    document.getElementById("btnPropose").textContent = "✨ 查看提案命令 (离线模式)";
    document.getElementById("btnSkipUnselected").style.display = "none";
  }}

  if (!props.length) {{
    grid.innerHTML = `<div class="empty">暂无提案。点击上方「✨ 让大脑生成新一轮候选」或运行 <code>.venv/bin/python -m src.rsi.cli propose</code>。</div>`;
    return;
  }}

  grid.innerHTML = props.map(p => {{
    const isPending = p.proposal_status === "PENDING";
    const checked = SELECTED_PROPOSALS.has(p.candidate_id) && isPending;
    const refs = (p.referenced_lessons || []).map(r => `<span class="ref-pill">📘 ${{esc(r)}}</span>`).join("");
    return `
      <div class="proposal-card ${{checked ? 'selected' : ''}}">
        <div class="proposal-head">
          ${{isPending ? `<input type="checkbox" ${{checked ? "checked" : ""}} onchange="toggleProposal('${{esc(p.candidate_id)}}', this.checked)" />` : ""}}
          <div style="flex:1;">
            <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
              <span class="proposal-title">${{esc(p.title)}}</span>
              ${{statusBadge(p.proposal_status)}}
            </div>
            <div class="proposal-id">${{esc(p.candidate_id)}} · Round ${{p.round_num}} · 基于 ${{esc(p.parent_id)}}</div>
          </div>
        </div>
        <div>${{modPills(p.strategy_kwargs)}} <span class="badge green">${{effectLabel(p.expected_effect)}}</span></div>
        <div style="font-size:13px; color:#cbd5e1;"><strong>金融假设：</strong>${{esc(p.hypothesis)}}</div>
        ${{refs ? `<div class="ref-list">${{refs}}</div>` : ""}}
        <details>
          <summary class="muted" style="cursor:pointer; font-size:12px;">查看白名单参数配置 (strategy_kwargs)</summary>
          <pre class="json-box">${{esc(JSON.stringify(p.strategy_kwargs, null, 2))}}</pre>
        </details>
      </div>
    `;
  }}).join("");

  const cmdBanner = document.getElementById("staticCmdBanner");
  if (!LIVE_MODE && selectedIds.length > 0) {{
    const cmd = `.venv/bin/python -m src.rsi.cli run-selected --ids ${{selectedIds.join(" ")}}`;
    cmdBanner.style.display = "block";
    cmdBanner.innerHTML = `<div class="cmd-box"><span>离线模式已为你生成执行命令：<code>${{esc(cmd)}}</code></span><button class="btn secondary" onclick="copyText('${{esc(cmd)}}')">复制命令</button></div>`;
  }} else {{
    cmdBanner.style.display = "none";
  }}
}}

function toggleProposal(id, checked) {{
  window._userTouchedSelection = true;
  if (checked) SELECTED_PROPOSALS.add(id); else SELECTED_PROPOSALS.delete(id);
  renderProposals();
}}
function selectAllPending(flag) {{
  window._userTouchedSelection = true;
  SELECTED_PROPOSALS.clear();
  if (flag) {{
    (STATE.proposals || []).filter(p => p.proposal_status === "PENDING").forEach(p => SELECTED_PROPOSALS.add(p.candidate_id));
  }}
  renderProposals();
}}

// =========================================================================
// 核心专业图表组件库（供 Tab 2 体检单 与 Tab 5 Lockbox 复用！）
// =========================================================================

function registerChartStore(key, diag) {{
  if (!CHART_STORE[key]) {{
    CHART_STORE[key] = {{
      diag,
      scaleMode: diag.is_lockbox ? "linear" : "log",
      tradeFilter: "diff",
      activeSwingIdx: (diag.price_attribution_swings || []).length - 1,
    }};
  }} else {{
    CHART_STORE[key].diag = diag;
  }}
  return CHART_STORE[key];
}}

function renderFullVisualSuite(chartKey, diag, isBaseline=false) {{
  const curve = diag?.equity_curve || [];
  if (!curve.length) {{
    return `<div class="muted" style="padding:10px 0;">（该实验为旧格式记录，尚无曲线明细；运行 <code>.venv/bin/python -m src.rsi.cli refresh-charts</code> 即可一键无损补齐全部收益/回撤/仓位/订单曲线）</div>`;
  }}
  const st = registerChartStore(chartKey, diag);
  return `
    <h3>
      <span>📈 累计收益曲线 & 水下回撤对比（候选 vs 基准 leaps_smartrisk vs ${{esc(diag.symbol)}} 买入持有）</span>
      <span>
        <button class="btn sm secondary ${{st.scaleMode === 'linear' ? 'active' : ''}}" onclick="setScaleMode('${{chartKey}}','linear')">线性坐标</button>
        <button class="btn sm secondary ${{st.scaleMode === 'log' ? 'active' : ''}}" onclick="setScaleMode('${{chartKey}}','log')">对数坐标 (Log)</button>
      </span>
    </h3>
    <div id="retdd_${{chartKey}}">${{buildReturnAndDrawdownBlock(chartKey)}}</div>

    <h3>
      <span>🎛️ 仓位暴露对比（含 Tier 4 触发高亮）& LEAPS 执行订单时序</span>
      <span class="muted" style="font-size:12px;">琥珀色竖带 = 新策略宏观/估值调节器生效区间</span>
    </h3>
    <div id="expord_${{chartKey}}">${{buildExposureAndOrdersBlock(chartKey, isBaseline)}}</div>

    <h3>
      <span>🧭 ${{esc(diag.symbol)}} 价格走势与真实市场涨跌归因（宏观/地缘/产业催化 + 量化辅助拆解）</span>
      <span class="muted" style="font-size:12px;">点击下方波段标签看该阶段真实市场驱动原因，或自选任意起止日期即时归因</span>
    </h3>
    <div id="xq_${{chartKey}}">${{buildXueqiuAttributionBlock(chartKey)}}</div>
  `;
}}

function setScaleMode(key, mode) {{
  if (!CHART_STORE[key]) return;
  CHART_STORE[key].scaleMode = mode;
  const el = document.getElementById("retdd_" + key);
  if (el) el.innerHTML = buildReturnAndDrawdownBlock(key);
}}

function setTradeFilter(key, mode) {{
  if (!CHART_STORE[key]) return;
  CHART_STORE[key].tradeFilter = mode;
  const el = document.getElementById("expord_" + key);
  if (el) el.innerHTML = buildExposureAndOrdersBlock(key, false);
}}

function selectSwing(key, idx) {{
  if (!CHART_STORE[key]) return;
  CHART_STORE[key].activeSwingIdx = idx;
  const el = document.getElementById("xq_" + key);
  if (el) el.innerHTML = buildXueqiuAttributionBlock(key);
}}

function buildReturnAndDrawdownBlock(key) {{
  const st = CHART_STORE[key];
  const d = st.diag;
  const pts = d.equity_curve || [];
  if (pts.length < 2) return "";
  const isLog = st.scaleMode === "log";

  const W = 980, H1 = 270, H2 = 200;
  const padL = 62, padR = 24, padT = 18, padB = 28;
  const plotW = W - padL - padR;
  const xAt = i => padL + (i / (pts.length - 1)) * plotW;

  // --- 图 1: Cumulative Return ---
  const tf = v => isLog ? Math.log10(Math.max(0.05, 1 + v)) : v;
  const allY1 = pts.flatMap(p => [tf(p.cr), tf(p.br), tf(p.mr)]);
  let minY1 = Math.min(...allY1), maxY1 = Math.max(...allY1);
  if (maxY1 - minY1 < 1e-4) {{ maxY1 += 0.1; minY1 -= 0.1; }}
  const y1At = v => padT + ((maxY1 - tf(v)) / (maxY1 - minY1)) * (H1 - padT - padB);

  const pathOf = getter => pts.map((p, i) => `${{i === 0 ? 'M' : 'L'}}${{xAt(i).toFixed(1)}},${{y1At(getter(p)).toFixed(1)}}`).join(" ");

  let grid1 = "";
  for (let g = 0; g <= 4; g++) {{
    const frac = g / 4;
    const yy = padT + frac * (H1 - padT - padB);
    const tv = maxY1 - frac * (maxY1 - minY1);
    const orig = isLog ? (Math.pow(10, tv) - 1) : tv;
    const lbl = Math.abs(orig) >= 10 ? (orig * 100).toFixed(0) + "%" : (orig * 100).toFixed(1) + "%";
    grid1 += `<line x1="${{padL}}" y1="${{yy.toFixed(1)}}" x2="${{W - padR}}" y2="${{yy.toFixed(1)}}" stroke="#1e293b" stroke-width="1"/>`;
    grid1 += `<text x="${{padL - 8}}" y="${{(yy + 4).toFixed(1)}}" text-anchor="end" fill="#94a3b8" font-size="10.5">${{lbl}}</text>`;
  }}

  // X轴日期刻度
  let xTicks = "";
  const tickCount = Math.min(8, pts.length);
  for (let t = 0; t < tickCount; t++) {{
    const idx = Math.round((t / Math.max(1, tickCount - 1)) * (pts.length - 1));
    const xx = xAt(idx);
    xTicks += `<text x="${{xx.toFixed(1)}}" y="${{H1 - 8}}" text-anchor="middle" fill="#94a3b8" font-size="10.5">${{pts[idx].d.slice(0, 7)}}</text>`;
  }}

  // --- 图 2: Underwater Drawdown ---
  const minDD = Math.min(-0.10, ...pts.flatMap(p => [p.cdd, p.bdd, p.mdd])) * 1.12;
  const y2At = v => padT + ((0 - v) / (0 - minDD)) * (H2 - padT - padB);
  const pathDD = getter => pts.map((p, i) => `${{i === 0 ? 'M' : 'L'}}${{xAt(i).toFixed(1)}},${{y2At(getter(p)).toFixed(1)}}`).join(" ");
  const areaCandDD = `${{pathDD(p => p.cdd)}} L${{xAt(pts.length-1).toFixed(1)}},${{y2At(0).toFixed(1)}} L${{xAt(0).toFixed(1)}},${{y2At(0).toFixed(1)}} Z`;

  let grid2 = "";
  for (let g = 0; g <= 4; g++) {{
    const frac = g / 4;
    const yy = padT + frac * (H2 - padT - padB);
    const dv = frac * minDD;
    grid2 += `<line x1="${{padL}}" y1="${{yy.toFixed(1)}}" x2="${{W - padR}}" y2="${{yy.toFixed(1)}}" stroke="#1e293b" stroke-width="1"/>`;
    grid2 += `<text x="${{padL - 8}}" y="${{(yy + 4).toFixed(1)}}" text-anchor="end" fill="#94a3b8" font-size="10.5">${{(dv * 100).toFixed(1)}}%</text>`;
  }}
  let xTicks2 = "";
  for (let t = 0; t < tickCount; t++) {{
    const idx = Math.round((t / Math.max(1, tickCount - 1)) * (pts.length - 1));
    xTicks2 += `<text x="${{xAt(idx).toFixed(1)}}" y="${{H2 - 8}}" text-anchor="middle" fill="#94a3b8" font-size="10.5">${{pts[idx].d.slice(0, 7)}}</text>`;
  }}

  // 最大回撤精确标注点
  let cMinI = 0, mMinI = 0;
  pts.forEach((p, i) => {{ if (p.cdd < pts[cMinI].cdd) cMinI = i; if (p.mdd < pts[mMinI].mdd) mMinI = i; }});
  const cddX = xAt(cMinI), cddY = y2At(pts[cMinI].cdd);
  const mddX = xAt(mMinI), mddY = y2At(pts[mMinI].mdd);
  const cddAnchor = cddX > W * 0.72 ? "end" : "start";
  const mddAnchor = mddX > W * 0.72 ? "end" : "start";

  const last = pts[pts.length - 1];
  return `
    <div class="svg-wrap">
      <div class="chart-legend">
        <span class="leg-item"><span class="leg-line" style="background:#38bdf8;"></span>候选策略 (${{fmtPct(last.cr, true, 1)}})</span>
        <span class="leg-item"><span class="leg-line" style="background:#22c55e;"></span>基准 leaps_smartrisk (${{fmtPct(last.br, true, 1)}})</span>
        <span class="leg-item"><span class="leg-line" style="background:#f59e0b;"></span>${{esc(d.symbol)}} Buy & Hold (${{fmtPct(last.mr, true, 1)}})</span>
        <span class="muted">（鼠标在图上左右移动可查看任意日期的精确净值、回撤与超额）</span>
      </div>
      <div class="hover-tip" id="tip_ret_${{key}}">
        <span>📅 ${{last.d}}</span>
        <span>候选收益: <strong style="color:#38bdf8;">${{fmtPct(last.cr,true)}}</strong></span>
        <span>基准收益: <strong style="color:#22c55e;">${{fmtPct(last.br,true)}}</strong></span>
        <span>${{esc(d.symbol)}}: <strong style="color:#f59e0b;">${{fmtPct(last.mr,true)}}</strong></span>
        <span>候选回撤: <strong style="color:#ef4444;">${{fmtPct(last.cdd)}}</strong></span>
        <span>基准回撤: <strong>${{fmtPct(last.bdd)}}</strong></span>
      </div>
      <svg id="svg_ret_${{key}}" width="100%" viewBox="0 0 ${{W}} ${{H1}}" style="display:block; cursor:crosshair;" onmousemove="onHoverRet('${{key}}', event, ${{W}}, ${{padL}}, ${{padR}})">
        ${{grid1}}
        <path d="${{pathOf(p => p.mr)}}" fill="none" stroke="#f59e0b" stroke-width="1.6" stroke-dasharray="5,4"/>
        <path d="${{pathOf(p => p.br)}}" fill="none" stroke="#22c55e" stroke-width="1.8" stroke-dasharray="6,3"/>
        <path d="${{pathOf(p => p.cr)}}" fill="none" stroke="#38bdf8" stroke-width="2.3"/>
        <line id="cross_ret_${{key}}" x1="0" y1="${{padT}}" x2="0" y2="${{H1-padB}}" stroke="#94a3b8" stroke-dasharray="3,3" visibility="hidden"/>
        ${{xTicks}}
      </svg>
      <div style="font-size:12px; color:#94a3b8; margin:6px 0 2px; font-weight:600;">水下回撤曲线 Drawdown (%)</div>
      <svg id="svg_dd_${{key}}" width="100%" viewBox="0 0 ${{W}} ${{H2}}" style="display:block; cursor:crosshair;" onmousemove="onHoverRet('${{key}}', event, ${{W}}, ${{padL}}, ${{padR}})">
        ${{grid2}}
        <path d="${{areaCandDD}}" fill="rgba(239, 68, 68, 0.22)"/>
        <path d="${{pathDD(p => p.mdd)}}" fill="none" stroke="#f59e0b" stroke-width="1.4" stroke-dasharray="5,4"/>
        <path d="${{pathDD(p => p.bdd)}}" fill="none" stroke="#22c55e" stroke-width="1.5" stroke-dasharray="4,3"/>
        <path d="${{pathDD(p => p.cdd)}}" fill="none" stroke="#ef4444" stroke-width="1.8"/>
        <circle cx="${{cddX.toFixed(1)}}" cy="${{cddY.toFixed(1)}}" r="4" fill="#ef4444"/>
        <text x="${{(cddX + (cddAnchor==='start'?8:-8)).toFixed(1)}}" y="${{Math.min(H2-padB-4, cddY + 4).toFixed(1)}}" text-anchor="${{cddAnchor}}" fill="#fca5a5" font-size="11" font-weight="600">策略最大回撤 ${{fmtPct(pts[cMinI].cdd)}} (${{pts[cMinI].d}})</text>
        <circle cx="${{mddX.toFixed(1)}}" cy="${{mddY.toFixed(1)}}" r="3.5" fill="#f59e0b"/>
        <text x="${{(mddX + (mddAnchor==='start'?8:-8)).toFixed(1)}}" y="${{Math.max(padT+12, mddY - 8).toFixed(1)}}" text-anchor="${{mddAnchor}}" fill="#fcd34d" font-size="10.5">${{esc(d.symbol)}}最大回撤 ${{fmtPct(pts[mMinI].mdd)}}</text>
        <line id="cross_dd_${{key}}" x1="0" y1="${{padT}}" x2="0" y2="${{H2-padB}}" stroke="#94a3b8" stroke-dasharray="3,3" visibility="hidden"/>
        ${{xTicks2}}
      </svg>
    </div>
  `;
}}

function onHoverRet(key, evt, W, padL, padR) {{
  const st = CHART_STORE[key];
  if (!st) return;
  const pts = st.diag.equity_curve || [];
  if (pts.length < 2) return;
  const svg = evt.currentTarget;
  const rect = svg.getBoundingClientRect();
  const relX = ((evt.clientX - rect.left) / rect.width) * W;
  const frac = Math.max(0, Math.min(1, (relX - padL) / (W - padL - padR)));
  const idx = Math.round(frac * (pts.length - 1));
  const p = pts[idx];
  const xPos = (padL + (idx / (pts.length - 1)) * (W - padL - padR)).toFixed(1);

  for (const prefix of ["cross_ret_", "cross_dd_"]) {{
    const line = document.getElementById(prefix + key);
    if (line) {{ line.setAttribute("x1", xPos); line.setAttribute("x2", xPos); line.setAttribute("visibility", "visible"); }}
  }}
  const excess = (1 + p.cr) / (1 + p.br) - 1;
  const tip = document.getElementById("tip_ret_" + key);
  if (tip) {{
    tip.innerHTML = `
      <span>📅 <strong>${{p.d}}</strong></span>
      <span>候选: <strong style="color:#38bdf8;">${{fmtPct(p.cr,true)}}</strong></span>
      <span>基准: <strong style="color:#22c55e;">${{fmtPct(p.br,true)}}</strong></span>
      <span>相对超额: <strong class="${{excess>=0?'num-pos':'num-neg'}}">${{fmtPct(excess,true)}}</strong></span>
      <span>${{esc(st.diag.symbol)}}: <strong style="color:#f59e0b;">${{fmtPct(p.mr,true)}}</strong></span>
      <span>回撤: <strong style="color:#ef4444;">${{fmtPct(p.cdd)}}</strong> (基准 ${{fmtPct(p.bdd)}})</span>
    `;
  }}
}}

function buildExposureAndOrdersBlock(key, isBaseline) {{
  const st = CHART_STORE[key];
  const d = st.diag;
  const pts = d.equity_curve || [];
  if (pts.length < 2) return "";

  const W = 980, H1 = 190, H2 = 210;
  const padL = 56, padR = 24, padT = 16, padB = 26;
  const plotW = W - padL - padR;
  const xAt = i => padL + (i / (pts.length - 1)) * plotW;

  // --- 仓位暴露 SVG ---
  const maxE = Math.max(3.1, ...pts.flatMap(p => [p.ce || 0, p.be || 0]));
  const yE = v => padT + ((maxE - v) / maxE) * (H1 - padT - padB);
  const pathE = getter => pts.map((p, i) => `${{i === 0 ? 'M' : 'L'}}${{xAt(i).toFixed(1)}},${{yE(getter(p)).toFixed(1)}}`).join(" ");

  // Tier 4 触发高亮竖带
  let bands = "";
  const barW = Math.max(2, plotW / pts.length + 0.8);
  pts.forEach((p, i) => {{
    if (p.m4) {{
      bands += `<rect x="${{(xAt(i) - barW/2).toFixed(1)}}" y="${{padT}}" width="${{barW.toFixed(1)}}" height="${{H1 - padT - padB}}" fill="rgba(245, 158, 11, 0.25)"/>`;
    }}
  }});

  let gridE = "";
  [0, 1, 2, 3].forEach(lv => {{
    const yy = yE(lv);
    gridE += `<line x1="${{padL}}" y1="${{yy.toFixed(1)}}" x2="${{W - padR}}" y2="${{yy.toFixed(1)}}" stroke="#1e293b" stroke-width="1"/>`;
    gridE += `<text x="${{padL - 8}}" y="${{(yy + 4).toFixed(1)}}" text-anchor="end" fill="#94a3b8" font-size="10.5">${{lv.toFixed(1)}}x</text>`;
  }});

  // --- 执行订单时序图（QQQ 价格 + 买卖标点） ---
  const validPx = pts.filter(p => p.px !== null && p.px > 0);
  const minP = validPx.length ? Math.min(...validPx.map(p => p.px)) * 0.96 : 0;
  const maxP = validPx.length ? Math.max(...validPx.map(p => p.px)) * 1.04 : 100;
  const yP = v => padT + ((maxP - v) / (maxP - minP || 1)) * (H2 - padT - padB);
  const pxPath = pts.map((p, i) => p.px ? `${{i===0?'M':'L'}}${{xAt(i).toFixed(1)}},${{yP(p.px).toFixed(1)}}` : "").filter(Boolean).join(" ");

  const dateToIdx = {{}};
  pts.forEach((p, i) => {{ dateToIdx[p.d] = i; }});
  const findNearestIdx = dtStr => {{
    if (dateToIdx[dtStr] !== undefined) return dateToIdx[dtStr];
    let best = 0;
    for (let i = 0; i < pts.length; i++) {{ if (pts[i].d <= dtStr) best = i; else break; }}
    return best;
  }};

  const trades = d.trade_events || [];
  const baseTrades = d.baseline_trade_events || [];
  const baseSigSet = new Set(baseTrades.map(t => `${{t.d}}|${{t.action}}|${{t.strike}}`));

  let markers = "";
  trades.forEach(t => {{
    const idx = findNearestIdx(t.d);
    const px = t.px || pts[idx]?.px;
    if (!px) return;
    const cx = xAt(idx), cy = yP(px);
    const isBuy = t.action === "open" || t.action === "stock_buy";
    const color = isBuy ? "#22c55e" : (t.action === "roll" ? "#a78bfa" : "#ef4444");
    const sym = isBuy
      ? `<polygon points="${{cx}},${{cy-6}} ${{cx-4.5}},${{cy+3}} ${{cx+4.5}},${{cy+3}}" fill="${{color}}"><title>${{t.d}} [${{t.action.toUpperCase()}}] ${{t.symbol}} qty=${{t.qty}} @$${{t.price}} | ${{t.reason}}</title></polygon>`
      : `<polygon points="${{cx}},${{cy+6}} ${{cx-4.5}},${{cy-3}} ${{cx+4.5}},${{cy-3}}" fill="${{color}}"><title>${{t.d}} [${{t.action.toUpperCase()}}] ${{t.symbol}} qty=${{t.qty}} @$${{t.price}} PnL=${{t.pnl ?? '-'}} | ${{t.reason}}</title></polygon>`;
    markers += sym;
  }});

  let xTicks = "";
  const tickCount = Math.min(8, pts.length);
  for (let t = 0; t < tickCount; t++) {{
    const idx = Math.round((t / Math.max(1, tickCount - 1)) * (pts.length - 1));
    xTicks += `<text x="${{xAt(idx).toFixed(1)}}" y="${{H2 - 6}}" text-anchor="middle" fill="#94a3b8" font-size="10.5">${{pts[idx].d.slice(0, 7)}}</text>`;
  }}

  // 订单明细表过滤
  const diffTrades = trades.filter(t => !baseSigSet.has(`${{t.d}}|${{t.action}}|${{t.strike}}`));
  const mode = st.tradeFilter || "diff";
  const shownTrades = (isBaseline || mode === "all") ? trades : (mode === "base" ? baseTrades : (diffTrades.length ? diffTrades : trades));
  const tradeRows = shownTrades.slice(-60).reverse().map(t => {{
    const isBuy = t.action === "open" || t.action === "stock_buy";
    const isDiff = !baseSigSet.has(`${{t.d}}|${{t.action}}|${{t.strike}}`);
    return `
      <tr>
        <td>${{t.d}}</td>
        <td><span class="badge ${{isBuy ? 'green' : 'red'}}">${{t.action.toUpperCase()}}</span> ${{(!isBaseline && mode !== 'base' && isDiff) ? '<span class="badge amber">差异</span>' : ''}}</td>
        <td><code>${{esc(t.symbol)}}</code></td>
        <td>${{t.qty}}</td>
        <td>$${{t.price}}</td>
        <td class="${{(t.pnl||0) >= 0 ? 'num-pos' : 'num-neg'}}">${{t.pnl !== null && t.pnl !== undefined ? Math.round(t.pnl).toLocaleString() : '-'}}</td>
        <td class="muted" style="font-size:12px;">${{esc(t.reason)}}</td>
      </tr>
    `;
  }}).join("");

  const last = pts[pts.length - 1];
  return `
    <div class="svg-wrap">
      <div class="chart-legend">
        <span class="leg-item"><span class="leg-line" style="background:#38bdf8;"></span>候选实际杠杆 (${{last.ce}}x)</span>
        <span class="leg-item"><span class="leg-line" style="background:#22c55e;"></span>基准实际杠杆 (${{last.be}}x)</span>
        <span class="leg-item"><span class="leg-line" style="background:#f59e0b;height:10px;opacity:0.5;"></span>Tier 4 宏观/估值刹车触发期</span>
        <span class="leg-item" style="color:#22c55e;">▲ 开仓/加仓</span>
        <span class="leg-item" style="color:#ef4444;">▼ 平仓/减仓/到期</span>
      </div>
      <div class="hover-tip" id="tip_exp_${{key}}">
        <span>📅 ${{last.d}}</span>
        <span>候选杠杆: <strong style="color:#38bdf8;">${{last.ce}}x</strong> (目标 ${{last.ct}}x)</span>
        <span>基准杠杆: <strong style="color:#22c55e;">${{last.be}}x</strong> (目标 ${{last.bt}}x)</span>
        <span>Tier 4 状态: <strong style="color:#f59e0b;">${{last.m4 || '未触发'}}</strong></span>
        <span>${{esc(d.symbol)}}: <strong>${{last.px ?? '-'}}</strong> | TNX: <strong>${{last.tnx ?? '-'}}%</strong> | PE: <strong>${{last.pe ?? '-'}}</strong></span>
      </div>
      <svg width="100%" viewBox="0 0 ${{W}} ${{H1}}" style="display:block; cursor:crosshair;" onmousemove="onHoverExp('${{key}}', event, ${{W}}, ${{padL}}, ${{padR}})">
        ${{gridE}}
        ${{bands}}
        <path d="${{pathE(p => p.be || 0)}}" fill="none" stroke="#22c55e" stroke-width="1.6" stroke-dasharray="5,3"/>
        <path d="${{pathE(p => p.ce || 0)}}" fill="none" stroke="#38bdf8" stroke-width="2.1"/>
        <line id="cross_exp_${{key}}" x1="0" y1="${{padT}}" x2="0" y2="${{H1-padB}}" stroke="#94a3b8" stroke-dasharray="3,3" visibility="hidden"/>
      </svg>
      <div style="font-size:12px; color:#94a3b8; margin:6px 0 2px; font-weight:600;">LEAPS 执行订单时序图（标的价格 + 开/平仓节点，悬停三角形查看合约与原因）</div>
      <svg width="100%" viewBox="0 0 ${{W}} ${{H2}}" style="display:block; cursor:crosshair;" onmousemove="onHoverExp('${{key}}', event, ${{W}}, ${{padL}}, ${{padR}})">
        <path d="${{pxPath}}" fill="none" stroke="#64748b" stroke-width="1.6"/>
        ${{markers}}
        <line id="cross_ord_${{key}}" x1="0" y1="${{padT}}" x2="0" y2="${{H2-padB}}" stroke="#94a3b8" stroke-dasharray="3,3" visibility="hidden"/>
        ${{xTicks}}
      </svg>
      <div class="toolbar" style="margin:10px 0 0;">
        <button class="btn sm secondary ${{mode==='diff'?'active':''}}" onclick="setTradeFilter('${{key}}','diff')">仅看差异订单 (${{diffTrades.length}})</button>
        <button class="btn sm secondary ${{mode==='all'?'active':''}}" onclick="setTradeFilter('${{key}}','all')">候选全部 LEAPS 订单 (${{trades.length}})</button>
        ${{!isBaseline ? `<button class="btn sm secondary ${{mode==='base'?'active':''}}" onclick="setTradeFilter('${{key}}','base')">基准 LEAPS 订单 (${{baseTrades.length}})</button>` : ""}}
      </div>
      <div class="scroll-table">
        <table>
          <thead><tr><th>日期</th><th>动作</th><th>期权合约</th><th>张数</th><th>成交价</th><th>已实现盈亏 (USD)</th><th>执行原因</th></tr></thead>
          <tbody>${{tradeRows || '<tr><td colspan="7" class="muted">暂无 LEAPS 期权订单记录</td></tr>'}}</tbody>
        </table>
      </div>
    </div>
  `;
}}

function onHoverExp(key, evt, W, padL, padR) {{
  const st = CHART_STORE[key];
  if (!st) return;
  const pts = st.diag.equity_curve || [];
  if (pts.length < 2) return;
  const rect = evt.currentTarget.getBoundingClientRect();
  const relX = ((evt.clientX - rect.left) / rect.width) * W;
  const frac = Math.max(0, Math.min(1, (relX - padL) / (W - padL - padR)));
  const idx = Math.round(frac * (pts.length - 1));
  const p = pts[idx];
  const xPos = (padL + (idx / (pts.length - 1)) * (W - padL - padR)).toFixed(1);
  for (const prefix of ["cross_exp_", "cross_ord_"]) {{
    const line = document.getElementById(prefix + key);
    if (line) {{ line.setAttribute("x1", xPos); line.setAttribute("x2", xPos); line.setAttribute("visibility", "visible"); }}
  }}
  const tip = document.getElementById("tip_exp_" + key);
  if (tip) {{
    tip.innerHTML = `
      <span>📅 <strong>${{p.d}}</strong></span>
      <span>候选杠杆: <strong style="color:#38bdf8;">${{p.ce}}x</strong> (目标 ${{p.ct}}x)</span>
      <span>基准杠杆: <strong style="color:#22c55e;">${{p.be}}x</strong> (目标 ${{p.bt}}x)</span>
      <span>Tier 4: <strong style="color:#f59e0b;">${{p.m4 || '未触发'}}</strong></span>
      <span>${{esc(st.diag.symbol)}}: <strong>${{p.px ?? '-'}}</strong> | TNX: <strong>${{p.tnx ?? '-'}}%</strong> | PE: <strong>${{p.pe ?? '-'}}</strong></span>
    `;
  }}
}}

function buildXueqiuAttributionBlock(key) {{
  const st = CHART_STORE[key];
  const d = st.diag;
  const pts = d.equity_curve || [];
  const swings = d.price_attribution_swings || [];
  if (pts.length < 2) return "";

  const W = 980, H = 260;
  const padL = 58, padR = 24, padT = 26, padB = 28;
  const plotW = W - padL - padR;
  const xAt = i => padL + (i / (pts.length - 1)) * plotW;

  const validPx = pts.filter(p => p.px !== null && p.px > 0);
  if (!validPx.length) return `<div class="muted">暂无标的价格序列</div>`;
  const minP = Math.min(...validPx.map(p => p.px)) * 0.94;
  const maxP = Math.max(...validPx.map(p => p.px)) * 1.05;
  const yP = v => padT + ((maxP - v) / (maxP - minP || 1)) * (H - padT - padB);

  const findIdx = dt => {{
    let best = 0;
    for (let i = 0; i < pts.length; i++) {{ if (pts[i].d <= dt) best = i; else break; }}
    return best;
  }};

  const activeIdx = Math.max(0, Math.min(swings.length - 1, st.activeSwingIdx ?? 0));

  let swingRects = "";
  let pivotLabels = "";
  swings.forEach((sw, si) => {{
    const i1 = findIdx(sw.start_date), i2 = findIdx(sw.end_date);
    const x1 = xAt(i1), x2 = xAt(i2);
    const isUp = sw.direction === "up";
    const isAct = si === activeIdx;
    const fill = isUp
      ? (isAct ? "rgba(239, 68, 68, 0.24)" : "rgba(239, 68, 68, 0.08)")
      : (isAct ? "rgba(34, 197, 94, 0.24)" : "rgba(34, 197, 94, 0.08)");
    const tipTitle = (sw.market_headline_zh ? `[${{sw.market_headline_zh}}] ` : "") + (sw.attribution_zh || "");
    swingRects += `<rect x="${{x1.toFixed(1)}}" y="${{padT}}" width="${{Math.max(3, x2 - x1).toFixed(1)}}" height="${{H - padT - padB}}" fill="${{fill}}" style="cursor:pointer;" onclick="selectSwing('${{key}}',${{si}})"><title>${{esc(tipTitle)}}</title></rect>`;

    // 标出波段顶底价格与涨/跌小标（雪球风格）
    const mx = (x1 + x2) / 2;
    const tagBg = isUp ? "#ef4444" : "#22c55e";
    pivotLabels += `<rect x="${{(mx-10).toFixed(1)}}" y="${{padT+4}}" width="20" height="16" rx="3" fill="${{tagBg}}" opacity="0.85" style="cursor:pointer;" onclick="selectSwing('${{key}}',${{si}})"/>`;
    pivotLabels += `<text x="${{mx.toFixed(1)}}" y="${{padT+15}}" text-anchor="middle" fill="#fff" font-size="10.5" font-weight="700" style="pointer-events:none;">${{isUp ? '涨' : '跌'}}</text>`;

    const py2 = yP(sw.end_price);
    pivotLabels += `<circle cx="${{x2.toFixed(1)}}" cy="${{py2.toFixed(1)}}" r="3" fill="${{tagBg}}"/>`;
    pivotLabels += `<text x="${{x2.toFixed(1)}}" y="${{(isUp ? py2 - 6 : py2 + 13).toFixed(1)}}" text-anchor="middle" fill="#e2e8f0" font-size="10">${{sw.end_price}}</text>`;
  }});

  let grid = "";
  for (let g = 0; g <= 4; g++) {{
    const frac = g / 4;
    const yy = padT + frac * (H - padT - padB);
    const pv = maxP - frac * (maxP - minP);
    grid += `<line x1="${{padL}}" y1="${{yy.toFixed(1)}}" x2="${{W - padR}}" y2="${{yy.toFixed(1)}}" stroke="#1e293b" stroke-width="1"/>`;
    grid += `<text x="${{padL - 8}}" y="${{(yy + 4).toFixed(1)}}" text-anchor="end" fill="#94a3b8" font-size="10.5">${{pv.toFixed(0)}}</text>`;
  }}
  const pxPath = pts.map((p, i) => p.px ? `${{i===0?'M':'L'}}${{xAt(i).toFixed(1)}},${{yP(p.px).toFixed(1)}}` : "").filter(Boolean).join(" ");
  let xTicks = "";
  const tickCount = Math.min(8, pts.length);
  for (let t = 0; t < tickCount; t++) {{
    const idx = Math.round((t / Math.max(1, tickCount - 1)) * (pts.length - 1));
    xTicks += `<text x="${{xAt(idx).toFixed(1)}}" y="${{H - 8}}" text-anchor="middle" fill="#94a3b8" font-size="10.5">${{pts[idx].d.slice(0, 7)}}</text>`;
  }}

  // 叠印雪球每日「涨/跌」真实事件圆点（悬停直接看雪球原话）
  const xqEvents = d.xueqiu_events || [];
  let xqDots = "";
  xqEvents.forEach(ev => {{
    const ei = findIdx(ev.d);
    const epx = pts[ei]?.px;
    if (!epx) return;
    const ex = xAt(ei), ey = yP(epx);
    const col = ev.tag === "涨" ? "#f87171" : "#4ade80";
    xqDots += `<circle cx="${{ex.toFixed(1)}}" cy="${{ey.toFixed(1)}}" r="4" fill="${{col}}" stroke="#0f172a" stroke-width="1.2" style="cursor:pointer;"><title>📰 雪球归因 [${{ev.d}} ${{ev.tag}}] ${{esc(ev.reason || ev.description)}}</title></circle>`;
  }});

  const curSw = swings[activeIdx];
  const pills = swings.map((sw, si) => {{
    const shortHead = sw.market_headline_zh
      ? ` · ${{sw.market_headline_zh.length > 14 ? sw.market_headline_zh.slice(0, 14) + "…" : sw.market_headline_zh}}`
      : "";
    return `
      <span class="swing-pill ${{sw.direction}} ${{si === activeIdx ? 'active' : ''}}" title="${{esc(sw.market_headline_zh || '')}}" onclick="selectSwing('${{key}}',${{si}})">
        ${{sw.direction === 'up' ? '🔴涨' : '🟢跌'}} ${{sw.start_date.slice(2,7)}}~${{sw.end_date.slice(2,7)}} (${{fmtPct(sw.price_ret, true, 1)}})${{esc(shortHead)}}
      </span>
    `;
  }}).join("");

  const sourceBadgeOf = src => {{
    if (src === "verified_history+xueqiu") return '<span class="badge blue">已核验市场史实 + 雪球异动</span>';
    if (src === "verified_history") return '<span class="badge purple">已核验市场史实</span>';
    if (src === "xueqiu") return '<span class="badge blue">雪球真实归因</span>';
    return '<span class="badge amber">待补充外部事件</span>';
  }};

  const renderNewsEvents = evs => {{
    if (!evs || !evs.length) return "";
    const items = evs.slice(0, 8).map(ev => {{
      const srcBadge = ev.source === "xueqiu"
        ? '<span class="badge blue">雪球每日异动</span>'
        : '<span class="badge purple">关键催化里程碑</span>';
      const tagBadge = ev.tag === "涨"
        ? '<span class="badge red">涨</span>'
        : (ev.tag === "跌" ? '<span class="badge green">跌</span>' : '');
      return `<li style="margin:5px 0;">${{srcBadge}} ${{tagBadge}} <span class="muted">${{esc(ev.d)}}</span>：${{esc(ev.reason || ev.description)}}</li>`;
    }}).join("");
    return `<div style="margin-top:10px; padding-top:8px; border-top:1px dashed var(--border);"><strong style="font-size:12.5px; color:var(--accent);">🗓️ 区间内关键催化时间线（真实新闻/宏观里程碑 + 雪球异动）</strong><ul style="margin:6px 0 0 18px; padding:0; font-size:12.5px; color:#e2e8f0;">${{items}}</ul></div>`;
  }};

  const callout = curSw ? `
    <div class="swing-callout" id="xq_box_${{key}}">
      <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; align-items:center;">
        <strong>📌 波段真实市场归因：${{curSw.start_date}} ~ ${{curSw.end_date}} ${{curSw.market_headline_zh ? '· ' + esc(curSw.market_headline_zh) : ''}}</strong>
        <span>
          ${{sourceBadgeOf(curSw.attribution_source)}}
          <span class="badge ${{curSw.direction==='up'?'red':'green'}}">${{esc(d.symbol)}} ${{fmtPct(curSw.price_ret, true, 1)}}</span>
          <span class="badge blue">候选 ${{fmtPct(curSw.cand_ret, true, 1)}} vs 基准 ${{fmtPct(curSw.base_ret, true, 1)}}</span>
          <span class="badge ${{curSw.excess_ret >= 0 ? 'green' : 'amber'}}">相对基准 ${{fmtPct(curSw.excess_ret, true, 1)}}</span>
        </span>
      </div>
      <div style="margin-top:10px; padding:10px 12px; border-radius:8px; background:rgba(56,189,248,0.08); border-left:3px solid var(--accent); color:#f8fafc; font-size:13.5px; line-height:1.65;">
        <strong>📰 真实市场涨跌主因：</strong>${{esc(curSw.attribution_zh || "暂无已核验事件归因")}}
      </div>
      ${{renderNewsEvents(curSw.news_events)}}
      <div style="margin-top:12px; padding-top:10px; border-top:1px dashed var(--border); color:#94a3b8; font-size:12px;">
        <div style="margin-bottom:6px;"><strong style="color:#cbd5e1;">📊 同期量化指标拆解（仅作数学辅助观察，非消息面因果）：</strong>${{esc(curSw.quant_breakdown_zh || "")}}</div>
        <div style="display:flex; flex-wrap:wrap; gap:16px;">
          <span>隐含盈利变动: <strong style="color:#e2e8f0;">${{curSw.eps_contrib !== null ? fmtPct(curSw.eps_contrib, true, 1) : '-'}}</strong></span>
          <span>PE 估值变动: <strong style="color:#e2e8f0;">${{curSw.pe_contrib !== null ? fmtPct(curSw.pe_contrib, true, 1) : '-'}}</strong> (${{curSw.pe_start ?? '-'}}x → ${{curSw.pe_end ?? '-'}}x)</span>
          <span>10Y 美债变动: <strong style="color:#e2e8f0;">${{curSw.tnx_delta_bps !== null ? (curSw.tnx_delta_bps >= 0 ? '+' : '') + curSw.tnx_delta_bps + ' bps' : '-'}}</strong></span>
          <span>期间 VIX 峰值: <strong style="color:#e2e8f0;">${{curSw.vix_peak ?? '-'}}</strong></span>
        </div>
      </div>
    </div>
  ` : "";

  const firstD = pts[0].d, lastD = pts[pts.length - 1].d;
  return `
    <div class="svg-wrap">
      <div class="chart-legend">
        <span class="leg-item"><span class="leg-line" style="background:#f8fafc;"></span>${{esc(d.symbol)}} 收盘价</span>
        <span class="leg-item"><span class="leg-line" style="background:#ef4444;height:10px;opacity:0.4;"></span>主要上涨波段（红区）</span>
        <span class="leg-item"><span class="leg-line" style="background:#22c55e;height:10px;opacity:0.4;"></span>主要回调波段（绿区）</span>
        ${{xqEvents.length ? `<span class="leg-item">● 红/绿圆点 = 雪球真实涨跌事件 (${{xqEvents.length}}条，悬停看原话)</span>` : ""}}
      </div>
      <svg width="100%" viewBox="0 0 ${{W}} ${{H}}" style="display:block;">
        ${{grid}}
        ${{swingRects}}
        <path d="${{pxPath}}" fill="none" stroke="#f8fafc" stroke-width="2"/>
        ${{xqDots}}
        ${{pivotLabels}}
        ${{xTicks}}
      </svg>
      <div class="swing-pills">${{pills}}</div>
      ${{callout}}
      <div class="toolbar" style="margin:10px 0 0; padding-top:10px; border-top:1px dashed var(--border);">
        <span class="muted" style="font-size:12px;">🔎 自定义任意区间归因：</span>
        <input type="date" id="xq_s_${{key}}" value="${{firstD}}" min="${{firstD}}" max="${{lastD}}" style="width:150px;" />
        <span class="muted">~</span>
        <input type="date" id="xq_e_${{key}}" value="${{lastD}}" min="${{firstD}}" max="${{lastD}}" style="width:150px;" />
        <button class="btn sm" onclick="computeCustomAttribution('${{key}}')">计算该区间归因</button>
      </div>
      <div id="xq_custom_${{key}}"></div>
    </div>
  `;
}}

function computeCustomAttribution(key) {{
  const st = CHART_STORE[key];
  if (!st) return;
  const pts = st.diag.equity_curve || [];
  const s = document.getElementById("xq_s_" + key)?.value;
  const e = document.getElementById("xq_e_" + key)?.value;
  const sub = pts.filter(p => p.d >= s && p.d <= e && p.px);
  const out = document.getElementById("xq_custom_" + key);
  if (sub.length < 2) {{ out.innerHTML = '<div class="muted" style="margin-top:6px;">该区间交易日不足 2 天。</div>'; return; }}
  const r1 = sub[0], r2 = sub[sub.length - 1];
  const pxRet = r2.px / r1.px - 1;
  const peC = (r1.pe && r2.pe) ? (r2.pe / r1.pe - 1) : null;
  const epsC = (peC !== null && (1 + peC) > 0.05) ? ((1 + pxRet) / (1 + peC) - 1) : null;
  const tnxBps = (r1.tnx !== null && r2.tnx !== null) ? Math.round((r2.tnx - r1.tnx) * 100) : null;
  const cRet = (1 + r2.cr) / (1 + r1.cr) - 1;
  const bRet = (1 + r2.br) / (1 + r1.br) - 1;
  const avgCe = sub.reduce((a,b) => a + (b.ce||0), 0) / sub.length;
  const avgBe = sub.reduce((a,b) => a + (b.be||0), 0) / sub.length;
  const m4Cnt = sub.filter(p => p.m4).length;
  const msInRange = (MARKET_MILESTONES || []).filter(m => m.d >= r1.d && m.d <= r2.d);
  const xqInRange = (st.diag.xueqiu_events || []).filter(ev => ev.d >= r1.d && ev.d <= r2.d);
  const mergedEvents = [
    ...msInRange.map(m => ({{ d: m.d, tag: m.tag, reason: m.reason, src: "关键催化里程碑", cls: "purple" }})),
    ...xqInRange.map(ev => ({{ d: ev.d, tag: ev.tag, reason: ev.reason || ev.description, src: "雪球每日异动", cls: "blue" }})),
  ].sort((a, b) => a.d.localeCompare(b.d));
  const eventListHtml = mergedEvents.length
    ? `<div style="margin-top:8px; padding:8px 10px; border-radius:8px; background:rgba(56,189,248,0.08); border-left:3px solid var(--accent);"><strong>📰 区间内真实市场催化事件 (${{mergedEvents.length}}条)：</strong><ul style="margin:6px 0 0 18px;padding:0;font-size:12.5px;color:#f1f5f9;">${{mergedEvents.slice(0,10).map(ev => `<li style="margin:3px 0;"><span class="badge ${{ev.cls}}">${{ev.src}}</span> [${{ev.d}} ${{ev.tag}}] ${{esc(ev.reason)}}</li>`).join("")}}</ul></div>`
    : `<div style="margin-top:8px; font-size:12.5px; color:#f59e0b;">📰 该自定义区间内暂无已收录的重大公开事件或雪球异动记录（以下仅展示同期量化指标变化供辅助参考）。</div>`;
  out.innerHTML = `
    <div class="swing-callout" style="border-color:var(--purple);">
      <strong>🧪 自定义区间 [${{r1.d}} ~ ${{r2.d}}]（共 ${{sub.length}} 采样点）</strong>
      ${{eventListHtml}}
      <div style="margin-top:8px; padding-top:8px; border-top:1px dashed var(--border); font-size:12.5px; color:#cbd5e1;">
        • <strong>量化辅助拆解</strong>：${{esc(st.diag.symbol)}} 涨跌 <strong>${{fmtPct(pxRet,true,1)}}</strong>（${{r1.px}} → ${{r2.px}}），
          隐含盈利变动 <strong>${{epsC !== null ? fmtPct(epsC,true,1) : '-'}}</strong>、
          PE 估值变动 <strong>${{peC !== null ? fmtPct(peC,true,1) : '-'}}</strong>（PE ${{r1.pe ?? '-'}}x → ${{r2.pe ?? '-'}}x）；
          10Y 美债 <strong>${{tnxBps !== null ? (tnxBps>=0?'+':'') + tnxBps + 'bps' : '-'}}</strong>。<br/>
        • <strong>策略表现对比</strong>：候选 <strong>${{fmtPct(cRet,true,1)}}</strong> vs 基准 <strong>${{fmtPct(bRet,true,1)}}</strong>（超额 <strong class="${{cRet-bRet>=0?'num-pos':'num-neg'}}">${{fmtPct(cRet-bRet,true,1)}}</strong>），
          平均仓位 <strong>${{avgCe.toFixed(2)}}x</strong> vs 基准 <strong>${{avgBe.toFixed(2)}}x</strong>，Tier 4 触发 ${{m4Cnt}} 次。
      </div>
    </div>
  `;
}}

function renderDivergenceTable(episodes) {{
  if (!episodes || !episodes.length) {{
    return `<div class="muted" style="font-size:13px;">该区间内候选与基准仓位基本一致，无显著分歧波段。</div>`;
  }}
  return `
    <div style="overflow-x:auto;">
      <table>
        <thead>
          <tr>
            <th>分歧波段</th>
            <th>期间标的</th>
            <th>候选 vs 基准收益</th>
            <th>超额影响</th>
            <th>平均杠杆对比</th>
            <th>自动归因解释（为什么拉开差距？）</th>
          </tr>
        </thead>
        <tbody>
          ${{episodes.map(ep => `
            <tr>
              <td style="white-space:nowrap;">${{ep.start_date}} ~ ${{ep.end_date}}<div class="muted" style="font-size:11.5px;">${{ep.trading_days}} 交易日 · 触发 ${{ep.trigger_days}} 天</div></td>
              <td class="${{ep.underlying_ret>=0?'num-pos':'num-neg'}}">${{fmtPct(ep.underlying_ret,true,1)}}</td>
              <td>${{fmtPct(ep.cand_ret,true,1)}} vs ${{fmtPct(ep.base_ret,true,1)}}</td>
              <td class="${{ep.excess_ret>=0?'num-pos':'num-neg'}}">${{fmtPct(ep.excess_ret,true,1)}}</td>
              <td><strong>${{ep.avg_cand_exp}}x</strong> vs ${{ep.avg_base_exp}}x</td>
              <td style="font-size:12.5px; color:#e2e8f0;">${{esc(ep.explanation_zh)}}</td>
            </tr>
          `).join("")}}
        </tbody>
      </table>
    </div>
  `;
}}

function renderMacroRegimeTable(summaryMap) {{
  const entries = Object.entries(summaryMap || {{}}).sort((a,b) => a[1].avg_daily_pnl - b[1].avg_daily_pnl);
  const rows = entries.slice(0, 12).map(([label, st], idx) => {{
    const info = parseMacroRegimeLabel(label);
    return `
      <tr>
        <td title="${{esc(info.tooltip)}}" style="cursor:help;">
          ${{idx === 0 && st.avg_daily_pnl < 0 ? '🔥 ' : ''}}<code>${{esc(label)}}</code>
          <span class="tag-zh">${{esc(info.shortZh)}}</span>
        </td>
        <td>${{st.trading_days}} 天</td>
        <td class="${{st.avg_daily_pnl < 0 ? 'num-neg' : 'num-pos'}}">${{Math.round(st.avg_daily_pnl).toLocaleString()}}</td>
        <td class="${{st.total_pnl < 0 ? 'num-neg' : 'num-pos'}}">${{Math.round(st.total_pnl).toLocaleString()}}</td>
        <td>${{fmtPct(st.win_rate)}}</td>
      </tr>
    `;
  }}).join("");

  return `
    <details style="margin-bottom:8px;">
      <summary class="muted" style="cursor:pointer; font-size:12.5px;">📖 展开「流动性_估值_ERP」标签中文速查字典（鼠标悬停任意标签也可查看详细阈值）</summary>
      <div class="dict-box" style="margin-top:6px;">
        <div><strong>第 1 段 · 流动性（利率动量）</strong>：<code>TIGHTENING</code>=紧缩（近2月10Y美债涨≥50bps或政策利率涨≥25bps）｜<code>EASING</code>=宽松（美债降≥35bps或降息）｜<code>NEUTRAL</code>=平稳</div>
        <div style="margin-top:4px;"><strong>第 2 段 · 估值（PE-TTM 5年滚动分位）</strong>：<code>EXTREME_HIGH</code>=极度高估(≥90%)｜<code>HIGH</code>=偏贵(75%~90%)｜<code>NORMAL</code>=正常(20%~75%)｜<code>DEEP_VALUE</code>=深度低估(≤20%)</div>
        <div style="margin-top:4px;"><strong>第 3 段 · ERP 性价比（1/PE − 10Y美债）</strong>：<code>COMPRESSED</code>=风险溢价压缩(≤20%分位或≤0%，买股不如买债香)｜<code>NORMAL</code>=正常｜<code>ATTRACTIVE</code>=极具吸引力(≥80%分位)</div>
      </div>
    </details>
    <div style="overflow-x:auto;">
      <table>
        <thead><tr><th>宏观环境标签 (悬停看精确定义)</th><th>天数</th><th>日均盈亏 (USD)</th><th>累计盈亏 (USD)</th><th>胜率</th></tr></thead>
        <tbody>${{rows || '<tr><td colspan="5" class="muted">无归因数据</td></tr>'}}</tbody>
      </table>
    </div>
  `;
}}

function renderDiagnostics() {{
  const exps = STATE.experiments || [];
  if (!ACTIVE_EXP_ID && exps.length) ACTIVE_EXP_ID = exps[0].candidate_id;

  const tbody = document.getElementById("expTableBody");
  if (!exps.length) {{
    tbody.innerHTML = `<tr><td colspan="9" class="empty">暂无已评估实验记录。</td></tr>`;
    document.getElementById("diagDetailArea").innerHTML = "";
    return;
  }}

  tbody.innerHTML = exps.map(e => {{
    const d = e.diagnostic || {{}};
    const isSel = e.candidate_id === ACTIVE_EXP_ID;
    const isBase = e.status === "BASELINE";
    return `
      <tr class="clickable ${{isSel ? 'selected-row' : ''}}" onclick="selectExperiment('${{esc(e.candidate_id)}}')">
        <td><strong>${{esc(e.candidate_id)}}</strong><div class="muted" style="font-size:12px;">${{esc(e.title)}}</div></td>
        <td>R${{e.round_num}}</td>
        <td>${{fmtPct(e.cagr)}} ${{isBase ? "" : deltaSpan(d.cagr_delta, false, true)}}</td>
        <td>${{fmtPct(e.max_drawdown)}} ${{isBase ? "" : deltaSpan(d.max_dd_delta, true, true)}}</td>
        <td>${{fmtNum(e.sharpe)}} ${{isBase ? "" : deltaSpan(d.sharpe_delta, false, false)}}</td>
        <td>${{fmtNum(e.calmar)}} ${{isBase ? "" : deltaSpan(d.calmar_delta, false, false)}}</td>
        <td>${{d.bull_upside_retention !== undefined ? fmtPct(d.bull_upside_retention) : "-"}}</td>
        <td>${{e.trades}}</td>
        <td>${{statusBadge(e.status)}}</td>
      </tr>
    `;
  }}).join("");

  const cur = exps.find(e => e.candidate_id === ACTIVE_EXP_ID) || exps[0];
  const d = cur.diagnostic;
  if (!d) {{
    document.getElementById("diagDetailArea").innerHTML = "";
    return;
  }}

  const slices = [...(d.crisis_slices || []), ...(d.bull_slices || [])];
  const sliceRows = slices.map(s => `
    <tr>
      <td><span class="badge ${{s.category === 'crisis' ? 'red' : 'green'}}">${{s.category === 'crisis' ? '危机考场' : '牛市考场'}}</span> ${{esc(s.label_zh)}}</td>
      <td class="muted">${{s.start_date}} ~ ${{s.end_date}}</td>
      <td>${{fmtPct(s.period_return, true)}} (基准 ${{fmtPct(s.baseline_return, true)}}) ${{deltaSpan(s.return_delta, false, true)}}</td>
      <td>${{fmtPct(s.max_drawdown)}} (基准 ${{fmtPct(s.baseline_max_drawdown)}}) ${{deltaSpan(s.drawdown_delta, true, true)}}</td>
      <td>${{fmtNum(s.sharpe)}}</td>
    </tr>
  `).join("");

  const chartKey = "dev_" + cur.candidate_id;
  document.getElementById("diagDetailArea").innerHTML = `
    <div class="card">
      <h2>📋 策略深度体检单：${{esc(cur.candidate_id)}} — ${{esc(cur.title)}}</h2>
      <div style="margin-bottom:8px;">${{modPills(cur.strategy_kwargs)}} ${{statusBadge(cur.status)}}</div>
      <div class="muted" style="font-size:13px;"><strong>金融假设：</strong>${{esc(cur.hypothesis)}}</div>
      <pre class="summary-pre">${{esc(d.human_summary || "无摘要")}}</pre>

      ${{renderFullVisualSuite(chartKey, d, cur.status === "BASELINE")}}

      ${{cur.status !== "BASELINE" ? `<h3>🔍 候选与基准的关键分歧波段（超额收益从哪来/亏在哪）</h3>${{renderDivergenceTable(d.divergence_episodes)}}` : ""}}

      <h3>📊 年度滚动表现对比（蓝=候选策略 · 灰=基准 leaps_smartrisk）</h3>
      <div class="svg-wrap">${{buildYearlySvg(d.yearly_folds || [])}}</div>

      <h3>⚔️ 关键历史危机 vs 牛市考场切片</h3>
      <div style="overflow-x:auto;">
        <table>
          <thead><tr><th>考场周期</th><th>区间</th><th>区间收益 (vs 基准)</th><th>最大回撤 (vs 基准)</th><th>Sharpe</th></tr></thead>
          <tbody>${{sliceRows || '<tr><td colspan="5" class="muted">无切片数据</td></tr>'}}</tbody>
        </table>
      </div>

      <h3>🌍 宏观流动性 × 估值环境归因（按日均盈亏从最痛到最优排序）</h3>
      ${{renderMacroRegimeTable(d.macro_regime_summary)}}
    </div>
  `;
}}

function buildYearlySvg(folds) {{
  if (!folds.length) return '<div class="muted">暂无年度折数据</div>';
  const w = Math.max(680, folds.length * 88 + 80);
  const h = 230;
  const padL = 48, padR = 20, padT = 24, padB = 40;
  const plotH = h - padT - padB;
  const allVals = folds.flatMap(f => [f.candidate_return, f.baseline_return, 0]);
  const maxV = Math.max(0.3, ...allVals);
  const minV = Math.min(-0.25, ...allVals);
  const yOf = v => padT + ((maxV - v) / (maxV - minV || 1)) * plotH;
  const zeroY = yOf(0);

  let bars = `<line x1="${{padL}}" y1="${{zeroY}}" x2="${{w - padR}}" y2="${{zeroY}}" stroke="#475569" stroke-width="1"/>`;
  const step = (w - padL - padR) / folds.length;
  folds.forEach((f, i) => {{
    const cx = padL + i * step + step * 0.16;
    const bw = Math.min(26, step * 0.30);
    const yC = yOf(f.candidate_return);
    const yB = yOf(f.baseline_return);
    const rectC = f.candidate_return >= 0
      ? `<rect x="${{cx}}" y="${{yC}}" width="${{bw}}" height="${{Math.max(2, zeroY - yC)}}" rx="3" fill="#38bdf8"><title>${{f.year}} 候选: ${{fmtPct(f.candidate_return,true)}} | MaxDD ${{fmtPct(f.candidate_max_dd)}} | Sharpe ${{fmtNum(f.candidate_sharpe)}}</title></rect>`
      : `<rect x="${{cx}}" y="${{zeroY}}" width="${{bw}}" height="${{Math.max(2, yC - zeroY)}}" rx="3" fill="#ef4444"><title>${{f.year}} 候选: ${{fmtPct(f.candidate_return,true)}} | MaxDD ${{fmtPct(f.candidate_max_dd)}}</title></rect>`;
    const rectB = f.baseline_return >= 0
      ? `<rect x="${{cx + bw + 4}}" y="${{yB}}" width="${{bw}}" height="${{Math.max(2, zeroY - yB)}}" rx="3" fill="#64748b"><title>${{f.year}} 基准: ${{fmtPct(f.baseline_return,true)}} | MaxDD ${{fmtPct(f.baseline_max_dd)}}</title></rect>`
      : `<rect x="${{cx + bw + 4}}" y="${{zeroY}}" width="${{bw}}" height="${{Math.max(2, yB - zeroY)}}" rx="3" fill="#475569"><title>${{f.year}} 基准: ${{fmtPct(f.baseline_return,true)}}</title></rect>`;
    const labelY = f.candidate_return >= 0 ? yC - 5 : yC + 12;
    bars += rectC + rectB
      + `<text x="${{cx + bw/2}}" y="${{labelY}}" text-anchor="middle" fill="#bae6fd" font-size="10">${{(f.candidate_return*100).toFixed(0)}}%</text>`
      + `<text x="${{cx + bw + 2}}" y="${{h - 14}}" text-anchor="middle" fill="#cbd5e1" font-size="11">${{f.year}}</text>`
      + `<text x="${{cx + bw + 2}}" y="${{h - 2}}" text-anchor="middle" fill="${{f.beat_or_match ? '#22c55e' : '#ef4444'}}" font-size="10">${{f.beat_or_match ? '✓' : '✗'}}</text>`;
  }});
  return `<svg width="${{w}}" height="${{h}}" viewBox="0 0 ${{w}} ${{h}}">${{bars}}</svg>`;
}}

function selectExperiment(id) {{
  ACTIVE_EXP_ID = id;
  renderDiagnostics();
  renderGatekeeper();
}}

function renderGatekeeper() {{
  const exps = (STATE.experiments || []).filter(e => e.status !== "BASELINE");
  const tbody = document.getElementById("gateMatrixBody");
  if (!exps.length) {{
    tbody.innerHTML = `<tr><td colspan="6" class="empty">尚无候选策略进入 Gatekeeper 考核。请先在「1. 大脑提案」中勾选并运行候选。</td></tr>`;
    document.getElementById("gateDetailArea").innerHTML = "";
    return;
  }}

  const cell = (checks, name) => {{
    const c = (checks || []).find(x => x.gate_name === name);
    if (!c) return '<span class="muted">未运行</span>';
    return c.passed ? '<span class="badge green">✅ PASS</span>' : '<span class="badge red">❌ FAIL</span>';
  }};

  tbody.innerHTML = exps.map(e => {{
    const checks = e.gate_report?.checks || [];
    const sel = e.candidate_id === ACTIVE_EXP_ID;
    return `
      <tr class="clickable ${{sel ? 'selected-row' : ''}}" onclick="selectExperiment('${{esc(e.candidate_id)}}')">
        <td><strong>${{esc(e.candidate_id)}}</strong><div class="muted" style="font-size:12px;">${{esc(e.title)}}</div></td>
        <td>${{cell(checks, "gate1_static_and_sign")}}</td>
        <td>${{cell(checks, "gate2_walk_forward")}}</td>
        <td>${{cell(checks, "gate3_plateau_and_cross_symbol")}}</td>
        <td>${{cell(checks, "gate4_lockbox")}}</td>
        <td>${{statusBadge(e.status)}}</td>
      </tr>
    `;
  }}).join("");

  const cur = exps.find(e => e.candidate_id === ACTIVE_EXP_ID) || exps[0];
  const gr = cur.gate_report;
  if (!gr) {{
    document.getElementById("gateDetailArea").innerHTML = "";
    return;
  }}
  const gateTitles = {{
    "gate1_static_and_sign": "Gate 1 · 网格白名单 + 防踏空 + 言行一致",
    "gate2_walk_forward": "Gate 2 · 9年滚动分段模拟考",
    "gate3_plateau_and_cross_symbol": "Gate 3 · ±15% 参数高原 + SPY 跨标的",
    "gate4_lockbox": "Gate 4 · Lockbox 保险柜终极盲测",
  }};
  const boxes = ["gate1_static_and_sign", "gate2_walk_forward", "gate3_plateau_and_cross_symbol", "gate4_lockbox"].map(gname => {{
    const chk = (gr.checks || []).find(c => c.gate_name === gname);
    if (!chk) {{
      return `<div class="gate-box wait"><strong>${{gateTitles[gname]}}</strong><div class="muted" style="margin-top:6px;font-size:12.5px;">${{gname === 'gate4_lockbox' ? (gr.eligible_for_lockbox ? '已获资格，待人工在「Tab 5」手动解锁' : '前置门禁未通过，已锁定') : '因前置关卡淘汰未执行'}}</div></div>`;
    }}
    let extra = "";
    const det = chk.details || {{}};
    if (gname === "gate2_walk_forward" && det.overfitting_score !== undefined) {{
      const pct = Math.min(100, Math.round(det.overfitting_score * 100));
      extra = `<div style="margin-top:8px;font-size:12px;">过拟合风险评分: <strong>${{det.overfitting_score}}</strong> (越低越好，上限 0.60)<div class="meter"><div class="meter-fill" style="width:${{pct}}%;background:${{pct < 35 ? '#22c55e' : (pct < 60 ? '#f59e0b' : '#ef4444')}};"></div></div></div>`;
    }}
    if (gname === "gate3_plateau_and_cross_symbol" && det.perturb_minus) {{
      extra = `<div style="margin-top:8px;font-size:12px;line-height:1.7;">
        • -15% 扰动: Sharpe <strong>${{det.perturb_minus.sharpe}}</strong> / Calmar <strong>${{det.perturb_minus.calmar}}</strong><br/>
        • +15% 扰动: Sharpe <strong>${{det.perturb_plus.sharpe}}</strong> / Calmar <strong>${{det.perturb_plus.calmar}}</strong><br/>
        • 跨标的 ${{esc(det.cross_symbol)}}: Sharpe <strong>${{det.cross_sharpe}}</strong> (${{fmtNum(det.cross_sharpe_delta,3,true)}}) / Calmar <strong>${{det.cross_calmar}}</strong> (${{fmtNum(det.cross_calmar_delta,3,true)}})
      </div>`;
    }}
    return `
      <div class="gate-box ${{chk.passed ? 'pass' : 'fail'}}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <strong style="font-size:13.5px;">${{gateTitles[gname]}}</strong>
          <span class="badge ${{chk.passed ? 'green' : 'red'}}">${{chk.passed ? 'PASS' : 'FAIL'}}</span>
        </div>
        <div style="margin-top:8px;font-size:12.5px;color:#cbd5e1;">${{esc(chk.reason)}}</div>
        ${{extra}}
      </div>
    `;
  }}).join("");

  document.getElementById("gateDetailArea").innerHTML = `
    <div class="card">
      <h2>🔎 监考官逐关评语：${{esc(cur.candidate_id)}}</h2>
      <div class="gate-flow">${{boxes}}</div>
    </div>
  `;
}}

function renderSimpleMarkdown(md) {{
  const lines = (md || "").split("\\n");
  let html = "", inList = false;
  for (const raw of lines) {{
    const line = raw.trimEnd();
    if (line.startsWith("- ")) {{
      if (!inList) {{ html += "<ul>"; inList = true; }}
      html += "<li>" + inlineMd(line.slice(2)) + "</li>";
      continue;
    }}
    if (inList) {{ html += "</ul>"; inList = false; }}
    if (line.startsWith("### ")) html += "<h3>" + inlineMd(line.slice(4)) + "</h3>";
    else if (line.startsWith("## ")) html += "<h2>" + inlineMd(line.slice(3)) + "</h2>";
    else if (line.startsWith("# ")) html += "<h1>" + inlineMd(line.slice(2)) + "</h1>";
    else if (line.startsWith("> ")) html += "<blockquote>" + inlineMd(line.slice(2)) + "</blockquote>";
    else if (line === "---") html += "<hr style='border:0;border-top:1px solid #334155;margin:12px 0;'/>";
    else if (line.trim()) html += "<p>" + inlineMd(line) + "</p>";
  }}
  if (inList) html += "</ul>";
  return html;
}}
function inlineMd(s) {{
  return esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\\*\\*([^*]+)\\*\\*/g, "<strong>$1</strong>");
}}

function renderPlaybook() {{
  document.getElementById("playbookRender").innerHTML = renderSimpleMarkdown(STATE.playbook_markdown || "");
  const allItems = [
    ...(STATE.proposals || []).map(p => ({{ id: p.candidate_id, round: p.round_num, title: p.title, status: p.proposal_status, refs: p.referenced_lessons || [] }})),
  ];
  const area = document.getElementById("traceabilityArea");
  if (!allItems.length) {{
    area.innerHTML = `<div class="muted">暂无提案溯源记录。</div>`;
    return;
  }}
  area.innerHTML = allItems.map(it => `
    <div style="padding:10px 0; border-bottom:1px solid var(--border);">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <strong>R${{it.round}} · ${{esc(it.id)}}</strong> ${{statusBadge(it.status)}}
      </div>
      <div class="muted" style="font-size:12px; margin:2px 0 6px;">${{esc(it.title)}}</div>
      <div class="ref-list">
        ${{(it.refs.length ? it.refs : ["通用初始先验"]).map(r => `<span class="ref-pill">📘 ${{esc(r)}}</span>`).join("")}}
      </div>
    </div>
  `).join("");
}}

function lockboxVerdict(e, lb) {{
  if (!lb) return {{ cls: "amber", text: "🔒 尚未开启保险柜盲测", note: "" }};
  const passed = e.status === "LOCKBOX_PASSED";
  if (!passed) return {{ cls: "red", text: "⚠️ 不推荐上线（未通过保险柜底线）", note: "样本外收益或回撤衰减超限，建议回到研发期继续进化。" }};
  const strictStrong = (lb.sharpe_delta >= -0.02) && (lb.max_dd_delta <= 0.005);
  const riskAdjStrong = (lb.sharpe_delta >= 0.10) && (lb.calmar_delta >= 0.15) && (lb.max_dd_delta <= 0.015);
  if (strictStrong || riskAdjStrong) {{
    const reason = strictStrong
      ? "样本外优于/持平基准"
      : "样本外夏普与卡玛显著跃升，回撤受控";
    return {{
      cls: "green",
      text: `🏆 强推荐进入影子盘观察（${{reason}}）`,
      note: "研发期与 2025+ 样本外双线显著领先基准，建议上线影子盘跟踪真实盘口与成交滑点。"
    }};
  }}
  const betterReturnMoreDD = (lb.sharpe_delta > 0 && lb.calmar_delta > 0);
  const subLabel = betterReturnMoreDD
    ? "通过底线，夏普占优但回撤略增"
    : "通过底线，但近两年略逊于基准";
  const subNote = betterReturnMoreDD
    ? "样本外夏普与卡玛优于基准，但最大回撤增幅略超 0.5%~1.5% 严格线；请结合下方「自动分歧归因」评估风险偏好后决定是否上线。"
    : "虽然未触发样本外崩盘底线，但 2025~2026 收益/回撤弱于原版基准；请重点查看下方「自动分歧归因」和「仓位暴露图」判断是正常防守代价还是规则误触发，再决定是否上线。";
  return {{ cls: "amber", text: `⚖️ 谨慎观察（${{subLabel}}）`, note: subNote }};
}}

function toggleLockboxCard(cid, forceState) {{
  LOCKBOX_INIT_DONE = true;
  if (forceState === true) EXPANDED_LOCKBOX_IDS.add(cid);
  else if (forceState === false) EXPANDED_LOCKBOX_IDS.delete(cid);
  else if (EXPANDED_LOCKBOX_IDS.has(cid)) EXPANDED_LOCKBOX_IDS.delete(cid);
  else EXPANDED_LOCKBOX_IDS.add(cid);
  renderLockbox();
}}

function focusLockboxCard(cid) {{
  LOCKBOX_INIT_DONE = true;
  if (EXPANDED_LOCKBOX_IDS.has(cid) && EXPANDED_LOCKBOX_IDS.size === 1) {{
    EXPANDED_LOCKBOX_IDS.delete(cid);
  }} else {{
    EXPANDED_LOCKBOX_IDS.add(cid);
  }}
  renderLockbox();
  const el = document.getElementById("lb_card_" + cid);
  if (el) el.scrollIntoView({{ behavior: "smooth", block: "nearest" }});
}}

function setAllLockboxExpanded(expand) {{
  LOCKBOX_INIT_DONE = true;
  EXPANDED_LOCKBOX_IDS.clear();
  if (expand) {{
    const exps = (STATE.experiments || []).filter(e => e.gate_report?.eligible_for_lockbox || e.status === "LOCKBOX_PASSED" || e.status === "LOCKBOX_FAILED");
    exps.forEach(e => EXPANDED_LOCKBOX_IDS.add(e.candidate_id));
  }}
  renderLockbox();
}}

function latestPromotionOf(cid) {{
  const decs = (STATE.promotion_decisions || []).filter(d => d.candidate_id === cid);
  return decs.length ? decs[0] : null;
}}

function promoBadgeHtml(dec) {{
  if (!dec) return "";
  const map = {{
    "SHADOW_APPROVED": ["green", "🟢 已批准影子盘"],
    "DEFERRED": ["amber", "⏸️ 已暂缓"],
    "REJECTED": ["red", "❌ 已驳回"],
  }};
  const [cls, txt] = map[dec.decision] || ["blue", dec.decision];
  return `<span class="badge ${{cls}}" title="审批时间: ${{esc(dec.decided_at || '')}} ${{esc(dec.note || '')}}">${{txt}}</span>`;
}}

function renderLockbox() {{
  const exps = (STATE.experiments || []).filter(e => e.gate_report?.eligible_for_lockbox || e.status === "LOCKBOX_PASSED" || e.status === "LOCKBOX_FAILED");
  const area = document.getElementById("lockboxCandidatesArea");
  if (!exps.length) {{
    area.innerHTML = `<div class="card"><div class="empty">目前尚无通过 Gate 1~3 的候选策略。请先在「1. 大脑提案」勾选候选并完成研发期三关考核，优胜者会自动出现在这里等待你手动解锁保险柜。</div></div>`;
  }} else {{
    // 首次进入仅默认展开 1 个代表策略，其余折叠，避免多策略堆叠过长
    if (!LOCKBOX_INIT_DONE) {{
      LOCKBOX_INIT_DONE = true;
      const firstOpened = exps.find(e => Boolean(e.gate_report?.lockbox_report)) || exps[0];
      if (firstOpened) EXPANDED_LOCKBOX_IDS.add(firstOpened.candidate_id);
    }}

    const summaryRows = exps.map(e => {{
      const lb = e.gate_report?.lockbox_report;
      const verdict = lockboxVerdict(e, lb);
      const latestDec = latestPromotionOf(e.candidate_id);
      const isOpen = EXPANDED_LOCKBOX_IDS.has(e.candidate_id);
      return `
        <tr class="clickable ${{isOpen ? 'active-row' : ''}}" onclick="focusLockboxCard('${{esc(e.candidate_id)}}')">
          <td>
            <span style="display:inline-block;width:16px;color:var(--accent);">${{isOpen ? '▼' : '▶'}}</span>
            <strong>${{esc(e.candidate_id)}}</strong>
            <div class="muted" style="font-size:12px;margin-left:20px;">${{esc(e.title)}}</div>
          </td>
          <td>R${{e.round_num}}</td>
          <td>${{fmtPct(e.cagr)}} / ${{fmtNum(e.calmar)}}</td>
          <td>${{lb ? `${{fmtPct(lb.cagr)}} ${{deltaSpan(lb.cagr_delta, false, true)}}` : '<span class="muted">未开柜</span>'}}</td>
          <td>${{lb ? `${{fmtPct(lb.max_drawdown)}} ${{deltaSpan(lb.max_dd_delta, true, true)}}` : '<span class="muted">-</span>'}}</td>
          <td>${{lb ? `${{fmtNum(lb.sharpe)}} / ${{fmtNum(lb.calmar)}}` : '<span class="muted">-</span>'}}</td>
          <td><span class="badge ${{verdict.cls}}">${{verdict.text}}</span> ${{promoBadgeHtml(latestDec)}}</td>
          <td style="text-align:right;" onclick="event.stopPropagation();">
            <button class="btn sm secondary ${{isOpen ? 'active' : ''}}" onclick="toggleLockboxCard('${{esc(e.candidate_id)}}')">${{isOpen ? '▲ 收起报告' : '▼ 展开报告'}}</button>
          </td>
        </tr>
      `;
    }}).join("");

    const overviewCard = `
      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:10px;">
          <h2 style="margin:0;">🗂️ 保险柜候选一览总表（共 ${{exps.length}} 个 · 当前展开 ${{exps.filter(e => EXPANDED_LOCKBOX_IDS.has(e.candidate_id)).length}} 个，点击任意行缩放详情）</h2>
          <div class="toolbar" style="margin:0;">
            <button class="btn sm secondary" onclick="setAllLockboxExpanded(true)">📂 全部展开</button>
            <button class="btn sm secondary" onclick="setAllLockboxExpanded(false)">📁 全部收起</button>
          </div>
        </div>
        <div style="overflow-x:auto;">
          <table>
            <thead>
              <tr>
                <th>候选策略</th>
                <th>轮次</th>
                <th>研发期 CAGR / Calmar</th>
                <th>样本外 CAGR (vs基准)</th>
                <th>样本外 MaxDD (vs基准)</th>
                <th>样本外 Sharpe / Calmar</th>
                <th>推荐评级 / 审批状态</th>
                <th style="text-align:right;">操作</th>
              </tr>
            </thead>
            <tbody>${{summaryRows}}</tbody>
          </table>
        </div>
      </div>
    `;

    const cardsHtml = exps.map(e => {{
      const lb = e.gate_report?.lockbox_report;
      const opened = Boolean(lb);
      const isOpen = EXPANDED_LOCKBOX_IDS.has(e.candidate_id);
      const verdict = lockboxVerdict(e, lb);
      const latestDec = latestPromotionOf(e.candidate_id);
      const lbCmd = `.venv/bin/python -m src.rsi.cli lockbox-verify ${{e.candidate_id}}`;
      const lbChartKey = "lb_" + e.candidate_id;

      const compactMetrics = opened
        ? `样本外 CAGR <strong>${{fmtPct(lb.cagr)}}</strong> (${{deltaSpan(lb.cagr_delta, false, true)}}) · MaxDD <strong>${{fmtPct(lb.max_drawdown)}}</strong> (${{deltaSpan(lb.max_dd_delta, true, true)}}) · Sharpe <strong>${{fmtNum(lb.sharpe)}}</strong> · Calmar <strong>${{fmtNum(lb.calmar)}}</strong>`
        : `研发期 (2016~2024): CAGR ${{fmtPct(e.cagr)}} · MaxDD ${{fmtPct(e.max_drawdown)}} · Sharpe ${{fmtNum(e.sharpe)}} · Calmar ${{fmtNum(e.calmar)}}`;

      return `
        <div class="card" id="lb_card_${{esc(e.candidate_id)}}" style="border-color:${{isOpen ? 'var(--accent)' : 'var(--border)'}};">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; cursor:pointer;" onclick="toggleLockboxCard('${{esc(e.candidate_id)}}')">
            <div>
              <h2 style="margin:0;">
                <span style="color:var(--accent);font-size:14px;">${{isOpen ? '▼' : '▶'}}</span>
                ${{esc(e.candidate_id)}} — ${{esc(e.title)}}
              </h2>
              <div class="muted" style="font-size:12.5px; margin-top:4px;">${{compactMetrics}}</div>
            </div>
            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;" onclick="event.stopPropagation();">
              ${{promoBadgeHtml(latestDec)}}
              <span class="badge ${{verdict.cls}}">${{verdict.text}}</span>
              <button class="btn sm secondary ${{isOpen ? 'active' : ''}}" onclick="toggleLockboxCard('${{esc(e.candidate_id)}}')">${{isOpen ? '▲ 收起详情' : '▼ 展开完整报告'}}</button>
            </div>
          </div>
          ${{!isOpen ? "" : `
            <div style="margin-top:12px; padding-top:12px; border-top:1px solid var(--border);">
              <div class="muted" style="font-size:12.5px; margin-bottom:8px;">研发期 (2016~2024): CAGR ${{fmtPct(e.cagr)}} · MaxDD ${{fmtPct(e.max_drawdown)}} · Sharpe ${{fmtNum(e.sharpe)}} · Calmar ${{fmtNum(e.calmar)}}</div>
              <div>${{modPills(e.strategy_kwargs)}}</div>
              <p style="font-size:13px; color:#cbd5e1;"><strong>策略逻辑：</strong>${{esc(e.hypothesis)}}</p>
              ${{!opened ? `
                <div class="toolbar" style="margin-bottom:0;">
                  ${{LIVE_MODE
                    ? `<button class="btn amber" onclick="triggerLockbox('${{esc(e.candidate_id)}}')">🔓 手动开启保险柜终极盲测 (仅限 1 次)</button>`
                    : `<div class="cmd-box" style="flex:1;margin-top:0;"><span>解锁命令：<code>${{esc(lbCmd)}}</code></span><button class="btn secondary" onclick="copyText('${{esc(lbCmd)}}')">复制</button></div>`
                  }}
                </div>
              ` : `
                <div style="background:#0f172a; border:1px solid ${{verdict.cls==='green'?'var(--green)':(verdict.cls==='amber'?'var(--amber)':'var(--red)')}}; border-radius:10px; padding:16px; margin-top:10px;">
                  <strong style="color:${{verdict.cls==='green'?'var(--green)':(verdict.cls==='amber'?'var(--amber)':'var(--red)')}};">🔒 Lockbox ${{esc(lb.start_date)}} ~ ${{esc(lb.end_date)}} 样本外深度复盘</strong>
                  <p class="muted" style="font-size:12.5px; margin:6px 0 10px;">${{esc(verdict.note)}}</p>

                  <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(175px,1fr)); gap:10px; font-size:13px; margin-bottom:10px;">
                    <div class="kpi" style="padding:10px 12px;"><div class="label">样本外年化 CAGR</div><div class="val" style="font-size:18px;">${{fmtPct(lb.cagr)}}</div><div class="sub">基准 ${{fmtPct(lb.baseline_cagr)}} ${{deltaSpan(lb.cagr_delta, false, true)}}</div></div>
                    <div class="kpi" style="padding:10px 12px;"><div class="label">样本外最大回撤</div><div class="val" style="font-size:18px;">${{fmtPct(lb.max_drawdown)}}</div><div class="sub">基准 ${{fmtPct(lb.baseline_max_drawdown)}} ${{deltaSpan(lb.max_dd_delta, true, true)}}</div></div>
                    <div class="kpi" style="padding:10px 12px;"><div class="label">样本外 Sharpe</div><div class="val" style="font-size:18px;">${{fmtNum(lb.sharpe)}}</div><div class="sub">基准 ${{fmtNum(lb.baseline_sharpe)}} ${{deltaSpan(lb.sharpe_delta, false, false)}}</div></div>
                    <div class="kpi" style="padding:10px 12px;"><div class="label">样本外 Calmar</div><div class="val" style="font-size:18px;">${{fmtNum(lb.calmar)}}</div><div class="sub">基准 ${{fmtNum(lb.baseline_calmar)}} ${{deltaSpan(lb.calmar_delta, false, false)}}</div></div>
                  </div>

                  <h3>🔍 为什么样本外会跑赢 / 跑输基准？（自动定位分歧波段与触发信号）</h3>
                  ${{renderDivergenceTable(lb.divergence_episodes)}}

                  ${{renderFullVisualSuite(lbChartKey, lb, false)}}

                  <h3>🌍 样本外宏观环境归因</h3>
                  ${{renderMacroRegimeTable(lb.macro_regime_summary)}}

                  ${{latestDec ? `
                    <div style="margin-top:12px; padding:10px 12px; border-radius:8px; background:rgba(34,197,94,0.12); border:1px solid rgba(34,197,94,0.4); font-size:12.5px; color:#dcfce7;">
                      ✅ <strong>当前最新审批决议：</strong>${{promoBadgeHtml(latestDec)}}（时间: ${{esc((latestDec.decided_at || '').slice(0,16))}}${{latestDec.note ? ' · 备注: ' + esc(latestDec.note) : ''}}）。说明：审批决议仅写入审计台账，系统不会自动改动 <code>config/trading/</code> 实盘配置。
                    </div>
                  ` : ""}}

                  ${{LIVE_MODE ? `
                    <div class="toolbar" style="margin-top:14px; margin-bottom:0; padding-top:12px; border-top:1px solid var(--border);">
                      <input type="text" id="decNote_${{esc(e.candidate_id)}}" placeholder="输入你的上线审批备注（如：批准挂模拟盘观察 1 个月 / 暂缓待优化）" style="max-width:440px;" />
                      <button class="btn success" onclick="recordDecision('${{esc(e.candidate_id)}}','SHADOW_APPROVED')">✅ 批准进入影子盘观察</button>
                      <button class="btn secondary" onclick="recordDecision('${{esc(e.candidate_id)}}','DEFERRED')">⏸️ 暂缓，继续进化</button>
                      <button class="btn danger" onclick="recordDecision('${{esc(e.candidate_id)}}','REJECTED')">❌ 驳回</button>
                    </div>
                    <div id="decFeedback_${{esc(e.candidate_id)}}" style="margin-top:6px; font-size:12.5px;"></div>
                  ` : ""}}
                </div>
              `}}
            </div>
          `}}
        </div>
      `;
    }}).join("");

    area.innerHTML = overviewCard + cardsHtml;
  }}

  const audits = STATE.lockbox_audits || [];
  document.getElementById("lockboxAuditTable").innerHTML = audits.length
    ? `<table><thead><tr><th>#</th><th>候选</th><th>盲测区间</th><th>结果</th><th>时间</th></tr></thead><tbody>${{audits.map(a => `<tr><td>${{a.audit_id}}</td><td><code>${{esc(a.candidate_id)}}</code></td><td>${{a.start_date}}~${{a.end_date}}</td><td><span class="badge ${{a.passed ? 'green' : 'red'}}">${{a.passed ? 'PASS' : 'FAIL'}}</span></td><td class="muted">${{esc(a.opened_at.slice(0,16))}}</td></tr>`).join("")}}</tbody></table>`
    : `<div class="muted">保险柜尚未开启过（0 次审计记录）。</div>`;

  const decs = STATE.promotion_decisions || [];
  document.getElementById("promotionHistoryTable").innerHTML = decs.length
    ? `<table><thead><tr><th>#</th><th>候选</th><th>老板决议</th><th>备注</th><th>时间</th></tr></thead><tbody>${{decs.map(d => `<tr><td>${{d.decision_id}}</td><td><code>${{esc(d.candidate_id)}}</code></td><td><span class="badge ${{d.decision==='SHADOW_APPROVED'?'green':(d.decision==='REJECTED'?'red':'amber')}}">${{esc(d.decision)}}</span></td><td>${{esc(d.note)}}</td><td class="muted">${{esc(d.decided_at.slice(0,16))}}</td></tr>`).join("")}}</tbody></table>`
    : `<div class="muted">暂无上线审批记录。</div>`;
}}

// === Interactive Actions ===
function copyText(txt) {{
  navigator.clipboard?.writeText(txt).then(() => alert("已复制命令到剪贴板！"));
}}
function toggleCustomForm() {{
  const el = document.getElementById("customProposalWrap");
  el.style.display = el.style.display === "none" ? "block" : "none";
  if (el.style.display === "block" && !document.getElementById("cpKwargs").value) applyPreset();
}}
function applyPreset() {{
  const presets = {{
    liq: {{ liquidity: {{ enabled: true, lookback_days: 60, tnx_sma_days: 50, tnx_hike_bps: 0.60, tnx_min_level: 3.0, policy_hike_bps: 0.50, mild_cap: 2.0, severe_cap: 1.5 }} }},
    val: {{ valuation: {{ enabled: true, pct_window: "5y", high_pct: 0.90, extreme_high_pct: 0.95, high_cap: 2.0, extreme_high_cap: 1.5 }} }},
    erp: {{ erp: {{ enabled: true, pct_window: "5y", compressed_pct: 0.15, severe_compressed_pct: 0.10, severe_erp_floor: -0.020, require_rate_pressure: true, tnx_sma_days: 50, min_tnx_level: 3.5, mild_cap: 2.0, severe_cap: 1.5 }} }},
    combo: {{ liquidity: {{ enabled: true, lookback_days: 60, tnx_sma_days: 50, tnx_hike_bps: 0.60, tnx_min_level: 3.0, policy_hike_bps: 0.50, mild_cap: 2.0, severe_cap: 1.5 }}, erp: {{ enabled: true, pct_window: "5y", compressed_pct: 0.15, severe_compressed_pct: 0.10, require_rate_pressure: true, tnx_sma_days: 50, min_tnx_level: 3.5, mild_cap: 2.0, severe_cap: 1.5 }} }},
  }};
  const p = document.getElementById("cpPreset").value;
  document.getElementById("cpKwargs").value = JSON.stringify(presets[p], null, 2);
}}

async function apiPost(path, body) {{
  const res = await fetch(path, {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify(body || {{}}),
  }});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}}

async function refreshState() {{
  if (!LIVE_MODE) return;
  const res = await fetch("/api/state");
  STATE = await res.json();
  renderAll();
  checkJob();
}}

async function checkJob() {{
  if (!LIVE_MODE) return;
  const res = await fetch("/api/job");
  const j = await res.json();
  const banner = document.getElementById("jobBanner");
  if (j.running) {{
    banner.classList.add("show");
    document.getElementById("jobText").textContent = `⏳ 后台执行中：${{j.message}}`;
    if (!POLL_TIMER) POLL_TIMER = setInterval(refreshState, 2500);
  }} else {{
    if (POLL_TIMER) {{ clearInterval(POLL_TIMER); POLL_TIMER = null; }}
    if (j.last_error) {{
      banner.classList.add("show");
      document.getElementById("jobText").textContent = `❌ 上次任务失败：${{j.last_error}}`;
    }} else if (j.last_message) {{
      banner.classList.add("show");
      document.getElementById("jobText").textContent = `✅ ${{j.last_message}}`;
    }} else {{
      banner.classList.remove("show");
    }}
  }}
}}

async function triggerPropose() {{
  if (!LIVE_MODE) {{
    alert("当前为离线快照，请在终端运行：\\n.venv/bin/python -m src.rsi.cli propose\\n或启动交互模式：.venv/bin/python -m src.rsi.cli studio");
    return;
  }}
  const btn = document.getElementById("btnPropose");
  const banner = document.getElementById("jobBanner");
  const jobText = document.getElementById("jobText");
  const origLabel = btn ? btn.textContent : "";
  if (btn) {{ btn.disabled = true; btn.textContent = "⏳ 大脑思考中..."; }}
  if (banner && jobText) {{
    banner.classList.add("show");
    jobText.textContent = "🧠 正在调用大脑分析错题本并生成新一轮候选（LLM 推理可能需要 10~60 秒）...";
  }}
  try {{
    const res = await apiPost("/api/propose", {{ max_candidates: 5 }});
    await refreshState();
    const cnt = Number(res.count ?? (res.proposals || []).length);
    const src = res.brain_source || "";
    const err = res.llm_error || "";
    if (cnt === 0) {{
      const detail = err
        ? `LLM 调用失败：${{err}}\\n已降级到离线种子库，但离线库 15 个预设种子已全部试验完毕（去重后为 0）。\\n请检查 LLM 额度/网络，或点击「手动新增提案」/在终端用 --focus 指定新方向。`
        : "所有候选均与历史实验重复（去重后为 0），可点击「手动新增提案」或指定新研究方向。";
      if (banner && jobText) {{
        banner.classList.add("show");
        jobText.textContent = `⚠️ 本次未生成新候选：${{err || "候选已全部试验完毕"}}`;
      }}
      alert(detail);
    }} else if (src === "fallback" && err) {{
      if (banner && jobText) {{
        banner.classList.add("show");
        jobText.textContent = `⚠️ LLM 失败（${{err.slice(0, 120)}}），已降级离线库生成 ${{cnt}} 个候选`;
      }}
    }} else if (banner && jobText) {{
      banner.classList.add("show");
      jobText.textContent = `✅ 大脑已生成 ${{cnt}} 个新一轮候选提案（来源: ${{src || "llm"}}）`;
    }}
  }} catch (err) {{
    if (banner && jobText) {{
      banner.classList.add("show");
      jobText.textContent = `❌ 生成提案失败：${{err.message}}`;
    }}
    alert(err.message);
  }} finally {{
    if (btn) {{ btn.disabled = false; btn.textContent = origLabel || "✨ 让大脑生成新一轮候选"; }}
  }}
}}

async function runSelectedProposals() {{
  const ids = [...SELECTED_PROPOSALS].filter(id => (STATE.proposals||[]).some(p => p.candidate_id === id && p.proposal_status === "PENDING"));
  if (!ids.length) return;
  if (!LIVE_MODE) {{
    copyText(`.venv/bin/python -m src.rsi.cli run-selected --ids ${{ids.join(" ")}}`);
    return;
  }}
  try {{
    await apiPost("/api/run-selected", {{ candidate_ids: ids }});
    await checkJob();
  }} catch (err) {{ alert(err.message); }}
}}

async function skipUnselected() {{
  if (!LIVE_MODE) return;
  const toSkip = (STATE.proposals||[]).filter(p => p.proposal_status === "PENDING" && !SELECTED_PROPOSALS.has(p.candidate_id)).map(p => p.candidate_id);
  if (!toSkip.length) {{ alert("没有未勾选的待审提案"); return; }}
  try {{
    await apiPost("/api/skip-proposals", {{ candidate_ids: toSkip }});
    await refreshState();
  }} catch (err) {{ alert(err.message); }}
}}

async function submitCustomProposal() {{
  let kw;
  try {{ kw = JSON.parse(document.getElementById("cpKwargs").value); }} catch {{ alert("JSON 格式错误"); return; }}
  const payload = {{
    candidate_id: document.getElementById("cpId").value.trim() || ("human_" + Date.now().toString().slice(-4)),
    title: document.getElementById("cpTitle").value.trim() || "人工自定义策略假设",
    hypothesis: document.getElementById("cpHyp").value.trim() || "人工提出的新择时假设",
    expected_effect: document.getElementById("cpEffect").value,
    strategy_kwargs: kw,
    referenced_lessons: ["人工直觉提案"],
  }};
  if (!LIVE_MODE) {{
    alert("离线模式暂不能直接写数据库，请启动 `rsi studio` 后提交。");
    return;
  }}
  try {{
    await apiPost("/api/add-proposal", payload);
    toggleCustomForm();
    await refreshState();
  }} catch (err) {{ alert(err.message); }}
}}

async function submitHumanLesson() {{
  const heading = document.getElementById("noteHeading").value.trim();
  const body = document.getElementById("noteBody").value.trim();
  if (!heading || !body) {{ alert("请填写标题与内容"); return; }}
  if (!LIVE_MODE) {{
    const cmd = `.venv/bin/python -m src.rsi.cli playbook-add --title "${{heading.replace(/"/g,'\\"')}}" --body "${{body.replace(/"/g,'\\"')}}"`;
    document.getElementById("noteCmdOut").innerHTML = `<div class="cmd-box"><code>${{esc(cmd)}}</code><button class="btn secondary" onclick="copyText('${{esc(cmd)}}')">复制</button></div>`;
    return;
  }}
  try {{
    await apiPost("/api/playbook", {{ heading, body }});
    document.getElementById("noteHeading").value = "";
    document.getElementById("noteBody").value = "";
    await refreshState();
  }} catch (err) {{ alert(err.message); }}
}}

async function triggerLockbox(candidateId) {{
  if (!confirm(`确认对 ${{candidateId}} 开启 Lockbox 保险柜 (2025-01-01 至今) 终极盲测？\\n注意：每个候选终身仅允许开启 1 次，且写入不可篡改审计日志！`)) return;
  try {{
    await apiPost("/api/lockbox-verify", {{ candidate_id: candidateId }});
    await checkJob();
  }} catch (err) {{ alert(err.message); }}
}}

async function recordDecision(candidateId, decision) {{
  const note = document.getElementById("decNote_" + candidateId)?.value || "";
  const labelMap = {{
    "SHADOW_APPROVED": "批准进入影子盘观察",
    "DEFERRED": "暂缓，继续进化",
    "REJECTED": "驳回",
  }};
  try {{
    const res = await apiPost("/api/promote-decision", {{ candidate_id: candidateId, decision, note }});
    await refreshState();
    const banner = document.getElementById("jobBanner");
    if (banner) {{
      banner.classList.add("show");
      document.getElementById("jobText").textContent =
        `✅ 已记录审批决议 (#${{res.decision_id}})：${{candidateId}} → ${{labelMap[decision] || decision}}（已写入下方审批历史表，系统不会自动改动实盘配置）`;
    }}
    const fb = document.getElementById("decFeedback_" + candidateId);
    if (fb) {{
      fb.innerHTML = `<span style="color:#4ade80;">✅ 已成功保存审批记录 #${{res.decision_id}}：${{labelMap[decision] || decision}}</span>`;
    }}
  }} catch (err) {{ alert("审批记录保存失败：" + err.message); }}
}}

// Tab switching
document.querySelectorAll(".tab-btn").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(btn.dataset.tab).classList.add("active");
  }});
}});

renderAll();
if (LIVE_MODE) checkJob();
</script>
</body>
</html>
"""


def write_cockpit_html(
    memory: ExperimentMemory,
    output_path: Path | str | None = None,
    live_mode: bool = False,
) -> Path:
    """将当前 RSI 完整状态渲染并落盘为单文件本机 HTML。"""
    target = Path(output_path) if output_path else (memory.db_path.parent / "rsi_studio.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    html = render_cockpit_html(memory.export_cockpit_state(), live_mode=live_mode)
    target.write_text(html, encoding="utf-8")
    return target
