"""El documento como texto plano, para leerlo de corrido.

Cada bloque es un párrafo. Las celdas de una misma fila de tabla van en una línea, en el orden de sus
columnas y separadas por « | », para que se lea "Vida útil | 43 años." y no dos líneas sueltas. Los
párrafos de una misma celda van seguidos, con un espacio. El separador no es parte del texto del
documento: el texto de cada celda queda tal cual.
"""
from __future__ import annotations

from .modelos import Bloque, Documento, Timbre

SEPARADOR = " | "


def como_texto(doc: Documento) -> str:
    lineas = [f"Fuente: {doc.fuente}"]
    if doc.timbres:
        escritos = "; ".join(f"pág. {t.pagina}: {_timbre(t)}" for t in doc.timbres)
        lineas.append(f"Timbres de la firma (texto en imagen, escrito por una persona): {escritos}")
    anterior_en_tabla = False
    for grupo in _por_fila(doc.bloques):
        en_tabla = grupo[0].fila is not None
        if not (en_tabla and anterior_en_tabla):
            lineas.append("")  # las filas de una tabla van seguidas; lo demás, separado por una línea en blanco
        lineas.append(SEPARADOR.join(_celdas(grupo)))
        anterior_en_tabla = en_tabla
    return "\n".join(lineas) + "\n"


def _timbre(t: Timbre) -> str:
    if t.descartado:
        return "(imagen sin texto, descartada por la persona que revisó)"
    return t.texto or "(sin transcribir)"


def _celdas(fila: list[Bloque]) -> list[str]:
    """El texto de cada columna de la fila, de izquierda a derecha; los párrafos de una celda, en su orden."""
    por_columna: dict[int, list[str]] = {}
    for b in fila:
        por_columna.setdefault(b.columna or 0, []).append(b.texto)
    return [" ".join(textos) for _, textos in sorted(por_columna.items())]


def _por_fila(bloques: list[Bloque]) -> list[list[Bloque]]:
    """Agrupa los bloques seguidos que son celdas de una misma fila; cada bloque fuera de tabla va solo."""
    grupos: list[list[Bloque]] = []
    for b in bloques:
        if grupos and b.fila is not None and grupos[-1][0].fila == b.fila:
            grupos[-1].append(b)
        else:
            grupos.append([b])
    return grupos
