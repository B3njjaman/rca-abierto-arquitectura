"""Mapa local entre el vocabulario público y el de un perfil privado (decisión 0016).

Formato: {"version": 1, "publico_a_privado": {"<subtipo público>": [["<tipo privado>", "<subtipo privado>"], ...]},
"notas": "..."}. Un subtipo público sin entrada, o con lista vacía, es «no mapeable».
El mapa nombra etiquetas de la organización: vive fuera del repositorio, junto a la skill.
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import perfiles
from ..perfiles import Perfil

VERSION = 1


def cargar_mapa(ruta: Path, perfil_privado: Perfil | Path | str) -> dict[str, set[tuple[str, str]]]:
    """Subtipo público -> conjunto de pares (tipo, subtipo) privados. Valida contra los dos vocabularios.

    Los errores nombran el subtipo público, nunca las etiquetas privadas: salen por la consola.
    """
    if not isinstance(perfil_privado, Perfil):
        perfil_privado = perfiles.cargar(perfil_privado)
    publico = perfiles.cargar(perfiles.PUBLICO)
    try:
        datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"el mapa no es JSON válido: {error.msg}") from None
    if not isinstance(datos, dict) or datos.get("version") != VERSION:
        raise ValueError(f"el mapa debe ser un objeto con version {VERSION}")
    tabla = datos.get("publico_a_privado")
    if not isinstance(tabla, dict):
        raise ValueError("al mapa le falta 'publico_a_privado' (un objeto)")
    mapa: dict[str, set[tuple[str, str]]] = {}
    for subtipo, pares in tabla.items():
        if subtipo not in publico.subtipos:
            # Sin nombrar la clave: si el mapa está al revés, sería una etiqueta privada y el error sale por consola.
            raise ValueError("el mapa trae una clave que no es un subtipo del vocabulario público "
                             "(¿está al revés? las claves son subtipos públicos)")
        if not isinstance(pares, list):
            raise ValueError(f"«{subtipo}»: se esperaba una lista de pares [tipo, subtipo]")
        conjunto = set()
        for par in pares:
            if not (isinstance(par, list) and len(par) == 2 and all(isinstance(x, str) for x in par)):
                raise ValueError(f"«{subtipo}»: cada par debe ser [tipo, subtipo] de texto")
            if not perfil_privado.permitido(par[0], par[1]):
                raise ValueError(f"«{subtipo}»: hay un par que no es una combinación permitida del perfil privado")
            conjunto.add((par[0], par[1]))
        if conjunto:
            mapa[subtipo] = conjunto
    return mapa
