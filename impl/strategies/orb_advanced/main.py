"""
main.py — Punto de entrada para la estrategia ORB Advanced.

Permite ejecutar la estrategia en modo BACKTEST o LIVE, aceptando parámetros
de configuración a través de argumentos de línea de comandos (argparse).
Esto facilita la ejecución de múltiples combinaciones desde el runner
sin necesidad de modificar el código fuente con expresiones regulares.

Uso:
  python strategies/orb_advanced/main.py --mode BACKTEST --entry BREAKOUT --sl OPPOSITE_RANGE --tp FIXED --rr 1.5
  python strategies/orb_advanced/main.py --mode LIVE
"""

import sys
import os
import json
import argparse
import logging
from decimal import Decimal
import pandas as pd

# Aseguramos que el import path incluya la raíz del proyecto
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

import MetaTrader5 as mt5

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# /impl/strategies/orb_advanced/ -> subimos 2 niveles hasta /impl/ -> /impl/backtest/historical_data
DATA_DIR = os.path.join(_SCRIPT_DIR, "..", "..", "backtest", "historical_data")
RESULTS_DIR = os.path.join(_SCRIPT_DIR, "..", "..", "backtest", "results")

from pyeventbt import (
    Strategy,
    Modules,
    RiskPctSizingConfig,
    MinSizingConfig,
    Mt5PlatformConfig,
)
from pyeventbt.hooks.hook_service import Hooks
from pyeventbt.strategy.core.account_currencies import AccountCurrencies
from pyeventbt.utils.utils import TerminalColors

# Imports del package orb_advanced
from impl.strategies.orb_advanced import config
from impl.strategies.orb_advanced.patches import (
    apply_s1_patch,
    apply_filename_patch,
    apply_symbol_info_patch,
    apply_commission_patch,
    apply_live_patches,
    apply_close_partial_patch,
)
from impl.strategies._shared.risk_manager import RiskManager
from impl.strategies.orb_advanced.sl_calculators import SL_OppositeRange, SL_CandleATR
from impl.strategies.orb_advanced.tp_calculators import TP_Fixed, TP_Trailing, TP_Asymmetric
from impl.strategies.orb_advanced.entry_calculators import Entry_Breakout, Entry_RetestORB, Entry_Breakout_Confirmed, Entry_FVG_Retest, Entry_VolumeRetest
from impl.strategies.orb_advanced.state_manager import ORBStateManager
from impl.strategies.orb_advanced.strategy import ORBAdvancedStrategy
from impl.strategies.orb_advanced.hooks import make_on_fill_hook, make_on_end_hook


def setup_logger(verbose: bool):
    """Configura el logger de pyeventbt con el formateador de color customizado."""
    class ResultColorFormatter(logging.Formatter):
        def format(self, record):
            msg = record.getMessage()
            if "TP reached:" in msg:
                msg = f"{TerminalColors.OKGREEN}{msg}{TerminalColors.ENDC}"
            elif "SL reached:" in msg:
                msg = f"{TerminalColors.FAIL}{msg}{TerminalColors.ENDC}"
            record.msg = msg
            return super().format(record)

    logger = logging.getLogger("pyeventbt")
    logger.handlers.clear()
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    ch = logging.StreamHandler()
    ch.setLevel(logging.DEBUG if verbose else logging.INFO)
    ch.setFormatter(ResultColorFormatter(formatter._fmt))
    logger.addHandler(ch)

    return logger


def parse_args():
    parser = argparse.ArgumentParser(description="Run ORB Advanced Strategy")
    parser.add_argument("--mode", type=str, choices=["BACKTEST", "LIVE"],
                        help="Execution mode (BACKTEST or LIVE). Defaults to config.MODE.")
    parser.add_argument("--entry", type=str, choices=[e.value for e in config.EntryMethod],
                        help="Entry method. Defaults to config.ENTRY_METHOD.")
    parser.add_argument("--sl", type=str, choices=[e.value for e in config.SLMethod],
                        help="Stop Loss method. Defaults to config.SL_METHOD.")
    parser.add_argument("--tp", type=str, choices=[e.value for e in config.TPMethod],
                        help="Take Profit method. Defaults to config.TP_METHOD.")
    parser.add_argument("--rr", type=float,
                        help="Risk:Reward ratio for Fixed TP. Defaults to config.RR_RATIO.")
    parser.add_argument("--symbols", type=str,
                        help="Comma-separated list of symbols (e.g. XAUUSD,SP500). Defaults to config.SYMBOLS.")
    parser.add_argument("--start-date", type=str,
                        help="Start date for backtest (YYYY-MM-DD)")
    parser.add_argument("--end-date", type=str,
                        help="End date for backtest (YYYY-MM-DD)")
    parser.add_argument("--verbose", action="store_true",
                        help="Enable verbose debug logging.")
    parser.add_argument("--force-download", action="store_true",
                        help="Force re-download of historical data even if CSV exists.")
    parser.add_argument("--trailing-atr", type=float,
                        help="ATR multiplier for trailing stop. Defaults to config.TRAILING_ATR_MULTIPLIER.")
    tf_group = parser.add_mutually_exclusive_group()
    tf_group.add_argument("--1m", action="store_true", dest="use_1m",
                          help="Use 1-minute bars (default).")
    tf_group.add_argument("--1s", action="store_true", dest="use_1s",
                          help="Use 1-second bars (requires S1 data).")
    return parser.parse_args()


