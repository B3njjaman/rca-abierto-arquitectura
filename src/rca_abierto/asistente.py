"""Asistente guiado: del PDF a la matriz sin escribir comandos.

No decide nada por la persona: lee, abre el revisor, espera las dos firmas y escribe la matriz. Cada paso mira la
compuerta de su fase, así que se puede cerrar en cualquier momento y seguir después desde el mismo punto.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
import webbrowser
from getpass import getpass
from pathlib import Path
from typing import Callable

from . import ia as conexiones
from . import matriz, perfiles, revision
from . import servidor as servidor_local
from .etiquetas import etiquetar as fase_2
from .etiquetas import formato
from .etiquetas import revision as etiquetas_revision
from .lectura import leer

Preguntar = Callable[[str], str]
_OPCIONES = {"1": "manual", "2": "api", "3": "claude", "4": "no"}
_MENU = """
¿Qué IA vas a usar? Usa solo una que tu organización autorice para este documento.
  1. Un chat de IA: copias cada pregunta y pegas la respuesta (no se instala nada)
  2. Una API compatible con OpenAI (pide la dirección, el modelo y la clave)
  3. Claude Code, si ya está instalado y con la sesión iniciada en este PC
  4. Ninguna: completas todo a mano"""
_REVISAR_LECTURA = ("Se abrió el revisor en el navegador. Decide las dudas, marca cada página como revisada, "
                    "aplica los cambios y firma la lectura.")
_REVISAR_ETIQUETAS = "Se abrió el revisor en el navegador. En el modo Etiquetas, decide los bloques pendientes y firma."


def carpeta_de(base: Path, pdf: Path) -> Path:
    """La carpeta de trabajo de un PDF: siempre la misma, para poder retomar."""
    nombre = re.sub(r"[^\w-]+", "_", pdf.stem).strip("_") or "rca"
    if len(nombre) > 60:  # Windows limita el largo de la ruta completa
        nombre = f"{nombre[:50].rstrip('_')}_{hashlib.sha256(nombre.encode('utf-8')).hexdigest()[:8]}"
    return base / "salida" / nombre


def correr(base: Path, *, pdf: Path | None = None, preguntar: Preguntar = input) -> Path | None:
    """Lleva un PDF hasta la matriz y devuelve su ruta, o None si la persona prefirió seguir después."""
    pdf = pdf or _ruta(preguntar("Arrastra aquí el PDF de la RCA y presiona Enter: "))
    if pdf is None or pdf.suffix.lower() != ".pdf" or not pdf.is_file():
        raise ValueError(f"{pdf or 'lo que escribiste'} no es un PDF que exista")
    carpeta = carpeta_de(base, pdf)
    _leer(pdf, carpeta)
    if not _firmar(carpeta, "lectura", lambda: revision.compuerta(carpeta), _REVISAR_LECTURA, preguntar):
        return None

    eleccion = None
    if not (carpeta / formato.ARCHIVO).exists():
        eleccion = _elegir_ia(preguntar)
        _etiquetar(carpeta, *eleccion)
    if not _firmar(carpeta, "etiquetas", lambda: etiquetas_revision.compuerta(carpeta), _REVISAR_ETIQUETAS, preguntar):
        return None

    ia, entorno = eleccion or _elegir_ia(preguntar)
    ficha = _ruta(preguntar("Arrastra la ficha del proyecto (JSON) y presiona Enter, o solo Enter para seguir sin ella: "))
    datos = matriz.leer_ficha(ficha) if ficha else {}
    destino = carpeta.with_name(carpeta.name + "_matriz")
    print("\nArmando la matriz…", flush=True)
    with conexiones.conectar(ia, entorno=entorno) as (ejecutor, modelo):
        r = matriz.generar(carpeta, destino, datos, ejecutor=ejecutor, modelo=modelo or "ninguno",
                           conexion=ia)
    excel = destino / "matriz.xlsx"
    print(f"{r['filas']} filas: {r['con_ia']} con propuestas de la IA y {r['sin_ia']} para completar a mano.")
    if r["problemas"]:
        print(f"La IA no dio una respuesta válida para {r['problemas']} filas. Si repites el asistente, solo pregunta por ellas.")
    print(f"Matriz lista en {excel}. Revisa cada fila antes de usarla.")
    print("Si ya había una matriz ahí, quedó guardada como matriz_anterior_<fecha>.")
    _abrir(excel)
    return excel


def _ruta(texto: str) -> Path | None:
    texto = texto.strip().strip('"').strip("'").strip()  # al arrastrar un archivo, Windows lo pega entre comillas
    return Path(texto) if texto else None


def _leer(pdf: Path, carpeta: Path) -> None:
    if (carpeta / revision.DOCUMENTO).exists():
        if revision._cargar_documento(carpeta / revision.DOCUMENTO).sha256_pdf != revision._huella(pdf):
            raise ValueError(f"en {carpeta} ya está la lectura de otro PDF con el mismo nombre: cambia el nombre de este PDF")
        print(f"Sigo con lo que ya está en {carpeta}.")
        return
    print("Leyendo el PDF…", flush=True)
    doc = leer(pdf)
    if doc.paginas_sin_texto:
        raise ValueError("el PDF tiene páginas escaneadas, sin texto: " + ", ".join(map(str, doc.paginas_sin_texto))
                         + ". Pásalo primero por OCR")
    aviso = revision.crear_carpeta_de_revision(doc, carpeta, pdf)
    print(f"{doc.n_paginas} páginas y {len(doc.bloques)} bloques." + (f" Aviso: {aviso}" if aviso else ""))


def _firmar(carpeta: Path, fase: str, problemas: Callable[[], list[str]], instrucciones: str, preguntar: Preguntar) -> bool:
    """Abre el revisor hasta que la compuerta quede abierta. False si la persona prefiere seguir después."""
    while problemas():
        _revisar(carpeta, preguntar, instrucciones)
        faltan = problemas()
        if faltan:
            print(f"\nTodavía falta para cerrar la fase de {fase}:")
            for problema in faltan[:8]:
                print(f"  - {problema}")
            if preguntar("Enter para volver al revisor, o S y Enter para seguir otro día: ").strip().lower() == "s":
                print("Guardado. Cuando vuelvas, abre el asistente con el mismo PDF.")
                return False
    return True


def _revisar(carpeta: Path, preguntar: Preguntar, instrucciones: str) -> None:
    servidor, url = servidor_local.crear_servidor(carpeta)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    try:
        webbrowser.open(url)
        print(f"\n{instrucciones}\nSi no se abrió, copia esta dirección en el navegador: {url}", flush=True)
        preguntar("Cuando hayas firmado, vuelve aquí y presiona Enter: ")
    finally:
        servidor.shutdown()
        servidor.server_close()
        hilo.join(5)


def _elegir_ia(preguntar: Preguntar) -> tuple[str, dict[str, str]]:
    """La conexión elegida y sus datos. La clave se escribe sin mostrarse y solo vive en la memoria de este proceso."""
    print(_MENU)
    while (ia := _OPCIONES.get(preguntar("Escribe 1, 2, 3 o 4 y presiona Enter: ").strip())) is None:
        print("Escribe solo 1, 2, 3 o 4.")
    entorno = {n: os.environ.get(n, "") for n in ("RCA_IA_URL", "RCA_IA_MODELO", "RCA_IA_CLAVE", "RCA_IA_ENCABEZADO")}
    if ia == "api":
        entorno["RCA_IA_URL"] = entorno["RCA_IA_URL"] or preguntar(
            "Dirección de la API (por ejemplo, https://api.openai.com/v1; en Azure, la URL completa que termina "
            "en /chat/completions?api-version=…): ").strip()
        entorno["RCA_IA_MODELO"] = entorno["RCA_IA_MODELO"] or preguntar("Nombre del modelo: ").strip()
        entorno["RCA_IA_CLAVE"] = entorno["RCA_IA_CLAVE"] or getpass("Clave (no se muestra al escribirla): ").strip()
    return ia, entorno


def _etiquetar(carpeta: Path, ia: str, entorno: dict[str, str]) -> None:
    print("\nEtiquetando los bloques…" + (" Puede tardar varios minutos." if ia != "no" else ""), flush=True)
    with conexiones.conectar(ia, entorno=entorno) as (ejecutor, modelo):
        etiquetas = fase_2.etiquetar(
            carpeta, perfiles.cargar("publico"), modelo=modelo, ejecutor=ejecutor or fase_2.ejecutor_claude_cli,
            juntar_apartados=ia == "manual",
            **({"max_caracteres_por_lote": conexiones.LOTE_CHAT} if ia == "manual" else {}))
    print(f"{len(etiquetas.bloques)} bloques; {sum(b.revisar for b in etiquetas.bloques)} para revisar.")


def _abrir(ruta: Path) -> None:
    if hasattr(os, "startfile"):  # solo existe en Windows
        try:
            os.startfile(ruta)
        except OSError:
            print("No se pudo abrir Excel: abre el archivo desde su carpeta.")
