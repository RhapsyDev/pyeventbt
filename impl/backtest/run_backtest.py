"""
Backtest Runner — ORB Advanced
Ejecuta todas las combinaciones entry × SL × TP para cada símbolo por separado.
Reporte con abreviaciones, fechas y leyenda.
"""

# =============================================================================
# CONFIGURACIÓN DEL TEST
# =============================================================================
FROM_DATE = "2026-06-01"
TO_DATE   = "2026-06-02"
STRATEGY_PATH = "impl/strategies/orb_advanced/main.py"
REPORT_NAME = "orb_advanced_report"
TIMEFRAME = "1s"

SYMBOLS = ["NAS100"]

ENTRIES = ["BREAKOUT", "RETEST_ORB"]
SLS    = ["OPPOSITE_RANGE", "CANDLE_ATR"]
TPS    = [
    {"tp": "FIXED",   "rr": 1.0},
    {"tp": "FIXED",   "rr": 1.5},
    {"tp": "TRAILING", "trailing_atr": 1.0},
    {"tp": "TRAILING", "trailing_atr": 1.5},
    {"tp": "ASYMMETRIC"},
]

COMBINATIONS = []
for sym in SYMBOLS:
    for entry in ENTRIES:
        for sl in SLS:
            for tp_cfg in TPS:
                combo = {
                    "symbols": [sym],
                    "entry": entry,
                    "sl": sl,
                    "tp": tp_cfg["tp"],
                }
                if tp_cfg["tp"] == "FIXED":
                    combo["rr"] = tp_cfg["rr"]
                elif tp_cfg["tp"] == "TRAILING":
                    combo["trailing_atr"] = tp_cfg["trailing_atr"]
                COMBINATIONS.append(combo)


import os
import sys
import re
import subprocess
import json
from datetime import datetime

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VENV_PYTHON = os.path.join(BASE, "venv", "Scripts", "python.exe")
sys.path.insert(0, BASE)

from impl.strategies.orb_advanced import config # Importar config

from impl.backtest.data_downloader import ensure_backtest_data_for_symbols

HISTORICAL_DIR = os.path.join(BASE, "impl", "backtest", "historical_data")


def download_all_data(timeframe: str = TIMEFRAME):
    """Descarga datos de todos los símbolos de todas las combinaciones."""
    all_symbols = set()
    for combo in COMBINATIONS:
        for sym in combo.get("symbols", []):
            all_symbols.add(sym)
    start = datetime.strptime(FROM_DATE, "%Y-%m-%d")
    end   = datetime.strptime(TO_DATE,   "%Y-%m-%d")
    print(f"  Descargando datos: {len(all_symbols)} simbolos, {FROM_DATE} -> {TO_DATE}, tf={timeframe}")
    ensure_backtest_data_for_symbols(
        symbols=list(all_symbols),
        start_date=start,
        end_date=end,
        csv_dir=HISTORICAL_DIR,
        force=True,
        timeframe=timeframe,
    )
    print()


def _json_path(label: str) -> str:
    """Ruta al JSON que main.py escribe tras cada backtest."""
    return os.path.join(BASE, "impl", "backtest", "results", f"{label}.json")


def parse_json(label: str) -> dict:
    """Lee el JSON que main.py exportó después del backtest."""
    path = _json_path(label)
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


_SHORT = {
    "BREAKOUT":           "BO",
    "RETEST_ORB":         "RO",
    "BREAKOUT_CONFIRMED": "BC",
    "FVG_RETEST":         "FG",
    "OPPOSITE_RANGE":     "OR",
    "MID_RANGE":          "MD",
}


def label_from_combo(combo: dict) -> str:
    """Genera etiqueta = nombre del archivo JSON que main.py escribe."""
    sym = combo["symbols"][0]
    tp_str = ""
    if combo["tp"] == "FIXED":
        tp_str = f"FIXED_{combo['rr']}R"
    elif combo["tp"] == "TRAILING":
        tp_str = f"TRAILING_{combo.get('trailing_atr',1.5)}xATR"
    elif combo["tp"] == "ASYMMETRIC":
        tp_str = f"ASYM_{config.ASYMMETRIC_PARTIAL_R}R_TR{config.ASYMMETRIC_TRAIL_ATR}x" # Usar valores de config.py
    return f"{sym}_{combo['entry']}_{combo['sl']}_{tp_str}"


