"""拉取雪球 QQQ / SPY 公开「涨跌归因」历史事件并保存至本地 data/backtest/。

Usage:
    .venv/bin/python scripts/download_xueqiu_attribution.py
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.backtest.data.xueqiu_attribution_downloader import XueqiuAttributionDownloader


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    dl = XueqiuAttributionDownloader(data_dir="data/backtest")
    counts = dl.download_symbols(("QQQ", "SPY"))
    print("=== Xueqiu Attribution Download Summary ===")
    print(f"Parquet: {dl.parquet_path}")
    print(f"JSON   : {dl.json_path}")
    for sym, cnt in counts.items():
        print(f"  [{sym}] {cnt} events")


if __name__ == "__main__":
    main()
