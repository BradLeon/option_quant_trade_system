"""一键下载四大正交研究方向（跨资产 / 行业轮动 / 期权VRP / CTA趋势）所需的全部 ETF 日线与波动率指标。

数据将无损增量合并到 `data/backtest/stock_daily.parquet` 与 `data/backtest/macro_daily.parquet`，
并自动更新 `data/backtest/data_catalog.json`，不会破坏已有的 QQQ/SPY/SHV 与宏观数据。

Usage:
    .venv/bin/python scripts/download_multi_engine_universe.py
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.backtest.data.macro_downloader import MacroDownloader

# 按四大研究方向分组的标准化标的池（全部为高流动性美股 ETF，IBKR / Yahoo 双端可用）
UNIVERSE_GROUPS: dict[str, list[str]] = {
    "core": ["QQQ", "SPY", "SHV"],
    "cross_asset": ["GLD", "TLT", "IEF", "DBC", "TIP", "UUP", "HYG"],
    "sector_rotation": ["SMH", "XLK", "XLE", "XLU", "XLV", "XLP", "XLF", "XLI", "SCHD"],
    "cta_trend": ["DBMF", "KMLM", "USO"],
}

EXTRA_MACRO_INDICATORS = ["^VXN"]  # 纳指 100 隐含波动率（用于 QQQ VRP / PMCC 研究）


def get_all_universe_symbols() -> list[str]:
    ordered: list[str] = []
    for syms in UNIVERSE_GROUPS.values():
        for s in syms:
            if s not in ordered:
                ordered.append(s)
    return ordered


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download multi-engine ETF universe (cross-asset, sectors, VRP, CTA) into data/backtest."
    )
    parser.add_argument("--data-dir", default="data/backtest")
    parser.add_argument("--start-date", default="2014-01-01")
    parser.add_argument("--end-date", default=date.today().isoformat())
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    start_dt = date.fromisoformat(args.start_date)
    end_dt = date.fromisoformat(args.end_date)
    symbols = get_all_universe_symbols()

    dl = MacroDownloader(data_dir=args.data_dir, rate_limit=0.3)

    print(f"1) Downloading {len(symbols)} ETFs into stock_daily.parquet ({start_dt} ~ {end_dt}):")
    for group, syms in UNIVERSE_GROUPS.items():
        print(f"   [{group}] {', '.join(syms)}")
    etf_res = dl.download_as_stock_daily(symbols, start_dt, end_dt)
    print("   ETF download counts:", etf_res)

    print(f"2) Downloading extra volatility indicators into macro_daily.parquet: {EXTRA_MACRO_INDICATORS}")
    macro_res = dl.download_indicators(EXTRA_MACRO_INDICATORS, start_dt, end_dt)
    print("   Macro download counts:", macro_res)


if __name__ == "__main__":
    main()
