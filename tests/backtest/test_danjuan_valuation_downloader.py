"""Unit tests for DanjuanValuationDownloader (timezone alignment & zero look-ahead guarantees)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from src.backtest.data.danjuan_valuation_downloader import (
    DanjuanValuationDownloader,
    RawValuationRecord,
    compute_trailing_percentile,
    ts_ms_to_shanghai_date,
)


def test_ts_ms_to_shanghai_date_matches_danjuan_calendar():
    # 1480262400000 -> 2016-11-28 00:00:00+08:00
    assert ts_ms_to_shanghai_date(1480262400000) == date(2016, 11, 28)
    # 1795622400000 -> 2026-11-26 00:00:00+08:00
    assert ts_ms_to_shanghai_date(1795622400000) == date(2026, 11, 26)


def test_trailing_percentile_has_zero_future_leakage():
    base_series = [float(20 + (i % 10)) for i in range(150)]
    # Append extreme future bubble values after index 120
    future_shock_series = base_series[:120] + [999.0] * 30

    pct_base = compute_trailing_percentile(base_series, window=100, min_periods=50)
    pct_shock = compute_trailing_percentile(future_shock_series, window=100, min_periods=50)

    # Every historical point prior to index 120 MUST be strictly identical
    assert pct_base[:120] == pct_shock[:120]


def test_point_in_time_daily_never_uses_future_observations(tmp_path: Path):
    # Prepare synthetic QQQ daily prices across two weeks
    start = date(2024, 1, 2)
    stock_rows = [
        {"symbol": "QQQ", "date": start + timedelta(days=i), "close": 400.0 + i * 4.0}
        for i in range(10)
    ]
    pq.write_table(pa.Table.from_pylist(stock_rows), tmp_path / "stock_daily.parquet")

    downloader = DanjuanValuationDownloader(data_dir=tmp_path)

    week1 = RawValuationRecord(
        index_code="NDX", date=date(2024, 1, 2), pe_ttm=25.0, pb=6.0, roe=0.24
    )
    # Run 1: only week 1 exists
    raw_1 = downloader.save_raw_records([week1])
    daily_1 = downloader.build_point_in_time_daily(raw_1)

    # Run 2: week 2 jumps sharply to PE=40.0 on 2024-01-09
    week2 = RawValuationRecord(
        index_code="NDX", date=date(2024, 1, 9), pe_ttm=40.0, pb=8.0, roe=0.25
    )
    raw_2 = downloader.save_raw_records([week2])
    daily_2 = downloader.build_point_in_time_daily(raw_2)

    # All days strictly before 2024-01-09 MUST remain identical (no backward interpolation!)
    before_w2_1 = daily_1[daily_1["date"] < date(2024, 1, 9)].reset_index(drop=True)
    before_w2_2 = daily_2[daily_2["date"] < date(2024, 1, 9)].reset_index(drop=True)
    assert before_w2_1["pe_ttm"].tolist() == before_w2_2["pe_ttm"].tolist()
    assert (before_w2_2["anchor_obs_date"] == date(2024, 1, 2)).all()

    # On 2024-01-04 (price 408 vs 400 on 2024-01-02), dynamic PE = 25.0 * (408 / 400) = 25.5
    jan4_pe = float(daily_2.loc[daily_2["date"] == date(2024, 1, 4), "pe_ttm"].iloc[0])
    assert abs(jan4_pe - 25.5) < 1e-9
