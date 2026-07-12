# ORB Advanced Strategy

Estrategia de Opening Range Breakout (ORB) con soporte para múltiples métodos de entrada, stop loss y take profit. Resolución configurable: 1 segundo (`--s1`) o 1 minuto (por defecto).

---

## 1. Data Downloader — Descarga Inteligente de Datos

Descarga ticks de Dukascopy y los resamplea a velas OHLC. Soporta descarga incremental: solo descarga los rangos faltantes sin re-descargar todo.

```
python impl/backtest/data_downloader.py --symbol XAUUSD --start YYYY-MM-DD --end YYYY-MM-DD [--tf 1s|1m] [--csv-dir RUTA] [--force]
```

### Ejemplos

```bash
# Descargar 1 mes de datos en velas de 1 minuto (Julio 2026)
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-01 --end 2026-07-31 --tf 1m

# Descargar 1 semana de datos en velas de 1 segundo
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-06 --end 2026-07-11 --tf 1s

# Descargar múltiples símbolos (NAS100) para campaña
python impl/backtest/data_downloader.py --symbol NAS100 --start 2026-07-01 --end 2026-07-31 --tf 1m

# Forzar re-descarga completa (ignora datos existentes)
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-01 --end 2026-07-11 --tf 1m --force
```

**Comportamiento inteligente:**
- Si el rango solicitado ya existe → omite descarga (`[DATA] ... Skipping download.`)
- Si faltan días al inicio → descarga solo los días faltantes y los concatena al inicio
- Si faltan días al final → descarga solo los días faltantes y los concatena al final
- Los archivos se guardan como `{symbol}_{timeframe}.csv` (ej. `XAUUSD_1m.csv`, `XAUUSD_1s.csv`)
- Ambos timeframes coexisten en el mismo directorio sin conflictos

---

## 2. Backtest Individual (Combinación Única)

Prueba una sola configuración de estrategia desde la terminal. Todos los parámetros tienen valores por defecto en `config.py`, pero pueden sobreescribirse vía CLI.

```
python impl/strategies/orb_advanced/main.py --mode BACKTEST [opciones]
```

### Opciones disponibles

| Flag | Descripción |
|------|-------------|
| `--symbols` | Símbolos separados por coma (ej. `XAUUSD,NAS100`). Default: `config.SYMBOLS` |
| `--entry` | Método de entrada: `BREAKOUT`, `RETEST_ORB`, `BREAKOUT_CONFIRMED`, `FVG_RETEST` |
| `--sl` | Método de stop loss: `OPPOSITE_RANGE`, `MID_RANGE` |
| `--tp` | Método de take profit: `FIXED`, `TRAILING` |
| `--rr` | Ratio Risk:Reward para TP fijo (ej. `1.0`, `1.5`) |
| `--start-date` | Fecha inicio (YYYY-MM-DD). Default: `config.DATA_FROM` |
| `--end-date` | Fecha fin (YYYY-MM-DD). Default: `config.DATA_TO` |
| `--s1` | Usar velas de 1 segundo para breakout (requiere datos 1s) |
| `--force-download` | Forzar re-descarga de datos antes del backtest |
| `--trailing-atr` | Multiplicador ATR para trailing stop |
| `--verbose` | Logging detallado para depuración |

### Ejemplos

```bash
# Backtest básico (default: BREAKOUT + OPPOSITE_RANGE + FIXED_1R, velas 1m)
python impl/strategies/orb_advanced/main.py --mode BACKTEST --start-date 2026-07-01 --end-date 2026-07-10

# Breakout + Mid Range + Fixed 1.5R (velas 1m)
python impl/strategies/orb_advanced/main.py --mode BACKTEST --symbols XAUUSD --start-date 2026-07-01 --end-date 2026-07-10 --entry BREAKOUT --sl MID_RANGE --tp FIXED --rr 1.5

# Retest ORB + Opposite Range + Trailing (velas 1m)
python impl/strategies/orb_advanced/main.py --mode BACKTEST --symbols XAUUSD --start-date 2026-07-01 --end-date 2026-07-10 --entry RETEST_ORB --sl OPPOSITE_RANGE --tp TRAILING --trailing-atr 2.0

# Con resolución de 1 segundo (--s1) — más preciso, más lento
python impl/strategies/orb_advanced/main.py --mode BACKTEST --symbols XAUUSD --start-date 2026-07-01 --end-date 2026-07-10 --entry BREAKOUT --sl OPPOSITE_RANGE --tp FIXED --rr 1.0 --s1

# Forzar descarga de datos antes de ejecutar
python impl/strategies/orb_advanced/main.py --mode BACKTEST --symbols XAUUSD --start-date 2026-07-01 --end-date 2026-07-10 --force-download --s1

# NAS100 con breakout confirmado
python impl/strategies/orb_advanced/main.py --mode BACKTEST --symbols NAS100 --start-date 2026-07-01 --end-date 2026-07-10 --entry BREAKOUT_CONFIRMED --sl OPPOSITE_RANGE --tp FIXED --rr 1.0
```

