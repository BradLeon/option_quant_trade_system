"""RSI 角色 3：防作弊监考官（AntiOverfitGatekeeper）。

量化回测最大的陷阱不是“算得不够快”，而是 AI 太擅长“背历史答案”（过拟合）：把过去
8 年的巧合当成永恒规律，回测曲线美如画，实盘拿真金白银一跑就亏钱。
本模块设置 4 道逐级加严的“防作弊安全闸”，只有全部闯关成功的策略才允许推荐上线：

================================================================================
Gate 1：静态复杂度 + 禁魔数 + 样本底线 + 防踏空 + 言行一致（“基本功与动机审查”）
================================================================================
包含 5 项硬检查：
1. 静态复杂度上限（最多同时启用 2 个新增宏观/估值调节器）：
   - 物理含义：限制规则条数，逼迫策略保持简单（奥卡姆剃刀原则）。
   - 为什么设闸：规则叠得越多、条件越碎，越容易把历史上那几次下跌精准“描边”扣掉，
     但在未来稍有不同的行情里就会互相打架或全面失效。
2. 禁止“魔数”参数（所有窗口/分位数/阈值必须落在标准整数网格内，如 20/60/120 天、85%/90%/95%）：
   - 物理含义：不允许出现类似“回看 37 天”“估值 83.7% 分位”这种毫无经济意义的怪数字。
   - 为什么设闸：如果一个规律非要调到 37 天才赚钱、改成 30 或 40 天就亏钱，那 100%
     是在硬凑历史日期巧合，而不是真正的市场规律。
3. 最低交易样本底线（默认 >= 20 笔交易）：
   - 物理含义：要求规则在 8.5 年里至少经历了足够多的买卖决策样本。
   - 为什么设闸：如果一共只触发过三五次交易，就算全对也和“连续猜对 3 次硬币正反面”
     没区别，统计学上毫无可信度。
4. 防踏空底线（牛市跟涨率 >= 85%）：
   - 物理含义：单独拎出 2020-2021 放水牛、2023-2024 高利率 AI 牛，看新策略赚到的钱
     至少要达到原版基准 leaps_smartrisk 的 85%。
   - 为什么设闸：最偷懒的“降回撤”办法就是平时永远轻仓甚至空仓——这样确实不怎么跌，
     但大牛市来时严重踏空，违背了做 LEAPS 趋势策略吃主升浪的初衷。
5. 言行一致检验（预期改进方向必须与实测结果一致）：
   - 物理含义：如果大脑事前声称“这个改动是为了降回撤”，那回测必须真的降低了回撤；
     声称“为了提夏普”，夏普就必须真的上升。
   - 为什么设闸：防止 AI “先射箭后画靶”——本来猜 A 导致涨，结果测出来 A 导致跌，
     就偷偷加个负号硬说发现了新规律（典型的数据窥探作弊）。

================================================================================
Gate 2：按年份分段滚动模拟考（Walk-Forward）+ 前后半段衰减检查（“跨时代稳定性审查”）
================================================================================
- 物理含义：
  不只看 8.5 年打包在一起的总分，而是把连续净值拆成 2017~2024 共 8~9 个独立年份，
  逐年拿候选策略和基准单挑：
  · 正收益年份占比 >= 60%；
  · 跑赢或稳健持平基准的年份占比 >= 60%；
  · 任何单一年份的最大回撤都不允许比基准恶化超过 5%；
  · 对比前半段（2016-2020 低利率时代）与后半段（2021-2024 高利率通胀时代）的夏普衰减，
    算出综合过拟合风险分（overfitting_score <= 0.60）。
- 为什么设闸：
  防止“一招鲜吃老本”的偏科策略——例如只在 2022 熊市碰巧蒙对了一次暴赚，但在其余
  6 年里年年拖后腿；或者只在 2020 年前的零利率时代有效、换到高利率时代就彻底失灵。

================================================================================
Gate 3：抗折腾压力测试——参数 ±15% 高原扰动 + QQQ/SPY 跨标的检验（“真规律 vs 狗屎运审查”）
================================================================================
包含 2 项硬核实弹压测：
1. 参数 ±15% 高原扰动测试：
   - 物理含义：系统自动把候选策略的核心阈值分别调松 15% 和调紧 15% 再各跑一遍完整回测，
     要求夏普至少保住原来的 85%、卡玛保住 80%。
   - 为什么设闸：真正的金融规律像一片宽阔的“高原”，参数微调一点表现依然稳健；
     背答案凑出来的假规律像一根“针尖”，稍微碰一下参数成绩就断崖暴跌。
2. 跨标的检验（在 QQQ 挖出的规则，不改任何参数直接拿到 SPY 标普500 上跑 8.5 年）：
   - 物理含义：验证这套宏观流动性/估值逻辑对整个美股大盘是否普适，要求在 SPY 上相对
     SPY 基准不能明显劣化。
   - 为什么设闸：防止规则只是过度贴合了 QQQ 某几只科技股的历史走势，而非普适的宏观
     流动性与估值定价规律。

================================================================================
Gate 4：封存金库终极密卷（Lockbox：2025-01-01 ~ 至今）（“最后一次模拟真实实盘的盲考”）
================================================================================
- 物理含义：
  整个研发进化期（Gate 1~3）被代码强行封锁在 2024-12-31 之前，AI 永远看不到 2025 年
  以后的任何行情。只有连过前三关、并由人类在页面/命令行手动批准的优胜策略，才允许打开
  保险柜在 2025-01-01 至今的“完全未知未来”里考唯一一次，且开锁记录写入不可篡改审计表。
- 为什么设闸：
  哪怕有 Gate 1~3，只要反复拿 2016~2024 这同一份历史卷子试几百轮，总会有运气好的
  策略蒙混过关。锁死一份绝对没见过的最新行情作为终极盲测，并且严禁同一候选反复开柜
  刷分，是上真金白银前最后一道保命防火墙。
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.rsi.evaluator import DiagnosticEvaluator
from src.rsi.memory import ExperimentMemory
from src.rsi.models import (
    ALLOWED_ADD_COOLDOWN_DAYS,
    ALLOWED_CAPS,
    ALLOWED_ERP_FLOORS,
    ALLOWED_HIGH_PERCENTILES,
    ALLOWED_LOOKBACK_DAYS,
    ALLOWED_LOW_PERCENTILES,
    ALLOWED_MAX_MOMENTUM_SCORES,
    ALLOWED_MULTIPLIERS,
    ALLOWED_PCT_WINDOWS,
    ALLOWED_RATE_BPS,
    ALLOWED_RATE_LEVELS,
    ALLOWED_REBALANCE_THRESHOLDS,
    ALLOWED_SIGNAL_COUNTS,
    ALLOWED_SMA_DAYS,
    DiagnosticReport,
    EVOLUTION_END_DATE,
    EVOLUTION_START_DATE,
    GateCheck,
    GateReport,
    HypothesisSpec,
    LOCKBOX_START_DATE,
)

logger = logging.getLogger(__name__)


@dataclass
class GatekeeperConfig:
    """四道防作弊关卡阈值配置"""

    # Gate 1: 复杂度 & 防踏空底线
    max_active_modulators: int = 2
    min_total_trades: int = 20
    min_bull_upside_retention: float = 0.85

    # Gate 2: 年度滚动模拟考 & 衰减上限
    min_oos_positive_pct: float = 0.60
    min_beat_or_match_pct: float = 0.60
    max_single_year_dd_worsen: float = 0.05
    max_overfitting_score: float = 0.60

    # Gate 3: 参数高原扰动 (±15%) & 跨标的 (SPY) 一致性
    perturbation_pct: float = 0.15
    min_plateau_sharpe_ratio: float = 0.85
    min_plateau_calmar_ratio: float = 0.80
    cross_symbol: str = "SPY"
    min_cross_sharpe_delta: float = -0.05
    min_cross_calmar_delta: float = -0.10

    # Gate 4: 保险柜盲测验收标准
    lockbox_start_date: date = LOCKBOX_START_DATE
    min_lockbox_sharpe_ratio: float = 0.90
    max_lockbox_dd_worsen: float = 0.03


def _approx_in(value: float, allowed: frozenset[float], tol: float = 1e-6) -> bool:
    return any(abs(float(value) - a) <= tol for a in allowed)


def _perturb_strategy_kwargs(kwargs: dict[str, Any], factor: float) -> dict[str, Any]:
    """对已启用的宏观/估值调节器核心连续阈值施加统一比例扰动（如 0.85 或 1.15）。"""
    out = copy.deepcopy(kwargs)

    liq = out.get("liquidity")
    if isinstance(liq, dict) and liq.get("enabled"):
        for k in ("tnx_hike_bps", "tnx_min_level", "policy_hike_bps"):
            if k in liq and liq[k] is not None:
                liq[k] = round(float(liq[k]) * factor, 4)

    val = out.get("valuation")
    if isinstance(val, dict) and val.get("enabled"):
        # 对分位数：以距边界的余量按比例扰动，并确保 high_pct < extreme_high_pct
        for k in ("high_pct", "extreme_high_pct", "deep_value_pct"):
            if k in val and val[k] is not None:
                v = float(val[k])
                if k == "deep_value_pct":
                    new_v = min(0.45, max(0.02, v * factor))
                else:
                    # e.g. 0.90 距 1.0 余量 0.10，缩放后落在合理区间
                    margin = max(0.02, 1.0 - v)
                    new_v = min(0.99, max(0.55, 1.0 - margin * factor))
                val[k] = round(new_v, 4)
        if "high_pct" in val and "extreme_high_pct" in val and val["high_pct"] >= val["extreme_high_pct"]:
            val["high_pct"] = round(max(0.55, val["extreme_high_pct"] - 0.05), 4)

    erp = out.get("erp")
    if isinstance(erp, dict) and erp.get("enabled"):
        for k in ("compressed_pct", "severe_compressed_pct"):
            if k in erp and erp[k] is not None:
                erp[k] = round(min(0.45, max(0.02, float(erp[k]) * factor)), 4)
        if (
            "compressed_pct" in erp
            and "severe_compressed_pct" in erp
            and erp["severe_compressed_pct"] >= erp["compressed_pct"]
        ):
            erp["severe_compressed_pct"] = round(max(0.02, erp["compressed_pct"] - 0.05), 4)
        if "min_tnx_level" in erp and erp["min_tnx_level"] is not None:
            erp["min_tnx_level"] = round(max(0.5, float(erp["min_tnx_level"]) * factor), 4)
        if "severe_erp_floor" in erp and erp["severe_erp_floor"] is not None:
            erp["severe_erp_floor"] = round(float(erp["severe_erp_floor"]) * factor, 4)

    eg = out.get("execution_guard")
    if isinstance(eg, dict) and eg.get("enabled"):
        for tk in ("rebalance_up_threshold", "rebalance_down_threshold"):
            if tk in eg and eg[tk] is not None:
                eg[tk] = round(max(0.05, float(eg[tk]) * factor), 4)
        if "add_cooldown_days" in eg and eg["add_cooldown_days"] is not None:
            eg["add_cooldown_days"] = max(1, int(round(int(eg["add_cooldown_days"]) * factor)))

    fb = out.get("forward_bond")
    if isinstance(fb, dict) and fb.get("enabled"):
        for k in (
            "dgs2_hike_bps",
            "dgs2_min_level",
            "real_rate_hike_bps",
            "real_rate_min_level",
            "breakeven_hike_bps",
            "breakeven_min_level",
            "credit_widen_bps",
            "credit_min_level",
        ):
            if k in fb and fb[k] is not None:
                fb[k] = round(float(fb[k]) * factor, 4)

    # 闲置资金跨资产/CTA 轮动插槽 ±15% 高原扰动
    sh = out.get("safe_haven_sweep")
    if isinstance(sh, dict) and sh.get("enabled"):
        if "dedicated_budget_pct" in sh and sh["dedicated_budget_pct"] is not None:
            sh["dedicated_budget_pct"] = round(min(0.60, max(0.10, float(sh["dedicated_budget_pct"]) * factor)), 4)
        if "bear_budget_pct" in sh and sh["bear_budget_pct"] is not None:
            sh["bear_budget_pct"] = round(min(0.80, max(0.25, float(sh["bear_budget_pct"]) * factor)), 4)
        if "max_idle_allocation" in sh and sh["max_idle_allocation"] is not None:
            sh["max_idle_allocation"] = round(min(0.90, max(0.15, float(sh["max_idle_allocation"]) * factor)), 4)
        if "target_vol" in sh and sh["target_vol"] is not None:
            sh["target_vol"] = round(min(0.35, max(0.04, float(sh["target_vol"]) * factor)), 4)
        if "momentum_lookback" in sh and sh["momentum_lookback"] is not None:
            sh["momentum_lookback"] = max(15, int(round(float(sh["momentum_lookback"]) * factor)))
        if "momentum_lookbacks" in sh and isinstance(sh["momentum_lookbacks"], list) and sh["momentum_lookbacks"]:
            sh["momentum_lookbacks"] = [
                max(15, int(round(float(lb) * factor))) for lb in sh["momentum_lookbacks"]
            ]
        if "trend_sma_period" in sh and sh["trend_sma_period"] is not None:
            sh["trend_sma_period"] = max(40, int(round(float(sh["trend_sma_period"]) * factor)))
        if "chandelier_atr_mult" in sh and sh["chandelier_atr_mult"] is not None:
            sh["chandelier_atr_mult"] = round(max(1.5, float(sh["chandelier_atr_mult"]) * factor), 3)

    # 兼容多资产 / 行业轮动 / CTA 等扁平参数策略的 ±15% 高原扰动
    for flat_int_key, min_v in (
        ("momentum_lookback", 10),
        ("trend_sma_period", 30),
        ("vol_lookback", 15),
        ("rebalance_frequency", 5),
    ):
        if flat_int_key in out and isinstance(out[flat_int_key], (int, float)):
            out[flat_int_key] = max(min_v, int(round(float(out[flat_int_key]) * factor)))

    return out


class AntiOverfitGatekeeper:
    """四道防作弊监考官。"""

    def __init__(
        self,
        evaluator: DiagnosticEvaluator,
        memory: ExperimentMemory | None = None,
        config: GatekeeperConfig | None = None,
    ) -> None:
        self._evaluator = evaluator
        self._memory = memory
        self._cfg = config or GatekeeperConfig()

    # ============================================================
    # Gate 1: 静态参数白名单 + 复杂度 + 言行一致 + 防踏空底线
    # ============================================================
    def check_gate1_static_and_sign(
        self,
        spec: HypothesisSpec,
        diag: DiagnosticReport,
    ) -> GateCheck:
        violations: list[str] = []
        kw = spec.strategy_kwargs or {}

        is_multi_engine_family = spec.strategy_version in (
            "cross_asset_dual_momentum",
            "sector_rotation_momentum",
            "cta_tsmom_trend",
            "vrp_income_engine",
        )

        active_mods: list[str] = []
        if is_multi_engine_family:
            active_mods.append(spec.strategy_version)
            allowed_mom_lb = {21, 42, 63, 126, 189, 252}
            allowed_sma = {50, 100, 150, 200}
            allowed_vol_lb = {20, 40, 60, 63, 120}
            allowed_rebal = {5, 10, 21, 42, 63}
            allowed_top_k = {1, 2, 3, 4}
            if "momentum_lookback" in kw and kw["momentum_lookback"] not in allowed_mom_lb:
                violations.append(f"momentum_lookback={kw['momentum_lookback']} 不在标准网格 {sorted(allowed_mom_lb)}")
            if "trend_sma_period" in kw and kw["trend_sma_period"] not in allowed_sma:
                violations.append(f"trend_sma_period={kw['trend_sma_period']} 不在标准网格 {sorted(allowed_sma)}")
            if "vol_lookback" in kw and kw["vol_lookback"] not in allowed_vol_lb:
                violations.append(f"vol_lookback={kw['vol_lookback']} 不在标准网格 {sorted(allowed_vol_lb)}")
            if "rebalance_frequency" in kw and kw["rebalance_frequency"] not in allowed_rebal:
                violations.append(f"rebalance_frequency={kw['rebalance_frequency']} 不在标准网格 {sorted(allowed_rebal)}")
            if "top_k" in kw and kw["top_k"] not in allowed_top_k:
                violations.append(f"top_k={kw['top_k']} 不在标准网格 {sorted(allowed_top_k)}")
        else:
            for mod_key in ("liquidity", "valuation", "erp", "forward_bond", "execution_guard", "safe_haven_sweep"):
                cfg = kw.get(mod_key)
                if isinstance(cfg, dict) and cfg.get("enabled"):
                    active_mods.append(mod_key)

            if len(active_mods) == 0:
                violations.append("未启用任何宏观、估值或风控执行调节器（无实际改动）")
            if len(active_mods) > self._cfg.max_active_modulators:
                violations.append(
                    f"同时启用了 {len(active_mods)} 个调节器（上限 {self._cfg.max_active_modulators}，防止过度复杂）"
                )

        # 离散标准网格校验（禁魔数）
        liq = kw.get("liquidity")
        if isinstance(liq, dict) and liq.get("enabled"):
            if "lookback_days" in liq and liq["lookback_days"] not in ALLOWED_LOOKBACK_DAYS:
                violations.append(f"liquidity.lookback_days={liq['lookback_days']} 不在标准网格 {sorted(ALLOWED_LOOKBACK_DAYS)}")
            if "tnx_sma_days" in liq and liq["tnx_sma_days"] not in ALLOWED_SMA_DAYS:
                violations.append(f"liquidity.tnx_sma_days={liq['tnx_sma_days']} 不在标准网格 {sorted(ALLOWED_SMA_DAYS)}")
            if "credit_sma_days" in liq and liq["credit_sma_days"] not in ALLOWED_SMA_DAYS:
                violations.append(f"liquidity.credit_sma_days={liq['credit_sma_days']} 不在标准网格 {sorted(ALLOWED_SMA_DAYS)}")
            for rk in ("tnx_hike_bps", "policy_hike_bps"):
                if rk in liq and not _approx_in(liq[rk], ALLOWED_RATE_BPS):
                    violations.append(f"liquidity.{rk}={liq[rk]} 不在标准网格 {sorted(ALLOWED_RATE_BPS)}")
            if "tnx_min_level" in liq and not _approx_in(liq["tnx_min_level"], ALLOWED_RATE_LEVELS):
                violations.append(f"liquidity.tnx_min_level={liq['tnx_min_level']} 不在标准网格 {sorted(ALLOWED_RATE_LEVELS)}")
            for ck in ("mild_cap", "severe_cap"):
                if ck in liq and not _approx_in(liq[ck], ALLOWED_CAPS):
                    violations.append(f"liquidity.{ck}={liq[ck]} 不在标准网格 {sorted(ALLOWED_CAPS)}")
            if "max_momentum_score" in liq and liq["max_momentum_score"] is not None:
                if liq["max_momentum_score"] not in ALLOWED_MAX_MOMENTUM_SCORES:
                    violations.append(
                        f"liquidity.max_momentum_score={liq['max_momentum_score']} 不在标准网格 {sorted(ALLOWED_MAX_MOMENTUM_SCORES)}"
                    )

        val = kw.get("valuation")
        if isinstance(val, dict) and val.get("enabled"):
            if "pct_window" in val and val["pct_window"] not in ALLOWED_PCT_WINDOWS:
                violations.append(f"valuation.pct_window={val['pct_window']} 不在标准网格 {sorted(ALLOWED_PCT_WINDOWS)}")
            for hk in ("high_pct", "extreme_high_pct"):
                if hk in val and not _approx_in(val[hk], ALLOWED_HIGH_PERCENTILES):
                    violations.append(f"valuation.{hk}={val[hk]} 不在标准网格 {sorted(ALLOWED_HIGH_PERCENTILES)}")
            if "deep_value_pct" in val and not _approx_in(val["deep_value_pct"], ALLOWED_LOW_PERCENTILES):
                violations.append(f"valuation.deep_value_pct={val['deep_value_pct']} 不在标准网格 {sorted(ALLOWED_LOW_PERCENTILES)}")
            for ck in ("high_cap", "extreme_high_cap"):
                if ck in val and not _approx_in(val[ck], ALLOWED_CAPS):
                    violations.append(f"valuation.{ck}={val[ck]} 不在标准网格 {sorted(ALLOWED_CAPS)}")
            if "deep_value_multiplier" in val and not _approx_in(val["deep_value_multiplier"], ALLOWED_MULTIPLIERS):
                violations.append(f"valuation.deep_value_multiplier={val['deep_value_multiplier']} 不在标准网格")

        erp = kw.get("erp")
        if isinstance(erp, dict) and erp.get("enabled"):
            if "pct_window" in erp and erp["pct_window"] not in ALLOWED_PCT_WINDOWS:
                violations.append(f"erp.pct_window={erp['pct_window']} 不在标准网格 {sorted(ALLOWED_PCT_WINDOWS)}")
            for lk in ("compressed_pct", "severe_compressed_pct"):
                if lk in erp and not _approx_in(erp[lk], ALLOWED_LOW_PERCENTILES):
                    violations.append(f"erp.{lk}={erp[lk]} 不在标准网格 {sorted(ALLOWED_LOW_PERCENTILES)}")
            if "tnx_sma_days" in erp and erp["tnx_sma_days"] not in ALLOWED_SMA_DAYS:
                violations.append(f"erp.tnx_sma_days={erp['tnx_sma_days']} 不在标准网格 {sorted(ALLOWED_SMA_DAYS)}")
            if "min_tnx_level" in erp and not _approx_in(erp["min_tnx_level"], ALLOWED_RATE_LEVELS):
                violations.append(f"erp.min_tnx_level={erp['min_tnx_level']} 不在标准网格 {sorted(ALLOWED_RATE_LEVELS)}")
            if "severe_erp_floor" in erp and erp["severe_erp_floor"] is not None:
                if not _approx_in(erp["severe_erp_floor"], ALLOWED_ERP_FLOORS):
                    violations.append(f"erp.severe_erp_floor={erp['severe_erp_floor']} 不在标准网格 {sorted(ALLOWED_ERP_FLOORS)}")
            for ck in ("mild_cap", "severe_cap"):
                if ck in erp and not _approx_in(erp[ck], ALLOWED_CAPS):
                    violations.append(f"erp.{ck}={erp[ck]} 不在标准网格 {sorted(ALLOWED_CAPS)}")
            if "max_momentum_score" in erp and erp["max_momentum_score"] is not None:
                if erp["max_momentum_score"] not in ALLOWED_MAX_MOMENTUM_SCORES:
                    violations.append(
                        f"erp.max_momentum_score={erp['max_momentum_score']} 不在标准网格 {sorted(ALLOWED_MAX_MOMENTUM_SCORES)}"
                    )

        eg = kw.get("execution_guard")
        if isinstance(eg, dict) and eg.get("enabled"):
            for tk in ("rebalance_up_threshold", "rebalance_down_threshold"):
                if tk in eg and not _approx_in(eg[tk], ALLOWED_REBALANCE_THRESHOLDS):
                    violations.append(
                        f"execution_guard.{tk}={eg[tk]} 不在标准网格 {sorted(ALLOWED_REBALANCE_THRESHOLDS)}"
                    )
            if "add_cooldown_days" in eg and eg["add_cooldown_days"] not in ALLOWED_ADD_COOLDOWN_DAYS:
                violations.append(
                    f"execution_guard.add_cooldown_days={eg['add_cooldown_days']} 不在标准网格 {sorted(ALLOWED_ADD_COOLDOWN_DAYS)}"
                )

        fb = kw.get("forward_bond")
        if isinstance(fb, dict) and fb.get("enabled"):
            if "lookback_days" in fb and fb["lookback_days"] not in ALLOWED_LOOKBACK_DAYS:
                violations.append(f"forward_bond.lookback_days={fb['lookback_days']} 不在标准网格 {sorted(ALLOWED_LOOKBACK_DAYS)}")
            if "sma_days" in fb and fb["sma_days"] not in ALLOWED_SMA_DAYS:
                violations.append(f"forward_bond.sma_days={fb['sma_days']} 不在标准网格 {sorted(ALLOWED_SMA_DAYS)}")
            for rk in ("dgs2_hike_bps", "real_rate_hike_bps", "breakeven_hike_bps", "credit_widen_bps"):
                if rk in fb and not _approx_in(fb[rk], ALLOWED_RATE_BPS):
                    violations.append(f"forward_bond.{rk}={fb[rk]} 不在标准网格 {sorted(ALLOWED_RATE_BPS)}")
            for lk in ("dgs2_min_level", "real_rate_min_level", "breakeven_min_level", "credit_min_level"):
                if lk in fb and not _approx_in(fb[lk], ALLOWED_RATE_LEVELS):
                    violations.append(f"forward_bond.{lk}={fb[lk]} 不在标准网格 {sorted(ALLOWED_RATE_LEVELS)}")
            for sk in ("min_signals_for_mild", "min_signals_for_severe"):
                if sk in fb and fb[sk] not in ALLOWED_SIGNAL_COUNTS:
                    violations.append(f"forward_bond.{sk}={fb[sk]} 不在标准网格 {sorted(ALLOWED_SIGNAL_COUNTS)}")
            for ck in ("mild_cap", "severe_cap"):
                if ck in fb and not _approx_in(fb[ck], ALLOWED_CAPS):
                    violations.append(f"forward_bond.{ck}={fb[ck]} 不在标准网格 {sorted(ALLOWED_CAPS)}")
            if "max_momentum_score" in fb and fb["max_momentum_score"] is not None:
                if fb["max_momentum_score"] not in ALLOWED_MAX_MOMENTUM_SCORES:
                    violations.append(
                        f"forward_bond.max_momentum_score={fb['max_momentum_score']} 不在标准网格 {sorted(ALLOWED_MAX_MOMENTUM_SCORES)}"
                    )
            if not any(bool(fb.get(ch)) for ch in ("use_dgs2", "use_real_rate", "use_breakeven", "use_credit_spread")):
                violations.append("forward_bond 已启用但未勾选任何前瞻债市通道 (use_dgs2/use_real_rate/use_breakeven/use_credit_spread)")

        # 最低样本交易笔数
        if diag.total_trades < self._cfg.min_total_trades:
            violations.append(
                f"交易样本数过少（{diag.total_trades} < {self._cfg.min_total_trades}），无统计显著性"
            )

        # 防踏空底线
        if diag.bull_upside_retention < self._cfg.min_bull_upside_retention:
            violations.append(
                f"牛市跟涨率过低（{diag.bull_upside_retention:.1%} < {self._cfg.min_bull_upside_retention:.0%}），存在严重踏空"
            )

        # 言行一致检验（预期改进方向必须与实测结果一致）
        effect = spec.expected_effect
        crisis_dd_improved = any(
            (s.drawdown_delta is not None and s.drawdown_delta < -0.005)
            for s in diag.crisis_slices
        )
        if effect == "reduce_drawdown":
            if not (diag.max_dd_delta < -1e-4 or (crisis_dd_improved and diag.max_dd_delta <= 0.005)):
                violations.append(
                    f"言行不一致：预期 reduce_drawdown，但实测总回撤变化 {diag.max_dd_delta:+.2%} 且危机切片未显著改善"
                )
        elif effect == "improve_sharpe":
            if diag.sharpe_delta <= 0.0:
                violations.append(f"言行不一致：预期 improve_sharpe，但实测 Sharpe 变化 {diag.sharpe_delta:+.3f}")
        elif effect == "improve_calmar":
            if diag.calmar_delta <= 0.0:
                violations.append(f"言行不一致：预期 improve_calmar，但实测 Calmar 变化 {diag.calmar_delta:+.3f}")
        elif effect == "improve_cagr":
            if diag.cagr_delta <= 0.0:
                violations.append(f"言行不一致：预期 improve_cagr，但实测 CAGR 变化 {diag.cagr_delta:+.2%}")

        passed = len(violations) == 0
        reason = "静态网格、样本数、防踏空与言行一致检查全部通过" if passed else "；".join(violations)
        return GateCheck(
            gate_name="gate1_static_and_sign",
            passed=passed,
            reason=reason,
            details={
                "active_modulators": active_mods,
                "bull_upside_retention": round(diag.bull_upside_retention, 4),
                "expected_effect": effect,
                "violations": violations,
            },
        )

    # ============================================================
    # Gate 2: 分段模拟考（Walk-Forward 年度折 + 前后半段衰减）
    # ============================================================
    def check_gate2_walk_forward(self, diag: DiagnosticReport) -> GateCheck:
        folds = diag.yearly_folds
        if len(folds) < 4:
            return GateCheck(
                gate_name="gate2_walk_forward",
                passed=False,
                reason=f"可用完整年度折数不足（{len(folds)} < 4），无法执行滚动验证",
                details={"n_folds": len(folds)},
            )

        pos_pct = sum(1 for f in folds if f.candidate_return > 0) / len(folds)
        beat_pct = sum(1 for f in folds if f.beat_or_match) / len(folds)
        worst_dd_worsen = max(f.candidate_max_dd - f.baseline_max_dd for f in folds)

        # 前半段 (2016~2020) vs 后半段 (2021~2024) Sharpe 衰减评估
        if diag.half1_sharpe > 0.1:
            sharpe_decay = max(0.0, (diag.half1_sharpe - diag.half2_sharpe) / abs(diag.half1_sharpe))
        else:
            sharpe_decay = 0.0
        overfitting_score = min(1.0, max(0.0, 0.5 * sharpe_decay + 0.5 * (1.0 - beat_pct)))

        issues: list[str] = []
        if pos_pct < self._cfg.min_oos_positive_pct:
            issues.append(f"年度正收益占比 {pos_pct:.0%} < {self._cfg.min_oos_positive_pct:.0%}")
        if beat_pct < self._cfg.min_beat_or_match_pct:
            issues.append(f"年度跑赢/持平基准占比 {beat_pct:.0%} < {self._cfg.min_beat_or_match_pct:.0%}")
        if worst_dd_worsen > self._cfg.max_single_year_dd_worsen:
            issues.append(f"单年最大回撤较基准恶化 {worst_dd_worsen:+.2%} > {self._cfg.max_single_year_dd_worsen:.0%}")
        if overfitting_score > self._cfg.max_overfitting_score:
            issues.append(f"综合过拟合评分 {overfitting_score:.2f} > {self._cfg.max_overfitting_score:.2f}")

        passed = len(issues) == 0
        reason = (
            f"滚动年度考通过（正收益年份 {pos_pct:.0%}，跑赢/持平基准 {beat_pct:.0%}，过拟合评分 {overfitting_score:.2f}）"
            if passed
            else "；".join(issues)
        )
        return GateCheck(
            gate_name="gate2_walk_forward",
            passed=passed,
            reason=reason,
            details={
                "n_folds": len(folds),
                "oos_positive_pct": round(pos_pct, 4),
                "beat_or_match_pct": round(beat_pct, 4),
                "worst_year_dd_worsen": round(worst_dd_worsen, 4),
                "half1_sharpe": round(diag.half1_sharpe, 3),
                "half2_sharpe": round(diag.half2_sharpe, 3),
                "overfitting_score": round(overfitting_score, 3),
            },
        )

    # ============================================================
    # Gate 3: 抗折腾测试（±15% 参数高原扰动 + QQQ/SPY 跨标的）
    # ============================================================
    def check_gate3_plateau_and_cross_symbol(
        self,
        spec: HypothesisSpec,
        primary_diag: DiagnosticReport,
        primary_symbol: str = "QQQ",
        start_date: date = EVOLUTION_START_DATE,
        end_date: date = EVOLUTION_END_DATE,
    ) -> GateCheck:
        issues: list[str] = []
        p = self._cfg.perturbation_pct

        # 3a. 参数 ±15% 扰动高原测试
        minus_spec = HypothesisSpec(
            candidate_id=f"{spec.candidate_id}__perturb_minus",
            title=f"{spec.title} (-{int(p*100)}%)",
            hypothesis=spec.hypothesis,
            expected_effect=spec.expected_effect,
            strategy_kwargs=_perturb_strategy_kwargs(spec.strategy_kwargs, 1.0 - p),
            parent_id=spec.candidate_id,
            strategy_version=spec.strategy_version,
        )
        plus_spec = HypothesisSpec(
            candidate_id=f"{spec.candidate_id}__perturb_plus",
            title=f"{spec.title} (+{int(p*100)}%)",
            hypothesis=spec.hypothesis,
            expected_effect=spec.expected_effect,
            strategy_kwargs=_perturb_strategy_kwargs(spec.strategy_kwargs, 1.0 + p),
            parent_id=spec.candidate_id,
            strategy_version=spec.strategy_version,
        )

        minus_diag = self._evaluator.evaluate(
            minus_spec,
            symbol=primary_symbol,
            start_date=start_date,
            end_date=end_date,
            allow_lockbox=False,
            include_regime_attribution=False,
        )
        plus_diag = self._evaluator.evaluate(
            plus_spec,
            symbol=primary_symbol,
            start_date=start_date,
            end_date=end_date,
            allow_lockbox=False,
            include_regime_attribution=False,
        )

        for tag, pd_rep in (("-15%", minus_diag), ("+15%", plus_diag)):
            if primary_diag.sharpe > 0 and pd_rep.sharpe < primary_diag.sharpe * self._cfg.min_plateau_sharpe_ratio:
                issues.append(
                    f"参数扰动 {tag} 后 Sharpe 断崖跌至 {pd_rep.sharpe:.2f}（原 {primary_diag.sharpe:.2f}）"
                )
            if primary_diag.calmar > 0 and pd_rep.calmar < primary_diag.calmar * self._cfg.min_plateau_calmar_ratio:
                issues.append(
                    f"参数扰动 {tag} 后 Calmar 断崖跌至 {pd_rep.calmar:.2f}（原 {primary_diag.calmar:.2f}）"
                )

        # 3b. 跨标的检验（QQQ -> SPY）
        cross_sym = self._cfg.cross_symbol if primary_symbol.upper() != self._cfg.cross_symbol.upper() else "QQQ"
        cross_diag = self._evaluator.evaluate(
            spec,
            symbol=cross_sym,
            start_date=start_date,
            end_date=end_date,
            allow_lockbox=False,
            include_regime_attribution=False,
        )

        if cross_diag.sharpe_delta < self._cfg.min_cross_sharpe_delta:
            issues.append(
                f"跨标的 {cross_sym} Sharpe 显著劣于基准 ({cross_diag.sharpe_delta:+.3f} < {self._cfg.min_cross_sharpe_delta:+.2f})"
            )
        if cross_diag.calmar_delta < self._cfg.min_cross_calmar_delta:
            issues.append(
                f"跨标的 {cross_sym} Calmar 显著劣于基准 ({cross_diag.calmar_delta:+.3f} < {self._cfg.min_cross_calmar_delta:+.2f})"
            )

        passed = len(issues) == 0
        reason = (
            f"高原扰动 (±{int(p*100)}%) 与跨标的 {cross_sym} 检验全部稳健通过"
            if passed
            else "；".join(issues)
        )
        return GateCheck(
            gate_name="gate3_plateau_and_cross_symbol",
            passed=passed,
            reason=reason,
            details={
                "perturb_minus": {"sharpe": round(minus_diag.sharpe, 3), "calmar": round(minus_diag.calmar, 3), "max_dd": round(minus_diag.max_drawdown, 4)},
                "perturb_plus": {"sharpe": round(plus_diag.sharpe, 3), "calmar": round(plus_diag.calmar, 3), "max_dd": round(plus_diag.max_drawdown, 4)},
                "cross_symbol": cross_sym,
                "cross_sharpe": round(cross_diag.sharpe, 3),
                "cross_sharpe_delta": round(cross_diag.sharpe_delta, 3),
                "cross_calmar": round(cross_diag.calmar, 3),
                "cross_calmar_delta": round(cross_diag.calmar_delta, 3),
            },
        )

    # ============================================================
    # 研发期三道门禁串联入口（绝不触碰 Lockbox）
    # ============================================================
    def screen_candidate(
        self,
        spec: HypothesisSpec,
        primary_diag: DiagnosticReport,
        primary_symbol: str = "QQQ",
        start_date: date = EVOLUTION_START_DATE,
        end_date: date = EVOLUTION_END_DATE,
        fail_fast: bool = True,
    ) -> GateReport:
        """执行 Gate 1 → Gate 2 → Gate 3 研发期完整防作弊考核（严格不触碰 Lockbox）。"""
        checks: list[GateCheck] = []

        c1 = self.check_gate1_static_and_sign(spec, primary_diag)
        checks.append(c1)
        if not c1.passed and fail_fast:
            return GateReport(
                candidate_id=spec.candidate_id,
                passed_all=False,
                failed_gate=c1.gate_name,
                checks=checks,
                eligible_for_lockbox=False,
            )

        c2 = self.check_gate2_walk_forward(primary_diag)
        checks.append(c2)
        if not c2.passed and fail_fast:
            return GateReport(
                candidate_id=spec.candidate_id,
                passed_all=False,
                failed_gate=c2.gate_name,
                checks=checks,
                eligible_for_lockbox=False,
            )

        c3 = self.check_gate3_plateau_and_cross_symbol(
            spec,
            primary_diag,
            primary_symbol=primary_symbol,
            start_date=start_date,
            end_date=end_date,
        )
        checks.append(c3)

        failed_gate = next((c.gate_name for c in checks if not c.passed), None)
        passed_all = failed_gate is None
        return GateReport(
            candidate_id=spec.candidate_id,
            passed_all=passed_all,
            failed_gate=failed_gate,
            checks=checks,
            eligible_for_lockbox=passed_all,
        )

    # ============================================================
    # Gate 4: 保险柜终极密卷（Lockbox >= 2025-01-01，一次性审计盲测）
    # ============================================================
    def verify_lockbox(
        self,
        spec: HypothesisSpec,
        prior_gate_report: GateReport,
        symbol: str = "QQQ",
        lockbox_end_date: date | None = None,
    ) -> GateReport:
        """对通过 Gate 1~3 的唯一优胜者开启保险柜执行一次性终极盲测。"""
        if not prior_gate_report.eligible_for_lockbox:
            raise PermissionError(
                f"候选 {spec.candidate_id} 尚未通过前置门禁（失败关：{prior_gate_report.failed_gate}），禁止开启保险柜！"
            )

        if self._memory is not None:
            prior_opens = self._memory.get_lockbox_open_count(spec.candidate_id)
            if prior_opens > 0:
                raise PermissionError(
                    f"候选 {spec.candidate_id} 已开启过 {prior_opens} 次保险柜！严禁对同一候选反复刷保险柜密卷。"
                )

        end_dt = lockbox_end_date or date.today()
        lb_diag = self._evaluator.evaluate(
            spec,
            symbol=symbol,
            start_date=self._cfg.lockbox_start_date,
            end_date=end_dt,
            allow_lockbox=True,
            include_regime_attribution=True,
        )

        issues: list[str] = []
        if lb_diag.baseline_sharpe > 0 and lb_diag.sharpe < lb_diag.baseline_sharpe * self._cfg.min_lockbox_sharpe_ratio:
            issues.append(
                f"保险柜样本外 Sharpe 衰减过大 ({lb_diag.sharpe:.2f} vs 基准 {lb_diag.baseline_sharpe:.2f})"
            )
        if lb_diag.max_dd_delta > self._cfg.max_lockbox_dd_worsen:
            issues.append(
                f"保险柜样本外最大回撤较基准恶化 {lb_diag.max_dd_delta:+.2%} > {self._cfg.max_lockbox_dd_worsen:.0%}"
            )

        passed_lb = len(issues) == 0
        c4 = GateCheck(
            gate_name="gate4_lockbox",
            passed=passed_lb,
            reason="保险柜终极密卷一次性盲测通过！可提交人类审批进入影子盘观察" if passed_lb else "；".join(issues),
            details={
                "lockbox_period": f"{self._cfg.lockbox_start_date} ~ {end_dt}",
                "cagr": round(lb_diag.cagr, 4),
                "max_drawdown": round(lb_diag.max_drawdown, 4),
                "sharpe": round(lb_diag.sharpe, 3),
                "baseline_sharpe": round(lb_diag.baseline_sharpe, 3),
                "max_dd_delta": round(lb_diag.max_dd_delta, 4),
            },
        )

        if self._memory is not None:
            self._memory.record_lockbox_audit(
                candidate_id=spec.candidate_id,
                start_date=self._cfg.lockbox_start_date,
                end_date=end_dt,
                passed=passed_lb,
                summary=c4.details,
            )

        checks = list(prior_gate_report.checks) + [c4]
        return GateReport(
            candidate_id=spec.candidate_id,
            passed_all=passed_lb,
            failed_gate=None if passed_lb else c4.gate_name,
            checks=checks,
            eligible_for_lockbox=True,
            lockbox_report=lb_diag,
        )
