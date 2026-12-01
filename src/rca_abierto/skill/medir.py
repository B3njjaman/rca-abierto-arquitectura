"""Mide tres métodos sobre validación. Nunca abre prueba: solo se nombran entrenamiento y validación."""
from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .. import consumo
from . import metricas, modelo as modelo_local
from .construir import verificar_salida_fuera_del_repo
from .normalizar import normalizar_texto

# Los únicos conjuntos que este módulo sabe leer. `prueba` no está y no se puede pedir.
LEIBLES = ("entrenamiento", "validacion")
METODOS = ("mayoria_global", "mayoria_por_ubicacion", "clasificador")
OBJETIVOS = ("tipo", "subtipo", "tipo_subtipo")


def leer_conjunto(carpeta: Path, nombre: str) -> list[dict]:
    if nombre not in LEIBLES:
        raise ValueError(f"el conjunto '{nombre}' no se puede leer al medir")
    ruta = carpeta / f"{nombre}.jsonl"
    return [json.loads(linea) for linea in ruta.read_text(encoding="utf-8").splitlines() if linea.strip()]


def etiqueta(fila: dict, objetivo: str) -> str:
    if objetivo == "tipo_subtipo":
        return f"{fila['tipo']} | {fila['subtipo']}"
    return fila[objetivo]


def _ganadora(conteo: Counter) -> str:
    """La más frecuente; en empate, la primera por orden alfabético (no depende del orden de las filas)."""
    return sorted(conteo.items(), key=lambda par: (-par[1], par[0]))[0][0]


def mayoria_global(entrenamiento: list[dict], objetivo: str) -> str:
    return _ganadora(Counter(etiqueta(f, objetivo) for f in entrenamiento))


def mayoria_por_ubicacion(entrenamiento: list[dict], objetivo: str) -> dict[str, str]:
    por_clave: dict[str, Counter] = defaultdict(Counter)
    for f in entrenamiento:
        por_clave[f["clave_ubicacion"]][etiqueta(f, objetivo)] += 1
    return {k: _ganadora(c) for k, c in por_clave.items()}


def predicciones(entrenamiento: list[dict], filas: list[dict], modelo) -> tuple[dict[str, dict[str, list[str]]], int]:
    """Predicción de cada método para cada objetivo, y cuántas veces el clasificador separado daba un par no permitido."""
    tipos, subtipos = modelo.predecir(filas)
    salida: dict[str, dict[str, list[str]]] = {m: {} for m in METODOS}
    for objetivo in OBJETIVOS:
        global_ = mayoria_global(entrenamiento, objetivo)
        por_clave = mayoria_por_ubicacion(entrenamiento, objetivo)
        salida["mayoria_global"][objetivo] = [global_] * len(filas)
        salida["mayoria_por_ubicacion"][objetivo] = [por_clave.get(f["clave_ubicacion"], global_) for f in filas]
    salida["clasificador"]["tipo"] = tipos
    salida["clasificador"]["subtipo"] = subtipos
    pares, no_permitidos = modelo.predecir_par(filas)
    salida["clasificador"]["tipo_subtipo"] = [f"{t} | {s}" for t, s in pares]
    return salida, no_permitidos


def _evaluar(filas: list[dict], preds: dict[str, dict[str, list[str]]], indices: list[int]) -> dict:
    rcas = [filas[i]["rca"] for i in indices]
    resultado = {"filas": len(indices), "metodos": {}}
    for metodo in METODOS:
        resultado["metodos"][metodo] = {
            objetivo: metricas.resumen([etiqueta(filas[i], objetivo) for i in indices],
                                       [preds[metodo][objetivo][i] for i in indices], rcas)
            for objetivo in OBJETIVOS
        }
    return resultado


def evaluar_conjunto(entrenamiento: list[dict], filas: list[dict], modelo) -> dict:
    """Las cifras de los tres métodos sobre `filas`, con y sin los textos que ya estaban en entrenamiento."""
    preds, no_permitidos = predicciones(entrenamiento, filas, modelo)
    vistos = {normalizar_texto(f["texto"]) for f in entrenamiento}
    nuevos = [i for i, f in enumerate(filas) if normalizar_texto(f["texto"]) not in vistos]
    return {
        "prediccion_separada_no_permitida": no_permitidos,
        "todas": _evaluar(filas, preds, list(range(len(filas)))),
        "sin_textos_de_entrenamiento": _evaluar(filas, preds, nuevos) if nuevos else {"filas": 0},
    }


def medir_skill(carpeta: Path) -> dict:
    """Mide sobre validación y escribe metricas_validacion.json. Devuelve las métricas."""
    verificar_salida_fuera_del_repo(carpeta)
    pared, cpu = time.perf_counter(), time.process_time()
    entrenamiento = leer_conjunto(carpeta, "entrenamiento")
    validacion = leer_conjunto(carpeta, "validacion")
    if not validacion:
        raise ValueError("el conjunto de validación está vacío; no hay nada que medir")
    cruzadas = {f["rca"] for f in entrenamiento} & {f["rca"] for f in validacion}
    if cruzadas:
        raise ValueError(f"las RCAs de entrenamiento y validación se cruzan ({len(cruzadas)}); "
                         "la skill está mal armada y no se puede medir")
    modelo, _ = modelo_local.cargar(carpeta / "modelo")
    resultado = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "conjunto": "validacion",
                 **evaluar_conjunto(entrenamiento, validacion, modelo)}
    resultado["seg_pared"] = round(time.perf_counter() - pared, 3)
    resultado["seg_cpu"] = round(time.process_time() - cpu, 3)
    consumo.registrar(carpeta, consumo.Medicion(tipo="local", etiqueta="skill_medir",
                                                seg_pared=resultado["seg_pared"], seg_cpu=resultado["seg_cpu"]))
    (carpeta / "metricas_validacion.json").write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return resultado


def resumen_corto(resultado: dict) -> str:
    lineas = []
    for variante, titulo in (("todas", f"todo el conjunto de {resultado['conjunto']}"), ("sin_textos_de_entrenamiento", "sin textos vistos en entrenamiento")):
        bloque = resultado[variante]
        lineas.append(f"[{titulo}: {bloque['filas']} filas]")
        if not bloque["filas"]:
            continue
        for metodo in METODOS:
            partes = []
            for objetivo in OBJETIVOS:
                m = bloque["metodos"][metodo][objetivo]
                partes.append(f"{objetivo} exact {m['exactitud']:.3f} F1m {m['f1_macro']:.3f}")
            lineas.append(f"  {metodo:<22} " + " | ".join(partes))
        sub = bloque["metodos"]["clasificador"]["subtipo"]["por_rca"]
        lineas.append(f"  subtipo del clasificador por RCA: min {sub['minima']:.3f}, mediana {sub['mediana']:.3f}, "
                      f"max {sub['maxima']:.3f} ({sub['n_rcas']} RCAs)")
    lineas.append(f"Par tipo+subtipo: la predicción separada daba una combinación no permitida "
                  f"{resultado['prediccion_separada_no_permitida']} veces (el par usado siempre es permitido).")
    lineas.append(f"Tiempo: {resultado['seg_pared']} s de pared, {resultado['seg_cpu']} s de CPU.")
    return "\n".join(lineas)
