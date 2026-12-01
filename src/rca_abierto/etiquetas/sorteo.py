"""Sorteo de los apartados que la persona etiqueta a ciegas (referencia para medir encontrar y clasificar).

Si la persona elige qué apartados etiquetar, puede elegir sin querer los más fáciles o los que conoce mejor. El
sorteo usa una semilla y queda anotado en `sorteo_a_ciegas.json`. Volver a sortear exige `--rehacer` y deja los
sorteos anteriores a la vista: sortear hasta que salga una muestra cómoda también sesga la medición.
"""
from __future__ import annotations

import json
import os
import random
from datetime import datetime, timezone
from pathlib import Path

from .formato import Etiquetas
from .revision import cargar, leer_revision

ARCHIVO = "sorteo_a_ciegas.json"
VERSION = 1
BLOQUES = 150  # bloques que se juntan por defecto: unas diez páginas de una RCA


def candidatos(etiquetas: Etiquetas) -> dict[str, int]:
    """Los apartados de primer nivel dentro de cada parte («CONSIDERANDO › 7°»), con cuántos bloques tiene cada uno.

    Un bloque que cuelga directo de la parte (su título, por ejemplo) no tiene apartado que sortear.
    """
    cuenta: dict[str, int] = {}
    for b in etiquetas.bloques:
        if len(b.ruta) >= 2:
            cuenta[b.ruta[1]] = cuenta.get(b.ruta[1], 0) + 1
    return cuenta


def sortear(carpeta: Path, *, bloques: int = BLOQUES, semilla: int = 0, rehacer: bool = False) -> dict:
    """Sortea apartados hasta juntar `bloques` bloques y escribe el sorteo en la carpeta de la lectura."""
    if bloques < 1:
        raise ValueError("--bloques debe ser al menos 1")
    carpeta = Path(carpeta)
    etiquetas = cargar(carpeta)
    anteriores = _anteriores(carpeta, rehacer)
    cuenta = candidatos(etiquetas)
    if not cuenta:
        raise ValueError("no hay apartados que sortear: ningún bloque está dentro de un apartado numerado")
    elegidos, total = _elegir(cuenta, bloques, semilla)
    resultado = {
        "version": VERSION,
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "semilla": semilla,
        "bloques_objetivo": bloques,
        "sha256_documento_final": etiquetas.sha256_documento_final,
        "candidatos": len(cuenta),
        "apartados": elegidos,
        "bloques": total,
        # Decisiones que ya existían al sortear: si alguna cae en lo sorteado, el sorteo no la eligió a ciegas.
        "decisiones_previas": len(leer_revision(carpeta)["decisiones"]),
        "anteriores": anteriores,
    }
    _escribir(carpeta / ARCHIVO, resultado)
    return resultado


def _elegir(cuenta: dict[str, int], bloques: int, semilla: int) -> tuple[list[str], int]:
    """Baraja los candidatos con la semilla y toma apartados enteros hasta juntar `bloques` (puede pasarse)."""
    orden = sorted(cuenta)
    random.Random(semilla).shuffle(orden)
    elegidos, total = [], 0
    for apartado in orden:
        if total >= bloques:
            break
        elegidos.append(apartado)
        total += cuenta[apartado]
    return elegidos, total


def verificar(datos: dict, etiquetas: Etiquetas) -> None:
    """El sorteo se rehace con su semilla: si los apartados anotados no son los que salen, se editó a mano."""
    if datos.get("sha256_documento_final") != etiquetas.sha256_documento_final:
        raise ValueError("el sorteo se hizo sobre otra versión de la lectura: vuelve a sortear con --rehacer")
    try:
        esperados, _ = _elegir(candidatos(etiquetas), int(datos["bloques_objetivo"]), int(datos["semilla"]))
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{ARCHIVO} no trae la semilla o el objetivo con que se sorteó") from error
    if list(datos["apartados"]) != esperados:
        raise ValueError(f"los apartados de {ARCHIVO} no son los que da su semilla: el sorteo se editó a mano")


def leer(carpeta: Path) -> dict | None:
    """El sorteo de la lectura, o None si no se sorteó."""
    ruta = Path(carpeta) / ARCHIVO
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, dict) or not isinstance(datos.get("apartados"), list):
        raise ValueError(f"{ARCHIVO} no tiene la forma esperada")
    return datos


def _anteriores(carpeta: Path, rehacer: bool) -> list[dict]:
    previo = leer(carpeta)
    if previo is None:
        return []
    if not rehacer:
        raise ValueError(f"ya hay un sorteo en {ARCHIVO}. Sortear de nuevo hasta que salga una muestra cómoda sesga "
                         "la medición; si de verdad hace falta (la lectura cambió), usa --rehacer: queda anotado")
    return [*previo.get("anteriores", []), {k: v for k, v in previo.items() if k != "anteriores"}]


def _escribir(ruta: Path, datos: dict) -> None:
    temporal = ruta.with_name(f"{ruta.name}.{os.getpid()}.tmp")
    try:
        temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporal, ruta)
    finally:
        temporal.unlink(missing_ok=True)