def format_table(results: list, title: str, from_date: str, to_date: str) -> str:
    """Tabla con abreviaciones, fechas y ancho fijo."""
    cols = [
        ("#", 3), ("Sym", 7), ("Ent", 3), ("SL", 3), ("TP", 4),
        ("Trad", 5), ("TP", 3), ("SL", 3), ("WR%", 5),
        ("Net", 10), ("PF", 6), ("DD%", 6), ("Fees", 7),
    ]
    total_w = sum(w + 1 for _, w in cols)

    lines = []
    lines.append("=" * total_w)
    lines.append(f"  {title}  [{from_date} -> {to_date}]")
    lines.append(f"  Combos: {len(results)}")
    lines.append("=" * total_w)

    hdr = "    " + " ".join(n.rjust(w) if n not in ("#", "Sym", "Ent", "SL", "TP") else n.ljust(w) for n, w in cols)
    lines.append(hdr)
    lines.append("  " + "-" * (total_w - 2))

    for i, r in enumerate(results):
        sym = r["symbols"][0]
        e = _SHORT.get(r["entry"], r["entry"])
        s = _SHORT.get(r["sl"], r["sl"])
        tp = r["tp"]
        if tp == "FIXED":
            tp_code = f"R{int(r['rr']*10)}"
        else:
            atr = r.get("trailing_atr", 1.5)
            tp_code = f"T{int(atr*10)}"

        vals = [
            str(i + 1).ljust(3),
            sym.ljust(7),
            e.ljust(3),
            s.ljust(3),
            tp_code.ljust(4),
            str(r.get("trades", 0)).rjust(5),
            str(r.get("tp_count", 0)).rjust(3),
            str(r.get("sl_count", 0)).rjust(3),
            f"{r.get('winrate', 0.0):.1f}%".rjust(5),
            f"${r.get('net', 0):+,.0f}".rjust(10),
            f"{r.get('profit_factor', 0):.2f}".rjust(6),
            f"{r.get('max_dd_pct', 0):.1f}%".rjust(6),
            f"${r.get('fees', 0):,.0f}".rjust(7),
        ]
        lines.append("    " + " ".join(vals))

    lines.append("=" * total_w)
    return "\n".join(lines)


def format_legend() -> str:
    lines = ["", "  LEGENDA:"]
    lines.append("    Entries:  BO=Breakout  RO=RetestORB  BC=BreakoutConfirmed  FG=FVG_Retest")
    lines.append("    SL:       OR=OppositeRange  MD=MidRange")
    lines.append("    TP:       R10=Fixed 1:1  R15=Fixed 1:1.5  T15=Trailing 1.5xATR  T20=Trailing 2.0xATR")
    return "\n".join(lines)


def format_summary(results: list) -> str:
    """Mejores y peores métricas."""
    valid = [r for r in results if "net" in r]
    if not valid:
        return ""

    best_net = max(valid, key=lambda x: x["net"])
    worst_net = min(valid, key=lambda x: x["net"])
    best_wr = max(valid, key=lambda x: x.get("winrate", 0))
    best_pf = max(valid, key=lambda x: x.get("profit_factor", 0))
    best_exp = max(valid, key=lambda x: x.get("expectancy", 0))

    def get_name(r):
        tp_str = r.get('tp', '')
        if tp_str == "FIXED" and "rr" in r:
            tp_str = f"FX_{r['rr']}R"
        elif tp_str == "TRAILING":
            atr = r.get("trailing_atr", 1.5)
            tp_str = f"TR_{atr}x"
        elif tp_str == "ASYMMETRIC":
            tp_str = f"ASYM_{config.ASYMMETRIC_PARTIAL_R}R_TR{config.ASYMMETRIC_TRAIL_ATR}x" # Usar valores de config.py
        return f"{r['symbols'][0]}_{_SHORT.get(r.get('entry','?'),'?')}_{_SHORT.get(r.get('sl','?'),'?')}_{tp_str}"

    return "\n".join([
        f"  BEST NET      : {get_name(best_net)}  Net=${best_net['net']:+,.0f}  WR={best_net.get('winrate',0):.1f}%",
        f"  WORST NET     : {get_name(worst_net)}  Net=${worst_net['net']:+,.0f}  WR={worst_net.get('winrate',0):.1f}%",
        f"  BEST WIN RATE : {get_name(best_wr)}  WR={best_wr.get('winrate',0):.1f}%  Net=${best_wr['net']:+,.0f}",
        f"  BEST PROF.FACT: {get_name(best_pf)}  PF={best_pf.get('profit_factor',0):.2f}  Net=${best_pf['net']:+,.0f}",
        f"  BEST EXPECT.  : {get_name(best_exp)}  E={best_exp.get('expectancy',0):+.2f}  Net=${best_exp['net']:+,.0f}",
    ])


