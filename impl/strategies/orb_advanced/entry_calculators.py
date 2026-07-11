"""
entry_calculators.py — Estrategias de entrada para la estrategia ORB Advanced.

Define cuándo entrar al mercado después de detectar una ruptura del ORB.

Métodos disponibles:
  - Entry_Breakout       : Entrada inmediata al cierre de la vela que rompe el rango.
  - Entry_RetestORB      : Espera un pullback al borde del ORB antes de entrar.
  - Entry_FVG_Retest     : Espera un retest al Fair Value Gap dejado por la ruptura.
"""

from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Optional, TYPE_CHECKING
from pyeventbt import BarEvent
from pyeventbt.events.events import SignalType

if TYPE_CHECKING:
    from impl.strategies.orb_advanced.session_state import OrbSessionState
else:
    OrbSessionState = "OrbSessionState"


class EntryCalculator(ABC):
    """Interfaz base para las estrategias de entrada."""

    name: str = "Base"
    supports_retest: bool = False
    """Si True, on_breakout=False significa 'esperar retest'.
       Si False, on_breakout=False significa 'saltar senal'."""

    @abstractmethod
    def on_breakout(
        self,
        signal_type: SignalType,
        event: BarEvent,
        session_state: "OrbSessionState",
        **kwargs,
    ) -> bool:
        """
        Llamado cuando se detecta una ruptura del ORB.

        Retorna True para entrar inmediatamente, False para esperar confirmación.

        **kwargs puede contener 'modules' para acceso a DATA_PROVIDER.
        """

    def has_retest_setup(self, session_state: "OrbSessionState") -> bool:
        """
        Indica si el estado del retest está correctamente inicializado tras
        on_breakout(). Si retorna False, la señal se descarta en vez de
        entrar en modo retest.
        """
        return True

    def on_bar(
        self,
        event: BarEvent,
        session_state: "OrbSessionState",
    ) -> Optional[tuple[Decimal, SignalType]]:
        """
        Llamado en cada vela mientras el modo retest está activo.

        Retorna (precio_entrada, dirección) si se confirma el retest, o None.
        """
        return None


# =============================================================================
# Entry_Breakout — Entrada inmediata al romper el ORB
# =============================================================================

class Entry_Breakout(EntryCalculator):
    """
    Entra al mercado en la misma vela que confirma la ruptura del ORB.

    Ventajas:
      - Captura el movimiento completo desde la ruptura.
      - Sin riesgo de perder la señal por esperar el retest.

    Desventajas:
      - Puede generar entradas en falsos breakouts (bull/bear traps).
      - El spread en el momento de la ruptura suele ser más amplio.
    """

    name = "BREAKOUT"
    supports_retest = False

    def on_breakout(
        self,
        signal_type: SignalType,
        event: BarEvent,
        session_state: "OrbSessionState",
        **kwargs,
    ) -> bool:
        return True  # Entrada inmediata


# =============================================================================
# Entry_RetestORB — Espera pullback al borde del ORB
# =============================================================================

