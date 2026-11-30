"""
Danjuan Index Valuation Downloader - 蛋卷基金指数历史估值下载与本地转换工具

从蛋卷基金公开估值接口拉取指数（默认 NDX 纳斯达克100、SP500 标普500）的：
- 历史周频 PE / PB / ROE 序列（近 10 年）
- 当日最新估值快照（PE / PB / ROE / PEG / 股息率）

并生成两张本地 Parquet 表（及便于人工查看的 CSV 副本）：
1. `valuation_danjuan_raw.parquet`: 原始观测点（支持增量追加去重）
2. `valuation_daily.parquet`: 严格无未来函数（Point-in-Time）的日频估值序列，
   包含动态日频 PE_TTM、盈利收益率 (E/P) 以及滚动 3 年 / 5 年历史分位数。
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

logger = logging.getLogger(__name__)

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

# 指数代码 -> 用于周内动态推算 PE 的本地日线价格代理标的（按优先级排列）
INDEX_PRICE_PROXIES: dict[str, tuple[str, ...]] = {
    "NDX": ("QQQ", "^IXIC"),
    "SP500": ("SPY", "^GSPC"),
}


@dataclass
class RawValuationRecord:
    """蛋卷基金单条原始估值观测记录"""

    index_code: str
    date: date
    pe_ttm: float
    pb: float | None = None
    roe: float | None = None
    peg: float | None = None
    dividend_yield: float | None = None
    eva_type: str | None = None
    source_freq: str = "weekly_history"
    fetched_at: str = ""


def ts_ms_to_shanghai_date(ts_ms: int | float) -> date:
    """将蛋卷毫秒时间戳转换为北京时间自然日（与蛋卷前端展示日期严格一致）"""
    return datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=SHANGHAI_TZ).date()


def compute_trailing_percentile(
    values: list[float] | np.ndarray,
    window: int,
    min_periods: int = 126,
) -> list[float | None]:
    """计算严格仅向后看（Point-in-Time）的滚动历史分位数 [0.0, 1.0]。

    对位置 i 的样本值 x_i，仅使用窗口 values[max(0, i - window + 1) : i + 1]
    计算 <= x_i 的比例，绝不引用 i 之后的任何未来数据。
    """
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    out: list[float | None] = [None] * n

    for i in range(n):
        val = arr[i]
        if np.isnan(val):
            continue
        start = max(0, i - window + 1)
        win = arr[start : i + 1]
        valid = win[~np.isnan(win)]
        if len(valid) < min_periods:
            continue
        out[i] = float(np.mean(valid <= val))

    return out


class DanjuanValuationDownloader:
    """蛋卷基金指数估值下载器与本地落盘构建器"""

    BASE_URL = "https://danjuanfunds.com/djapi/index_eva"

    def __init__(
        self,
        data_dir: Path | str = "data/backtest",
        timeout: float = 20.0,
        rate_limit_sec: float = 0.4,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._timeout = timeout
        self._rate_limit_sec = rate_limit_sec

    @property
    def raw_parquet_path(self) -> Path:
        return self._data_dir / "valuation_danjuan_raw.parquet"

    @property
    def raw_csv_path(self) -> Path:
        return self._data_dir / "valuation_danjuan_raw.csv"

    @property
    def daily_parquet_path(self) -> Path:
        return self._data_dir / "valuation_daily.parquet"

    def _fetch_json(self, url: str, index_code: str) -> dict[str, Any]:
        """请求蛋卷 JSON 接口（若环境变量代理不可达则自动回退直连）"""
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://danjuanfunds.com/dj-valuation-table-detail/{index_code}",
        }
        req = urllib.request.Request(url, headers=headers)

        # 先尝试直连（蛋卷为国内域名，直连最稳），若失败再尝试系统默认 opener（含代理）
        openers = [
            urllib.request.build_opener(urllib.request.ProxyHandler({})),
            urllib.request.build_opener(),
        ]
        last_err: Exception | None = None
        for opener in openers:
            try:
                with opener.open(req, timeout=self._timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if payload.get("result_code") not in (0, None):
                        raise RuntimeError(f"Danjuan API error for {url}: {payload}")
                    return payload
            except Exception as exc:
                last_err = exc
                continue
        raise RuntimeError(f"Failed to fetch {url}: {last_err}") from last_err

    @staticmethod
    def _extract_series(
        payload: dict[str, Any],
        preferred_key: str,
        value_field: str,
    ) -> dict[date, float]:
        """从蛋卷响应中提取 {date: metric_value} 字典"""
        data = payload.get("data") or {}
        items = data.get(preferred_key)
        if not isinstance(items, list):
            # 兜底查找包含目标字段的列表
            items = []
            for v in data.values():
                if isinstance(v, list) and v and isinstance(v[0], dict) and value_field in v[0]:
                    items = v
                    break

        out: dict[date, float] = {}
        for item in items:
            ts = item.get("ts")
            val = item.get(value_field)
            if ts is None or val is None:
                continue
            try:
                fval = float(val)
                if fval > 0 or value_field == "roe":
                    out[ts_ms_to_shanghai_date(ts)] = fval
            except (TypeError, ValueError):
                continue
        return out

    def fetch_index_records(self, index_code: str = "NDX") -> list[RawValuationRecord]:
        """拉取单个指数的 10 年历史 PE/PB/ROE 及最新快照"""
        fetched_at = datetime.now(timezone.utc).isoformat()

        pe_payload = self._fetch_json(
            f"{self.BASE_URL}/pe_history/{index_code}?day=all", index_code
        )
        time.sleep(self._rate_limit_sec)

        pb_map: dict[date, float] = {}
        try:
            pb_payload = self._fetch_json(
                f"{self.BASE_URL}/pb_history/{index_code}?day=all", index_code
            )
            pb_map = self._extract_series(pb_payload, "index_eva_pb_growths", "pb")
            time.sleep(self._rate_limit_sec)
        except Exception as exc:
            logger.warning(f"[{index_code}] Optional PB history skipped: {exc}")

        roe_map: dict[date, float] = {}
        try:
            roe_payload = self._fetch_json(
                f"{self.BASE_URL}/roe_history/{index_code}?day=all", index_code
            )
            roe_map = self._extract_series(roe_payload, "index_eva_roe_growths", "roe")
            time.sleep(self._rate_limit_sec)
        except Exception as exc:
            logger.warning(f"[{index_code}] Optional ROE history skipped: {exc}")

        detail_data: dict[str, Any] = {}
        try:
            detail_payload = self._fetch_json(
                f"{self.BASE_URL}/detail/{index_code}", index_code
            )
            detail_data = detail_payload.get("data") or {}
        except Exception as exc:
            logger.warning(f"[{index_code}] Optional detail snapshot skipped: {exc}")

        pe_map = self._extract_series(pe_payload, "index_eva_pe_growths", "pe")
        if not pe_map:
            raise RuntimeError(f"No PE history records returned for {index_code}")

        records_by_date: dict[date, RawValuationRecord] = {}
        for dt in sorted(pe_map.keys()):
            records_by_date[dt] = RawValuationRecord(
                index_code=index_code,
                date=dt,
                pe_ttm=pe_map[dt],
                pb=pb_map.get(dt),
                roe=roe_map.get(dt),
                source_freq="weekly_history",
                fetched_at=fetched_at,
            )

        # 合并当日最新快照（补充最新日频点及 PEG / 股息率）
        if detail_data.get("ts") and detail_data.get("pe"):
            snap_dt = ts_ms_to_shanghai_date(detail_data["ts"])
            snap_pe = float(detail_data["pe"])
            existing = records_by_date.get(snap_dt)
            records_by_date[snap_dt] = RawValuationRecord(
                index_code=index_code,
                date=snap_dt,
                pe_ttm=snap_pe,
                pb=float(detail_data["pb"]) if detail_data.get("pb") is not None else (existing.pb if existing else None),
                roe=float(detail_data["roe"]) if detail_data.get("roe") is not None else (existing.roe if existing else None),
                peg=float(detail_data["peg"]) if detail_data.get("peg") is not None else None,
                dividend_yield=float(detail_data["yeild"]) if detail_data.get("yeild") is not None else None,
                eva_type=str(detail_data["eva_type"]) if detail_data.get("eva_type") is not None else None,
                source_freq="daily_snapshot" if existing is None else existing.source_freq,
                fetched_at=fetched_at,
            )

        return [records_by_date[d] for d in sorted(records_by_date.keys())]

    def save_raw_records(self, records: list[RawValuationRecord]) -> pd.DataFrame:
        """增量合并去重并保存原始估值表（Parquet + CSV）"""
        if not records:
            raise ValueError("records must not be empty")

        new_df = pd.DataFrame([
            {
                "index_code": r.index_code,
                "date": r.date,
                "pe_ttm": float(r.pe_ttm),
                "pb": float(r.pb) if r.pb is not None else np.nan,
                "roe": float(r.roe) if r.roe is not None else np.nan,
                "peg": float(r.peg) if r.peg is not None else np.nan,
                "dividend_yield": float(r.dividend_yield) if r.dividend_yield is not None else np.nan,
                "eva_type": r.eva_type,
                "source_freq": r.source_freq,
                "fetched_at": r.fetched_at,
            }
            for r in records
        ])
        new_df["date"] = pd.to_datetime(new_df["date"]).dt.date

        if self.raw_parquet_path.exists():
            old_df = pq.read_table(self.raw_parquet_path).to_pandas()
            old_df["date"] = pd.to_datetime(old_df["date"]).dt.date
            combined = pd.concat([old_df, new_df], ignore_index=True)
            # 若同一天既有旧记录又有新快照，用非空字段回填并保留最新记录
            combined = (
                combined.sort_values(["index_code", "date", "fetched_at"])
                .groupby(["index_code", "date"], as_index=False)
                .last()
            )
        else:
            combined = new_df

        combined = combined.sort_values(["index_code", "date"]).reset_index(drop=True)

        schema = pa.schema([
            ("index_code", pa.string()),
            ("date", pa.date32()),
            ("pe_ttm", pa.float64()),
            ("pb", pa.float64()),
            ("roe", pa.float64()),
            ("peg", pa.float64()),
            ("dividend_yield", pa.float64()),
            ("eva_type", pa.string()),
            ("source_freq", pa.string()),
            ("fetched_at", pa.string()),
        ])
        table = pa.Table.from_pandas(combined, schema=schema, preserve_index=False)
        pq.write_table(table, self.raw_parquet_path)
        combined.to_csv(self.raw_csv_path, index=False)
        return combined

    def _load_price_series(self, index_code: str) -> dict[date, float]:
        """从本地 stock_daily.parquet 或 macro_daily.parquet 读取指数/ETF 日收盘价"""
        proxies = INDEX_PRICE_PROXIES.get(index_code, ())
        stock_path = self._data_dir / "stock_daily.parquet"
        if stock_path.exists():
            sdf = pq.read_table(stock_path, columns=["symbol", "date", "close"]).to_pandas()
            sdf["date"] = pd.to_datetime(sdf["date"]).dt.date
            for sym in proxies:
                sub = sdf[sdf["symbol"] == sym]
                if not sub.empty:
                    return dict(zip(sub["date"], sub["close"].astype(float)))

        macro_path = self._data_dir / "macro_daily.parquet"
        if macro_path.exists():
            mdf = pq.read_table(macro_path, columns=["indicator", "date", "close"]).to_pandas()
            mdf["date"] = pd.to_datetime(mdf["date"]).dt.date
            for sym in proxies:
                sub = mdf[mdf["indicator"] == sym]
                if not sub.empty:
                    return dict(zip(sub["date"], sub["close"].astype(float)))

        return {}

    def _load_macro_close_series(self, indicator: str) -> dict[date, float]:
        """从本地 macro_daily.parquet 读取指定宏观指标日收盘值"""
        macro_path = self._data_dir / "macro_daily.parquet"
        if not macro_path.exists():
            return {}
        mdf = pq.read_table(macro_path, columns=["indicator", "date", "close"]).to_pandas()
        mdf["date"] = pd.to_datetime(mdf["date"]).dt.date
        sub = mdf[mdf["indicator"] == indicator]
        if sub.empty:
            return {}
        return dict(zip(sub["date"], sub["close"].astype(float)))

    def build_point_in_time_daily(self, raw_df: pd.DataFrame | None = None) -> pd.DataFrame:
        """基于原始周频+快照数据构建严格无未来函数的日频估值表 `valuation_daily.parquet`。

        规则：
        - 在任意日期 t，仅引用观测日期 d_0 <= t 的最近一条原始估值记录；
        - 若存在本地指数/ETF 收盘价（如 QQQ 对应 NDX），用 P(t) / P(d_ref) 动态缩放周内 PE/PB
          （反映股价每日波动而已披露 TTM 盈利在周内保持不变），绝不使用未来观测点做线性插值；
        - 若本地存在 `^TNX` / `DFII10`，严格取 <= t 的最新利率计算名义/实际股权风险溢价
          `erp = earnings_yield - tnx_yield` 与 `erp_real = earnings_yield - dfii10_yield`；
        - 滚动 3 年 (756 日) / 5 年 (1260 日) PE 与 ERP 分位数严格仅用 <= t 的历史样本计算。
        """
        if raw_df is None:
            if not self.raw_parquet_path.exists():
                raise FileNotFoundError(f"Raw valuation file not found: {self.raw_parquet_path}")
            raw_df = pq.read_table(self.raw_parquet_path).to_pandas()

        raw_df = raw_df.copy()
        raw_df["date"] = pd.to_datetime(raw_df["date"]).dt.date

        tnx_map = self._load_macro_close_series("^TNX")
        dfii10_map = self._load_macro_close_series("DFII10")
        sorted_tnx_dates = sorted(tnx_map.keys())
        sorted_dfii10_dates = sorted(dfii10_map.keys())

        def _latest_le(series_map: dict[date, float], sorted_dates: list[date], target_dt: date) -> float | None:
            if not sorted_dates:
                return None
            if target_dt in series_map:
                return series_map[target_dt]
            # 二分查找 <= target_dt 最近一天，绝不引用未来日期
            import bisect
            idx = bisect.bisect_right(sorted_dates, target_dt) - 1
            return series_map[sorted_dates[idx]] if idx >= 0 else None

        daily_frames: list[pd.DataFrame] = []

        for index_code, group in raw_df.groupby("index_code"):
            group = group.sort_values("date").reset_index(drop=True)
            first_obs_date: date = group["date"].iloc[0]

            price_map = self._load_price_series(str(index_code))
            sorted_price_dates = sorted(price_map.keys())

            all_dates = sorted(
                set(group["date"].tolist())
                | {d for d in sorted_price_dates if d >= first_obs_date}
            )

            obs_records = group.to_dict("records")
            obs_idx = 0
            n_obs = len(obs_records)

            rows: list[dict[str, Any]] = []
            for dt in all_dates:
                while obs_idx + 1 < n_obs and obs_records[obs_idx + 1]["date"] <= dt:
                    obs_idx += 1

                anchor = obs_records[obs_idx]
                anchor_dt: date = anchor["date"]
                is_observed = dt == anchor_dt

                base_pe = float(anchor["pe_ttm"])
                base_pb = float(anchor["pb"]) if pd.notna(anchor["pb"]) else np.nan
                roe = float(anchor["roe"]) if pd.notna(anchor["roe"]) else np.nan

                if is_observed:
                    pe_ttm = base_pe
                    pb = base_pb
                else:
                    ref_p = _latest_le(price_map, sorted_price_dates, anchor_dt)
                    cur_p = _latest_le(price_map, sorted_price_dates, dt)
                    if ref_p and cur_p and ref_p > 0:
                        scale = cur_p / ref_p
                        pe_ttm = base_pe * scale
                        pb = base_pb * scale if not np.isnan(base_pb) else np.nan
                    else:
                        pe_ttm = base_pe
                        pb = base_pb

                earnings_yield = (1.0 / pe_ttm) if pe_ttm > 0 else np.nan
                tnx_raw = _latest_le(tnx_map, sorted_tnx_dates, dt)
                dfii10_raw = _latest_le(dfii10_map, sorted_dfii10_dates, dt)
                tnx_yield = (tnx_raw / 100.0) if tnx_raw is not None else np.nan
                dfii10_yield = (dfii10_raw / 100.0) if dfii10_raw is not None else np.nan
                erp = (earnings_yield - tnx_yield) if (not np.isnan(earnings_yield) and not np.isnan(tnx_yield)) else np.nan
                erp_real = (earnings_yield - dfii10_yield) if (not np.isnan(earnings_yield) and not np.isnan(dfii10_yield)) else np.nan

                rows.append({
                    "index_code": str(index_code),
                    "date": dt,
                    "pe_ttm": pe_ttm,
                    "earnings_yield": earnings_yield,
                    "pb": pb,
                    "roe": roe,
                    "tnx_yield": tnx_yield,
                    "dfii10_yield": dfii10_yield,
                    "erp": erp,
                    "erp_real": erp_real,
                    "anchor_obs_date": anchor_dt,
                    "is_observed": is_observed,
                })

            idx_df = pd.DataFrame(rows)
            idx_df["pe_pct_3y"] = compute_trailing_percentile(
                idx_df["pe_ttm"].to_numpy(), window=756, min_periods=50
            )
            idx_df["pe_pct_5y"] = compute_trailing_percentile(
                idx_df["pe_ttm"].to_numpy(), window=1260, min_periods=100
            )
            idx_df["erp_pct_3y"] = compute_trailing_percentile(
                idx_df["erp"].to_numpy(), window=756, min_periods=50
            )
            idx_df["erp_pct_5y"] = compute_trailing_percentile(
                idx_df["erp"].to_numpy(), window=1260, min_periods=100
            )
            daily_frames.append(idx_df)

        result_df = pd.concat(daily_frames, ignore_index=True).sort_values(
            ["index_code", "date"]
        ).reset_index(drop=True)

        schema = pa.schema([
            ("index_code", pa.string()),
            ("date", pa.date32()),
            ("pe_ttm", pa.float64()),
            ("earnings_yield", pa.float64()),
            ("pb", pa.float64()),
            ("roe", pa.float64()),
            ("tnx_yield", pa.float64()),
            ("dfii10_yield", pa.float64()),
            ("erp", pa.float64()),
            ("erp_real", pa.float64()),
            ("anchor_obs_date", pa.date32()),
            ("is_observed", pa.bool_()),
            ("pe_pct_3y", pa.float64()),
            ("pe_pct_5y", pa.float64()),
            ("erp_pct_3y", pa.float64()),
            ("erp_pct_5y", pa.float64()),
        ])
        table = pa.Table.from_pandas(result_df, schema=schema, preserve_index=False)
        pq.write_table(table, self.daily_parquet_path)
        return result_df

    def download_and_build(
        self, index_codes: list[str] | tuple[str, ...] = ("NDX", "SP500")
    ) -> dict[str, dict[str, Any]]:
        """一键拉取指定指数估值数据并生成原始表与日频无未来函数表"""
        all_records: list[RawValuationRecord] = []
        summary: dict[str, dict[str, Any]] = {}

        for code in index_codes:
            try:
                recs = self.fetch_index_records(code)
                all_records.extend(recs)
                summary[code] = {
                    "raw_fetched": len(recs),
                    "start_date": recs[0].date.isoformat(),
                    "end_date": recs[-1].date.isoformat(),
                    "latest_pe": recs[-1].pe_ttm,
                }
            except Exception as exc:
                if code == "NDX":
                    raise
                logger.warning(f"Skipping optional index {code}: {exc}")

        raw_df = self.save_raw_records(all_records)
        daily_df = self.build_point_in_time_daily(raw_df)

        for code in summary:
            sub_daily = daily_df[daily_df["index_code"] == code]
            if not sub_daily.empty:
                summary[code]["daily_rows"] = int(len(sub_daily))
                summary[code]["latest_pe_pct_5y"] = (
                    round(float(sub_daily["pe_pct_5y"].iloc[-1]), 4)
                    if pd.notna(sub_daily["pe_pct_5y"].iloc[-1])
                    else None
                )

        return summary