---

## 3. Campaña Masiva (Múltiples Combinaciones)

Ejecuta todas las combinaciones de `ENTRIES × SLS × TPS` para cada símbolo y genera un reporte unificado.

Solo edita las constantes al inicio de `impl/backtest/run_backtest.py`:

```python
FROM_DATE = "2026-07-01"
TO_DATE   = "2026-07-11"
TIMEFRAME = "1m"           # "1s" o "1m"

SYMBOLS = ["XAUUSD", "NAS100"]
ENTRIES = ["BREAKOUT", "RETEST_ORB", ...]
SLS     = ["OPPOSITE_RANGE", "MID_RANGE"]
TPS     = [{"tp": "FIXED", "rr": 1.0}, ...]
```

Luego ejecuta:

```bash
python impl/backtest/run_backtest.py
```

La campaña:
1. Descarga datos para todos los símbolos según `TIMEFRAME`
2. Ejecuta cada combinación secuencialmente vía `main.py`
3. Recoge resultados de cada JSON generado por `main.py`
4. Imprime una tabla resumen al final

---

## 4. Ejemplos por Escenario

### Escenario A — Primera vez (sin datos locales)

```bash
# 1. Descargar datos históricos (1 mes, 1 minuto)
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-01 --end 2026-07-31 --tf 1m

# 2. Ejecutar backtest (usa los datos descargados automáticamente)
python impl/strategies/orb_advanced/main.py --mode BACKTEST --start-date 2026-07-01 --end-date 2026-07-10
```

### Escenario B — Quieres probar con resolución de 1 segundo

```bash
# 1. Descargar datos 1s (al menos 1 semana)
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-06 --end 2026-07-11 --tf 1s

# 2. Backtest con --s1
python impl/strategies/orb_advanced/main.py --mode BACKTEST --symbols XAUUSD --start-date 2026-07-06 --end-date 2026-07-10 --entry BREAKOUT --sl OPPOSITE_RANGE --tp FIXED --rr 1.0 --s1
```

### Escenario C — Campaña completa con descarga incluida

```bash
# Editar impl/backtest/run_backtest.py con fechas deseadas y TIMEFRAME
# Luego:
python impl/backtest/run_backtest.py
```

### Escenario D — Extender datos existentes hacia atrás o adelante

```bash
# Si ya tienes Jul 06-10 y quieres Jul 01-10 (rellena hacia atrás)
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-01 --end 2026-07-10 --tf 1m

# Si ya tienes hasta Jul 10 y quieres hasta Jul 20 (rellena hacia adelante)
python impl/backtest/data_downloader.py --symbol XAUUSD --start 2026-07-01 --end 2026-07-20 --tf 1m
```

### Escenario E — Modo Live (MetaTrader 5)

Requiere archivo `.env` en la raíz del proyecto con las credenciales de MT5.

```bash
python impl/strategies/orb_advanced/main.py --mode LIVE
```

---

## 5. Notas Técnicas

- **Datos 1s vs 1m**: La resolución 1s da entradas más precisas pero el backtest es más lento (~30s vs ~2s para 5 días). Usa 1m para campañas rápidas y 1s para análisis detallados.
- **Datos coexisten**: `XAUUSD_1s.csv` y `XAUUSD_1m.csv` pueden estar en el mismo directorio sin problema. El framework selecciona el archivo correcto según el timeframe base (1s con `--s1`, 1m sin `--s1`).
- **Sin velas falsas**: Periodos sin ticks (mercado cerrado, fines de semana) no generan velas repetidas — se filtran automáticamente.
- **Descarga única**: La primera descarga de datos históricos es lenta (descarga ticks vía Dukascopy). Las siguientes son incrementales y rápidas.

## Arquitectura Modular

| Archivo | Propósito |
|---------|-----------|
| `main.py` | Entry point CLI con argparse |
| `config.py` | Configuración base, constantes, credenciales |
| `state_manager.py` | Estado mutable de la estrategia |
| `strategy.py` | Ciclo principal de eventos, generación de señales |
| `hooks.py` | Reacciones a FillEvent y fin de backtest |
| `entry_calculators.py` | Métodos de entrada (Breakout, Retest, etc.) |
| `sl_calculators.py` | Métodos de stop loss (OppositeRange, MidRange) |
| `tp_calculators.py` | Métodos de take profit (Fixed, Trailing) |
| `patches.py` | Monkey-patches al framework PyEventBT |
