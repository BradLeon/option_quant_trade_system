"""Valuation data model for Point-in-Time index valuation & Equity Risk Premium."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass
class ValuationData:
    """Point-in-Time 指数估值与股权风险溢价（ERP）记录。

    Attributes:
        index_code: 指数代码（如 "NDX", "SP500"）
        date: 交易日期
        pe_ttm: 动态滚动市盈率（严格仅用 <= date 的已披露观测点推算）
        earnings_yield: 盈利收益率 = 1 / pe_ttm（小数形式，如 0.04 表示 4%）
        pb: 市净率
        roe: 净资产收益率（小数形式）
        pe_pct_3y: 过去 3 年（756 日）滚动历史分位数 [0, 1]
        pe_pct_5y: 过去 5 年（1260 日）滚动历史分位数 [0, 1]
        tnx_yield: 当日 10 年期美债名义收益率（小数形式，如 0.0425）
        dfii10_yield: 当日 10 年期 TIPS 实际收益率（小数形式）
        erp: 名义股权风险溢价 = earnings_yield - tnx_yield
        erp_real: 实际股权风险溢价 = earnings_yield - dfii10_yield
        erp_pct_3y: 过去 3 年 ERP 滚动分位数 [0, 1]（越低表示股市相对美债越贵）
        erp_pct_5y: 过去 5 年 ERP 滚动分位数 [0, 1]
        anchor_obs_date: 对应的最近一次原始估值观测日期（恒满足 <= date）
        is_observed: 当日是否为原始观测点
    """

    index_code: str
    date: date
    pe_ttm: float
    earnings_yield: float
    pb: float | None = None
    roe: float | None = None
    pe_pct_3y: float | None = None
    pe_pct_5y: float | None = None
    tnx_yield: float | None = None
    dfii10_yield: float | None = None
    erp: float | None = None
    erp_real: float | None = None
    erp_pct_3y: float | None = None
    erp_pct_5y: float | None = None
    anchor_obs_date: date | None = None
    is_observed: bool = False