def _export_results(results) -> None:
    """Extrae métricas del BacktestResults y las guarda como JSON."""
    trades_df = results.trades
    pnl_df = results.pnl

    closed = trades_df[trades_df["DEAL"] == "OUT"] if "DEAL" in trades_df.columns else trades_df
    n_trades = len(closed)
    n_wins = len(closed[closed["GROSS_PROFIT"] > 0]) if n_trades else 0
    n_losses = len(closed[closed["GROSS_PROFIT"] <= 0]) if n_trades else 0
    gross_profit = float(closed[closed["GROSS_PROFIT"] > 0]["GROSS_PROFIT"].sum()) if n_wins else 0.0
    gross_loss = float(closed[closed["GROSS_PROFIT"] <= 0]["GROSS_PROFIT"].sum()) if n_losses else 0.0
    net_profit = float(closed["GROSS_PROFIT"].sum()) if n_trades else 0.0
    # Fees: diferencia entre Gross PnL y el cambio real en balance
    balances = pnl_df["BALANCE"]
    actual_net = float(balances.iloc[-1]) - float(balances.iloc[0]) if len(balances) > 1 else 0.0
    total_fees = round(net_profit - actual_net, 2) if n_trades else 0.0
    net_with_fees = net_profit - total_fees

    win_rate = (n_wins / n_trades * 100) if n_trades else 0.0
    profit_factor = abs(gross_profit / gross_loss) if gross_loss != 0 else (gross_profit if gross_profit > 0 else 0.0)
    expectancy = (net_profit / n_trades) if n_trades else 0.0

    eq_series = pnl_df["EQUITY"]
    peak = eq_series.expanding().max()
    dd = (eq_series - peak) / peak
    max_dd = float(dd.min()) if len(dd) else 0.0

    days = int(pnl_df.index.normalize().nunique()) if hasattr(pnl_df.index, "normalize") else 0

    metrics = {
        "days":       days,
        "trades":     n_trades,
        "tp_count":   n_wins,
        "sl_count":   n_losses,
        "winrate":    round(win_rate, 1),
        "net":        round(net_with_fees, 2),
        "gross":      round(net_profit, 2),
        "fees":       round(total_fees, 2),
        "profit_factor": round(profit_factor, 2),
        "expectancy":   round(expectancy, 2),
        "max_dd_pct":  round(max_dd * 100, 2),
        "wide_sl":   0,
        "expired":   0,
    }

    label = f"{','.join(config.STRATEGY_SYMBOLS)}_{config.ENTRY_METHOD.value}_{config.SL_METHOD.value}_{config.TP_METHOD.value}"
    if config.TP_METHOD == config.TPMethod.FIXED:
        label += f"_{config.RR_RATIO}R"
    elif config.TP_METHOD == config.TPMethod.TRAILING:
        label += f"_{config.TRAILING_ATR_MULTIPLIER}xATR"
    elif config.TP_METHOD == config.TPMethod.ASYMMETRIC:
        label += f"_{config.ASYMMETRIC_PARTIAL_R}R_TRAIL{config.ASYMMETRIC_TRAIL_ATR}x"

    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, f"{label}.json")
    with open(path, "w") as f:
        json.dump(metrics, f, indent=2)


