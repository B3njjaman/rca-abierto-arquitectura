"""Registro de lo que cuesta cada paso: tiempo de máquina, tokens y dinero.

Todo se anota en `consumo.jsonl` dentro de la carpeta de trabajo, una línea por
medición. Lo que no se puede medir no se inventa: un campo sin dato queda en cero
y `resumen` lo dice.
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

ARCHIVO = "consumo.jsonl"


@dataclass
class Medicion:
    tipo: str  # "local" (código nuestro) o "modelo" (llamada a un LLM)
    etiqueta: str
    modelo: str = ""
    esfuerzo: str = ""
    tokens_entrada: int = 0
    tokens_salida: int = 0
    tokens_cache_escritos: int = 0
    tokens_cache_leidos: int = 0
    costo_usd: float = 0.0
    seg_pared: float = 0.0
    seg_cpu: float = 0.0
    fecha: str = ""


def registrar(carpeta: Path, medicion: Medicion) -> None:
    medicion.fecha = medicion.fecha or datetime.now(timezone.utc).isoformat(timespec="seconds")
    carpeta.mkdir(parents=True, exist_ok=True)
    with (carpeta / ARCHIVO).open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(medicion), ensure_ascii=False) + "\n")


@contextmanager
def medir(carpeta: Path, etiqueta: str):
    """Mide el tiempo de pared y de CPU de este proceso mientras corre el bloque."""
    pared, cpu = time.perf_counter(), time.process_time()
    try:
        yield
    finally:
        registrar(carpeta, Medicion(
            tipo="local", etiqueta=etiqueta,
            seg_pared=round(time.perf_counter() - pared, 3),
            seg_cpu=round(time.process_time() - cpu, 3),
        ))


def leer_mediciones(carpeta: Path) -> list[Medicion]:
    ruta = carpeta / ARCHIVO
    if not ruta.exists():
        return []
    mediciones = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if linea.strip():
            mediciones.append(Medicion(**json.loads(linea)))
    return mediciones


def resumen(carpeta: Path) -> dict:
    """Totales y desglose por etiqueta. Los tokens de caché se separan de los de entrada."""
    mediciones = leer_mediciones(carpeta)
    por_etiqueta: dict[str, dict] = {}
    total = {"llamadas_modelo": 0, "tokens_entrada": 0, "tokens_salida": 0, "tokens_cache_escritos": 0,
             "tokens_cache_leidos": 0, "costo_usd": 0.0, "seg_pared": 0.0, "seg_cpu": 0.0}
    for m in mediciones:
        fila = por_etiqueta.setdefault(m.etiqueta, {
            "tipo": m.tipo, "modelo": m.modelo, "veces": 0, "tokens_entrada": 0, "tokens_salida": 0,
            "tokens_cache_escritos": 0, "tokens_cache_leidos": 0, "costo_usd": 0.0, "seg_pared": 0.0, "seg_cpu": 0.0,
        })
        fila["veces"] += 1
        for campo in ("tokens_entrada", "tokens_salida", "tokens_cache_escritos", "tokens_cache_leidos",
                      "costo_usd", "seg_pared", "seg_cpu"):
            valor = getattr(m, campo)
            fila[campo] += valor
            total[campo] += valor
        if m.tipo == "modelo":
            total["llamadas_modelo"] += 1
    for fila in (*por_etiqueta.values(), total):
        fila["costo_usd"] = round(fila["costo_usd"], 6)
        fila["seg_pared"] = round(fila["seg_pared"], 3)
        fila["seg_cpu"] = round(fila["seg_cpu"], 3)
    return {"total": total, "por_etiqueta": por_etiqueta, "mediciones": len(mediciones)}
