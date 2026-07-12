"""
data_downloader.py — Intelligent incremental data downloader with multi-resolution support
========================================================================================

Downloads tick data from Dukascopy, resamples to OHLC at configurable timeframes,
and stores incrementally. Supports smart updates: only downloads missing date ranges.

Storage layout:

    historical_data/
    ├── XAUUSD_1s.csv
    ├── XAUUSD_1m.csv
    ├── NAS100_1s.csv
    └── ...

All timestamps are stored in UTC.
"""

import os
import argparse
import math
from datetime import datetime, timezone, timedelta
from typing import Optional

import polars as pl
import dukascopy_python as duka
from dukascopy_python.instruments import (
    INSTRUMENT_FX_MAJORS_EUR_USD,
    INSTRUMENT_FX_MAJORS_GBP_USD,
    INSTRUMENT_FX_MAJORS_USD_JPY,
    INSTRUMENT_FX_MAJORS_USD_CHF,
    INSTRUMENT_FX_MAJORS_USD_CAD,
    INSTRUMENT_FX_MAJORS_AUD_USD,
    INSTRUMENT_FX_MAJORS_NZD_USD,
    INSTRUMENT_FX_CROSSES_AUD_CAD,
    INSTRUMENT_FX_CROSSES_AUD_CHF,
    INSTRUMENT_FX_CROSSES_AUD_JPY,
    INSTRUMENT_FX_CROSSES_CAD_CHF,
    INSTRUMENT_FX_CROSSES_CAD_JPY,
    INSTRUMENT_FX_CROSSES_CHF_JPY,
    INSTRUMENT_FX_CROSSES_EUR_AUD,
    INSTRUMENT_FX_CROSSES_EUR_CAD,
    INSTRUMENT_FX_CROSSES_EUR_CHF,
    INSTRUMENT_FX_CROSSES_EUR_GBP,
    INSTRUMENT_FX_CROSSES_EUR_JPY,
    INSTRUMENT_FX_CROSSES_EUR_NZD,
    INSTRUMENT_FX_CROSSES_GBP_AUD,
    INSTRUMENT_FX_CROSSES_GBP_CAD,
    INSTRUMENT_FX_CROSSES_GBP_CHF,
    INSTRUMENT_FX_CROSSES_GBP_JPY,
    INSTRUMENT_FX_CROSSES_GBP_NZD,
    INSTRUMENT_FX_CROSSES_NZD_CAD,
    INSTRUMENT_FX_CROSSES_NZD_CHF,
    INSTRUMENT_FX_CROSSES_NZD_JPY,
    INSTRUMENT_FX_CROSSES_EUR_NOK,
    INSTRUMENT_FX_CROSSES_EUR_SEK,
    INSTRUMENT_FX_CROSSES_EUR_TRY,
    INSTRUMENT_FX_CROSSES_EUR_ZAR,
    INSTRUMENT_FX_CROSSES_USD_CNH,
    INSTRUMENT_FX_CROSSES_USD_HKD,
    INSTRUMENT_FX_CROSSES_USD_MXN,
    INSTRUMENT_FX_CROSSES_USD_NOK,
    INSTRUMENT_FX_CROSSES_USD_PLN,
    INSTRUMENT_FX_CROSSES_USD_SEK,
    INSTRUMENT_FX_CROSSES_USD_SGD,
    INSTRUMENT_FX_CROSSES_USD_TRY,
    INSTRUMENT_FX_CROSSES_USD_ZAR,
    INSTRUMENT_FX_CROSSES_USD_ILS,
    INSTRUMENT_FX_CROSSES_EUR_HUF,
    INSTRUMENT_FX_CROSSES_EUR_PLN,
    INSTRUMENT_FX_CROSSES_USD_CZK,
    INSTRUMENT_FX_CROSSES_USD_HUF,
    INSTRUMENT_FX_METALS_XAU_USD,
    INSTRUMENT_FX_METALS_XAG_USD,
    INSTRUMENT_CMD_METALS_XPD_CMD_USD,
    INSTRUMENT_CMD_METALS_XPT_CMD_USD,
    INSTRUMENT_CMD_ENERGY_E_LIGHT,
    INSTRUMENT_CMD_ENERGY_E_BRENT,
    INSTRUMENT_CMD_ENERGY_GAS_CMD_USD,
    INSTRUMENT_CMD_AGRICULTURAL_SUGAR_CMD_USD,
    INSTRUMENT_CMD_AGRICULTURAL_COFFEE_CMD_USX,
    INSTRUMENT_CMD_AGRICULTURAL_SOYBEAN_CMD_USX,
    INSTRUMENT_CMD_METALS_COPPER_CMD_USD,
    INSTRUMENT_IDX_AMERICA_E_SANDP_500,
    INSTRUMENT_IDX_AMERICA_E_NQ_100,
    INSTRUMENT_IDX_AMERICA_E_D_J_IND,
    INSTRUMENT_IDX_AMERICA_RUSSELL_IDX_USD,
    INSTRUMENT_IDX_AMERICA_VOL_IDX_USD,
    INSTRUMENT_IDX_EUROPE_E_DJE50XX,
    INSTRUMENT_IDX_EUROPE_E_DAAX,
    INSTRUMENT_IDX_EUROPE_E_CAAC_40,
    INSTRUMENT_IDX_EUROPE_E_FUTSEE_100,
    INSTRUMENT_IDX_EUROPE_E_SWMI,
    INSTRUMENT_IDX_ASIA_E_N225JAP,
    INSTRUMENT_IDX_ASIA_E_H_KONG,
    INSTRUMENT_IDX_ASIA_E_XJO_ASX,
    INSTRUMENT_VCCY_BTC_USD,
    INSTRUMENT_VCCY_ETH_USD,
    INSTRUMENT_VCCY_LTC_USD,
    INSTRUMENT_VCCY_XRP_USD,
    INSTRUMENT_VCCY_ADA_USD,
    INSTRUMENT_VCCY_UNI_USD,
)