def main():
    print(f"\n  Campaign: {REPORT_NAME}")
    print(f"  Strategy: {STRATEGY_PATH}")
    print(f"  Dates:    {FROM_DATE} to {TO_DATE}")
    print(f"  Combos:   {len(COMBINATIONS)}")
    print(f"{'='*70}\n")

    download_all_data()

    results = []
    out_dir = os.path.join(BASE, "impl", "backtest", "results", REPORT_NAME)
    os.makedirs(out_dir, exist_ok=True)

    for idx, combo in enumerate(COMBINATIONS):
        label = label_from_combo(combo)
        print(f"\n{'='*70}")
        print(f"  [{idx+1}/{len(COMBINATIONS)}] {label}")
        print(f"{'='*70}")

        cmd = [VENV_PYTHON, STRATEGY_PATH, "--mode", "BACKTEST",
               "--start-date", FROM_DATE, "--end-date", TO_DATE, "--1s"]

        if "symbols" in combo and combo["symbols"]:
            cmd.extend(["--symbols", ",".join(combo["symbols"])])
        if "entry" in combo:
            cmd.extend(["--entry", str(combo["entry"])])
        if "sl" in combo:
            cmd.extend(["--sl", str(combo["sl"])])
        if "tp" in combo:
            cmd.extend(["--tp", str(combo["tp"])])
        if "rr" in combo:
            cmd.extend(["--rr", str(combo["rr"])])
        if "trailing_atr" in combo:
            cmd.extend(["--trailing-atr", str(combo["trailing_atr"])])

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=BASE)
            output = proc.stdout + proc.stderr
        except subprocess.TimeoutExpired:
            output = ""

        parsed = parse_json(label)
        m = re.search(r"Total Fees:\s+-?(\d+\.\d+)", output)
        if m:
            parsed["fees"] = float(m.group(1))
            if "net" in parsed and "gross" in parsed and parsed["net"] == parsed["gross"]:
                parsed["net"] = round(parsed["gross"] - parsed["fees"], 2)
        parsed.update(combo)
        results.append(parsed)

        net = parsed.get("net", 0)
        wr = parsed.get("winrate", 0.0)
        fees = parsed.get("fees", 0.0)
        print(f"  Days={parsed.get('days','?')}  Trades={parsed.get('trades','?')}  "
              f"TPs={parsed.get('tp_count','?')}  SLs={parsed.get('sl_count','?')}  "
              f"WR={wr:.1f}%  Net=${net:+.2f}  "
              f"Fees=${fees:.2f}")

    print(f"\n{'='*70}")
    table_str = format_table(results, title=REPORT_NAME.upper(), from_date=FROM_DATE, to_date=TO_DATE)
    print(table_str)
    legend_str = format_legend()
    print(legend_str)
    print()
    summary_str = format_summary(results)
    print(summary_str)

    txt_path = os.path.join(out_dir, f"{REPORT_NAME}.txt")
    full = table_str + "\n" + legend_str + "\n\n" + summary_str + "\n"
    with open(txt_path, "w") as f:
        f.write(full)
    print(f"\n  Saved: {txt_path}")


if __name__ == "__main__":
    main()