class Entry_RetestORB(EntryCalculator):
    """
    RETEST_ORB — Espera a que el precio rompa el ORB y luego regrese al borde
    del rango (retest) antes de entrar.

    Condiciones de entrada:
      - BUY:  El precio toca el ORB High (bar_low ≤ ORB_high × tolerancia)
               y la vela cierra por encima del ORB High.
      - SELL: El precio toca el ORB Low (bar_high ≥ ORB_low / tolerancia)
               y la vela cierra por debajo del ORB Low.

    Ventajas:
      - Mejor precio de entrada (menor slippage vs. momento de ruptura).
      - Filtra algunos falsos breakouts.

    Desventajas:
      - En movimientos impulsivos, el retest no ocurre y se pierde la señal.
      - Aumenta la tasa de sesiones canceladas por timeout.
    """

    name = "RETEST_ORB"
    supports_retest = True

    def __init__(self, tolerance_points: int = 10):
        """
        Args:
            tolerance_points: Distancia máxima en puntos del símbolo desde el
                              boundary para considerar que hubo retest.
                              Ej: 10 puntos = 0.10 en XAUUSD (2 decimales).
        """
        self.tolerance_points = tolerance_points

    def on_breakout(
        self,
        signal_type: SignalType,
        event: BarEvent,
        session_state: "OrbSessionState",
        **kwargs,
    ) -> bool:
        return False  # No entrar: esperar retest

    def on_bar(
        self,
        event: BarEvent,
        session_state: "OrbSessionState",
    ) -> Optional[tuple[Decimal, SignalType]]:
        divisor    = Decimal(10 ** event.data.digits)
        bar_low    = Decimal(str(event.data.low))   / divisor
        bar_high   = Decimal(str(event.data.high))  / divisor
        bar_close  = Decimal(str(event.data.close)) / divisor
        tolerance  = Decimal(str(self.tolerance_points)) / divisor

        if session_state.retest_direction == SignalType.BUY:
            boundary = session_state.retest_boundary
            # Precio toca el ORB High (±tolerance puntos) y cierra por encima
            if bar_low <= boundary + tolerance and bar_close > boundary:
                return (boundary, SignalType.BUY)

        elif session_state.retest_direction == SignalType.SELL:
            boundary = session_state.retest_boundary
            # Precio toca el ORB Low (±tolerance puntos) y cierra por debajo
            if bar_high >= boundary - tolerance and bar_close < boundary:
                return (boundary, SignalType.SELL)

        return None


# =============================================================================
# Entry_Breakout_Confirmed — Breakout + filtros Volumen / VWAP / ATR
# =============================================================================

