"""
risk_manager.py — Gestión de sizing dinámico y risk pooling por sesión.
Reutilizable entre estrategias.
"""

from decimal import Decimal, ROUND_DOWN
from typing import Dict, Set, Optional, Any, Callable

from pyeventbt.portfolio_handler.core.entities.suggested_order import SuggestedOrder
from pyeventbt import Modules
from pyeventbt.events.events import SignalType
from pyeventbt.utils.utils import TerminalColors


class RiskManager:
    """
    Risk pool por sesión: reparte el risk_pct total entre los símbolos
    pendientes de la sesión y escala el volumen dinámicamente.
    """

    def __init__(
        self,
        state: Any,
        symbol_risk_pct: float,
        strategy_symbols: list,
        mt5_module,
        logger: Any,
    ):
        self.state = state
        self.symbol_risk_pct = Decimal(str(symbol_risk_pct))
        self.strategy_symbols = strategy_symbols
        self.mt5 = mt5_module
        self.logger = logger

    def __call__(self, suggested_order: SuggestedOrder, modules: Modules) -> float:
        vol = Decimal(str(suggested_order.volume))
        sym = suggested_order.signal_event.symbol.rstrip("+")
        entry = suggested_order.signal_event.order_price
        sl = suggested_order.signal_event.sl
        sig_type = suggested_order.signal_event.signal_type
        ts = suggested_order.signal_event.time_generated
        signal_session = self.state.current_session_for_signal.get(
            sym, self.state.current_session
        )

        # ── Symbol info del broker/simulador ──────────────────────────
        sym_info = self.mt5.symbol_info(suggested_order.signal_event.symbol)
        if sym_info:
            vol_step = Decimal(str(sym_info.volume_step))
            vol_min = Decimal(str(sym_info.volume_min))
            contract_size = Decimal(str(sym_info.trade_contract_size))
        else:
            vol_step = Decimal("0.01")
            vol_min = Decimal("0.01")
            contract_size = Decimal("100")

        # ── Session Risk Pool ─────────────────────────────────────────
        pool = self.state.session_risk_pool.get(signal_session)
        if pool and sym in pool["pending_symbols"]:
            pending = len(pool["pending_symbols"])
            dyn_risk_pct = (
                pool["budget_pct"] / pending if pending > 0 else self.symbol_risk_pct
            )
            pool["pending_symbols"].discard(sym)
            if vol > Decimal("0.0"):
                scale = Decimal(str(dyn_risk_pct)) / self.symbol_risk_pct
                vol = (vol * scale).quantize(vol_step, rounding=ROUND_DOWN)
        else:
            dyn_risk_pct = self.symbol_risk_pct

        # ── Si el pool redujo vol por debajo del mínimo ───────────────
        if vol < vol_min:
            dist = abs(entry - sl)
            eq = modules.PORTFOLIO.get_account_equity()
            risk_budget = eq * Decimal(str(dyn_risk_pct)) / Decimal("100")
            risk_per_lot = dist * contract_size
            if risk_per_lot > 0:
                max_vol = (risk_budget / risk_per_lot / vol_step).quantize(
                    Decimal("1"), rounding=ROUND_DOWN
                ) * vol_step
            else:
                max_vol = Decimal("0")

            if max_vol >= vol_min:
                vol = max_vol
            else:
                self.state.skipped["wide_sl"][sym] = (
                    self.state.skipped["wide_sl"].get(sym, 0) + 1
                )
                label = "BUY" if sig_type == SignalType.BUY else "SELL"
                needed = risk_per_lot * vol_min
                self.logger.info(
                    f"{TerminalColors.WARNING}[{signal_session}] "
                    f"[{ts.strftime('%Y-%m-%d %H:%M:%S')}] [{sym}]: "
                    f"{label} trade @{float(entry):.2f} SL @{float(sl):.2f} skipped: "
                    f"risk ${float(needed):.2f} > budget ${float(risk_budget):.2f} "
                    f"(SL={float(dist):.2f} pts x {float(contract_size):.0f} csize)"
                    f"{TerminalColors.ENDC}"
                )
                return 0.0

        # ── Deducción del pool y log final ────────────────────────────
        if pool and vol >= vol_min:
            pool["budget_pct"] -= float(dyn_risk_pct)

        bal = modules.PORTFOLIO.get_account_balance()
        eq = modules.PORTFOLIO.get_account_equity()
        self.logger.info(
            f"[{signal_session}] [{ts.strftime('%Y-%m-%d %H:%M:%S')}] [{sym}]: "
            f"Account: Balance ${float(bal):.2f} | Equity ${float(eq):.2f} | "
            f"Volume {float(vol):.2f} lot | "
            f"Risk {dyn_risk_pct:.4f}% of session pool"
        )
        return float(vol)
