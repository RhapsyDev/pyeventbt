"""
hooks.py — Hooks de pyeventbt para la estrategia ORB Advanced.

Los hooks se registran en pyeventbt para reaccionar a eventos del framework:
  - ON_FILL_EVENT : Se llama cada vez que una posición es abierta o cerrada.
  - ON_END        : Se llama al terminar el backtest o detener el live.

Este módulo expone funciones de fábrica que construyen los hooks como closures,
recibiendo las dependencias (state, config) en lugar de acceder a globales.
"""

import logging
from decimal import Decimal
from datetime import datetime
from typing import List

from pyeventbt import Modules, FillEvent
from pyeventbt.events.events import SignalType
from pyeventbt.utils.utils import TerminalColors

from impl.strategies._shared.helpers import clean_symbol, fmt_time, log_prefix

logger = logging.getLogger("pyeventbt")


# =============================================================================
# Utilidad de impresión de tablas (compartida entre _on_fill y _on_end)
# =============================================================================

def _print_results_table(
    results: List[dict],
    symbols: List[str],
    title: str = "Session Summary",
    dates_str: str = "",
):
    """Imprime una tabla con los resultados de las operaciones cerradas."""
    logger.info("")
    logger.info(f"{'=' * 70}")
    logger.info(f"  {title}{dates_str}")
    logger.info(f"{'=' * 70}")

    sym_stats: dict = {}
    for t in results:
        sym = t["symbol"]
        if sym not in sym_stats:
            sym_stats[sym] = {"trades": 0, "tp": 0, "sl": 0, "trail": 0, "eod": 0, "winners": 0, "gross": 0, "fees": 0, "net": 0, "gain_pts": 0.0, "trail_excess": 0.0}
        s = sym_stats[sym]
        s["trades"] += 1
        s["gross"]  += float(t["gross_profit"])
        s["fees"]   += float(t["fee"])
        s["net"]    += float(t["profit"])
        s["gain_pts"] += float(t.get("gain_pts", 0))
        s["trail_excess"] += float(t.get("trail_excess", 0))
        if float(t["profit"]) > 0:
            s["winners"] += 1
        reason_key = t["reason"].lower()
        if reason_key in s:
            s[reason_key] += 1

    cols = [
        ("Symbol", 24, "l"),
        ("Trades",  6, "r"),
        ("TP",      4, "r"),
        ("SL",      3, "r"),
        ("Trl",     4, "r"),
        ("EOD",     4, "r"),
        ("WR%",     6, "r"),
        ("Gross",   8, "r"),
        ("Fees",    8, "r"),
        ("Net",     8, "r"),
        ("GainPts", 8, "r"),
        ("TrailEx", 8, "r"),
    ]
    hdr = "  " + " ".join((n.rjust(w) if a == "r" else n.ljust(w)) for n, w, a in cols)
    logger.info(hdr)
    logger.info("  " + "-" * (sum(w for _, w, _ in cols) + len(cols) - 1))

    for sym in symbols:
        if sym not in sym_stats:
            cells = [
                sym.ljust(24), "0".rjust(6), "0".rjust(4), "0".rjust(3), "0".rjust(4), "0".rjust(4),
                "---".rjust(6), "0.00".rjust(8), "0.00".rjust(8), "0.00".rjust(8), "0.00".rjust(8), "0.00".rjust(8),
            ]
            logger.info("  " + " ".join(cells))
            continue
        s = sym_stats[sym]
        wr = f"{s['winners'] / s['trades'] * 100:>5.1f}%" if s["trades"] > 0 else "  ---"
        net_str = f"{s['net']:>+8.2f}"
        net_color = TerminalColors.OKGREEN if s["net"] > 0 else (TerminalColors.FAIL if s["net"] < 0 else "")
        gain_pts = s.get("gain_pts", 0)
        trail_ex = s.get("trail_excess", 0)
        sigil = "+" if s["trail"] > 0 else ""
        cells = [
            sym.ljust(24),
            str(s["trades"]).rjust(6),
            str(s["tp"]).rjust(4),
            str(s["sl"]).rjust(3),
            f"{sigil}{s['trail']}".rjust(4),
            str(s["eod"]).rjust(4),
            wr.rjust(6),
            f"{s['gross']:>+8.2f}",
            f"{s['fees']:>8.2f}",
            f"{net_color}{net_str}{TerminalColors.ENDC}" if net_color else net_str,
            f"{gain_pts:>8.2f}",
            f"{trail_ex:>8.2f}",
        ]
        logger.info("  " + " ".join(cells))

    logger.info("  " + "-" * (sum(w for _, w, _ in cols) + len(cols) - 1))

    total   = len(results)
    tp_cnt  = sum(1 for t in results if t["reason"] == "TP")
    sl_cnt  = sum(1 for t in results if t["reason"] == "SL")
    trl_cnt = sum(1 for t in results if t["reason"] == "TRAIL")
    eod_cnt = sum(1 for t in results if t["reason"] == "EOD")
    gross   = sum(float(t["gross_profit"]) for t in results)
    fees    = sum(float(t["fee"]) for t in results)
    net     = sum(float(t["profit"]) for t in results)
    winners = sum(1 for t in results if t["profit"] > 0)
    total_gain_pts = sum(float(t.get("gain_pts", 0)) for t in results)
    total_trail_ex = sum(float(t.get("trail_excess", 0)) for t in results)
    wr      = f"{winners / total * 100:>5.1f}%" if total > 0 else "  ---"
    net_str = f"{net:>+8.2f}"
    pft_col = TerminalColors.OKGREEN if net > 0 else (TerminalColors.FAIL if net < 0 else "")
    trail_sigil = "+" if trl_cnt > 0 else ""
    cells = [
        "TOTAL".ljust(24),
        str(total).rjust(6),
        str(tp_cnt).rjust(4),
        str(sl_cnt).rjust(3),
        f"{trail_sigil}{trl_cnt}".rjust(4),
        str(eod_cnt).rjust(4),
        wr.rjust(6),
        f"{gross:>+8.2f}",
        f"{fees:>8.2f}",
        f"{pft_col}{net_str}{TerminalColors.ENDC}" if pft_col else net_str,
        f"{total_gain_pts:>8.2f}",
        f"{total_trail_ex:>8.2f}",
    ]
    logger.info("  " + " ".join(cells))
    logger.info(f"{'=' * 70}")


