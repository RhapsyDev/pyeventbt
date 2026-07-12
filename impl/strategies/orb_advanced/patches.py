"""
patches.py — Monkey-patches al framework pyeventbt.

Expone funciones explícitas que main.py llama en orden correcto,
evitando side effects implícitos al importar el módulo.
"""

from decimal import Decimal
from time import sleep


def apply_symbol_info_patch():
    """
    Inyecta información de símbolo faltante en el simulador MT5 para backtest.
    Permite operar con índices y crypto que el simulador no conoce por defecto.
    """
    from pyeventbt.broker.mt5_broker.shared.shared_data import SharedData
    from pyeventbt.broker.mt5_broker.core.entities.symbol_info import SymbolInfo
    from pyeventbt.broker.mt5_broker.connectors.mt5_simulator_connector import SymbolConnector

    _orig_symbol_info = SymbolConnector.symbol_info

    @staticmethod
    def _patched_symbol_info(symbol: str):
        info = _orig_symbol_info(symbol)
        if info is not None:
            return info
        # Fallback: usa SP500 como plantilla para símbolos desconocidos
        fallback = SharedData.symbol_info.get("SP500")
        if fallback is None:
            fallback = next(iter(SharedData.symbol_info.values()), None)
        if fallback is not None:
            d = fallback.model_dump()
            d.update(
                name=symbol, description=symbol, path=symbol,
                digits=2, currency_margin="USD", currency_profit="USD",
                currency_base="USD", trade_contract_size=Decimal("100"),
                point=Decimal("0.01"), trade_tick_size=Decimal("0.01"),
                trade_tick_value=Decimal("1"), trade_tick_value_profit=Decimal("1"),
                trade_tick_value_loss=Decimal("1"),
            )
            return SymbolInfo(**d)
        return None

    SymbolConnector.symbol_info = _patched_symbol_info


def apply_commission_patch(broker):
    """
    Reemplaza el cálculo de comisiones del simulador por el del broker configurado.
    Permite simular spreads y comisiones reales de Vantage RawECN.
    """
    from pyeventbt.execution_engine.connectors.mt5_simulator_execution_engine_connector import (
        Mt5SimulatorExecutionEngineConnector,
    )

    def _patched_commission(self, symbol: str, volume: Decimal, trade_price: Decimal) -> Decimal:
        return broker.commission_per_lot(symbol) * volume

    Mt5SimulatorExecutionEngineConnector._compute_commission_in_account_ccy = _patched_commission


def apply_live_patches(state):
    """
    Patches necesarios únicamente en modo LIVE:
      1. ORDER_FILLING_IOC — Vantage RawECN requiere IOC en lugar de FOK.
      2. Detección de cierres por SL/TP en MT5 (genera OUT FillEvent cuando
         MT5 cierra una posición automáticamente sin pasar por el framework).

    Parámetros
    ----------
    state : ORBStateManager
        Referencia al state manager; el patch accede a position_map y closed_tickets.
    """
    import MetaTrader5 as mt5

    # --- Patch 1: ORDER_FILLING_IOC ---
    _mt5_order_send_orig = mt5.order_send

    def _mt5_order_send_patched(request):
        request["type_filling"] = mt5.ORDER_FILLING_IOC
        return _mt5_order_send_orig(request)

    mt5.order_send = _mt5_order_send_patched

    # --- Patch 2: detección de cierres MT5 (SL/TP hit fuera del framework) ---
    from pyeventbt.execution_engine.connectors.mt5_live_execution_engine_connector import (
        Mt5LiveExecutionEngineConnector,
    )

    _original_update_check = (
        Mt5LiveExecutionEngineConnector._update_values_and_check_executions_and_fills
    )

    def _patched_update_check(self, bar_event):
        _original_update_check(self, bar_event)
        if not state.position_map:
            return
        try:
            open_positions = mt5.positions_get()
        except Exception:
            return
        if open_positions is None:
            return
        open_tickets = set(p.identifier for p in open_positions)
        for ticket in list(state.position_map.keys()):
            if ticket in open_tickets or ticket in state.detected_closes:
                continue
            deals = mt5.history_deals_get(position=ticket)
            if not deals:
                for _ in range(20):
                    sleep(0.05)
                    deals = mt5.history_deals_get(position=ticket)
                    if deals:
                        break
            if deals:
                for deal in deals:
                    if deal.entry == 1:  # OUT
                        state.detected_closes.add(ticket)
                        self._generate_and_put_fill_event(
                            trade_deal=deal, events_queue=self.events_queue
                        )
                        break

    Mt5LiveExecutionEngineConnector._update_values_and_check_executions_and_fills = (
        _patched_update_check
    )


