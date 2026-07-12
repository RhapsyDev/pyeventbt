# Data Downloader — Dukascopy OHLC

Descarga datos OHLC desde Dukascopy con resampleo a **1s** o **1m** y
**actualización incremental**: solo descarga los rangos faltantes en el CSV.

## Formato de salida

Los archivos se guardan en `historical_data/` con el formato
`{SÍMBOLO}_{TIMEFRAME}.csv` (sin cabecera):

```
2026.07.08,00:00:00,29070.04,29088.59,29034.909,29038.414,1946399,1946399,0
```

| Col | Contenido |
| --- | --------- |
| 1-2 | Fecha y hora UTC (`%Y.%m.%d %H:%M:%S`) |
| 3-6 | OHLC (precios con precisión completa de Dukascopy) |
| 7-8 | Volumen repetido (formato PyEventBT) |
| 9   | `0` fijo |

## Comandos de ejemplo

```bash
# Descarga completa de XAUUSD a 1m (Jul 8-10, 2026)
python data_downloader.py --symbol XAUUSD --start 2026-07-08 --end 2026-07-10 --tf 1m

# Descarga completa de NAS100 a 1s
python data_downloader.py --symbol NAS100 --start 2026-07-08 --end 2026-07-10 --tf 1s

# Incremental: solo baja lo que falta en el CSV existente
python data_downloader.py --symbol XAUUSD --start 2026-07-01 --end 2026-07-15 --tf 1m

# Forzar redescarga completa (ignora datos existentes)
python data_downloader.py --symbol BTCUSD --start 2026-01-01 --end 2026-07-12 --tf 1m --force
```

## Cómo funciona

Cada ejecución ...

1. **Lee** el CSV existente para encontrar el rango de timestamps (`min`, `max`).
2. **Calcula los gaps**: si `start` es anterior al mínimo existente → gap pasado;
   si `end` es posterior al máximo existente → gap futuro.
3. **Descarga solo esos gaps** desde Dukascopy, sin tocar los datos que ya están.
4. **Fusiona** datos nuevos + existentes, elimina duplicados (conserva el último),
   ordena y guarda.

No se descarga nada si el rango solicitado ya está completamente cubierto.
No hay redondeo de precios ni truncamiento.
