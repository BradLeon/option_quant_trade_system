"""Macro Liquidity & Valuation Exposure Modulators (Tier 4 Pluggable Risk Blocks).

为 `LeapsMacroSmartRiskStrategy` 提供可插拔的宏观流动性与估值仓位调节积木：
1. LiquidityModulator — 宏观流动性刹车（联邦基准利率 DFF/^IRX + 10Y 美债 ^TNX + 信用利差 HYG/TLT）
2. ValuationModulator — 估值分位数温度计（NDX/SP500 P/E TTM 3Y/5Y 滚动历史分位数）
3. ERPModulator       — 流动性 × 估值联合共振（股权风险溢价 ERP = 1/PE_TTM - TNX 及其滚动分位数）

设计原则：
- 所有外部查询严格受限于回测当日 `market.date`（通过 data_provider Point-in-Time 接口），严禁偷看未来；
- 缺失数据时自动降级为中性透传（cap=None, multiplier=1.0），避免数据缺口触发误清仓；
- 所有阈值参数均为干净的离散配置，便于 RSI 框架做结构化假设搜索与 ±15% 高原扰动检验。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal, Protocol, runtime_checkable

from src.strategy.models import MarketSnapshot

logger = logging.getLogger(__name__)

# 标的 ETF/指数 -> 蛋卷估值指数代码映射
SYMBOL_TO_INDEX_CODE: dict[str, str] = {
    "QQQ": "NDX",
    "TQQQ": "NDX",
    "QLD": "NDX",
    "^NDX": "NDX",
    "^IXIC": "NDX",
    "NDX": "NDX",
    "SPY": "SP500",
    "SSO": "SP500",
    "UPRO": "SP500",
    "VOO": "SP500",
    "IVV": "SP500",
    "^GSPC": "SP500",
    "SP500": "SP500",
}


def resolve_index_code(symbol: str, override: str | None = None) -> str:
    """将交易标的映射为对应的估值指数代码（默认 QQQ->NDX, SPY->SP500）"""
    if override:
        return override.upper()
    return SYMBOL_TO_INDEX_CODE.get(symbol.upper(), "NDX")


@dataclass
class ModulatorDecision:
    """单个调节器在当日给出的仓位约束决策"""

    name: str
    cap: float | None = None          # 最大目标杠杆上限（None 表示不限幅）
    multiplier: float = 1.0           # 仓位乘数（1.0 表示不变）
    regime: str = "normal"            # 人类可读状态标签
    detail: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class ExposureModulator(Protocol):
    """可插拔仓位调节器协议"""

    @property
    def name(self) -> str: ...

    @property
    def enabled(self) -> bool: ...

    def evaluate(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        current_target: float,
        symbol: str,
    ) -> ModulatorDecision: ...


# ============================================================
# Helper: Macro history lookup (strictly <= market.date)
# ============================================================

def _fetch_macro_closes(
    data_provider: Any,
    indicator: str,
    end_date: date,
    lookback_calendar_days: int = 180,
) -> list[tuple[date, float]]:
    """安全拉取单个宏观指标 <= end_date 的历史收盘序列"""
    try:
        start_date = end_date - timedelta(days=lookback_calendar_days)
        rows = data_provider.get_macro_data(indicator, start_date, end_date)
        out: list[tuple[date, float]] = []
        for item in rows or []:
            dt = getattr(item, "date", None)
            val = getattr(item, "close", None)
            if val is None:
                val = getattr(item, "value", None)
            if dt is not None and val is not None:
                out.append((dt, float(val)))
        return out
    except Exception as exc:
        logger.debug(f"Macro fetch failed for {indicator}: {exc}")
        return []


# ============================================================
# 1. LiquidityModulator (方向 A: 宏观流动性刹车)
# ============================================================

@dataclass
class LiquidityModulatorConfig:
    """宏观流动性调节器配置"""

    enabled: bool = False
    # 利率指标回看交易日数（标准网格: 20, 60, 120）
    lookback_days: int = 60
    tnx_sma_days: int = 50

    # 10Y 美债 (^TNX) 利率水平与抬升速度阈值（百分点，0.60 = 60bps）
    tnx_hike_bps: float = 0.60
    tnx_min_level: float = 3.0

    # 政策利率 (DFF, 缺失时回退 ^IRX) 抬升阈值（百分点，0.50 = 50bps）
    policy_hike_bps: float = 0.50

    # 信用利差代理 (HYG / TLT 低于其 N 日均线表示风险偏好收紧)
    use_credit_confirmation: bool = False
    credit_sma_days: int = 50

    # 触发后的杠杆封顶
    mild_cap: float = 2.0
    severe_cap: float = 1.5

    # P2 条件化趋势确认（None=无条件介入；如设为 6 表示仅当动量分 <= 6 出现裂痕时才限杠杆，不在满分强牛市逆势封顶）
    max_momentum_score: int | None = None


class LiquidityModulator:
    """方向 A: 基于政策利率、10Y 美债与可选信用利差的宏观流动性刹车。"""

    def __init__(self, config: LiquidityModulatorConfig | None = None) -> None:
        self._cfg = config or LiquidityModulatorConfig()

    @property
    def name(self) -> str:
        return "liquidity"

    @property
    def enabled(self) -> bool:
        return self._cfg.enabled

    def evaluate(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        current_target: float,
        symbol: str,
    ) -> ModulatorDecision:
        if not self._cfg.enabled or current_target <= 0:
            return ModulatorDecision(name=self.name, regime="disabled")

        cfg = self._cfg
        cal_days = max(cfg.lookback_days, cfg.tnx_sma_days, cfg.credit_sma_days) * 2 + 30

        tnx_series = _fetch_macro_closes(data_provider, "^TNX", market.date, cal_days)
        policy_series = _fetch_macro_closes(data_provider, "DFF", market.date, cal_days)
        policy_source = "DFF"
        if len(policy_series) <= cfg.lookback_days:
            policy_series = _fetch_macro_closes(data_provider, "^IRX", market.date, cal_days)
            policy_source = "^IRX"

        if len(tnx_series) <= max(cfg.lookback_days, cfg.tnx_sma_days):
            return ModulatorDecision(name=self.name, regime="no_data")

        tnx_now = tnx_series[-1][1]
        tnx_past = tnx_series[-1 - cfg.lookback_days][1]
        tnx_change = tnx_now - tnx_past
        tnx_sma = sum(v for _, v in tnx_series[-cfg.tnx_sma_days :]) / cfg.tnx_sma_days
        tnx_pressure = (
            tnx_now >= cfg.tnx_min_level
            and tnx_now > tnx_sma
            and tnx_change >= cfg.tnx_hike_bps
        )

        policy_now: float | None = None
        policy_change: float | None = None
        policy_pressure = False
        if len(policy_series) > cfg.lookback_days:
            policy_now = policy_series[-1][1]
            policy_change = policy_now - policy_series[-1 - cfg.lookback_days][1]
            policy_pressure = policy_change >= cfg.policy_hike_bps

        credit_stress = False
        credit_ratio: float | None = None
        if cfg.use_credit_confirmation:
            hyg_s = _fetch_macro_closes(data_provider, "HYG", market.date, cal_days)
            tlt_s = _fetch_macro_closes(data_provider, "TLT", market.date, cal_days)
            tlt_map = dict(tlt_s)
            ratios = [v / tlt_map[d] for d, v in hyg_s if d in tlt_map and tlt_map[d] > 0]
            if len(ratios) >= cfg.credit_sma_days:
                credit_ratio = ratios[-1]
                credit_sma = sum(ratios[-cfg.credit_sma_days :]) / cfg.credit_sma_days
                credit_stress = credit_ratio < credit_sma

        detail = {
            "tnx": round(tnx_now, 3),
            "tnx_change": round(tnx_change, 3),
            "policy_source": policy_source,
            "policy_rate": round(policy_now, 3) if policy_now is not None else None,
            "policy_change": round(policy_change, 3) if policy_change is not None else None,
            "credit_stress": credit_stress,
            "credit_ratio": round(credit_ratio, 4) if credit_ratio is not None else None,
        }

        if tnx_pressure and (policy_pressure or (cfg.use_credit_confirmation and credit_stress)):
            return ModulatorDecision(
                name=self.name,
                cap=cfg.severe_cap,
                regime="severe_tightening",
                detail=detail,
            )
        if tnx_pressure and (not cfg.use_credit_confirmation or credit_stress):
            return ModulatorDecision(
                name=self.name,
                cap=cfg.mild_cap,
                regime="mild_tightening",
                detail=detail,
            )

        return ModulatorDecision(name=self.name, regime="normal", detail=detail)


# ============================================================
# 2. ValuationModulator (方向 B: 估值分位数温度计)
# ============================================================

@dataclass
class ValuationModulatorConfig:
    """指数估值分位数调节器配置"""

    enabled: bool = False
    index_code: str | None = None            # None -> 自动按标的映射 (QQQ->NDX, SPY->SP500)
    pct_window: Literal["3y", "5y"] = "5y"   # 滚动分位窗口

    # 高估封顶阈值（标准分位网格: 0.80, 0.85, 0.90, 0.95）
    high_pct: float = 0.85
    extreme_high_pct: float = 0.95
    high_cap: float = 2.0
    extreme_high_cap: float = 1.5

    # 低估标签阈值（标准分位网格: 0.10, 0.15, 0.20）
    deep_value_pct: float = 0.20
    deep_value_multiplier: float = 1.0       # 默认 1.0 不额外加杠杆，可配置如 1.15 加速修复

    # P2 条件化趋势确认（None=无条件介入；如设为 6 表示仅当动量分 <= 6 出现裂痕时才限杠杆）
    max_momentum_score: int | None = None


class ValuationModulator:
    """方向 B: 基于无未来函数滚动 P/E TTM 分位数的估值温度计。"""

    def __init__(self, config: ValuationModulatorConfig | None = None) -> None:
        self._cfg = config or ValuationModulatorConfig()

    @property
    def name(self) -> str:
        return "valuation"

    @property
    def enabled(self) -> bool:
        return self._cfg.enabled

    def evaluate(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        current_target: float,
        symbol: str,
    ) -> ModulatorDecision:
        if not self._cfg.enabled or current_target <= 0:
            return ModulatorDecision(name=self.name, regime="disabled")

        if not hasattr(data_provider, "get_latest_valuation"):
            return ModulatorDecision(name=self.name, regime="no_provider")

        cfg = self._cfg
        idx_code = resolve_index_code(symbol, cfg.index_code)
        val = data_provider.get_latest_valuation(idx_code, as_of=market.date)
        if val is None:
            return ModulatorDecision(name=self.name, regime="no_data")

        pe_pct = val.pe_pct_5y if cfg.pct_window == "5y" else val.pe_pct_3y
        detail = {
            "index_code": idx_code,
            "pe_ttm": round(val.pe_ttm, 2),
            "pe_pct": round(pe_pct, 4) if pe_pct is not None else None,
            "pct_window": cfg.pct_window,
        }

        if pe_pct is None:
            return ModulatorDecision(name=self.name, regime="warmup", detail=detail)

        if pe_pct >= cfg.extreme_high_pct:
            return ModulatorDecision(
                name=self.name,
                cap=cfg.extreme_high_cap,
                regime="extreme_high_valuation",
                detail=detail,
            )
        if pe_pct >= cfg.high_pct:
            return ModulatorDecision(
                name=self.name,
                cap=cfg.high_cap,
                regime="high_valuation",
                detail=detail,
            )
        if pe_pct <= cfg.deep_value_pct:
            return ModulatorDecision(
                name=self.name,
                multiplier=cfg.deep_value_multiplier,
                regime="deep_value",
                detail=detail,
            )

        return ModulatorDecision(name=self.name, regime="normal", detail=detail)


# ============================================================
# 3. ERPModulator (方向 C: 流动性 × 估值联合共振 — 股权风险溢价 ERP)
# ============================================================

@dataclass
class ERPModulatorConfig:
    """股权风险溢价 (ERP = 1/PE_TTM - TNX) 调节器配置"""

    enabled: bool = False
    index_code: str | None = None
    pct_window: Literal["3y", "5y"] = "5y"

    # ERP 滚动分位数警戒线（越低代表相对美债越贵，标准网格: 0.05, 0.10, 0.15, 0.20）
    compressed_pct: float = 0.20
    severe_compressed_pct: float = 0.10

    # 可选绝对 ERP 红线（如 -0.015 表示盈利收益率比 10Y 美债低 1.5 个百分点）
    severe_erp_floor: float | None = -0.015

    # 利率压力确认：避免在零利率/降息牛市中仅因 PE 偏高而误伤上涨
    require_rate_pressure: bool = True
    tnx_sma_days: int = 50
    min_tnx_level: float = 2.5

    # 触发后的杠杆封顶
    mild_cap: float = 2.0
    severe_cap: float = 1.5

    # P2 条件化趋势确认（None=无条件介入；如设为 6 表示仅当动量分 <= 6 出现裂痕时才限杠杆，不在满分强牛市逆势封顶）
    max_momentum_score: int | None = None


class ERPModulator:
    """方向 C: 流动性 × 估值共振温度计。

    核心经济逻辑：
    - 单独利率高或单独 PE 高都可能处在牛市；
    - 只有当“高利率/利率上行 + 高估值”同时导致股权风险溢价 ERP 极度压缩时，
      LEAPS 才面临高胜率的戴维斯双杀风险，此时主动压降高倍杠杆上限。
    """

    def __init__(self, config: ERPModulatorConfig | None = None) -> None:
        self._cfg = config or ERPModulatorConfig()

    @property
    def name(self) -> str:
        return "erp"

    @property
    def enabled(self) -> bool:
        return self._cfg.enabled

    def evaluate(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        current_target: float,
        symbol: str,
    ) -> ModulatorDecision:
        if not self._cfg.enabled or current_target <= 0:
            return ModulatorDecision(name=self.name, regime="disabled")

        if not hasattr(data_provider, "get_latest_valuation"):
            return ModulatorDecision(name=self.name, regime="no_provider")

        cfg = self._cfg
        idx_code = resolve_index_code(symbol, cfg.index_code)
        val = data_provider.get_latest_valuation(idx_code, as_of=market.date)
        if val is None or val.erp is None:
            return ModulatorDecision(name=self.name, regime="no_data")

        erp_pct = val.erp_pct_5y if cfg.pct_window == "5y" else val.erp_pct_3y
        rate_ok = True
        tnx_now: float | None = (val.tnx_yield * 100.0) if val.tnx_yield is not None else None

        if cfg.require_rate_pressure:
            tnx_series = _fetch_macro_closes(
                data_provider, "^TNX", market.date, cfg.tnx_sma_days * 2 + 20
            )
            if len(tnx_series) >= cfg.tnx_sma_days:
                tnx_now = tnx_series[-1][1]
                tnx_sma = sum(v for _, v in tnx_series[-cfg.tnx_sma_days :]) / cfg.tnx_sma_days
                rate_ok = (tnx_now >= cfg.min_tnx_level) and (tnx_now >= tnx_sma)
            elif tnx_now is not None:
                rate_ok = tnx_now >= cfg.min_tnx_level
            else:
                rate_ok = False

        detail = {
            "index_code": idx_code,
            "pe_ttm": round(val.pe_ttm, 2),
            "earnings_yield": round(val.earnings_yield, 4),
            "tnx_pct": round(tnx_now, 3) if tnx_now is not None else None,
            "erp": round(val.erp, 4),
            "erp_pct": round(erp_pct, 4) if erp_pct is not None else None,
            "rate_pressure": rate_ok,
        }

        if not rate_ok:
            return ModulatorDecision(name=self.name, regime="no_rate_pressure", detail=detail)

        if erp_pct is None:
            return ModulatorDecision(name=self.name, regime="warmup", detail=detail)

        is_severe_floor = cfg.severe_erp_floor is not None and val.erp <= cfg.severe_erp_floor
        if erp_pct <= cfg.severe_compressed_pct or is_severe_floor:
            return ModulatorDecision(
                name=self.name,
                cap=cfg.severe_cap,
                regime="severe_erp_compressed",
                detail=detail,
            )
        if erp_pct <= cfg.compressed_pct:
            return ModulatorDecision(
                name=self.name,
                cap=cfg.mild_cap,
                regime="erp_compressed",
                detail=detail,
            )

        return ModulatorDecision(name=self.name, regime="normal", detail=detail)


# ============================================================
# 4. BondPricingModulator (方向 D: 债券市场实时定价前瞻刹车)
# ============================================================


@dataclass
class BondPricingModulatorConfig:
    """债券市场前瞻定价调节器配置（用实时债市定价替代滞后的美联储决议落地）。

    包含 4 条正交子通道，支持单因子消融或多因子共振验证：
    1. DGS2     : 2 年期美债收益率（华尔街公认“美联储政策利率影子”，提前 1~3 个月反应 CPI/PCE/非农预期差）
    2. DFII10   : 10 年期 TIPS 实际利率（真实无风险贴现率，直接决定长久期科技股/LEAPS 估值压力）
    3. T10YIE   : 10 年期盈亏平衡通胀预期（债市实时交易的再通胀升温警报）
    4. BAA10Y / BAMLH0A0HYM2 : 企业债信用利差 / 高收益债 OAS（剥离利率久期后的纯粹企业融资收紧信号）
    """

    enabled: bool = False
    lookback_days: int = 60
    sma_days: int = 50

    # 通道 1: 2Y 美债前瞻加息影子 (DGS2)
    use_dgs2: bool = False
    dgs2_hike_bps: float = 0.50
    dgs2_min_level: float = 2.5

    # 通道 2: 10Y 实际利率冲击 (DFII10)
    use_real_rate: bool = False
    real_rate_hike_bps: float = 0.35
    real_rate_min_level: float = 1.0

    # 通道 3: 10Y 盈亏平衡通胀预期升温 (T10YIE)
    use_breakeven: bool = False
    breakeven_hike_bps: float = 0.25
    breakeven_min_level: float = 2.3

    # 通道 4: 企业债信用利差走阔 (全周期 BAA10Y + 近端高收益债 BAMLH0A0HYM2 OAS 联合监测)
    use_credit_spread: bool = False
    credit_widen_bps: float = 0.25
    credit_min_level: float = 2.5

    # 共振触发门槛与杠杆上限
    min_signals_for_mild: int = 1
    min_signals_for_severe: int = 2
    mild_cap: float = 2.0
    severe_cap: float = 1.5

    # 可选条件化趋势确认（如设为 6 表示动量满分 7 时暂缓封顶，趋势初现裂痕 <=6 立刻介入）
    max_momentum_score: int | None = None


class BondPricingModulator:
    """方向 D: 基于 2Y 美债 / 10Y 实际利率 / 10Y 通胀预期 / 信用利差 OAS 的前瞻流动性刹车。"""

    def __init__(self, config: BondPricingModulatorConfig | None = None) -> None:
        self._cfg = config or BondPricingModulatorConfig()

    @property
    def name(self) -> str:
        return "forward_bond"

    @property
    def enabled(self) -> bool:
        return self._cfg.enabled

    @staticmethod
    def _eval_channel(
        series: list[tuple[date, float]],
        lookback_days: int,
        sma_days: int,
        min_level: float,
        hike_bps: float,
    ) -> tuple[bool, float | None, float | None, float | None]:
        needed = max(lookback_days + 1, sma_days)
        if len(series) < needed:
            return False, None, None, None
        now_val = series[-1][1]
        past_val = series[-1 - lookback_days][1]
        chg = now_val - past_val
        sma_val = sum(v for _, v in series[-sma_days:]) / float(sma_days)
        triggered = (now_val >= min_level) and (now_val > sma_val) and (chg >= hike_bps)
        return triggered, round(now_val, 3), round(chg, 3), round(sma_val, 3)

    def inspect(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        symbol: str,
    ) -> ModulatorDecision:
        """仅用于实盘可观测性：在目标仓位为 0 或动量满分豁免时仍读取当前债市指标状态。"""
        if not self._cfg.enabled:
            return ModulatorDecision(name=self.name, regime="disabled")
        return self._evaluate_channels(market, data_provider)

    def evaluate(
        self,
        market: MarketSnapshot,
        data_provider: Any,
        current_target: float,
        symbol: str,
    ) -> ModulatorDecision:
        if not self._cfg.enabled or current_target <= 0:
            return ModulatorDecision(name=self.name, regime="disabled")
        return self._evaluate_channels(market, data_provider)

    def _evaluate_channels(
        self,
        market: MarketSnapshot,
        data_provider: Any,
    ) -> ModulatorDecision:
        cfg = self._cfg
        cal_days = max(cfg.lookback_days, cfg.sma_days) * 2 + 40
        fired: list[str] = []
        detail: dict[str, Any] = {}
        any_data = False

        if cfg.use_dgs2:
            s_dgs2 = _fetch_macro_closes(data_provider, "DGS2", market.date, cal_days)
            ok, lvl, chg, sma = self._eval_channel(
                s_dgs2, cfg.lookback_days, cfg.sma_days, cfg.dgs2_min_level, cfg.dgs2_hike_bps
            )
            if lvl is not None:
                any_data = True
                detail["dgs2"] = lvl
                detail["dgs2_sma"] = sma
                detail["dgs2_chg"] = chg
            if ok:
                fired.append("dgs2")

        if cfg.use_real_rate:
            s_real = _fetch_macro_closes(data_provider, "DFII10", market.date, cal_days)
            ok, lvl, chg, sma = self._eval_channel(
                s_real, cfg.lookback_days, cfg.sma_days, cfg.real_rate_min_level, cfg.real_rate_hike_bps
            )
            if lvl is not None:
                any_data = True
                detail["dfii10"] = lvl
                detail["dfii10_sma"] = sma
                detail["dfii10_chg"] = chg
                detail["dfii10_rule"] = (
                    f">={cfg.real_rate_min_level:.2f}% & >SMA{cfg.sma_days} & "
                    f"{cfg.lookback_days}dΔ>={cfg.real_rate_hike_bps:+.2f}%"
                )
            if ok:
                fired.append("dfii10")

        if cfg.use_breakeven:
            s_bei = _fetch_macro_closes(data_provider, "T10YIE", market.date, cal_days)
            ok, lvl, chg, sma = self._eval_channel(
                s_bei, cfg.lookback_days, cfg.sma_days, cfg.breakeven_min_level, cfg.breakeven_hike_bps
            )
            if lvl is not None:
                any_data = True
                detail["t10yie"] = lvl
                detail["t10yie_sma"] = sma
                detail["t10yie_chg"] = chg
            if ok:
                fired.append("t10yie")

        if cfg.use_credit_spread:
            # 主序列使用 10 年+全周期覆盖的 BAA10Y，同时若近端高收益债 OAS (BAMLH0A0HYM2) 满足窗口则一并监测急剧走阔
            s_baa = _fetch_macro_closes(data_provider, "BAA10Y", market.date, cal_days)
            ok_baa, lvl_baa, chg_baa, sma_baa = self._eval_channel(
                s_baa, cfg.lookback_days, cfg.sma_days, cfg.credit_min_level, cfg.credit_widen_bps
            )
            if lvl_baa is not None:
                any_data = True
                detail["baa10y"] = lvl_baa
                detail["baa10y_sma"] = sma_baa
                detail["baa10y_chg"] = chg_baa

            s_hy = _fetch_macro_closes(data_provider, "BAMLH0A0HYM2", market.date, cal_days)
            ok_hy, lvl_hy, chg_hy, sma_hy = self._eval_channel(
                s_hy,
                cfg.lookback_days,
                cfg.sma_days,
                cfg.credit_min_level + 1.0,      # HY OAS 中枢比 BAA10Y 高约 100~120bps
                cfg.credit_widen_bps * 1.5,
            )
            if lvl_hy is not None:
                any_data = True
                detail["hy_oas"] = lvl_hy
                detail["hy_oas_sma"] = sma_hy
                detail["hy_oas_chg"] = chg_hy

            if ok_baa or ok_hy:
                fired.append("credit_oas")

        if not any_data:
            return ModulatorDecision(name=self.name, regime="no_data")

        detail["fired_channels"] = fired
        n_fired = len(fired)

        if n_fired >= cfg.min_signals_for_severe:
            return ModulatorDecision(
                name=self.name,
                cap=cfg.severe_cap,
                regime=f"severe_bond_pricing({'+'.join(fired)})",
                detail=detail,
            )
        if n_fired >= cfg.min_signals_for_mild:
            return ModulatorDecision(
                name=self.name,
                cap=cfg.mild_cap,
                regime=f"mild_bond_pricing({'+'.join(fired)})",
                detail=detail,
            )

        return ModulatorDecision(name=self.name, regime="normal", detail=detail)