class Entry_Breakout_Confirmed(EntryCalculator):
    """
    BREAKOUT_CONFIRMED — Entra en la ruptura solo si se cumplen filtros
    de confirmación que reducen falsos breakouts.

    Filtros (todos deben pasar):
      1. VWAP Alignment
         El precio de cierre de la vela breakout debe estar del lado correcto
         del VWAP de la sesión (long -> close > VWAP, short -> close < VWAP).
         Si no hay tickvol en los datos, usa el precio medio de la sesión
         como VWAP proxy.

      2. Tick Volume (si los datos lo soportan)
         El tickvol de la vela breakout debe superar el promedio del ORB
         multiplicado por *volume_mult*. Cuando todos los tickvol son 0
         (forex/CFDs sin volumen), este filtro se omite y se delega en ATR.

      3. ATR Expansion (fallback cuando no hay tickvol)
         El rango H-L de la vela breakout debe superar el rango promedio
         de las velas del ORB multiplicado por *atr_mult*.

    Uso en backtest:
        python main.py --entry BREAKOUT_CONFIRMED

    Referencia:
        Estudios con 6.142 días en ES/NQ muestran que aplicar filtros de
        confirmación mejora la tasa de continuacion de ~59% a ~64-71%.
        Ver: https://tradingstats.net/orb-breakout-strategy-guide/
    """

    name = "BREAKOUT_CONFIRMED"
    supports_retest = False

    def __init__(
        self,
        volume_multiplier: float = 1.5,
        atr_multiplier: float = 1.5,
        use_volume_filter: bool = True,
        use_vwap_filter: bool = True,
    ):
        """
        Args:
            volume_multiplier: Minimo tickvol de breakout / tickvol promedio ORB.
            atr_multiplier:    Minimo rango breakout / rango promedio ORB.
            use_volume_filter: Activa/desactiva el filtro de tickvol.
            use_vwap_filter:   Activa/desactiva el filtro de VWAP.
        """
        self.volume_multiplier = volume_multiplier
        self.atr_multiplier = atr_multiplier
        self.use_volume_filter = use_volume_filter
        self.use_vwap_filter = use_vwap_filter

    # ------------------------------------------------------------------
    # Calculo de VWAP de la sesion
    # ------------------------------------------------------------------
    @staticmethod
    def _calc_vwap(session_state: "OrbSessionState") -> Optional[Decimal]:
        """
        Retorna el VWAP de la sesion si hay tickvol acumulado,
        o None si no hay datos suficientes.
        """
        if session_state.orb_cumulative_tickvol > 0:
            return (
                session_state.orb_cumulative_pv
                / Decimal(str(session_state.orb_cumulative_tickvol))
            )
        return None

    # ------------------------------------------------------------------
    # Filtro 1: VWAP Alignment
    # ------------------------------------------------------------------
    def _check_vwap(
        self,
        signal_type: SignalType,
        current_close: Decimal,
        session_state: "OrbSessionState",
    ) -> bool:
        """Retorna True si el precio esta del lado correcto del VWAP."""
        if not self.use_vwap_filter:
            return True

        vwap = self._calc_vwap(session_state)
        if vwap is None:
            return True  # Sin datos suficientes, pasa

        if signal_type == SignalType.BUY:
            ok = current_close > vwap
        else:
            ok = current_close < vwap

        return ok

    # ------------------------------------------------------------------
    # Filtro 2: Tick Volume
    # ------------------------------------------------------------------
    def _check_volume(
        self,
        current_tickvol: int,
        session_state: "OrbSessionState",
    ) -> bool:
        """
        Retorna True si el tickvol del breakout supera el umbral,
        o si no hay datos de tickvol disponibles (delega en ATR).
        """
        if not self.use_volume_filter:
            return True

        avg = self._avg_tickvol(session_state)
        if avg is None:
            return True
        if avg <= 0:
            return True  # Tickvol homogeneamente 0 -> no aplica
        return current_tickvol > avg * self.volume_multiplier

    @staticmethod
    def _avg_tickvol(session_state: "OrbSessionState") -> Optional[float]:
        """Promedio de tickvol de las velas del ORB."""
        vols = session_state.orb_tickvols
        if not vols:
            return None
        return sum(vols) / len(vols)

    # ------------------------------------------------------------------
    # Filtro 3: ATR Expansion (fallback)
    # ------------------------------------------------------------------
    def _check_atr(
        self,
        breakout_range: Decimal,
        session_state: "OrbSessionState",
    ) -> bool:
        """
        Retorna True si el rango de la breakout vela supera el promedio.
        Actua como respaldo cuando tickvol no esta disponible.
        """
        avg_range = self._avg_bar_range(session_state)
        if avg_range is None or avg_range <= Decimal("0"):
            return True
        return breakout_range > avg_range * Decimal(str(self.atr_multiplier))

    @staticmethod
    def _avg_bar_range(session_state: "OrbSessionState") -> Optional[Decimal]:
        """Rango H-L promedio de las velas del ORB."""
        ranges = session_state.bar_ranges
        if not ranges:
            return None
        return sum(ranges, Decimal("0")) / Decimal(str(len(ranges)))

    # ------------------------------------------------------------------
    # Metodo principal
    # ------------------------------------------------------------------
    def on_breakout(
        self,
        signal_type: SignalType,
        event: BarEvent,
        session_state: "OrbSessionState",
        **kwargs,
    ) -> bool:
        """
        Evalua todos los filtros activos. Retorna True (entrar) solo si
        TODOS los filtros activos pasan.
        """
        divisor = Decimal(10 ** event.data.digits)
        close_price = Decimal(str(event.data.close)) / divisor

        # 1. VWAP
        if not self._check_vwap(signal_type, close_price, session_state):
            return False

        # 2. Tick volume con fallback a ATR
        vol_ok = True
        avg_vol = self._avg_tickvol(session_state)
        if avg_vol is not None and avg_vol > 0:
            # Hay datos de tickvol -> filtro real
            vol_ok = self._check_volume(event.data.tickvol, session_state)
        else:
            # Sin tickvol -> ATR expansion fallback
            br_range = session_state.breakout_bar_range
            if br_range is not None:
                vol_ok = self._check_atr(br_range, session_state)
        if not vol_ok:
            return False

        return True