# =============================================================================
# Fábricas de hooks
# =============================================================================

def _get_next_session_info(current_time: datetime, sessions: dict) -> str:
    """Devuelve un string describiendo la próxima sesión habilitada."""
    enabled = sorted(
        [(sn, sc) for sn, sc in sessions.items() if sc["enabled"]],
        key=lambda x: x[1]["start_time"],
    )
    if not enabled:
        return "next day..."
    current_t = current_time.time()
    for sn, sc in enabled:
        if sc["start_time"] > current_t:
            return f"{sn} at {sc['start_time'].strftime('%H:%M')}"
    first_sn, first_sc = enabled[0]
    return f"next {first_sn} at {first_sc['start_time'].strftime('%H:%M')}"


def make_on_fill_hook(state, strategy_symbols, symbol_risk_pct, broker, sessions, orb_strat):
    """
    Construye el hook ON_FILL_EVENT como closure con las dependencias necesarias.

    Parámetros
    ----------
    state            : ORBStateManager
    strategy_symbols : list[str]
    symbol_risk_pct  : float — porcentaje de riesgo por símbolo
    broker           : BrokerBase — para calcular la comisión en OUT
    sessions         : dict — configuración de sesiones (para calcular next session)
    orb_strat        : ORBAdvancedStrategy — para acceder al strategy_state
    """
    def _on_fill(modules: Modules, event: FillEvent) -> None:
        event_symbol = clean_symbol(event.symbol)

        if event.deal == "IN":
            for i, sig in enumerate(state.pending_signals):
                if (
                    clean_symbol(sig["symbol"]) == event_symbol
                    and sig["signal_type"] == event.signal_type
                    and sig["entry"] > 0
                ):
                    state.position_map[event.position_id] = {
                        "entry":       sig["entry"],
                        "sl":          sig["sl"],
                        "tp":          sig["tp"],
                        "signal_type": sig["signal_type"],
                        "symbol":      event_symbol,
                        "volume":      event.volume,
                        "session":     sig["session"],
                    }
                    state.session_positions.setdefault(sig["session"], set()).add(event.position_id)
                    state.pending_signals.pop(i)

                    eq       = modules.PORTFOLIO.get_account_equity()
                    max_risk = float(eq) * symbol_risk_pct / 100
                    side_label = (
                        f"{TerminalColors.OKGREEN}BUY{TerminalColors.ENDC}"
                        if sig["signal_type"] == SignalType.BUY
                        else f"{TerminalColors.FAIL}SELL{TerminalColors.ENDC}"
                    )
                    logger.info(
                        f"{log_prefix(sig['session'], event.time_generated, event_symbol)} "
                        f"{side_label} Filled {float(event.volume):.2f} lot @ {float(event.price):.2f} "
                        f"TP={float(sig['tp']):.2f}  SL={float(sig['sl']):.2f} | "
                        f"Risk {symbol_risk_pct:.2f}% ${max_risk:.2f}"
                    )
                    break

        elif event.deal == "OUT":
            pos = state.position_map.get(event.position_id)
            if pos is None:
                return

            # Determinar motivo de cierre
            price = event.price
            tol = max(price * Decimal("0.0002"), Decimal("0.02"))
            ts = state.trail_state.get(event_symbol)

            # 1) Asymmetric TP parcial (1.5R) — partial_target se acerca al precio
            if ts and ts.get("partial_target") and abs(price - ts["partial_target"]) <= tol:
                reason = "TP"
            # 2) Trailing real (el trail_level se movió respecto al SL inicial)
            elif ts and ts.get("trail_activated") and ts.get("trail_level") and abs(price - ts["trail_level"]) <= tol:
                reason = "TRAIL"
            # 3) SL/TP por precio
            else:
                tp    = pos["tp"]
                sl    = pos["sl"]
                dist_tp = abs(price - tp) if tp > 0 else Decimal("Infinity")
                dist_sl = abs(price - sl) if sl > 0 else Decimal("Infinity")
                if dist_tp < dist_sl and dist_tp <= tol:
                    reason = "TP"
                elif dist_sl <= dist_tp and dist_sl <= tol:
                    reason = "SL"
                else:
                    reason = "EOD"

            fee   = broker.calc_commission(event_symbol, event.volume, event.price)
            gross = event.gross_profit
            net   = gross - fee

            color = (
                TerminalColors.OKGREEN if reason == "TP"
                else (TerminalColors.FAIL if reason == "SL" else (
                    TerminalColors.OKGREEN if net >= 0 else TerminalColors.FAIL
                ))
            )
            logger.info(
                f"{color}{log_prefix(pos['session'], event.time_generated, event_symbol)} "
                f"{reason} reached: Gross ${float(gross):+.2f} | Fee -${float(fee):.2f} | "
                f"Net ${float(net):+.2f}{TerminalColors.ENDC}"
            )

            # Gain_Pts y Trail_Excess
            entry_price = pos["entry"]
            exit_price = event.price
            if pos["signal_type"] == SignalType.BUY:
                gain_pts = float(exit_price - entry_price) if exit_price > entry_price else 0.0
            else:
                gain_pts = float(entry_price - exit_price) if entry_price > exit_price else 0.0

            # Trailing excess: ganancia extra del trailing más allá del TP parcial
            trail_excess = 0.0
            ts = state.trail_state.get(event_symbol)
            if ts and ts.get("partial_target"):
                if pos["signal_type"] == SignalType.BUY:
                    trail_excess = max(0.0, float(exit_price - ts["partial_target"]))
                else:
                    trail_excess = max(0.0, float(ts["partial_target"] - exit_price))
            elif ts:
                trail_excess = gain_pts  # TP_Trailing puro

            state.trade_results.append({
                "position_id":   event.position_id,
                "symbol":        event_symbol,
                "reason":        reason,
                "gross_profit":  gross,
                "fee":           fee,
                "profit":        net,
                "date":          event.time_generated,
                "gain_pts":      gain_pts,
                "trail_excess":  trail_excess,
            })

            # Cierre parcial vs completo: si aún queda volumen, no marcar como cerrado
            pos_entry = state.position_map.get(event.position_id)
            if pos_entry:
                pos_entry["volume"] -= event.volume
                if pos_entry["volume"] <= Decimal("0"):
                    state.closed_tickets.add(event.position_id)
            else:
                state.closed_tickets.add(event.position_id)

            # Imprimir resumen de sesión cuando todos sus trades cerraron
            pos_session   = pos["session"]
            sess_positions = state.session_positions.get(pos_session, set())
            session_done = all(
                orb_strat.strategy_state[sym][pos_session].breakout_attempted
                for sym in strategy_symbols
            )
            if (
                pos_session not in state.summarized_sessions
                and len(sess_positions) > 0
                and sess_positions.issubset(state.closed_tickets)
                and session_done
            ):
                state.summarized_sessions.add(pos_session)
                sess_results = [t for t in state.trade_results if t["position_id"] in sess_positions]
                next_info = _get_next_session_info(event.time_generated, sessions)
                logger.info(
                    f"[SYS] [{fmt_time(event.time_generated)}] [---]: "
                    f"All positions closed for {pos_session} session. Waiting for {next_info}..."
                )
                dates = set()
                for t in sess_results:
                    if "date" in t:
                        dates.add(str(t["date"].date()) if hasattr(t["date"], "date") else str(t["date"]))
                dates_str = f" ({', '.join(sorted(dates))})" if dates else ""
                _print_results_table(sess_results, strategy_symbols, f"{pos_session} Session Summary", dates_str)
                logger.info("")

    return _on_fill


