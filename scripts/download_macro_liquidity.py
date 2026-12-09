"""一键下载宏观流动性指标（FRED DFF/DFII10/T10Y2Y + Yahoo ^IRX/HYG/TLT/^TNX/^VIX/^VIX3M + SPY/QQQ）
并重建含 ERP 及其 3Y/5Y 滚动分位数的无未来函数日频估值表 valuation_daily.parquet。

Usage:
    .venv/bin/python scripts/download_macro_liquidity.py
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.backtest.data.danjuan_valuation_downloader import DanjuanValuationDownloader
from src.backtest.data.macro_downloader import DEFAULT_FRED_INDICATORS, MacroDownloader

YAHOO_LIQUIDITY_MACRO = ["^VIX", "^VIX3M", "^TNX", "^IRX", "HYG", "TLT"]
CORE_ETFS = ["QQQ", "SPY", "SHV"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Download macro liquidity data and rebuild PIT valuation daily table.")
    parser.add_argument("--data-dir", default="data/backtest")
    parser.add_argument("--start-date", default="2014-01-01")
    parser.add_argument("--end-date", default=date.today().isoformat())
    parser.add_argument("--fred-only", action="store_true", help="仅增量下载 FRED 债券/宏观前瞻指标")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    start_dt = date.fromisoformat(args.start_date)
    end_dt = date.fromisoformat(args.end_date)

    macro_dl = MacroDownloader(data_dir=args.data_dir, rate_limit=0.5)

    print("1) Downloading FRED liquidity & forward bond series:", DEFAULT_FRED_INDICATORS)
    fred_res = macro_dl.download_fred_indicators(DEFAULT_FRED_INDICATORS, start_dt, end_dt)
    print("   FRED counts:", fred_res)
    if args.fred_only:
        return

    print("2) Downloading Yahoo macro/liquidity series:", YAHOO_LIQUIDITY_MACRO)
    yf_macro_res = macro_dl.download_indicators(YAHOO_LIQUIDITY_MACRO, start_dt, end_dt)
    print("   Yahoo macro counts:", yf_macro_res)

    print("3) Updating core ETF daily prices:", CORE_ETFS)
    etf_res = macro_dl.download_as_stock_daily(CORE_ETFS, start_dt, end_dt)
    print("   ETF counts:", etf_res)

    print("4) Rebuilding valuation_daily.parquet with ERP & trailing 3Y/5Y percentiles...")
    val_dl = DanjuanValuationDownloader(data_dir=args.data_dir)
    daily_df = val_dl.build_point_in_time_daily()
    for code, grp in daily_df.groupby("index_code"):
        last = grp.iloc[-1]
        print(
            f"   [{code}] rows={len(grp)} ({grp['date'].iloc[0]} ~ {last['date']}), "
            f"PE={last['pe_ttm']:.2f}, EY={last['earnings_yield']*100:.2f}%, "
            f"TNX={last['tnx_yield']*100:.2f}%, ERP={last['erp']*100:.2f}%, "
            f"PE_5y_pct={last['pe_pct_5y']*100:.1f}%, ERP_5y_pct={last['erp_pct_5y']*100:.1f}%"
        )


if __name__ == "__main__":
    main()
