"""
helpers.py — Funciones auxiliares reutilizables entre estrategias.
"""

import re
from datetime import datetime
from typing import Union

from pyeventbt.strategy.core.strategy_timeframes import StrategyTimeframes


def clean_symbol(s: str) -> str:
    """Elimina el sufijo '+' de los símbolos MT5 swap-free."""
    return s.rstrip("+")


def fmt_time(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M:%S")


def log_prefix(session: str, ts: datetime, symbol: str) -> str:
    return f"[{session}] [{fmt_time(ts)}] [{symbol}]:"


def timeframe_to_minutes(tf: Union[StrategyTimeframes, str]) -> int:
    """
    Convierte un timeframe a minutos usando to_timedelta() del framework.
    Soporta S1 (1s) gracias al patch de patches.py.
    """
    s = tf.value if hasattr(tf, "value") else str(tf)
    m = re.match(r"(\d+)\s*(min|hour|day|week|s)", s)
    if not m:
        return 5
    val, unit = int(m.group(1)), m.group(2)
    if unit == "s":
        return max(1, val // 60)  # 1s → 0 min, floor to 1
    if unit == "hour":
        return val * 60
    if unit == "day":
        return val * 1440
    if unit == "week":
        return val * 10080
    return val
