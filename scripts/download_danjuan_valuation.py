"""下载蛋卷基金纳斯达克100 (NDX) 及标普500 (SP500) 历史估值数据并落盘到本地 Parquet/CSV。

Usage:
    .venv/bin/python scripts/download_danjuan_valuation.py
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.backtest.data.danjuan_valuation_downloader import DanjuanValuationDownloader


def main() -> None:
    parser = argparse.ArgumentParser(description="Download Danjuan index PE/PB/ROE history to local Parquet.")
    parser.add_argument("--data-dir", default="data/backtest", help="Target directory for Parquet files")
    parser.add_argument(
        "--indices",
        nargs="+",
        default=["NDX", "SP500"],
        help="Danjuan index codes to fetch (default: NDX SP500)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    downloader = DanjuanValuationDownloader(data_dir=args.data_dir)
    summary = downloader.download_and_build(index_codes=args.indices)

    print("\n=== Danjuan Valuation Local Storage Summary ===")
    print(f"Raw Parquet  : {downloader.raw_parquet_path}")
    print(f"Raw CSV      : {downloader.raw_csv_path}")
    print(f"Daily Parquet: {downloader.daily_parquet_path}")
    for code, info in summary.items():
        print(
            f"  [{code}] raw={info['raw_fetched']} obs ({info['start_date']} ~ {info['end_date']}), "
            f"daily={info.get('daily_rows', 0)} rows, "
            f"latest_pe={info['latest_pe']:.2f}, "
            f"latest_5y_pct={info.get('latest_pe_pct_5y')}"
        )


if __name__ == "__main__":
    main()