def make_on_end_hook(state, strategy_symbols, risk_pct, symbol_risk_pct, entry_method, sl_method, tp_method, broker):
    """
    Construye el hook ON_END como closure.
    Imprime el resumen final del backtest/live con todos los parámetros usados.
    """
    def _on_end(modules: Modules) -> None:
        results = state.trade_results
        tps    = [t for t in results if t["reason"] == "TP"]
        sls    = [t for t in results if t["reason"] == "SL"]
        trails = [t for t in results if t["reason"] == "TRAIL"]
        eods   = [t for t in results if t["reason"] == "EOD"]

        total      = len(results)
        winners    = [t for t in results if t["profit"] > 0]
        win_rate   = (len(winners) / total * 100) if total > 0 else 0
        total_gross = sum(t["gross_profit"] for t in results)
        total_fees  = sum(t["fee"] for t in results)
        total_net   = sum(t["profit"] for t in results)
        tp_net  = sum(t["profit"] for t in tps)
        sl_net  = sum(t["profit"] for t in sls)
        tr_net  = sum(t["profit"] for t in trails)
        eod_net = sum(t["profit"] for t in eods)

        total_skipped   = sum(sum(v.values()) for v in state.skipped.values())
        total_cancelled = sum(sum(v.values()) for v in state.cancelled.values())

        logger.info(f"{TerminalColors.ENDC}")
        logger.info("")
        logger.info("=" * 100)
        _print_results_table(results, strategy_symbols, title="BACKTEST RESULTS — By Symbol")
        logger.info("")
        logger.info("=" * 100)
        logger.info("  Parámetros de la Estrategia")
        logger.info(f"  Entry={entry_method}  SL={sl_method}  TP={tp_method}  RISK={risk_pct}%")
        logger.info(f"  Broker: {broker.name}")
        logger.info("=" * 100)
        logger.info(f"  Days tested: {state.days_tested}")
        logger.info(f"  Trades:      {total}")

        tp_col = TerminalColors.OKGREEN
        sl_col = TerminalColors.FAIL
        logger.info(f"  {tp_col}TP's:        {len(tps)}  ({tp_net:+.2f} net){TerminalColors.ENDC}")
        logger.info(f"  {sl_col}SL's:        {len(sls)}  ({sl_net:+.2f} net){TerminalColors.ENDC}")

        eod_col = TerminalColors.OKGREEN if eod_net > 0 else (TerminalColors.FAIL if eod_net < 0 else "")
        logger.info(f"  {eod_col}EOD's:       {len(eods)}  ({eod_net:+.2f} net){TerminalColors.ENDC if eod_col else ''}")

        tr_col = TerminalColors.OKGREEN if tr_net > 0 else (TerminalColors.FAIL if tr_net < 0 else "")
        logger.info(f"  {tr_col}Trail's:     {len(trails)}  ({tr_net:+.2f} net){TerminalColors.ENDC if tr_col else ''}")

        logger.info(f"  Skipped:     {total_skipped}")
        for reason, per_sym in state.skipped.items():
            total_r = sum(per_sym.values())
            if total_r > 0:
                parts = [f"{sym}:{c}" for sym, c in sorted(per_sym.items()) if c > 0]
                logger.info(f"    - {reason}: {total_r} ({', '.join(parts)})")

        logger.info(f"  Cancelled:   {total_cancelled}")
        for reason, per_sym in state.cancelled.items():
            total_r = sum(per_sym.values())
            if total_r > 0:
                parts = [f"{sym}:{c}" for sym, c in sorted(per_sym.items()) if c > 0]
                logger.info(f"    - {reason}: {total_r} ({', '.join(parts)})")

        pft_col = TerminalColors.OKGREEN if total_net > 0 else (TerminalColors.FAIL if total_net < 0 else "")
        wr_col  = TerminalColors.OKGREEN if win_rate >= 50 else TerminalColors.FAIL

        logger.info(f"  Gross PnL:         {total_gross:+.2f}")
        logger.info(f"  Total Fees:        -{total_fees:.2f}")
        logger.info(f"  {wr_col}Win Rate:          {win_rate:.1f}%{TerminalColors.ENDC}")
        logger.info(f"  {pft_col}Net Profit:        {total_net:+.2f}{TerminalColors.ENDC}")
        logger.info(f"  {pft_col}Realised PnL (FW): {float(modules.PORTFOLIO._realised_pnl):+.2f}{TerminalColors.ENDC}")
        logger.info("=" * 100)

    return _on_end
