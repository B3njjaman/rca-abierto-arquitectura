"""Normalización de textos y claves. Funciones puras."""
from __future__ import annotations

import re
import unicodedata

PALABRAS_GENERICAS = frozenset(
    "proyecto actualizacion modificacion ampliacion optimizacion mejoramiento adecuacion "
    "de del la el los las y en para al a".split()
)


def sin_tildes(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def normalizar_texto(texto: str) -> str:
    """Minúsculas, sin tildes ni puntuación, espacios colapsados."""
    return re.sub(r"[^a-z0-9]+", " ", sin_tildes(texto).lower()).strip()


def tokens_nombre(nombre: str) -> frozenset[str]:
    """Tokens de un nombre de permiso o proyecto, sin las palabras genéricas."""
    return frozenset(t for t in normalizar_texto(nombre).split() if t not in PALABRAS_GENERICAS)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _numero_tras(palabra: str, texto: str) -> str | None:
    """El primer número (sin decimales) que sigue a `palabra` en un texto ya normalizado; admite «n», «n°», «nº»."""
    m = re.search(rf"\b{palabra} (?:n )?(\d+)", texto)
    return str(int(m.group(1))) if m else None


def clave_ubicacion(ubicacion: str) -> str:
    """Lleva la ubicación a una clave corta, buscando en cualquier parte del texto.

    1. «considerando» + número -> «considerando N»: «RCA N° 123/2016, Considerando 4.3» -> «considerando 4»;
    2. si no, «resuelvo» + número -> «resuelvo N»;
    3. si no, empieza con «adenda» -> «adenda»;
    4. si no, «otra». No hay clave «rca N»: el número de la resolución no dice dónde está el compromiso.
    """
    # º y ° se vuelven espacio antes de normalizar (NFKD convertiría «Nº» en «No»).
    t = normalizar_texto((ubicacion or "").replace("º", " ").replace("°", " "))
    for palabra in ("considerando", "resuelvo"):
        numero = _numero_tras(palabra, t)
        if numero is not None:
            return f"{palabra} {numero}"
    if t.startswith("adenda"):
        return "adenda"
    return "otra"


def normalizar_resolucion(resolucion: str) -> str:
    """«Res. Ex. 123 / 2010» -> «123/2010»; sin patrón N/AAAA, el texto normalizado."""
    m = re.search(r"(\d+)\s*/\s*(\d{4})", resolucion or "")
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    return normalizar_texto(resolucion or "")