# =============================================================================
# Symbol -> Dukascopy instrument mapping
# =============================================================================

SYMBOL_MAP = {
    "EURUSD":  INSTRUMENT_FX_MAJORS_EUR_USD,
    "GBPUSD":  INSTRUMENT_FX_MAJORS_GBP_USD,
    "USDJPY":  INSTRUMENT_FX_MAJORS_USD_JPY,
    "USDCHF":  INSTRUMENT_FX_MAJORS_USD_CHF,
    "USDCAD":  INSTRUMENT_FX_MAJORS_USD_CAD,
    "AUDUSD":  INSTRUMENT_FX_MAJORS_AUD_USD,
    "NZDUSD":  INSTRUMENT_FX_MAJORS_NZD_USD,
    "AUDCAD":  INSTRUMENT_FX_CROSSES_AUD_CAD,
    "AUDCHF":  INSTRUMENT_FX_CROSSES_AUD_CHF,
    "AUDJPY":  INSTRUMENT_FX_CROSSES_AUD_JPY,
    "CADCHF":  INSTRUMENT_FX_CROSSES_CAD_CHF,
    "CADJPY":  INSTRUMENT_FX_CROSSES_CAD_JPY,
    "CHFJPY":  INSTRUMENT_FX_CROSSES_CHF_JPY,
    "EURAUD":  INSTRUMENT_FX_CROSSES_EUR_AUD,
    "EURCAD":  INSTRUMENT_FX_CROSSES_EUR_CAD,
    "EURCHF":  INSTRUMENT_FX_CROSSES_EUR_CHF,
    "EURGBP":  INSTRUMENT_FX_CROSSES_EUR_GBP,
    "EURJPY":  INSTRUMENT_FX_CROSSES_EUR_JPY,
    "EURNZD":  INSTRUMENT_FX_CROSSES_EUR_NZD,
    "EURHUF":  INSTRUMENT_FX_CROSSES_EUR_HUF,
    "EURPLN":  INSTRUMENT_FX_CROSSES_EUR_PLN,
    "EURNOK":  INSTRUMENT_FX_CROSSES_EUR_NOK,
    "EURSEK":  INSTRUMENT_FX_CROSSES_EUR_SEK,
    "EURTRY":  INSTRUMENT_FX_CROSSES_EUR_TRY,
    "EURZAR":  INSTRUMENT_FX_CROSSES_EUR_ZAR,
    "GBPAUD":  INSTRUMENT_FX_CROSSES_GBP_AUD,
    "GBPCAD":  INSTRUMENT_FX_CROSSES_GBP_CAD,
    "GBPCHF":  INSTRUMENT_FX_CROSSES_GBP_CHF,
    "GBPJPY":  INSTRUMENT_FX_CROSSES_GBP_JPY,
    "GBPNZD":  INSTRUMENT_FX_CROSSES_GBP_NZD,
    "NZDCAD":  INSTRUMENT_FX_CROSSES_NZD_CAD,
    "NZDCHF":  INSTRUMENT_FX_CROSSES_NZD_CHF,
    "NZDJPY":  INSTRUMENT_FX_CROSSES_NZD_JPY,
    "USDCNH":  INSTRUMENT_FX_CROSSES_USD_CNH,
    "USDHKD":  INSTRUMENT_FX_CROSSES_USD_HKD,
    "USDMXN":  INSTRUMENT_FX_CROSSES_USD_MXN,
    "USDNOK":  INSTRUMENT_FX_CROSSES_USD_NOK,
    "USDPLN":  INSTRUMENT_FX_CROSSES_USD_PLN,
    "USDSEK":  INSTRUMENT_FX_CROSSES_USD_SEK,
    "USDSGD":  INSTRUMENT_FX_CROSSES_USD_SGD,
    "USDTRY":  INSTRUMENT_FX_CROSSES_USD_TRY,
    "USDZAR":  INSTRUMENT_FX_CROSSES_USD_ZAR,
    "USDILS":  INSTRUMENT_FX_CROSSES_USD_ILS,
    "USDCZK":  INSTRUMENT_FX_CROSSES_USD_CZK,
    "USDHUF":  INSTRUMENT_FX_CROSSES_USD_HUF,
    "XAUUSD":  INSTRUMENT_FX_METALS_XAU_USD,
    "XAGUSD":  INSTRUMENT_FX_METALS_XAG_USD,
    "XPDUSD":  INSTRUMENT_CMD_METALS_XPD_CMD_USD,
    "XPTUSD":  INSTRUMENT_CMD_METALS_XPT_CMD_USD,
    "USOIL":   INSTRUMENT_CMD_ENERGY_E_LIGHT,
    "XTIUSD":  INSTRUMENT_CMD_ENERGY_E_LIGHT,
    "UKOIL":   INSTRUMENT_CMD_ENERGY_E_BRENT,
    "XBRUSD":  INSTRUMENT_CMD_ENERGY_E_BRENT,
    "NATGAS":  INSTRUMENT_CMD_ENERGY_GAS_CMD_USD,
    "SUGAR":   INSTRUMENT_CMD_AGRICULTURAL_SUGAR_CMD_USD,
    "COFFEE":  INSTRUMENT_CMD_AGRICULTURAL_COFFEE_CMD_USX,
    "SOYBEAN": INSTRUMENT_CMD_AGRICULTURAL_SOYBEAN_CMD_USX,
    "COPPER":  INSTRUMENT_CMD_METALS_COPPER_CMD_USD,
    "SP500":   INSTRUMENT_IDX_AMERICA_E_SANDP_500,
    "NAS100":  INSTRUMENT_IDX_AMERICA_E_NQ_100,
    "US100":   INSTRUMENT_IDX_AMERICA_E_NQ_100,
    "US30":    INSTRUMENT_IDX_AMERICA_E_D_J_IND,
    "RUSSELL": INSTRUMENT_IDX_AMERICA_RUSSELL_IDX_USD,
    "VIX":     INSTRUMENT_IDX_AMERICA_VOL_IDX_USD,
    "EU50":    INSTRUMENT_IDX_EUROPE_E_DJE50XX,
    "DAX40":   INSTRUMENT_IDX_EUROPE_E_DAAX,
    "FRA40":   INSTRUMENT_IDX_EUROPE_E_CAAC_40,
    "UK100":   INSTRUMENT_IDX_EUROPE_E_FUTSEE_100,
    "SWI20":   INSTRUMENT_IDX_EUROPE_E_SWMI,
    "JP225":   INSTRUMENT_IDX_ASIA_E_N225JAP,
    "HK50":    INSTRUMENT_IDX_ASIA_E_H_KONG,
    "AUS200":  INSTRUMENT_IDX_ASIA_E_XJO_ASX,
    "BTCUSD":  INSTRUMENT_VCCY_BTC_USD,
    "ETHUSD":  INSTRUMENT_VCCY_ETH_USD,
    "LTCUSD":  INSTRUMENT_VCCY_LTC_USD,
    "XRPUSD":  INSTRUMENT_VCCY_XRP_USD,
    "ADAUSD":  INSTRUMENT_VCCY_ADA_USD,
    "UNIUSD":  INSTRUMENT_VCCY_UNI_USD,
}


