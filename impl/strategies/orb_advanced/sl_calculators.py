"""
sl_calculators.py — Calculadores de Stop Loss para la estrategia ORB Advanced.

Patrón Strategy (GoF): todas las implementaciones heredan de StopLossCalculator.
Para añadir un nuevo método de SL, crear una clase que herede de StopLossCalculator
e implementar calculate_sl().
"""

from abc import ABC, abstractmethod
from decimal import Decimal
from pyeventbt.events.events import SignalType


class StopLossCalculator(ABC):
    """Interfaz base para todos los calculadores de Stop Loss."""

    name: str = "Base"

    @abstractmethod
    def calculate_sl(
        self,
        entry_price: Decimal,
        orb_high: Decimal,
        orb_low: Decimal,
        signal_type: SignalType,
        **kwargs,
    ) -> Decimal:
        """
        Calcula el precio de Stop Loss.

        Parámetros
        ----------
        entry_price  : Precio de entrada estimado en el momento del breakout.
        orb_high     : Máximo del rango ORB.
        orb_low      : Mínimo del rango ORB.
        signal_type  : BUY o SELL.
        **kwargs     : Parámetros opcionales (volatility, bar_low, bar_high, ...).

        Retorna
        -------
        Decimal : Precio del Stop Loss.
        """


class SL_OppositeRange(StopLossCalculator):
    """
    Coloca el Stop Loss en el extremo opuesto del rango ORB:
      - BUY:  SL = ORB Low
      - SELL: SL = ORB High
    """

    name = "OPPOSITE_RANGE"

    def calculate_sl(
        self,
        entry_price: Decimal,
        orb_high: Decimal,
        orb_low: Decimal,
        signal_type: SignalType,
        **kwargs,
    ) -> Decimal:
        if signal_type == SignalType.BUY:
            return orb_low
        elif signal_type == SignalType.SELL:
            return orb_high
        return Decimal("0.0")


class SL_CandleATR(StopLossCalculator):
    """
    Coloca el Stop Loss en función de la vela de ruptura y el ATR.

    Lógica:
      - BUY:  SL = Mínimo de la vela de breakout - (ATR_14 * 0.5)
      - SELL: SL = Máximo de la vela de breakout + (ATR_14 * 0.5)

    Requiere pasar en **kwargs:
      - 'bar_low': Decimal — mínimo de la vela de breakout
      - 'bar_high': Decimal — máximo de la vela de breakout
      - 'volatility': Decimal — valor del ATR (calculado previamente)

    Ventaja: SL dinámico que se adapta a la volatilidad del breakout,
    evitando stops prematuros por ruido intrabarra (stop hunts).
    """

    name = "CANDLE_ATR"

    def __init__(self, atr_multiplier: float = 0.5):
        self.atr_mult = Decimal(str(atr_multiplier))

    def calculate_sl(
        self,
        entry_price: Decimal,
        orb_high: Decimal,
        orb_low: Decimal,
        signal_type: SignalType,
        **kwargs,
    ) -> Decimal:
        atr = kwargs.get("volatility", Decimal("0"))
        if atr <= Decimal("0"):
            return orb_low if signal_type == SignalType.BUY else orb_high

        if signal_type == SignalType.BUY:
            bar_low = kwargs.get("bar_low", entry_price)
            return bar_low - atr * self.atr_mult
        elif signal_type == SignalType.SELL:
            bar_high = kwargs.get("bar_high", entry_price)
            return bar_high + atr * self.atr_mult
        return Decimal("0.0")
