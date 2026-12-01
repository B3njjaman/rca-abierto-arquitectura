"""Escribe el SKILL.md del perfil privado solo con código (plantilla), desde lo que salió de entrenamiento.

No usa ningún modelo. Lo que escribe lo debe aprobar una persona antes de que se use: el manifiesto queda
con «generado por plantilla, sin aprobar» y solo `skill aprobar` lo cambia a «aprobado» (con quién y la huella).
"""
from __future__ import annotations

import json
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .. import perfiles
from .construir import _escribir_json, verificar_salida_fuera_del_repo

MARCA = "Uso local. No se envía a ningún modelo externo sin el permiso escrito del manifiesto (decisión 0016)."
ESTADO_MD = "generado por plantilla, sin aprobar"
APROBADO = perfiles.SKILL_APROBADA
MAX_EJEMPLOS_POR_SUBTIPO = 3

# Mismo criterio que el perfil público (src/rca_abierto/perfiles/publico/SKILL.md), sin ejemplos propios.
CRITERIO = """## 1. ¿Es compromiso?

Responde `si`, `no` o `duda` por bloque.

**`si`**: el bloque dice algo que el titular debe hacer, mantener, informar o no hacer, o fija una
característica del proyecto que la Superintendencia puede fiscalizar. Cuenta aunque no traiga «deberá»: lo
que la RCA describe del proyecto es lo que quedó aprobado.

- Obligaciones del titular y características fijadas del proyecto.
- Condiciones de un órgano sectorial.
- Normas aplicables y su forma de cumplimiento, permisos ambientales sectoriales y sus condiciones, medidas,
  planes de contingencias y de seguimiento.
- Una celda de tabla es compromiso si su fila lo es y la celda trae el dato que obliga. Una celda que solo
  repite el nombre de la columna no lo es.

**`no`**: el bloque no obliga a nada ni fija nada del proyecto: vistos, historia del trámite, justificación
de que no hay efectos del art. 11 de la Ley 19.300 (salvo que fije una medida o una condición), datos del
titular, encabezados de tabla, títulos que solo nombran un apartado, fórmulas de cierre.

**`duda`**: no puedes decidir con el bloque y su apartado. Es mejor `duda` que adivinar: una persona revisa
cada duda.

Nunca escribes ni corriges texto del documento: solo eliges etiquetas de la lista cerrada de abajo."""


def _leer_jsonl(ruta: Path) -> list[dict]:
    if not ruta.is_file():
        return []
    return [json.loads(linea) for linea in ruta.read_text(encoding="utf-8").splitlines() if linea.strip()]


def _una_linea(texto: str) -> str:
    return " ".join(texto.split())


def _elegir_ejemplos(ejemplos: list[dict]) -> dict[str, list[dict]]:
    por_subtipo: dict[str, list[dict]] = defaultdict(list)
    for e in ejemplos:
        if len(por_subtipo[e["subtipo"]]) < MAX_EJEMPLOS_POR_SUBTIPO:
            por_subtipo[e["subtipo"]].append(e)
    return por_subtipo


def armar_texto(vocabulario: dict, ejemplos: dict[str, list[dict]], manifiesto: dict) -> str:
    filas = manifiesto.get("filas", {}).get("entrenamiento")
    partes = [MARCA, "", "# Etiquetar bloques de una RCA (perfil privado)", "",
              "Recibes bloques de texto de una Resolución de Calificación Ambiental (RCA) chilena, cada uno con su id. "
              "Para cada id eliges etiquetas de una lista cerrada.", "", CRITERIO, "",
              "## 2. Tipos y subtipos (solo si es `si`)", "",
              "Las cuentas son filas del conjunto de entrenamiento"
              + (f" ({filas} en total)" if filas else "") + ".", "", "Tipos:", ""]
    partes += [f"- `{t}`: {n} filas" for t, n in vocabulario["tipos"].items()]
    partes += ["", "Subtipos:", ""]
    partes += [f"- `{s}`: {n} filas" for s, n in vocabulario["subtipos"].items()]
    partes += ["", "Combinaciones permitidas (elige siempre un par de esta lista):", ""]
    for c in vocabulario["combinaciones"]:
        aviso = " (pocas filas: poca evidencia)" if c.get("pocas_filas") else ""
        partes.append(f"- `{c['tipo']}` · `{c['subtipo']}`: {c['filas']} filas{aviso}")
    partes += ["", "## 3. Ejemplos", "",
               f"Hasta {MAX_EJEMPLOS_POR_SUBTIPO} por subtipo, tomados del entrenamiento. "
               "La ubicación es una pista, no una regla.", ""]
    for subtipo in sorted(ejemplos):
        partes += [f"### `{subtipo}`", ""]
        for e in ejemplos[subtipo]:
            partes.append(f"- Tipo `{e['tipo']}`, ubicación «{_una_linea(e.get('ubicacion', ''))}»:")
            partes.append(f"  > {_una_linea(e['texto'])}")
        partes.append("")
    partes += ["## 4. Confianza", "",
               "- `alta`: el texto y el apartado coinciden y no hay otra lectura razonable.",
               "- `media`: el texto calza, pero el apartado o el tipo admiten otra lectura.",
               "- `baja`: eliges, pero podría ser otra cosa; una persona lo va a revisar.", ""]
    return "\n".join(partes)