def _normalize_symbol(symbol: str) -> str:
    """Strip broker suffixes (+, ., m, .crp) to find the canonical name."""
    for suffix in ["+", ".", "m", ".crp"]:
        if symbol.endswith(suffix):
            return symbol[: -len(suffix)]
    return symbol


def get_dukascopy_instrument(symbol: str):
    """Resolve a symbol string to a Dukascopy instrument constant."""
    clean = _normalize_symbol(symbol)
    instr = SYMBOL_MAP.get(clean)
    if instr is not None:
        return instr
    for key, val in SYMBOL_MAP.items():
        if clean.startswith(key) or key.startswith(clean):
            return val
    raise ValueError(
        f"No Dukascopy mapping for '{symbol}' (clean: '{clean}'). "
        f"Available symbols: {list(SYMBOL_MAP.keys())}"
    )


# =============================================================================
# Timeframe helpers
# =============================================================================

def _parse_timedelta(tf: str) -> timedelta:
    """Convert a timeframe string like '1s', '1m', '5m' to a timedelta."""
    unit = tf[-1]
    qty = int(tf[:-1])
    if unit == "s":
        return timedelta(seconds=qty)
    elif unit == "m":
        return timedelta(minutes=qty)
    elif unit == "h":
        return timedelta(hours=qty)
    elif unit == "d":
        return timedelta(days=qty)
    raise ValueError(f"Unknown timeframe unit '{unit}' in '{tf}'")


