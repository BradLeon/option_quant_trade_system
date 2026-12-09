"""
Macro Data Downloader - 宏观数据下载工具

从 yfinance 下载 VIX、TNX 等宏观指数历史数据并保存为 Parquet 文件。
供 DuckDBProvider 的 get_macro_data() 使用。

支持指标:
- ^VIX: CBOE 波动率指数
- ^VIX3M: CBOE 3个月波动率指数 (VIX 期限结构)
- ^TNX: 10年期美国国债收益率
- ^TYX: 30年期美国国债收益率
- ^IRX: 13周美国国债利率
- ^GSPC: S&P 500 指数
- SPY: S&P 500 ETF

Usage:
    downloader = MacroDownloader(data_dir="/Volumes/TradingData/processed")

    # 下载所有默认指标
    downloader.download_all(date(2015, 1, 1), date(2024, 12, 31))

    # 下载特定指标
    downloader.download_indicators(["^VIX", "^TNX"], date(2015, 1, 1), date(2024, 12, 31))
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import pyarrow as pa
import pyarrow.parquet as pq

logger = logging.getLogger(__name__)


# 默认宏观指标列表 (Yahoo Finance)
DEFAULT_MACRO_INDICATORS = [
    # 波动率
    "^VIX",      # CBOE Volatility Index
    "^VIX3M",    # CBOE 3-Month Volatility Index
    # 利率
    "^TNX",      # 10-Year Treasury Note Yield
    "^TYX",      # 30-Year Treasury Bond Yield
    "^IRX",      # 13-Week Treasury Bill
    "^FVX",      # 5-Year Treasury Note Yield
    # 主要指数
    "^GSPC",     # S&P 500
    "^DJI",      # Dow Jones Industrial Average
    "^IXIC",     # NASDAQ Composite
    "^RUT",      # Russell 2000
    # ETF 代理
    "SPY",       # S&P 500 ETF
    "QQQ",       # NASDAQ-100 ETF
    "TLT",       # 20+ Year Treasury Bond ETF
    # All-Weather ETFs
    "GLD",       # Gold ETF
    "DBC",       # Commodities ETF
    "TIP",       # TIPS ETF
    "HYG",       # High Yield Bond ETF
    "EEM",       # Emerging Markets ETF
    "SHV",       # Short Treasury ETF (cash proxy)
]

# 默认 FRED 官方宏观与债券市场前瞻定价指标列表 (日频)
DEFAULT_FRED_INDICATORS = [
    "DFF",           # Federal Funds Effective Rate (联邦有效基准利率, %)
    "DGS2",          # 2-Year Treasury Constant Maturity Rate (2Y 美债收益率 — 美联储政策前瞻影子, %)
    "DFII10",        # 10-Year Treasury Inflation-Indexed Real Yield (10Y TIPS 实际利率, %)
    "T10YIE",        # 10-Year Breakeven Inflation Rate (10Y 盈亏平衡通胀预期, %)
    "T10Y2Y",        # 10-Year minus 2-Year Treasury Spread (10Y-2Y 收益率曲线利差, %)
    "BAA10Y",        # Moody's Baa Corporate Bond Minus 10Y Treasury Spread (完整10年+日频信用利差, %)
    "BAMLH0A0HYM2",  # ICE BofA US High Yield Index Option-Adjusted Spread (高收益债信用利差 OAS, 近3年, %)
]


@dataclass
class MacroEOD:
    """宏观数据 EOD 记录"""
    indicator: str
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int | None
    adj_close: float | None = None


class MacroDownloader:
    """宏观数据下载器

    从 yfinance 下载宏观指数历史数据并保存为 Parquet 文件。

    Features:
    - 支持多种宏观指标 (VIX, TNX, SPY 等)
    - 自动处理 yfinance rate limit
    - 保存为 Parquet 格式供 DuckDBProvider 使用
    """

    def __init__(
        self,
        data_dir: Path | str,
        rate_limit: float = 1.0,
    ) -> None:
        """初始化下载器

        Args:
            data_dir: 数据存储目录
            rate_limit: yfinance 请求间隔（秒）
        """
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._rate_limit = rate_limit

    def _get_parquet_path(self) -> Path:
        """获取宏观数据 Parquet 文件路径"""
        return self._data_dir / "macro_daily.parquet"

    def download_all(
        self,
        start_date: date,
        end_date: date,
        on_progress: Callable[[str, int, int], None] | None = None,
    ) -> dict[str, int]:
        """下载所有默认宏观指标

        Args:
            start_date: 开始日期
            end_date: 结束日期
            on_progress: 进度回调 (indicator, current, total)

        Returns:
            {indicator: record_count} 下载记录数
        """
        return self.download_indicators(
            DEFAULT_MACRO_INDICATORS,
            start_date,
            end_date,
            on_progress,
        )

    def download_indicators(
        self,
        indicators: list[str],
        start_date: date,
        end_date: date,
        on_progress: Callable[[str, int, int], None] | None = None,
    ) -> dict[str, int]:
        """下载指定宏观指标

        Args:
            indicators: 指标列表 (如 ["^VIX", "^TNX"])
            start_date: 开始日期
            end_date: 结束日期
            on_progress: 进度回调

        Returns:
            {indicator: record_count} 下载记录数
        """
        import time
        import yfinance as yf

        results = {}
        total = len(indicators)
        all_records: list[MacroEOD] = []

        for i, indicator in enumerate(indicators):
            if on_progress:
                on_progress(indicator, i + 1, total)

            try:
                # Rate limiting
                if i > 0:
                    time.sleep(self._rate_limit)

                logger.info(f"Downloading {indicator}...")

                # 使用 yfinance 下载
                ticker = yf.Ticker(indicator)
                hist = ticker.history(
                    start=start_date.strftime("%Y-%m-%d"),
                    end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
                    interval="1d",
                )

                if hist.empty:
                    logger.warning(f"No data for {indicator}")
                    results[indicator] = 0
                    continue

                # 转换为 MacroEOD 记录
                records = []
                for timestamp, row in hist.iterrows():
                    record = MacroEOD(
                        indicator=indicator,
                        date=timestamp.date(),
                        open=row["Open"],
                        high=row["High"],
                        low=row["Low"],
                        close=row["Close"],
                        volume=int(row["Volume"]) if row["Volume"] else None,
                        adj_close=row.get("Adj Close"),
                    )
                    records.append(record)

                all_records.extend(records)
                results[indicator] = len(records)
                logger.info(f"Downloaded {len(records)} records for {indicator}")

            except Exception as e:
                logger.error(f"Failed to download {indicator}: {e}")
                results[indicator] = 0

        # 保存所有数据
        if all_records:
            self._save_parquet(all_records)
            logger.info(f"Saved {len(all_records)} total macro records")

        # 更新数据目录
        self._update_catalog()

        return results

    def download_fred_indicators(
        self,
        indicators: list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        timeout: float = 25.0,
        api_key: str | None = None,
    ) -> dict[str, int]:
        """从圣路易斯联储 FRED 下载日频债券/宏观前瞻序列并增量合并至 macro_daily.parquet。

        若环境变量或 `.env` 配置了 `FRED_API_KEY`，优先走官方高速 JSON REST API
        (`api.stlouisfed.org/fred/series/observations`)；否则自动回退公开 CSV 接口。
        """
        import csv
        import io
        import json
        import os
        import time
        import urllib.request

        # 温和加载根目录 .env 中的 FRED_API_KEY / HTTP(S)_PROXY
        env_path = Path.cwd() / ".env"
        if env_path.exists():
            try:
                for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k and k not in os.environ:
                        os.environ[k] = v
            except Exception:
                pass

        resolved_key = (api_key or os.environ.get("FRED_API_KEY") or "").strip().strip("'").strip('"')
        series_list = indicators or list(DEFAULT_FRED_INDICATORS)
        results: dict[str, int] = {}
        all_records: list[MacroEOD] = []

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/csv, */*",
        }

        openers = [
            urllib.request.build_opener(),
            urllib.request.build_opener(urllib.request.ProxyHandler({})),
        ]
        # 若本机常见代理端口未写入环境变量，作为兜底候选
        if not os.environ.get("HTTPS_PROXY") and not os.environ.get("HTTP_PROXY"):
            openers.append(
                urllib.request.build_opener(
                    urllib.request.ProxyHandler(
                        {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
                    )
                )
            )

        for i, series_id in enumerate(series_list):
            if i > 0:
                time.sleep(min(self._rate_limit, 0.3))

            parsed_points: list[tuple[date, float]] = []
            last_err: Exception | None = None

            # 1) 优先官方 FRED JSON API（速度快、稳定性远高于 fredgraph.csv）
            if resolved_key:
                api_url = (
                    f"https://api.stlouisfed.org/fred/series/observations"
                    f"?series_id={series_id}&api_key={resolved_key}&file_type=json"
                )
                if start_date is not None:
                    api_url += f"&observation_start={start_date.isoformat()}"
                if end_date is not None:
                    api_url += f"&observation_end={end_date.isoformat()}"
                req = urllib.request.Request(api_url, headers=headers)
                for opener in openers:
                    try:
                        with opener.open(req, timeout=timeout) as resp:
                            payload = json.loads(resp.read().decode("utf-8"))
                        for obs in payload.get("observations") or []:
                            dt_str = str(obs.get("date") or "").strip()
                            val_str = str(obs.get("value") or "").strip()
                            if not dt_str or not val_str or val_str == ".":
                                continue
                            parsed_points.append((date.fromisoformat(dt_str), float(val_str)))
                        break
                    except Exception as exc:
                        last_err = exc

            # 2) 回退公开 CSV 接口
            if not parsed_points:
                csv_url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
                if start_date is not None:
                    csv_url += f"&cosd={start_date.isoformat()}"
                if end_date is not None:
                    csv_url += f"&coed={end_date.isoformat()}"
                req_csv = urllib.request.Request(csv_url, headers=headers)
                raw_text: str | None = None
                for opener in openers:
                    try:
                        with opener.open(req_csv, timeout=timeout) as resp:
                            raw_text = resp.read().decode("utf-8")
                        break
                    except Exception as exc:
                        last_err = exc
                if raw_text is not None:
                    reader = csv.reader(io.StringIO(raw_text))
                    header = next(reader, None)
                    if header and len(header) >= 2:
                        for row in reader:
                            if len(row) < 2:
                                continue
                            dt_str, val_str = row[0].strip(), row[1].strip()
                            if not dt_str or not val_str or val_str == ".":
                                continue
                            try:
                                parsed_points.append((date.fromisoformat(dt_str), float(val_str)))
                            except ValueError:
                                continue

            if not parsed_points:
                logger.error(f"Failed to download FRED {series_id}: {last_err}")
                results[series_id] = 0
                continue

            count = 0
            for dt, val in parsed_points:
                if start_date and dt < start_date:
                    continue
                if end_date and dt > end_date:
                    continue
                all_records.append(
                    MacroEOD(
                        indicator=series_id,
                        date=dt,
                        open=val,
                        high=val,
                        low=val,
                        close=val,
                        volume=None,
                    )
                )
                count += 1

            results[series_id] = count
            logger.info(f"Downloaded {count} FRED records for {series_id}")

        if all_records:
            self._save_parquet(all_records)
            self._update_catalog()

        return results

    def _update_catalog(self) -> None:
        """更新数据目录（如果 DataDownloader 可用）"""
        try:
            from src.backtest.data.data_downloader import DataDownloader
            downloader = DataDownloader(data_dir=self._data_dir)
            downloader.update_catalog()
        except Exception as e:
            logger.debug(f"Catalog update skipped: {e}")

    def _save_parquet(self, records: list[MacroEOD]) -> None:
        """保存宏观数据为 Parquet

        追加模式：如果文件存在，读取现有数据并合并去重。
        注意: 不保存 volume/adj_close — 宏观指标 (VIX/TNX 等) 的 volume 无意义,
        且不同指标的 volume 类型不一致 (int64 vs null) 会导致 concat schema 冲突。
        """
        parquet_path = self._get_parquet_path()

        # 转换为 PyArrow Table (不含 volume/adj_close)
        data = {
            "indicator": [r.indicator for r in records],
            "date": [r.date for r in records],
            "open": [r.open for r in records],
            "high": [r.high for r in records],
            "low": [r.low for r in records],
            "close": [r.close for r in records],
        }

        new_table = pa.Table.from_pydict(data)

        # 如果文件存在，合并数据
        if parquet_path.exists():
            existing_table = pq.read_table(parquet_path)
            # 旧文件可能含 volume/adj_close 列，需对齐到新 schema
            keep_cols = [c for c in existing_table.column_names
                         if c in new_table.column_names]
            existing_table = existing_table.select(keep_cols)
            combined = pa.concat_tables([existing_table, new_table])

            # 去重 (按 indicator, date)
            combined_df = combined.to_pandas()
            combined_df = combined_df.drop_duplicates(
                subset=["indicator", "date"], keep="last"
            )
            combined_df = combined_df.sort_values(["indicator", "date"])
            new_table = pa.Table.from_pandas(combined_df, preserve_index=False)

        pq.write_table(new_table, parquet_path)
        logger.debug(f"Saved macro data to {parquet_path}")

    def get_available_indicators(self) -> list[str]:
        """获取已下载的指标列表"""
        parquet_path = self._get_parquet_path()
        if not parquet_path.exists():
            return []

        try:
            import duckdb
            conn = duckdb.connect(":memory:")
            result = conn.execute(
                f"SELECT DISTINCT indicator FROM read_parquet('{parquet_path}') ORDER BY indicator"
            ).fetchall()
            return [r[0] for r in result]
        except Exception as e:
            logger.error(f"Failed to get available indicators: {e}")
            return []

    def get_date_range(self, indicator: str | None = None) -> tuple[date, date] | None:
        """获取数据的日期范围

        Args:
            indicator: 指定指标，None 表示所有数据

        Returns:
            (start_date, end_date) 或 None
        """
        parquet_path = self._get_parquet_path()
        if not parquet_path.exists():
            return None

        try:
            import duckdb
            conn = duckdb.connect(":memory:")

            if indicator:
                result = conn.execute(
                    f"""
                    SELECT MIN(date), MAX(date)
                    FROM read_parquet('{parquet_path}')
                    WHERE indicator = ?
                    """,
                    [indicator],
                ).fetchone()
            else:
                result = conn.execute(
                    f"SELECT MIN(date), MAX(date) FROM read_parquet('{parquet_path}')"
                ).fetchone()

            if result and result[0] and result[1]:
                return result[0], result[1]
            return None

        except Exception as e:
            logger.error(f"Failed to get date range: {e}")
            return None

    def download_as_stock_daily(
        self,
        symbols: list[str],
        start_date: date,
        end_date: date,
        on_progress: Callable[[str, int, int], None] | None = None,
    ) -> dict[str, int]:
        """Download ETF/stock OHLCV data via yfinance and save to stock_daily.parquet.

        Writes into the same stock_daily.parquet that DuckDBProvider reads,
        merging with any existing data (append + dedup).

        Args:
            symbols: List of tickers (e.g. ["GLD", "DBC", "SHV"])
            start_date: Start date
            end_date: End date
            on_progress: Progress callback (symbol, current, total)

        Returns:
            {symbol: record_count}
        """
        import time

        import pyarrow as pa
        import pyarrow.parquet as pq

        try:
            import yfinance as yf
        except ImportError:
            logger.error("yfinance not installed — run: pip install yfinance")
            return {}

        results: dict[str, int] = {}
        rows: list[dict] = []
        total = len(symbols)

        for i, symbol in enumerate(symbols):
            if on_progress:
                on_progress(symbol, i + 1, total)
            if i > 0:
                time.sleep(self._rate_limit)

            try:
                logger.info(f"Downloading stock daily for {symbol}...")
                ticker = yf.Ticker(symbol)
                hist = ticker.history(
                    start=start_date.strftime("%Y-%m-%d"),
                    end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
                    interval="1d",
                )
                if hist.empty:
                    logger.warning(f"No stock daily data for {symbol}")
                    results[symbol] = 0
                    continue

                count = 0
                for timestamp, row in hist.iterrows():
                    rows.append({
                        "symbol": symbol,
                        "date": timestamp.date(),
                        "open": float(row["Open"]),
                        "high": float(row["High"]),
                        "low": float(row["Low"]),
                        "close": float(row["Close"]),
                        "volume": int(row["Volume"]) if row["Volume"] else 0,
                    })
                    count += 1
                results[symbol] = count
                logger.info(f"Downloaded {count} stock daily records for {symbol}")

            except Exception as e:
                logger.error(f"Failed to download stock daily for {symbol}: {e}")
                results[symbol] = 0

        if not rows:
            return results

        # Build PyArrow table
        new_table = pa.Table.from_pydict({
            "symbol": [r["symbol"] for r in rows],
            "date": [r["date"] for r in rows],
            "open": [r["open"] for r in rows],
            "high": [r["high"] for r in rows],
            "low": [r["low"] for r in rows],
            "close": [r["close"] for r in rows],
            "volume": [r["volume"] for r in rows],
        })

        # Merge with existing stock_daily.parquet
        parquet_path = self._data_dir / "stock_daily.parquet"
        if parquet_path.exists():
            existing = pq.read_table(parquet_path)
            # Align columns
            keep_cols = [c for c in existing.column_names if c in new_table.column_names]
            existing = existing.select(keep_cols)
            combined = pa.concat_tables([existing, new_table])
            combined_df = combined.to_pandas()
            combined_df = combined_df.drop_duplicates(
                subset=["symbol", "date"], keep="last"
            )
            combined_df = combined_df.sort_values(["symbol", "date"])
            new_table = pa.Table.from_pandas(combined_df, preserve_index=False)

        pq.write_table(new_table, parquet_path)
        logger.info(f"Saved {len(rows)} stock daily records to {parquet_path}")

        self._update_catalog()
        return results

    def get_record_count(self, indicator: str | None = None) -> int:
        """获取记录数

        Args:
            indicator: 指定指标，None 表示所有数据

        Returns:
            记录数
        """
        parquet_path = self._get_parquet_path()
        if not parquet_path.exists():
            return 0

        try:
            import duckdb
            conn = duckdb.connect(":memory:")

            if indicator:
                result = conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM read_parquet('{parquet_path}')
                    WHERE indicator = ?
                    """,
                    [indicator],
                ).fetchone()
            else:
                result = conn.execute(
                    f"SELECT COUNT(*) FROM read_parquet('{parquet_path}')"
                ).fetchone()

            return result[0] if result else 0

        except Exception as e:
            logger.error(f"Failed to get record count: {e}")
            return 0
