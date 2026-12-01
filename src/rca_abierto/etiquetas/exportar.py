"""Exporta los candidatos de una lectura con etiquetas firmadas (decisión 0014).

Un bloque marcado es un candidato, no una fila de la matriz: puede traer más de un compromiso. El texto lo copia
el código desde documento.final.json y nunca un modelo (decisión 0002).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .. import revision as lectura
from ..modelos import Documento
from ..perfiles import Perfil
from . import revision as etiquetas_rev

NOTA = ("Bloque candidato: puede traer más de un compromiso; el tramo exacto de cada uno se marca en la fase 3 "
        "(decisión 0014).")
COLUMNAS = ("id", "paginas", "ruta", "compromiso", "tipo", "tipo_etiqueta", "subtipo", "subtipo_etiqueta",
            "decidio", "titulo", "remision", "texto", "nota")
_INICIOS_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def reunir(carpeta: Path, destino: Path) -> tuple[Documento, Perfil, list[dict]]:
    """Los bloques firmados como compromiso, con el texto copiado del documento final. Solo con la compuerta abierta."""
    problemas = etiquetas_rev.compuerta(carpeta)
    if problemas:
        raise ValueError("la compuerta de etiquetas está cerrada, no se exporta: " + "; ".join(problemas))
    etiquetas = etiquetas_rev.cargar(carpeta)
    perfil = etiquetas_rev.perfil_de(etiquetas)
    _comprobar_destino(perfil, destino)
    revision = etiquetas_rev.leer_revision(carpeta)
    finales = etiquetas_rev.final(etiquetas, revision)
    por_id = {b.id: b for b in etiquetas.bloques}
    marcas = {a.id: a.marca for a in lectura.esquema_de(carpeta).apartados}
    documento = lectura._cargar_documento(carpeta / lectura.FINAL)

    candidatos = []
    for bloque in documento.bloques:  # el orden del documento; el texto sale de aquí
        r = finales[bloque.id]
        if r.compromiso != "si":
            continue
        e = por_id[bloque.id]
        candidatos.append({
            "id": bloque.id,
            "paginas": [bloque.pagina_inicio, bloque.pagina_fin],
            "ruta": " > ".join(marcas.get(a, a) for a in e.ruta),
            "compromiso": r.compromiso,
            "tipo": r.tipo, "tipo_etiqueta": _legible(perfil, r.tipo),
            "subtipo": r.subtipo, "subtipo_etiqueta": _legible(perfil, r.subtipo),
            "decidio": r.nivel or "sin dato",
            "atributos": {"titulo": e.titulo, "remisiones": e.remisiones},
            "texto": bloque.texto,
            "nota": NOTA,
        })
    return documento, perfil, candidatos


def exportar(carpeta: Path, destino: Path) -> Path:
    """Escribe candidatos.csv y candidatos.json en la carpeta `destino` y la devuelve. Solo con la compuerta abierta."""
    documento, perfil, candidatos = reunir(carpeta, destino)
    destino.mkdir(parents=True, exist_ok=True)
    datos = {"version": 1, "fuente": documento.fuente, "sha256_pdf": documento.sha256_pdf,
             "perfil": {"nombre": perfil.nombre, "version": perfil.version}, "nota": NOTA, "candidatos": candidatos}
    (destino / "candidatos.json").write_bytes((json.dumps(datos, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    with open(destino / "candidatos.csv", "w", encoding="utf-8-sig", newline="") as archivo:  # BOM: Excel lo abre bien
        escritor = csv.DictWriter(archivo, fieldnames=COLUMNAS)
        escritor.writeheader()
        for c in candidatos:
            fila = {k: c.get(k) for k in COLUMNAS}
            a, b = c["paginas"]
            fila.update(paginas=str(a) if a == b else f"{a}-{b}", titulo="sí" if c["atributos"]["titulo"] else "no",
                        remision="sí" if c["atributos"]["remisiones"] else "no")
            escritor.writerow({k: _para_excel(v) for k, v in fila.items()})
    return destino


def _comprobar_destino(perfil: Perfil, destino: Path) -> None:
    """Con un perfil privado las etiquetas son de la organización: no pueden salir hacia un repositorio git."""
    if not perfil.publico:
        from ..skill.construir import verificar_salida_fuera_del_repo

        verificar_salida_fuera_del_repo(destino)


def _legible(perfil: Perfil, clave: str | None) -> str | None:
    return (perfil.descripciones.get(clave) or {}).get("etiqueta") if clave else None


def _para_excel(valor) -> str:
    """Un texto que empieza con = + - @ lo toma Excel por fórmula: en el CSV lleva un apóstrofo. El JSON queda literal."""
    texto = "" if valor is None else str(valor)
    return "'" + texto if texto.startswith(_INICIOS_DE_FORMULA) else texto