def _timeframe_to_seconds(tf: str) -> int:
    """Convert a timeframe string to total seconds."""
    return int(_parse_timedelta(tf).total_seconds())


# =============================================================================
# Core download + resample
# =============================================================================

def _download_and_resample(
    symbol: str,
    start_date: datetime,
    end_date: datetime,
    timeframe: str,
) -> pl.DataFrame:
    """
    Download ticks from Dukascopy and resample to OHLC at the given timeframe.

    Returns
    -------
    DataFrame
        Columns: [timestamp, open, high, low, close, volume]
        Only rows with actual tick activity (volume > 0) are kept.
    """
    clean = _normalize_symbol(symbol)
    instrument = get_dukascopy_instrument(symbol)

    if start_date.tzinfo is None:
        start_date = start_date.replace(tzinfo=timezone.utc)
    if end_date.tzinfo is None:
        end_date = end_date.replace(tzinfo=timezone.utc)

    try:
        df = duka.fetch(
            instrument=instrument,
            interval=duka.INTERVAL_TICK,
            offer_side=duka.OFFER_SIDE_BID,
            start=start_date,
            end=end_date,
            debug=False,
        )
    except Exception as e:
        raise RuntimeError(f"Error downloading {symbol}: {e}") from e

    if df is None or df.empty:
        raise RuntimeError(f"No data received for {symbol}")

    # Convert to Polars and ensure UTC timezone
    ticks = pl.from_pandas(df.reset_index()).with_columns(
        pl.col("timestamp").cast(pl.Datetime),
    )
    if ticks.schema["timestamp"].time_zone is None:
        ticks = ticks.with_columns(pl.col("timestamp").dt.replace_time_zone("UTC"))

    # Volume scaling factor
    _sample_vol = float(ticks.select(pl.col("bidVolume").first()).item() or 0)
    if _sample_vol > 0:
        _digits = max(0, 4 - int(math.log10(_sample_vol)))
        _vol_scale = 10**_digits
    else:
        _vol_scale = 1

    # Resample to OHLC at the requested timeframe
    ohlc = ticks.group_by_dynamic(
        index_column="timestamp",
        every=timeframe,
        closed="left",
        include_boundaries=False,
    ).agg(
        pl.col("bidPrice").first().alias("open"),
        pl.col("bidPrice").max().alias("high"),
        pl.col("bidPrice").min().alias("low"),
        pl.col("bidPrice").last().alias("close"),
        (pl.col("bidVolume").sum() * _vol_scale).cast(pl.Int64).alias("volume"),
        pl.len().alias("tick_count"),
    )

    # Fill gaps with forward-fill
    step_secs = _timeframe_to_seconds(timeframe)
    start_ts = start_date.replace(microsecond=0)
    end_ts = end_date.replace(microsecond=0)
    n_steps = int((end_ts - start_ts).total_seconds() // step_secs)

    full_ts_list = [start_ts + timedelta(seconds=s * step_secs) for s in range(n_steps)]
    full_range = pl.DataFrame({"timestamp": pl.Series("timestamp", full_ts_list).cast(pl.Datetime)})
    if full_range.schema["timestamp"].time_zone is None:
        full_range = full_range.with_columns(pl.col("timestamp").dt.replace_time_zone("UTC"))

    ohlc_full = full_range.join(ohlc, on="timestamp", how="left").sort("timestamp")
    ohlc_full = ohlc_full.with_columns(
        pl.col("volume").fill_null(0),
        pl.col("tick_count").fill_null(0),
    )

    # Drop rows with no trading activity (market closed / no ticks)
    ohlc_full = ohlc_full.filter(
        pl.col("volume") > 0
    )

    result = ohlc_full.select(["timestamp", "open", "high", "low", "close", "volume"])
    return result


# =============================================================================
# CSV I/O helpers (read/write the PyEventBT format)
# =============================================================================

CSV_COLUMNS = ["date_str", "time_str", "open", "high", "low", "close", "volume", "volume_dup", "zero_flag"]


def _write_csv(df: pl.DataFrame, output_path: str):
    """Write a DataFrame to the PyEventBT CSV format (no header).

    Preserves full float precision from Dukascopy — no rounding or truncation.
    Uses Polars' native CSV writer (Rust engine) — no Python loops,
    no string list in Python memory. Memory is O(n) in Arrow, not O(2n).
    """
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    if len(df) == 0:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("")
        return

    out = df.with_columns(
        pl.col("timestamp").dt.strftime("%Y.%m.%d").alias("__date"),
        pl.col("timestamp").dt.strftime("%H:%M:%S").alias("__time"),
        pl.col("volume").fill_null(0).cast(pl.Int64).alias("__vol"),
        pl.col("volume").fill_null(0).cast(pl.Int64).alias("__vol2"),
        pl.lit(0).alias("__zero"),
    ).select(
        "__date", "__time",
        "open", "high", "low", "close",
        "__vol", "__vol2", "__zero",
    )

    out.write_csv(output_path, include_header=False)


def _read_csv(csv_path: str) -> Optional[pl.DataFrame]:
    """
    Read a CSV written by this module back into a DataFrame.

    Returns None if the file does not exist or cannot be parsed.
    """
    if not os.path.exists(csv_path):
        return None
    try:
        df = pl.read_csv(
            csv_path,
            has_header=False,
            new_columns=CSV_COLUMNS,
            schema_overrides={"date_str": pl.Utf8, "time_str": pl.Utf8},
            try_parse_dates=True,
        )
        return (
            df.with_columns(
                (pl.col("date_str") + " " + pl.col("time_str"))
                .str.strptime(pl.Datetime, "%Y.%m.%d %H:%M:%S")
                .alias("timestamp"),
                pl.col("open").cast(pl.Float64),
                pl.col("high").cast(pl.Float64),
                pl.col("low").cast(pl.Float64),
                pl.col("close").cast(pl.Float64),
                pl.col("volume").cast(pl.Int64),
            )
            .with_columns(
                pl.col("timestamp").cast(pl.Datetime),  # robust fallback if already parsed
            )
            .with_columns(pl.col("timestamp").dt.replace_time_zone("UTC"))
            .select(["timestamp", "open", "high", "low", "close", "volume"])
            .sort("timestamp")
        )
    except Exception as e:
        print(f"[DATA] WARNING — Could not read {csv_path}: {e}")
        return None


def _check_local_data(csv_path: str) -> tuple[Optional[datetime], Optional[datetime]]:
    """
    Read min/max timestamps from an existing CSV using Polars Lazy API.

    Returns (min_ts, max_ts) from the actual data, without applying any
    day-boundary validation (markets close at different times).
    """
    if not os.path.exists(csv_path):
        return None, None
    try:
        q = (
            pl.scan_csv(
                csv_path,
                has_header=False,
                new_columns=CSV_COLUMNS,
                schema_overrides={"date_str": pl.Utf8, "time_str": pl.Utf8},
            )
            .with_columns(
                (pl.col("date_str") + " " + pl.col("time_str"))
                .str.strptime(pl.Datetime, "%Y.%m.%d %H:%M:%S")
                .dt.replace_time_zone("UTC")
                .alias("ts"),
            )
            .select([
                pl.col("ts").min().alias("min_ts"),
                pl.col("ts").max().alias("max_ts"),
            ])
        )
        row = q.collect().row(0)
        return row[0], row[1]
    except Exception as e:
        print(f"[DATA] WARNING — Could not read range from {csv_path}: {e}")
        return None, None


# =============================================================================
# Main public functions
# =============================================================================

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_CSV_DIR = os.path.join(_SCRIPT_DIR, "historical_data")


def ensure_backtest_data(
    symbol: str,
    start_date: datetime,
    end_date: datetime,
    csv_dir: str = "",
    force: bool = False,
    timeframe: str = "1s",
) -> str:
    """
    Smart incremental downloader for a single symbol at a given timeframe.

    - Skips if the requested range is already fully covered.
    - Downloads only the missing gaps (past and/or future).
    - Merges, deduplicates (keeping latest on overlap), sorts, and overwrites.
    - No day-boundary validation (markets close at different times).

    Parameters
    ----------
    symbol : str
        Symbol name (e.g. "XAUUSD", "BTCUSD"). Broker suffixes are normalised.
    start_date : datetime
        Start of the desired range (timezone-naive -> treated as UTC).
    end_date : datetime
        End of the desired range (timezone-naive -> treated as UTC).
    csv_dir : str
        Directory for CSV files (default "historical_data").
    force : bool
        If True, re-download the full range even if data is already present.
    timeframe : str
        OHLC resolution, e.g. "1s" or "1m" (default "1s").

    Returns
    -------
    str
        Absolute path to the resulting CSV file.
    """
    if start_date.tzinfo is None:
        start_date = start_date.replace(tzinfo=timezone.utc)
    if end_date.tzinfo is None:
        end_date = end_date.replace(tzinfo=timezone.utc)

    clean = _normalize_symbol(symbol)
    if not csv_dir:
        csv_dir = _DEFAULT_CSV_DIR
    csv_path = os.path.join(csv_dir, f"{clean}_{timeframe}.csv")

    if force:
        print(f"[DATA] {clean} ({timeframe}): Force re-download requested.")
        df = _download_and_resample(symbol, start_date, end_date, timeframe)
        _write_csv(df, csv_path)
        n_rows = len(df)
        size_mb = os.path.getsize(csv_path) / (1024 * 1024)
        print(f"[DATA] {clean} ({timeframe}): Done — {csv_path} ({n_rows:,} rows, {size_mb:.1f} MB)")
        return os.path.abspath(csv_path)

    # ── Smart incremental logic ──────────────────────────────────────────
    existing_min, existing_max = _check_local_data(csv_path)

    # No existing file -> full download
    if existing_min is None or existing_max is None:
        print(f"[DATA] {clean} ({timeframe}): No existing file. Full download from {start_date.date()} to {end_date.date()}...")
        df = _download_and_resample(symbol, start_date, end_date, timeframe)
        _write_csv(df, csv_path)
        n_rows = len(df)
        size_mb = os.path.getsize(csv_path) / (1024 * 1024)
        print(f"[DATA] {clean} ({timeframe}): Done — {csv_path} ({n_rows:,} rows, {size_mb:.1f} MB)")
        return os.path.abspath(csv_path)

    # Check if requested range is already covered
    if start_date >= existing_min and end_date <= existing_max:
        print(f"[DATA] {clean} ({timeframe}): Requested range already exists locally. Skipping download.")
        return os.path.abspath(csv_path)

    # ── Gap calculation (clean list of (start, end) ranges) ──────────────
    gaps: list[tuple[datetime, datetime]] = []

    # Case 1: data missing in the past
    if start_date < existing_min:
        gaps.append((start_date, existing_min))

    # Case 2: data missing in the future / last day incomplete
    if end_date > existing_max:
        gaps.append((existing_max, end_date))

    if not gaps:
        print(f"[DATA] {clean} ({timeframe}): No gaps to fill.")
        return os.path.abspath(csv_path)

    # Download each gap range, collecting DataFrames
    frames: list[pl.DataFrame] = []
    for gs, ge in gaps:
        print(f"[DATA] {clean} ({timeframe}): Downloading {gs.date()} to {ge.date()}...")
        try:
            frames.append(_download_and_resample(symbol, gs, ge, timeframe))
        except RuntimeError as e:
            print(f"[DATA] {clean} ({timeframe}): WARNING — gap download skipped ({e}).")

    if not frames:
        print(f"[DATA] {clean} ({timeframe}): No gaps to fill.")
        return os.path.abspath(csv_path)

    # Load existing data
    existing_df = _read_csv(csv_path)
    if existing_df is None:
        print(f"[DATA] {clean} ({timeframe}): WARNING — could not read existing CSV, re-downloading full range.")
        df = _download_and_resample(symbol, start_date, end_date, timeframe)
        _write_csv(df, csv_path)
        n_rows = len(df)
        size_mb = os.path.getsize(csv_path) / (1024 * 1024)
        print(f"[DATA] {clean} ({timeframe}): Done — {csv_path} ({n_rows:,} rows, {size_mb:.1f} MB)")
        return os.path.abspath(csv_path)

    # Merge: existing + new, deduplicate, sort, and strip any null-timestamp rows
    merged = (
        pl.concat([existing_df] + frames)
        .unique(subset=["timestamp"], keep="last")
        .sort("timestamp")
        .filter(pl.col("timestamp").is_not_null())
    )

    _write_csv(merged, csv_path)

    n_rows = len(merged)
    size_mb = os.path.getsize(csv_path) / (1024 * 1024)
    print(f"[DATA] {clean} ({timeframe}): Update complete. Total rows: {n_rows:,} ({size_mb:.1f} MB)")
    return os.path.abspath(csv_path)


def ensure_backtest_data_for_symbols(
    symbols: list[str],
    start_date: datetime,
    end_date: datetime,
    csv_dir: str = "",
    force: bool = False,
    timeframe: str = "1s",
) -> list[str]:
    """
    Run :func:`ensure_backtest_data` for every symbol in *symbols*.

    See :func:`ensure_backtest_data` for parameter details.
    """
    results = []
    for sym in symbols:
        path = ensure_backtest_data(sym, start_date, end_date, csv_dir, force, timeframe)
        results.append(path)
    return results


# =============================================================================
# CLI entry point
# =============================================================================

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Download OHLC data from Dukascopy with incremental updates."
    )
    parser.add_argument(
        "--symbol",
        type=str,
        required=True,
        help="Symbol to download (e.g. XAUUSD, BTCUSD, SP500)",
    )
    parser.add_argument(
        "--start",
        type=str,
        required=True,
        help="Start date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--end",
        type=str,
        required=True,
        help="End date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--tf",
        type=str,
        default="1s",
        choices=["1s", "1m"],
        help="OHLC timeframe resolution (default: 1s)",
    )
    parser.add_argument(
        "--csv-dir",
        type=str,
        default="",
        help="Directory to store CSV files (default: <script_dir>/historical_data)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-download even if data already exists",
    )

    args = parser.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d")
    end = datetime.strptime(args.end, "%Y-%m-%d").replace(hour=23, minute=59, second=59)

    ensure_backtest_data(
        symbol=args.symbol,
        start_date=start,
        end_date=end,
        csv_dir=args.csv_dir,
        force=args.force,
        timeframe=args.tf,
    )