# =============================================================================
# Filename Patch — Cambia {symbol}.csv a {symbol}_{suffix}.csv
# =============================================================================

def apply_filename_patch(use_s1: bool = False):
    """
    Parchea el CSVDataProvider para que:
      - Lea {symbol}_{base_timeframe}.csv en lugar de {symbol}.csv
      - Si use_s1=True, cambia every="1m" por every=self.base_timeframe
    Se aplica siempre en BACKTEST.
    """
    import inspect
    import textwrap
    from pyeventbt.data_provider.connectors.csv_data_connector import CSVDataProvider

    src = textwrap.dedent(inspect.getsource(CSVDataProvider._open_convert_csv_files))
    src_modified = src.replace(
        'f"{symbol}.csv"',
        'f"{symbol}_" + self.base_timeframe.replace("min", "m") + ".csv"',
    )
    if use_s1:
        src_modified = src_modified.replace(
            'every="1m"',
            "every=self._timeframe_to_duration(self.base_timeframe)",
        )

    csv_mod = inspect.getmodule(CSVDataProvider)
    csv_globals = dict(csv_mod.__dict__)
    compiled = compile(src_modified, "<patched_open_convert_csv_files>", "exec")
    exec(compiled, csv_globals)
    CSVDataProvider._open_convert_csv_files = csv_globals["_open_convert_csv_files"]


# =============================================================================
# S1 Patch — Habilita resolución de 1 segundo en el framework
# =============================================================================

