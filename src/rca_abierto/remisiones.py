"""Remisiones: «Para mayor detalle, ver numeral 1.2.3 de la DIA.» (calculadas al vuelo).

Una remisión es una oración que empieza con «Para mayor/más detalle/información» y manda a
«ver», «véase» o «consultar» otra parte. Puede ser el bloque entero o ir al final o en medio de
un párrafo. Esta función solo devuelve dónde está (offsets sobre el texto tal cual): el bloque no
se parte y ningún texto cambia, igual que el árbol de apartados (decisión 0012).
"""
from __future__ import annotations

import re

from .lectura import _cierra_frase
from .modelos import Bloque

_INICIO = re.compile(r"[Pp]ara\s+(?:mayor|m[aá]s)\s+(?:detalle|informaci[oó]n)\b")
_VER = re.compile(r"\b(?:ver|v[eé]ase|consultar)\b", re.IGNORECASE)
_NUMERAL_SUELTO = re.compile(r"\d+(?:\.\d+)*\.")  # «1.9.2.», «3.»: el punto cierra solo si sigue una oración nueva
_CIERRES_DE_AGRUPACION = "\"”»')]"


def buscar(texto: str) -> list[tuple[int, int]]:
    """Los tramos (inicio, fin) de remisión del texto; `fin` queda después del punto que cierra la oración."""
    tramos: list[tuple[int, int]] = []
    desde = 0
    for m in _INICIO.finditer(texto):
        inicio = m.start()
        if inicio < desde or not _empieza_oracion(texto, inicio):
            continue
        fin = _fin_de_oracion(texto, inicio)
        if _VER.search(texto, inicio, fin):
            tramos.append((inicio, fin))
            desde = fin
    return tramos


def de_los_bloques(bloques: list[Bloque]) -> dict[str, list[list[int]]]:
    """Las remisiones por id de bloque, solo de los que tienen alguna."""
    por_bloque = {b.id: [list(t) for t in buscar(b.texto)] for b in bloques}
    return {id_: tramos for id_, tramos in por_bloque.items() if tramos}


def _empieza_oracion(texto: str, inicio: int) -> bool:
    previo = texto[:inicio]
    if not previo.strip():
        return True
    if not previo[-1].isspace():
        return False
    nucleo = previo.rstrip().rstrip(_CIERRES_DE_AGRUPACION)
    return nucleo.endswith((".", "?", "!", "…")) and _cierra(nucleo, "P")


def _fin_de_oracion(texto: str, inicio: int) -> int:
    for i in range(inicio, len(texto)):
        if texto[i] != "." or (i + 1 < len(texto) and not texto[i + 1].isspace()):
            continue
        resto = texto[i + 1:].lstrip()
        if not resto or _cierra(texto[:i + 1], resto[0]):
            return i + 1
    return len(texto.rstrip())


def _cierra(hasta: str, siguiente: str) -> bool:
    """El punto final de `hasta` cierra la oración. Un numeral suelto («Anexo 3.») cierra solo si sigue una mayúscula."""
    if _NUMERAL_SUELTO.fullmatch(hasta.split()[-1]):
        return siguiente.isupper()
    return _cierra_frase(hasta)
