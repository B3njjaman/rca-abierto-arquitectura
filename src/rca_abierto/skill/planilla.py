"""Lectura de la planilla privada con un mapa de columnas."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .normalizar import clave_ubicacion, normalizar_texto

CAMPOS = ("id", "texto", "ubicacion", "resolucion", "permiso", "instrumento", "tipo", "subtipo", "unidad")
OBLIGATORIOS = tuple(c for c in CAMPOS if c != "unidad")


def leer_mapa(ruta: Path) -> dict:
    return validar_mapa(json.loads(ruta.read_text(encoding="utf-8")))


def validar_mapa(mapa: dict) -> dict:
    for clave in ("hoja", "fila_encabezado", "columnas"):
        if clave not in mapa:
            raise ValueError(f"al mapa le falta '{clave}'")
    if not isinstance(mapa["fila_encabezado"], int) or mapa["fila_encabezado"] < 1:
        raise ValueError("'fila_encabezado' debe ser un entero desde 1")
    desconocidas = [c for c in mapa["columnas"] if c not in CAMPOS]
    if desconocidas:
        raise ValueError(f"claves desconocidas en 'columnas': {', '.join(desconocidas)} "
                         f"(las válidas son: {', '.join(CAMPOS)})")
    faltan = [c for c in OBLIGATORIOS if not mapa["columnas"].get(c)]
    if faltan:
        raise ValueError(f"al mapa le faltan columnas: {', '.join(faltan)}")
    return mapa


def _celda(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return str(valor).strip()


def leer_planilla(ruta: Path, mapa: dict) -> tuple[list[dict], dict[str, int]]:
    """Devuelve las filas válidas (campos genéricos y clave de ubicación) y el conteo de descartes por motivo."""
    from openpyxl import load_workbook

    mapa = validar_mapa(mapa)
    libro = load_workbook(ruta, read_only=True, data_only=True)
    try:
        if mapa["hoja"] not in libro.sheetnames:
            raise ValueError(f"la planilla no tiene la hoja '{mapa['hoja']}'")
        filas_hoja = libro[mapa["hoja"]].iter_rows(min_row=mapa["fila_encabezado"], values_only=True)
        encabezado = next(filas_hoja, None)
        if encabezado is None:
            raise ValueError("la hoja no tiene la fila de encabezado indicada")
        nombres = [_celda(c) for c in encabezado]
        indices = {}
        for campo, columna in mapa["columnas"].items():
            if campo not in CAMPOS or not columna:
                continue
            if columna not in nombres:
                raise ValueError(f"la columna '{columna}' (campo {campo}) no está en el encabezado")
            indices[campo] = nombres.index(columna)
        filtro = normalizar_texto(mapa.get("filtro_instrumento", ""))
        validas: list[dict] = []
        descartes: Counter[str] = Counter()
        for n, fila in enumerate(filas_hoja, start=mapa["fila_encabezado"] + 1):
            valores = {c: _celda(fila[i]) if i < len(fila) else "" for c, i in indices.items()}
            if not any(_celda(c) for c in fila):
                descartes["fila vacía"] += 1
            elif filtro and f" {filtro} " not in f" {normalizar_texto(valores['instrumento'])} ":
                descartes["instrumento fuera del filtro"] += 1
            elif not valores["texto"]:
                descartes["sin texto"] += 1
            elif not valores["subtipo"]:
                descartes["sin subtipo"] += 1
            elif not valores["tipo"]:
                descartes["sin tipo"] += 1
            elif not valores["resolucion"]:
                descartes["sin resolución"] += 1
            else:
                valores.setdefault("unidad", "")
                valores["id"] = valores["id"] or f"fila{n}"
                valores["clave_ubicacion"] = clave_ubicacion(valores["ubicacion"])
                validas.append(valores)
        return validas, dict(descartes)
    finally:
        libro.close()
