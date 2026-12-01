"""Dónde está cada bloque en su página, para marcarlo sobre la imagen en la interfaz de revisión.

Va en un archivo aparte (posiciones.json) y no toca el documento ni la compuerta: si falta o es de
otra lectura, la interfaz solo deja de marcar las cajas. Cada caja se guarda como fracción del ancho y
del alto de la página tal como se ve (con su giro), así no depende de la resolución de la imagen.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pymupdf

from .lectura import extraer

ARCHIVO = "posiciones.json"


def calcular(ruta_pdf: Path, sha256_pdf: str) -> dict:
    """Las cajas de todos los bloques crudos y timbres. Exige el mismo PDF que se leyó."""
    ruta = Path(ruta_pdf)
    if hashlib.sha256(ruta.read_bytes()).hexdigest() != sha256_pdf:
        raise ValueError(f"{ruta.name} no es el PDF de esta lectura (su sha256 no coincide)")
    crudos, _, _, _, timbres = extraer(ruta)
    cajas: dict[str, list] = {}
    paginas: dict[str, list[float]] = {}
    with pymupdf.open(ruta) as pdf:
        for numero, pagina in enumerate(pdf, start=1):
            paginas[str(numero)] = [round(pagina.rect.width, 1), round(pagina.rect.height, 1)]
        for c in [*crudos, *timbres]:
            pagina = pdf[c.pagina - 1]
            caja = _fraccion(pymupdf.Rect(c.x0, c.y0, c.x1, c.y1) * pagina.rotation_matrix, pagina.rect)
            if caja:
                cajas[c.id] = [c.pagina, *caja]
    return {"sha256_pdf": sha256_pdf, "paginas": paginas, "cajas": cajas}


def _fraccion(r: pymupdf.Rect, pagina: pymupdf.Rect) -> list[float] | None:
    r = pymupdf.Rect(r).normalize() & pagina
    if r.is_empty or pagina.width <= 0 or pagina.height <= 0:
        return None
    return [round((r.x0 - pagina.x0) / pagina.width, 4), round((r.y0 - pagina.y0) / pagina.height, 4),
            round((r.x1 - pagina.x0) / pagina.width, 4), round((r.y1 - pagina.y0) / pagina.height, 4)]


def escribir(ruta_pdf: Path, carpeta: Path, sha256_pdf: str) -> dict:
    datos = calcular(ruta_pdf, sha256_pdf)
    (carpeta / ARCHIVO).write_text(json.dumps(datos, ensure_ascii=False) + "\n", encoding="utf-8")
    return datos


def leer(carpeta: Path, sha256_pdf: str) -> dict:
    """Las posiciones de la carpeta, o ninguna si faltan, están dañadas o son de otro PDF."""
    vacio = {"sha256_pdf": sha256_pdf, "paginas": {}, "cajas": {}}
    try:
        datos = json.loads((carpeta / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return vacio
    if not isinstance(datos, dict) or datos.get("sha256_pdf") != sha256_pdf or not isinstance(datos.get("cajas"), dict):
        return vacio
    return {"sha256_pdf": sha256_pdf, "paginas": datos.get("paginas") or {}, "cajas": datos["cajas"]}