def main():
    args = parse_args()

    # Sobreescribir configuración desde argparse
    if args.mode:
        config.MODE = args.mode
    if args.entry:
        config.ENTRY_METHOD = config.EntryMethod(args.entry)
    if args.sl:
        config.SL_METHOD = config.SLMethod(args.sl)
    if args.tp:
        config.TP_METHOD = config.TPMethod(args.tp)
    if args.rr is not None:
        config.RR_RATIO = args.rr
    if args.trailing_atr is not None:
        config.TRAILING_ATR_MULTIPLIER = args.trailing_atr
    if args.symbols:
        config.SYMBOLS = [s.strip() for s in args.symbols.split(",") if s.strip()]

    # Parsear fechas si vienen por CLI
    if args.use_1s:
        config.USE_S1 = True

    if args.start_date:
        from datetime import datetime
        dt = datetime.strptime(args.start_date, "%Y-%m-%d")
        config.BT_FROM = dt
        config.DATA_FROM = dt
    if args.end_date:
        from datetime import datetime
        dt = datetime.strptime(args.end_date, "%Y-%m-%d")
        config.BT_TO = dt.replace(hour=23, minute=59, second=59)
        config.DATA_TO = dt.replace(hour=23, minute=59, second=59)

    # Símbolos internos (limpios de sufijos MT5 en backtest, mapeados en live)
    if config.MODE == "LIVE":
        config.STRATEGY_SYMBOLS = [s.rstrip("+") for s in config.SYMBOLS]
        mt5_symbols = [config.MT5_SYMBOL_MAP.get(s, s) for s in config.SYMBOLS]
    else:
        config.STRATEGY_SYMBOLS = [s.rstrip("+") for s in config.SYMBOLS]
        mt5_symbols = config.STRATEGY_SYMBOLS  # No se usa en backtest, pero lo definimos

    logger = setup_logger(config.VERBOSE_MODE or args.verbose)
    state = ORBStateManager()

    tp_label = f"{config.TP_METHOD.value}"
    if config.TP_METHOD == config.TPMethod.FIXED:
        tp_label = f"FIXED_{config.RR_RATIO}R"
    elif config.TP_METHOD == config.TPMethod.TRAILING:
        tp_label = f"TRAILING_{config.TRAILING_ATR_MULTIPLIER}xATR"
    logger.info(f"[SYS] [---] [---]: {config.MODE} mode activated | ENTRY={config.ENTRY_METHOD.value} SL={config.SL_METHOD.value} TP={tp_label}")
    logger.info(f"[SYS] [---] [---]: Strategy symbols: {config.STRATEGY_SYMBOLS}")

    # =========================================================================
    # Inicialización de calculadores (Patrón Factory simple)
    # =========================================================================
    if config.ENTRY_METHOD == config.EntryMethod.BREAKOUT:
        entry_calc = Entry_Breakout()
    elif config.ENTRY_METHOD == config.EntryMethod.BREAKOUT_CONFIRMED:
        entry_calc = Entry_Breakout_Confirmed()
    elif config.ENTRY_METHOD == config.EntryMethod.FVG_RETEST:
        entry_calc = Entry_FVG_Retest(fvg_min_points=config.FVG_MIN_POINTS)
    elif config.ENTRY_METHOD == config.EntryMethod.VOLUME_RETEST:
        entry_calc = Entry_VolumeRetest(
            volume_sma_period=config.VOLUME_SMA_PERIOD,
            volume_multiplier=config.VOLUME_MULTIPLIER,
            ttl_bars=config.VOLUME_TTL_BARS,
        )
    else:
        entry_calc = Entry_RetestORB()

    if config.SL_METHOD == config.SLMethod.OPPOSITE_RANGE:
        sl_calc = SL_OppositeRange()
    elif config.SL_METHOD == config.SLMethod.CANDLE_ATR:
        sl_calc = SL_CandleATR(atr_multiplier=0.5)
    else:
        sl_calc = SL_OppositeRange()

    if config.TP_METHOD == config.TPMethod.FIXED:
        tp_calc = TP_Fixed(rr=config.RR_RATIO)
    elif config.TP_METHOD == config.TPMethod.ASYMMETRIC:
        tp_calc = TP_Asymmetric(
            partial_r=config.ASYMMETRIC_PARTIAL_R,
            partial_pct=config.ASYMMETRIC_PARTIAL_PCT,
            trail_atr=config.ASYMMETRIC_TRAIL_ATR,
            be_r=config.ASYMMETRIC_BE_R,
            be_additional=config.BREAKEVEN_ADDITIONAL_POINTS,
            digits=config.DIGITS,
        )
    else:
        tp_calc = TP_Trailing(
            atr_multiplier=config.TRAILING_ATR_MULTIPLIER,
            be_r=config.TRAILING_BE_R,
            activate_r=config.TRAILING_ACTIVATE_R,
            be_additional=config.BREAKEVEN_ADDITIONAL_POINTS,
            digits=config.DIGITS,
        )

    # =========================================================================
    # Configuración de Patches (Monkey-patching al framework)
    # =========================================================================
    if config.MODE == "BACKTEST":
        apply_filename_patch(use_s1=config.USE_S1)
        apply_symbol_info_patch()
    
    if config.USE_S1:
        apply_s1_patch()
    
    apply_commission_patch(config.BROKER)
    apply_close_partial_patch()
    
    if config.MODE == "LIVE":
        apply_live_patches(state)

    # =========================================================================
    # Construcción de la Estrategia (PyEventBT Strategy)
    # =========================================================================
    s = Strategy(logging_level=logging.DEBUG if (config.VERBOSE_MODE or args.verbose) else logging.INFO)

    # El framework añade su propio StreamHandler con color cyan.
    # Eliminamos todos los que no sean nuestro ResultColorFormatter.
    _keep = [h for h in logger.handlers if type(h.formatter).__name__ == 'ResultColorFormatter']
    logger.handlers.clear()
    for h in _keep:
        logger.addHandler(h)

    orb_strat = ORBAdvancedStrategy(
        strategy_id=config.STRATEGY_ID,
        symbols=config.STRATEGY_SYMBOLS,
        sessions=config.SESSIONS,
        session_end_hour=config.SESSION_END_HOUR,
        orb_base_timeframe=config.ORB_BASE_TIMEFRAME,
        breakout_timeframe=config.BREAKOUT_TIMEFRAME,
        entry_calculator=entry_calc,
        sl_calculator=sl_calc,
        tp_calculator=tp_calc,
        rr_ratio=config.RR_RATIO,
        risk_pct=config.RISK_PCT,
        state=state,
        logger=logger,
        verbose_mode=(config.VERBOSE_MODE or args.verbose),
        utc_offset_hours=config.UTC_OFFSET_HOURS,
        is_backtest=(config.MODE == "BACKTEST"),
        ny_close_hour=config.NY_CLOSE_HOUR if config.MODE == "BACKTEST" else config.NY_CLOSE_HOUR,
        s1_resolution_active=config.USE_S1,
    )

    # Custom signal engine (wrapper)
    def _signal_engine(event, modules):
        return orb_strat.process_bar_event(event, modules)

    _tf_list = [config.ORB_BASE_TIMEFRAME, config.BREAKOUT_TIMEFRAME]
    if config.USE_S1:
        from pyeventbt.strategy.core.strategy_timeframes import StrategyTimeframes
        _tf_list.insert(0, StrategyTimeframes.S1)  # S1 va primero (base)
    s.custom_signal_engine(
        strategy_id=config.STRATEGY_ID,
        strategy_timeframes=_tf_list
    )(_signal_engine)

    # =========================================================================
    # Motores de Sizing y Riesgo
    # =========================================================================
    symbol_risk_pct = config.RISK_PCT / len(config.SYMBOLS) if config.SYMBOLS else config.RISK_PCT
    sizing_config = RiskPctSizingConfig(risk_pct=symbol_risk_pct)
    risk_config = MinSizingConfig()

    s.configure_predefined_sizing_engine(sizing_config)
    s.configure_predefined_risk_engine(risk_config)

    risk_mgr = RiskManager(
        state=state,
        symbol_risk_pct=symbol_risk_pct,
        strategy_symbols=config.STRATEGY_SYMBOLS,
        mt5_module=mt5,
        logger=logger,
    )
    s.custom_risk_engine(strategy_id=config.STRATEGY_ID)(risk_mgr)

    # =========================================================================
    # Hooks
    # =========================================================================
    _on_fill_hook = make_on_fill_hook(
        state, config.STRATEGY_SYMBOLS, symbol_risk_pct, config.BROKER, config.SESSIONS, orb_strat
    )
    s.hook(Hooks.ON_FILL_EVENT)(_on_fill_hook)

    tp_method_label = config.TP_METHOD.value
    if config.TP_METHOD == config.TPMethod.FIXED:
        tp_method_label = f"FIXED_{config.RR_RATIO}R"
    _on_end_hook = make_on_end_hook(
        state, config.STRATEGY_SYMBOLS, config.RISK_PCT, symbol_risk_pct,
        config.ENTRY_METHOD.value, config.SL_METHOD.value, tp_method_label, config.BROKER
    )
    s.hook(Hooks.ON_END)(_on_end_hook)

    # =========================================================================
    # Ejecución
    # =========================================================================
    if config.MODE == "BACKTEST":
        if args.force_download:
            from impl.backtest.data_downloader import ensure_backtest_data_for_symbols
            ensure_backtest_data_for_symbols(
                symbols=config.STRATEGY_SYMBOLS,
                start_date=config.DATA_FROM,
                end_date=config.DATA_TO,
                csv_dir=DATA_DIR,
                force=True,
                timeframe="1s" if config.USE_S1 else "1m",
            )

        # Pre‑validation: check CSV covers the requested backtest range
        from datetime import timezone
        from impl.backtest.data_downloader import _check_local_data, _normalize_symbol
        _tf_suffix = "1s" if config.USE_S1 else "1m"
        for sym in config.STRATEGY_SYMBOLS:
            _clean = _normalize_symbol(sym)
            _csv = os.path.join(DATA_DIR, f"{_clean}_{_tf_suffix}.csv")
            _min_d, _max_d = _check_local_data(_csv)
            if _min_d is None or _max_d is None:
                logger.error(
                    f"[SYS] [{sym}] CSV not found or empty: {_csv}. "
                    f"Download it first:\n"
                    f"  python data_downloader.py --symbol {sym} --start {config.BT_FROM.strftime('%Y-%m-%d')} "
                    f"--end {config.BT_TO.strftime('%Y-%m-%d')} --tf {_tf_suffix}"
                )
                sys.exit(1)
            print(f"DEBUG: config.BT_FROM={config.BT_FROM} ({type(config.BT_FROM)}), _min_d={_min_d} ({type(_min_d)})")
            print(f"DEBUG: config.BT_TO={config.BT_TO} ({type(config.BT_TO)}), _max_d={_max_d} ({type(_max_d)})")
            print(f"DEBUG: config.BT_FROM.tz={config.BT_FROM.tzinfo}, _min_d.tz={_min_d.tzinfo}")
            print(f"DEBUG: config.BT_TO.tz={config.BT_TO.tzinfo}, _max_d.tz={_max_d.tzinfo}")

            bt_from_utc = config.BT_FROM.replace(tzinfo=timezone.utc)
            bt_to_utc = config.BT_TO.replace(hour=23, minute=59, second=59, microsecond=999999).replace(tzinfo=timezone.utc)

            print(f"DEBUG: bt_from_utc={bt_from_utc}, bt_to_utc={bt_to_utc}")

            if bt_from_utc < _min_d or bt_to_utc > _max_d:
                logger.error(
                    f"[SYS] [{sym}] Backtest range {config.BT_FROM.date()} to {config.BT_TO.date()} "
                    f"not fully covered by CSV ({_min_d.date()} to {_max_d.date()}). "
                    f"Download the required range first:\n"
                    f"  python data_downloader.py --symbol {sym} --start {config.BT_FROM.strftime('%Y-%m-%d')} "
                    f"--end {config.BT_TO.strftime('%Y-%m-%d')} --tf {_tf_suffix}"
                )
                sys.exit(1)

        results = s.backtest(
            strategy_id=config.STRATEGY_ID,
            initial_capital=config.STARTING_CAPITAL,
            symbols_to_trade=config.STRATEGY_SYMBOLS,
            csv_dir=DATA_DIR,
            backtest_name=f"{config.STRATEGY_ID}_{config.ENTRY_METHOD.value}_{config.SL_METHOD.value}_{config.TP_METHOD.value}",
            start_date=config.BT_FROM,
            end_date=config.BT_TO,
            export_backtest_parquet=False,
            account_currency=AccountCurrencies.USD,
            symbols_info_override={
                "*": {"margin_initial": 0.002},  # 1:500 leverage
            },
        )

        _export_results(results)

    elif config.MODE == "LIVE":
        mt5_config = Mt5PlatformConfig(
            path=config.MT5_PATH,
            login=config.MT5_LOGIN,
            password=config.MT5_PASSWORD,
            server=config.MT5_SERVER,
            timeout=config.MT5_TIMEOUT,
            portable=False
        )

        if not mt5.initialize(
            path=mt5_config.path, login=mt5_config.login,
            password=mt5_config.password, server=mt5_config.server,
            timeout=mt5_config.timeout
        ):
            logger.error("MT5 initialization failed")
            mt5.shutdown()
            sys.exit(1)
            
        live_balance = float(mt5.account_info()._asdict()['balance'])
        mt5.shutdown()
        logger.info(f"[SYS] [---] [---]: Account balance: ${live_balance:.2f}")

        try:
            s.run_live(
                mt5_configuration=mt5_config,
                strategy_id=config.STRATEGY_ID,
                initial_capital=live_balance,
                symbols_to_trade=mt5_symbols,
                heartbeat=0.1
            )
            logger.info("[SYS] [---] [---]: Live trading started. Monitoring market...")
        except Exception as e:
            logger.error(f"Error durante el live trading: {e}")
            mt5.shutdown()


if __name__ == "__main__":
    main()