def _copia_anterior(ruta: Path) -> Path:
    """Guarda `SKILL.md.anterior-AAAAMMDD-HHMMSS` al lado, sin pisar una copia que ya exista."""
    base = f"{ruta.name}.anterior-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    destino, n = ruta.with_name(base), 1
    while destino.exists():
        n += 1
        destino = ruta.with_name(f"{base}-{n}")
    shutil.copy2(ruta, destino)
    return destino


def generar_instrucciones(carpeta: Path, rehacer: bool = False) -> dict:
    """Escribe SKILL.md en la carpeta de la skill y anota el estado en el manifiesto. Devuelve solo conteos.

    Si ya hay un SKILL.md (quizá revisado a mano o aprobado) se niega, salvo con `rehacer`: entonces guarda una
    copia del anterior y, si estaba aprobado, la aprobación se anula (vuelve a «sin aprobar»).
    """
    verificar_salida_fuera_del_repo(carpeta)
    for nombre in ("vocabulario.json", "manifiesto.json"):
        if not (carpeta / nombre).is_file():
            raise ValueError(f"{carpeta} no es una skill: falta {nombre}")
    ruta = carpeta / "SKILL.md"
    if ruta.exists() and not rehacer:
        raise ValueError(f"ya existe {ruta}: puede estar revisado a mano. Si quieres rehacerlo con la plantilla, "
                         "repite con --rehacer (se guarda una copia del actual)")
    vocabulario = json.loads((carpeta / "vocabulario.json").read_text(encoding="utf-8"))
    manifiesto = json.loads((carpeta / "manifiesto.json").read_text(encoding="utf-8"))
    ejemplos = _elegir_ejemplos(_leer_jsonl(carpeta / "ejemplos.jsonl"))
    copia = _copia_anterior(ruta) if ruta.exists() else None
    anulada = manifiesto.get("skill_md") == APROBADO
    ruta.write_text(armar_texto(vocabulario, ejemplos, manifiesto), encoding="utf-8")
    manifiesto["skill_md"] = ESTADO_MD
    if anulada:  # el texto aprobado ya no existe: que nada de la aprobación anterior quede en pie
        manifiesto["aprobado_por"] = ""
        for campo in ("fecha_aprobacion", "sha256_skill_md"):
            manifiesto.pop(campo, None)
    _escribir_json(carpeta / "manifiesto.json", manifiesto)
    return {"ruta": str(ruta), "tipos": len(vocabulario["tipos"]), "subtipos": len(vocabulario["subtipos"]),
            "ejemplos": sum(len(v) for v in ejemplos.values()), "copia": str(copia) if copia else "",
            "aprobacion_anulada": anulada}


def aprobar_skill_md(carpeta: Path, por: str) -> dict:
    """Anota en el manifiesto que una persona revisó este SKILL.md, con la huella del texto aprobado.

    Si el SKILL.md cambia después, la huella ya no coincide y el perfil deja de poder ir a un proveedor.
    """
    verificar_salida_fuera_del_repo(carpeta)
    por = " ".join((por or "").split())
    if not (carpeta / "manifiesto.json").is_file():
        raise ValueError(f"{carpeta} no es una skill: falta manifiesto.json")
    if not (carpeta / "SKILL.md").is_file():
        raise ValueError(f"falta SKILL.md en {carpeta}: genéralo con 'skill instrucciones' y revísalo antes de aprobar")
    if not por:
        raise ValueError("falta el nombre de quien aprueba (--por)")
    manifiesto = json.loads((carpeta / "manifiesto.json").read_text(encoding="utf-8"))
    manifiesto.update(skill_md=APROBADO, aprobado_por=por,
                      fecha_aprobacion=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      sha256_skill_md=perfiles.huella_skill_md(carpeta))
    _escribir_json(carpeta / "manifiesto.json", manifiesto)
    return {"aprobado_por": por, "sha256_skill_md": manifiesto["sha256_skill_md"]}