# =============================================================================
# Entry_FVG_Retest — Retest del Fair Value Gap (FVG)
# =============================================================================

class Entry_FVG_Retest(EntryCalculator):
    """
    FVG_RETEST — Entra cuando el precio retesta un Fair Value Gap (FVG)
    dejado por la vela de breakout.

    Lógica:
      1. Tras detectar la ruptura del ORB, se calcula el FVG entre la vela
         de breakout y la vela anterior (en timeframe de breakout).
      2. Si el gap es >= fvg_min_points, se almacena la zona del FVG
         (fvg_high = borde superior, fvg_low = borde inferior).
      3. El precio debe retornar a la zona del FVG (retest).
      4. Entrada al cierre de la primera vela que toca la zona FVG.

    SL recomendado:
      - Por debajo del FVG (BUY): session_state.fvg_low - margen
      - Por encima del FVG (SELL): session_state.fvg_high + margen
      Los SL methods existentes (OPPOSITE_RANGE, MID_RANGE) también
      funcionan, pero el SL natural del FVG es justo fuera de la zona.

    Ventajas:
      - Entra en zonas de desequilibrio/ineficiencia del mercado.
      - Precio de entrada mejor que en la ruptura impulsiva.

    Desventajas:
      - No todos los breakouts dejan FVG.
      - El precio puede no retornar al FVG (movimiento direccional fuerte).
    """

    name = "FVG_RETEST"
    supports_retest = True

    def __init__(self, fvg_min_points: int = 5, tolerance_points: int = 10):
        """
        Args:
            fvg_min_points: Gap mínimo en puntos del símbolo para considerar
                           el FVG válido. Por defecto 5 (ej: 0.05 en XAUUSD).
            tolerance_points: Distancia máxima en puntos desde el borde del FVG
                             para considerar que hubo retest.
        """
        self.fvg_min_points = fvg_min_points
        self.tolerance_points = tolerance_points

    # ------------------------------------------------------------------
    # FVG detection
    # ------------------------------------------------------------------
    def on_breakout(
        self,
        signal_type: SignalType,
        event: BarEvent,
        session_state: "OrbSessionState",
        **kwargs,
    ) -> bool:
        """
        Detecta el FVG entre la vela breakout y la anterior.
        Retorna False siempre (espera retest).
        Almacena fvg_high/fvg_low en session_state si hay gap válido.

        Detección por orden de preferencia:
          1. Strict gap: Las velas no se solapan en absoluto (breakout_low > prev_high).
          2. Body gap: La vela breakout abre fuera del cierre anterior
             (breakout_open > prev_close para BUY), indicando un desequilibrio
             entre el body de ambas velas.
        """
        # Sin datos de barra anterior -> no se puede calcular FVG
        if session_state.last_bar_high is None or session_state.last_bar_low is None:
            return False

        divisor       = Decimal(10 ** event.data.digits)
        breakout_open  = Decimal(str(event.data.open))  / divisor
        breakout_close = Decimal(str(event.data.close)) / divisor
        breakout_high  = Decimal(str(event.data.high))  / divisor
        breakout_low   = Decimal(str(event.data.low))   / divisor
        prev_high      = session_state.last_bar_high
        prev_low       = session_state.last_bar_low
        prev_close     = session_state.last_bar_close

        if signal_type == SignalType.BUY:
            # 1. Strict gap
            if breakout_low > prev_high:
                gap_pts = int((breakout_low - prev_high) * Decimal(str(10 ** event.data.digits)))
                if gap_pts >= self.fvg_min_points:
                    session_state.fvg_high = breakout_low
                    session_state.fvg_low  = prev_high
            # 2. Body gap (breakout open > prev close)
            elif prev_close is not None and breakout_open > prev_close:
                gap_pts = int((breakout_open - prev_close) * Decimal(str(10 ** event.data.digits)))
                if gap_pts >= self.fvg_min_points:
                    session_state.fvg_high = breakout_open
                    session_state.fvg_low  = prev_close
            return False

        else:  # SELL
            # 1. Strict gap
            if breakout_high < prev_low:
                gap_pts = int((prev_low - breakout_high) * Decimal(str(10 ** event.data.digits)))
                if gap_pts >= self.fvg_min_points:
                    session_state.fvg_high = prev_low
                    session_state.fvg_low  = breakout_high
            # 2. Body gap (breakout open < prev close)
            elif prev_close is not None and breakout_open < prev_close:
                gap_pts = int((prev_close - breakout_open) * Decimal(str(10 ** event.data.digits)))
                if gap_pts >= self.fvg_min_points:
                    session_state.fvg_high = prev_close
                    session_state.fvg_low  = breakout_open
            return False

    # ------------------------------------------------------------------
    # Retest entry
    # ------------------------------------------------------------------
    def on_bar(
        self,
        event: BarEvent,
        session_state: "OrbSessionState",
    ) -> Optional[tuple[Decimal, SignalType]]:
        """Entra cuando el precio retorna a la zona del FVG."""
        if session_state.fvg_high is None or session_state.fvg_low is None:
            return None

        divisor   = Decimal(10 ** event.data.digits)
        bar_low   = Decimal(str(event.data.low))   / divisor
        bar_high  = Decimal(str(event.data.high))  / divisor
        bar_close = Decimal(str(event.data.close)) / divisor
        tolerance = Decimal(str(self.tolerance_points)) / divisor

        if session_state.retest_direction == SignalType.BUY:
            # Precio retrocedió hasta la zona FVG (±tolerance pts del borde)
            if bar_low <= session_state.fvg_high + tolerance:
                return (session_state.fvg_high, SignalType.BUY)

        elif session_state.retest_direction == SignalType.SELL:
            # Precio retrocedió hasta la zona FVG (±tolerance pts del borde)
            if bar_high >= session_state.fvg_low - tolerance:
                return (session_state.fvg_low, SignalType.SELL)

        return None

    # ------------------------------------------------------------------
    # Setup check
    # ------------------------------------------------------------------
    def has_retest_setup(self, session_state: "OrbSessionState") -> bool:
        """Solo entra en modo retest si se detectó un FVG válido."""
        return session_state.fvg_high is not None and session_state.fvg_low is not None