def apply_s1_patch():
    """
    Parchea el framework para soportar timeframes de 1 segundo (S1).

    Modificaciones:
      1. Añade StrategyTimeframes.S1 = '1s'
      2. Parchea to_timedelta() para '1s' -> timedelta(seconds=1)
      3. Parchea __lt__ / __gt__ para comparar correctamente '1s' con otros TFs
      4. Parchea CSVDataProvider._timeframe_to_duration() para sufijo 's'
      5. Parchea CSVDataProvider._parse_timeframe_to_minutes() para sufijo 's'
      (el cambio de every="1m" y filename se maneja en apply_filename_patch)
    """
    from datetime import timedelta
    from functools import lru_cache

    # ── 1. StrategyTimeframes.S1 (member real) ───────────────────────────
    from pyeventbt.strategy.core.strategy_timeframes import StrategyTimeframes
    _s1_member = str.__new__(StrategyTimeframes, "1s")
    _s1_member._name_ = "S1"
    _s1_member._value_ = "1s"
    _s1_member.__objclass__ = StrategyTimeframes
    type.__setattr__(StrategyTimeframes, "_member_map_",
                     {**StrategyTimeframes._member_map_, "S1": _s1_member})
    type.__setattr__(StrategyTimeframes, "_value2member_map_",
                     {**StrategyTimeframes._value2member_map_, "1s": _s1_member})
    type.__setattr__(StrategyTimeframes, "S1", _s1_member)

    # ── 2. to_timedelta() ────────────────────────────────────────────────
    _orig_timedelta = StrategyTimeframes.to_timedelta
    def _patched_to_timedelta(self):
        if self.value == "1s":
            return timedelta(seconds=1)
        return _orig_timedelta(self)
    StrategyTimeframes.to_timedelta = _patched_to_timedelta

    # ── 3. __lt__ / __gt__ (needed for sort()) ────────────────────────────
    def _parse_tf_duration(tf_val) -> timedelta:
        """Convierte cualquier string de timeframe a timedelta."""
        if tf_val == "1s":
            return timedelta(seconds=1)
        try:
            return StrategyTimeframes(tf_val).to_timedelta()
        except (ValueError, TypeError):
            return timedelta.max  # fallback: poner al final

    _orig_lt = StrategyTimeframes.__lt__
    def _patched_lt(self, other):
        if isinstance(other, StrategyTimeframes):
            return _orig_lt(self, other)
        if isinstance(other, str):
            return self.to_timedelta() < _parse_tf_duration(other)
        return NotImplemented
    StrategyTimeframes.__lt__ = _patched_lt

    _orig_gt = StrategyTimeframes.__gt__
    def _patched_gt(self, other):
        if isinstance(other, StrategyTimeframes):
            return _orig_gt(self, other)
        if isinstance(other, str):
            return self.to_timedelta() > _parse_tf_duration(other)
        return NotImplemented
    StrategyTimeframes.__gt__ = _patched_gt

    # ── 4. CSVDataProvider._timeframe_to_duration ────────────────────────
    from pyeventbt.data_provider.connectors.csv_data_connector import CSVDataProvider

    _orig_t2d = CSVDataProvider._timeframe_to_duration
    @lru_cache(maxsize=None)
    def _patched_t2d(self, tf: str) -> str:
        if tf.endswith("s") and not any(tf.endswith(u) for u in ["min", "H", "h", "D", "B", "W", "M"]):
            qty = int(tf[:-1]) if tf[:-1].isdigit() else 1
            return f"{qty}s"
        return _orig_t2d(self, tf)
    CSVDataProvider._timeframe_to_duration = _patched_t2d

    # ── 5. CSVDataProvider._parse_timeframe_to_minutes ───────────────────
    _orig_ptm = CSVDataProvider._parse_timeframe_to_minutes
    @lru_cache(maxsize=None)
    def _patched_ptm(self, tf: str) -> int:
        if tf.endswith("s") and not any(tf.endswith(u) for u in ["min", "H", "h", "D", "B", "W", "M"]):
            qty = int(tf[:-1]) if tf[:-1].isdigit() else 1
            return qty  # devuelve segundos (solo usado para comparar boundaries)
        return _orig_ptm(self, tf)
    CSVDataProvider._parse_timeframe_to_minutes = _patched_ptm

    # ── 6. every="1m" se cambia en apply_filename_patch(use_s1=True) ─────

    # Hacemos una comprobación de que los parches funcionaron.
    test_tf = CSVDataProvider._timeframe_to_duration
    assert test_tf(None, "1s") == "1s", "S1 patch: _timeframe_to_duration('1s') failed"
    assert test_tf(None, "1min") == "1m", "S1 patch: _timeframe_to_duration('1min') failed"
    print("[PATCH] S1 resolution enabled: StrategyTimeframes.S1 = '1s'")


def apply_close_partial_patch():
    """
    Parchea ExecutionEngineService.close_position para aceptar partial_volume.
    La infraestructura del conector ya lo soporta, pero el service layer no lo expone.
    """
    from pyeventbt.execution_engine.services.execution_engine_service import ExecutionEngine

    _orig_close_position = ExecutionEngine.close_position

    def _patched_close_position(self, position_ticket: int, partial_volume=None):
        if partial_volume is not None and partial_volume > 0:
            return self.EXECUTION_ENGINE.close_position(position_ticket, partial_volume=partial_volume)
        return _orig_close_position(self, position_ticket)

    ExecutionEngine.close_position = _patched_close_position
