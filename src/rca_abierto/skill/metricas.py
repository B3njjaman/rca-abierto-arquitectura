"""Métricas de clasificación. Funciones puras, sin dependencias."""
from __future__ import annotations

from collections import defaultdict
from statistics import median


def _mismo_largo(reales: list, predichos: list, *otros: list) -> None:
    if any(len(x) != len(reales) for x in (predichos, *otros)):
        raise ValueError("reales y predichos deben tener el mismo largo")


def exactitud(reales: list, predichos: list) -> float:
    _mismo_largo(reales, predichos)
    if not reales:
        return 0.0
    return sum(r == p for r, p in zip(reales, predichos)) / len(reales)


def por_clase(reales: list, predichos: list) -> dict[str, dict]:
    """Precisión, recall, F1 y soporte de cada clase vista en los reales o en las predicciones."""
    _mismo_largo(reales, predichos)
    clases = sorted({str(c) for c in (*reales, *predichos)})
    salida = {}
    for c in clases:
        vp = sum(1 for r, p in zip(reales, predichos) if str(r) == c and str(p) == c)
        predichos_c = sum(1 for p in predichos if str(p) == c)
        soporte = sum(1 for r in reales if str(r) == c)
        precision = vp / predichos_c if predichos_c else 0.0
        recall = vp / soporte if soporte else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        salida[c] = {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
                     "soporte": soporte}
    return salida


def exactitud_por_rca(reales: list, predichos: list, rcas: list[str]) -> dict:
    _mismo_largo(reales, predichos, rcas)
    grupos: dict[str, list[bool]] = defaultdict(list)
    for r, p, rca in zip(reales, predichos, rcas):
        grupos[rca].append(r == p)
    if not grupos:
        return {"n_rcas": 0, "minima": 0.0, "mediana": 0.0, "maxima": 0.0}
    valores = [sum(v) / len(v) for v in grupos.values()]
    return {"n_rcas": len(valores), "minima": round(min(valores), 4),
            "mediana": round(median(valores), 4), "maxima": round(max(valores), 4)}


def resumen(reales: list, predichos: list, rcas: list[str]) -> dict:
    _mismo_largo(reales, predichos, rcas)
    clases = por_clase(reales, predichos)
    n = len(clases) or 1
    return {
        "exactitud": round(exactitud(reales, predichos), 4),
        "f1_macro": round(sum(c["f1"] for c in clases.values()) / n, 4),
        "precision_macro": round(sum(c["precision"] for c in clases.values()) / n, 4),
        "recall_macro": round(sum(c["recall"] for c in clases.values()) / n, 4),
        "por_clase": clases,
        "por_rca": exactitud_por_rca(reales, predichos, rcas),
    }