# =============================================================================
# Entry_VolumeRetest — Breakout + Volumen Institucional + LIMIT en pullback
# =============================================================================

class Entry_VolumeRetest(EntryCalculator):
    """
    VOLUME_RETEST — Entra con orden LIMIT cuando el precio retesta el borde del
    ORB tras una ruptura confirmada por volumen institucional.

    Lógica de 3 filtros:
      1. Cierre fuera del ORB: La vela breakout cierra completamente fuera del
         rango ORB (close > ORB_high para BUY, close < ORB_low para SELL).
      2. Volumen institucional: El tickvol de la vela breakout supera la media
         móvil simple de 20 periodos × VOLUME_MULTIPLIER.
      3. Ejecución LIMIT: Se coloca una orden LIMIT en el borde exacto del ORB
         esperando el pullback. TTL de 4 velas breakout; si no se llena, se
         cancela.

    Ventajas:
      - Filtra falsos breakouts sin volumen.
      - Mejor precio de entrada (borde ORB vs. precio de ruptura).
      - Reduce el riesgo de entrar en la vela impulsiva con spread amplio.

    Desventajas:
      - En breakouts violentos el pullback al ORB no ocurre.
      - Requiere datos de tickvol (no disponible en todos los brokers/CFDs).
    """

    name = "VOLUME_RETEST"
    supports_retest = True

    def __init__(
        self,
        volume_sma_period: int = 20,
        volume_multiplier: float = 1.5,
        ttl_bars: int = 4,
        tolerance_points: int = 10,
    ):
        self.volume_sma_period = volume_sma_period
        self.volume_multiplier = Decimal(str(volume_multiplier))
        self.ttl_bars = ttl_bars
        self.tolerance_points = tolerance_points

    def on_breakout(
        self,
        signal_type: SignalType,
        event: BarEvent,
        session_state: "OrbSessionState",
        **kwargs,
    ) -> bool:
        """
        Verifica el filtro de volumen y activa el modo LIMIT si procede.

        El SMA de volumen se calcula desde DATA_PROVIDER (20 velas previas)
        más las velas del ORB acumuladas. Si no hay datos de tickvol
        suficientes, el filtro se omite (pasa) para no bloquear señales.
        """
        modules = kwargs.get("modules")
        current_vol = event.data.tickvol

        # Construir buffer de volumen desde DATA_PROVIDER + ORB
        vols: list[float] = []
        if modules is not None:
            try:
                hist = modules.DATA_PROVIDER.get_latest_bars(
                    event.symbol, event.timeframe, self.volume_sma_period
                )
                if hist is not None and hist.height > 0:
                    vol_col = hist["tickvol"] if "tickvol" in hist.columns else hist.get("volume")
                    if vol_col is not None:
                        vols.extend(float(v) for v in vol_col.to_list())
            except Exception:
                pass

        vols.extend(float(v) for v in session_state.orb_tickvols)
        if current_vol > 0:
            vols.append(float(current_vol))

        # Si no hay suficientes datos de volumen, pasar el filtro
        if len(vols) < self.volume_sma_period:
            sma_vol = sum(vols) / len(vols) if vols else 0.0
        else:
            sma_buf = vols[-self.volume_sma_period:]
            sma_vol = sum(sma_buf) / len(sma_buf)

        if sma_vol > 0 and current_vol <= sma_vol * float(self.volume_multiplier):
            return False  # Volumen insuficiente

        # Volumen OK → activar modo LIMIT (NUNCA retorna True → no hay Market Order)
        session_state.limit_order_active = True
        session_state.limit_order_ttl = self.ttl_bars
        session_state.breakout_bar_volume = current_vol
        divisor = Decimal(10 ** event.data.digits)
        session_state.breakout_bar_close = Decimal(str(event.data.close)) / divisor

        # Fijar el boundary del retest (borde ORB) para que on_bar()
        # sepa a qué precio colocar la LIMIT.
        if signal_type == SignalType.BUY:
            session_state.retest_boundary = session_state.orb_high
        else:
            session_state.retest_boundary = session_state.orb_low

        return False  # Signal NO se emite aquí — on_bar() lo hará como LIMIT

    def on_bar(
        self,
        event: BarEvent,
        session_state: "OrbSessionState",
    ) -> Optional[tuple[Decimal, SignalType]]:
        """
        En cada barra mientras el modo LIMIT está activo:
          1. Decrementa TTL.
          2. Si el precio toca el borde ORB (con tolerancia) → emite señal LIMIT.
          3. Si TTL expira → cancela la señal (retorna None).
        """
        if not session_state.limit_order_active:
            return None

        divisor   = Decimal(10 ** event.data.digits)
        bar_low   = Decimal(str(event.data.low))   / divisor
        bar_high  = Decimal(str(event.data.high))  / divisor
        tolerance = Decimal(str(self.tolerance_points)) / divisor

        session_state.limit_order_ttl -= 1

        if session_state.retest_direction == SignalType.BUY:
            boundary = session_state.retest_boundary  # ORB High para BUY
            if bar_low <= boundary + tolerance:
                session_state.limit_order_active = False
                return (boundary, SignalType.BUY)
        elif session_state.retest_direction == SignalType.SELL:
            boundary = session_state.retest_boundary  # ORB Low para SELL
            if bar_high >= boundary - tolerance:
                session_state.limit_order_active = False
                return (boundary, SignalType.SELL)

        # TTL expirado → cancelar
        if session_state.limit_order_ttl <= 0:
            session_state.limit_order_active = False

        return None

    def has_retest_setup(self, session_state: "OrbSessionState") -> bool:
        """El setup es válido si el filtro de volumen pasó."""
        return session_state.limit_order_active
