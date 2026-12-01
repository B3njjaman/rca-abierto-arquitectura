"""Partición por proyecto: las RCAs de un mismo proyecto van al mismo conjunto."""
from __future__ import annotations

import random
from collections import Counter, defaultdict
from itertools import combinations

from .normalizar import jaccard, normalizar_resolucion, normalizar_texto, tokens_nombre

CONJUNTOS = ("entrenamiento", "validacion", "prueba")
UMBRAL_POR_DEFECTO = 0.6
PROPORCIONES_POR_DEFECTO = (0.7, 0.15, 0.15)


def completar_unidades(filas: list[dict]) -> list[dict]:
    """Copias de las filas con la resolución y la unidad normalizadas y la clave `rca` («resolución|unidad»).

    Si todas las filas con unidad de una resolución comparten una sola, las filas sin unidad la heredan.
    """
    por_resolucion: dict[str, set[str]] = defaultdict(set)
    for f in filas:
        unidad = normalizar_texto(f.get("unidad", ""))
        if unidad:
            por_resolucion[normalizar_resolucion(f["resolucion"])].add(unidad)
    salida = []
    for f in filas:
        resolucion = normalizar_resolucion(f["resolucion"])
        unidad = normalizar_texto(f.get("unidad", ""))
        if not unidad and len(por_resolucion[resolucion]) == 1:
            unidad = next(iter(por_resolucion[resolucion]))
        nueva = dict(f)
        nueva.setdefault("resolucion_original", f["resolucion"])
        nueva.update(resolucion=resolucion, unidad_norm=unidad, rca=f"{resolucion}|{unidad}")
        salida.append(nueva)
    return salida


def agrupar_rcas(filas: list[dict], umbral: float = UMBRAL_POR_DEFECTO) -> list[list[str]]:
    """Agrupa RCAs (union-find) por unidad compatible y nombres de permiso parecidos.

    Una unidad vacía es comodín: compatible con cualquier otra. El resultado no depende del orden de las filas.
    """
    nombres: dict[str, set[frozenset[str]]] = defaultdict(set)
    unidades: dict[str, str] = {}
    for f in completar_unidades(filas):
        unidades[f["rca"]] = f["unidad_norm"]
        nombres[f["rca"]]  # noqa: B018  (registra la RCA aunque no tenga nombre)
        toks = tokens_nombre(f.get("permiso", ""))
        if toks:
            nombres[f["rca"]].add(toks)
    rcas = sorted(nombres)
    padre = {r: r for r in rcas}

    def raiz(r: str) -> str:
        while padre[r] != r:
            padre[r] = padre[padre[r]]
            r = padre[r]
        return r

    for a, b in combinations(rcas, 2):
        if unidades[a] and unidades[b] and unidades[a] != unidades[b]:
            continue
        if any(jaccard(x, y) >= umbral for x in nombres[a] for y in nombres[b]):
            padre[raiz(a)] = raiz(b)
    grupos: dict[str, list[str]] = defaultdict(list)
    for r in rcas:
        grupos[raiz(r)].append(r)
    return sorted(sorted(g) for g in grupos.values())


def repartir(grupos: list[list[str]], filas_por_rca: dict[str, int], proporciones: tuple[float, ...],
             semilla: int) -> dict[str, str]:
    """Reparte grupos en los tres conjuntos (greedy hacia la meta en filas). Devuelve resolución -> conjunto."""
    if len(proporciones) != 3 or any(p < 0 for p in proporciones) or abs(sum(proporciones) - 1) > 1e-6:
        raise ValueError("las proporciones deben ser tres números que sumen 1")
    total = sum(filas_por_rca.values())
    metas = [p * total for p in proporciones]
    actual = [0.0, 0.0, 0.0]

    def tamano(g: list[str]) -> int:
        return sum(filas_por_rca[r] for r in g)

    orden = list(grupos)
    random.Random(semilla).shuffle(orden)
    orden.sort(key=tamano, reverse=True)  # estable: el desempate lo da la semilla
    asignacion: dict[str, str] = {}
    for g in orden:
        i = max(range(3), key=lambda k: (metas[k] - actual[k], -k))
        actual[i] += tamano(g)
        for r in g:
            asignacion[r] = CONJUNTOS[i]
    return asignacion


def repetidos_entre_conjuntos(filas_por_conjunto: dict[str, list[dict]]) -> dict[str, int]:
    """Cuenta los textos normalizados que aparecen en dos conjuntos, por par «a|b»."""
    vistos = {c: {normalizar_texto(f["texto"]) for f in filas_por_conjunto.get(c, [])} for c in CONJUNTOS}
    return {f"{a}|{b}": len(vistos[a] & vistos[b]) for a, b in combinations(CONJUNTOS, 2)}


def particionar_detallado(filas: list[dict], proporciones: tuple[float, ...], semilla: int,
                          umbral: float = UMBRAL_POR_DEFECTO):
    """Devuelve (conjuntos, grupos, filas por RCA). Las filas salen con la clave `rca` y la resolución normalizada."""
    completas = completar_unidades(filas)
    conteo = dict(Counter(f["rca"] for f in completas))
    grupos = agrupar_rcas(completas, umbral)
    asignacion = repartir(grupos, conteo, proporciones, semilla)
    salida: dict[str, list[dict]] = {c: [] for c in CONJUNTOS}
    for f in completas:
        salida[asignacion[f["rca"]]].append(f)
    return salida, grupos, conteo


def particionar(filas: list[dict], proporciones: tuple[float, ...], semilla: int,
                umbral: float = UMBRAL_POR_DEFECTO) -> dict[str, list[dict]]:
    return particionar_detallado(filas, proporciones, semilla, umbral)[0]


def grupo_mas_grande(grupos: list[list[str]], filas_por_rca: dict[str, int]) -> dict:
    total = sum(filas_por_rca.values()) or 1
    mayor = max(grupos, key=lambda g: (sum(filas_por_rca[r] for r in g), len(g)))
    filas = sum(filas_por_rca[r] for r in mayor)
    return {"filas": filas, "rcas": len(mayor), "fraccion": round(filas / total, 4)}


def contar_repetidos_en_rca(filas: list[dict]) -> dict[str, int]:
    """Filas repetidas dentro de una misma RCA (mismo id o mismo texto normalizado). Solo se cuentan."""
    ids: set[tuple[str, str]] = set()
    textos: set[tuple[str, str]] = set()
    cuenta = {"mismo_id": 0, "mismo_texto": 0}
    for f in filas:
        clave_id, clave_texto = (f["rca"], f["id"]), (f["rca"], normalizar_texto(f["texto"]))
        cuenta["mismo_id"] += clave_id in ids
        cuenta["mismo_texto"] += clave_texto in textos
        ids.add(clave_id)
        textos.add(clave_texto)
    return cuenta
