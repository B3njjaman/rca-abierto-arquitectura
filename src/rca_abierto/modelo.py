"""Llamadas a un modelo de lenguaje, siempre medidas.

El modelo solo diagnostica: devuelve un veredicto de opciones fijas y una
explicación. Nunca escribe texto del documento (decisión 0002).

Por ahora hay un solo respaldo: el CLI `claude` en modo no interactivo, que usa
la sesión del usuario y entrega los tokens y el costo exactos de cada llamada.
Un respaldo con API directa cabe en `Ejecutor` sin tocar el resto.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .consumo import Medicion, registrar

MODELO_POR_DEFECTO = "haiku"
ESFUERZO_POR_DEFECTO = "low"
LIMITE_SEGUNDOS = 120


@dataclass
class Respuesta:
    texto: str
    medicion: Medicion


# Un ejecutor recibe (sistema, prompt, modelo, esfuerzo) y devuelve el JSON crudo del CLI.
Ejecutor = Callable[[str, str, str, str], dict]


def ejecutor_claude_cli(sistema: str, prompt: str, modelo: str, esfuerzo: str) -> dict:
    exe = shutil.which("claude")
    if not exe:
        raise ValueError("no se encontró el comando 'claude': instala Claude Code o usa otro respaldo")
    # --setting-sources vacío: sin el CLAUDE.md, los hooks ni los plugins de quien ejecuta. Aísla la llamada
    # del texto no confiable y bajó la base de 4.565 a 735 tokens (2026-10-27).
    try:
        # Carpeta vacía y propia: el CLI no encuentra instrucciones de ningún proyecto. El sistema va por archivo
        # y no por la línea de comandos (el límite de Windows es 32.767 caracteres), en otra carpeta temporal para
        # que la de trabajo siga vacía.
        with (tempfile.TemporaryDirectory(prefix="rca-abierto-") as vacia,
              tempfile.TemporaryDirectory(prefix="rca-abierto-sistema-") as aparte):
            archivo_sistema = Path(aparte) / "sistema.txt"
            archivo_sistema.write_text(sistema, encoding="utf-8")
            orden = [
                exe, "-p", "--model", modelo, "--effort", esfuerzo, "--output-format", "json",
                "--tools", "", "--no-session-persistence", "--disable-slash-commands",
                "--strict-mcp-config", "--setting-sources=", "--system-prompt-file", str(archivo_sistema),
            ]
            proceso = subprocess.run(
                orden, input=prompt, capture_output=True, text=True, encoding="utf-8",
                timeout=LIMITE_SEGUNDOS, cwd=vacia,
                env={k: v for k, v in os.environ.items() if k.upper() != "RCA_IA_CLAVE"},  # es de otro servicio
            )
    except subprocess.TimeoutExpired:
        raise ValueError(f"el modelo no respondió en {LIMITE_SEGUNDOS} s") from None
    try:
        datos = json.loads(proceso.stdout)
    except json.JSONDecodeError:
        raise ValueError(f"respuesta ilegible del CLI (código {proceso.returncode}): {proceso.stderr[:200]}") from None
    if datos.get("is_error"):
        raise ValueError(f"el modelo devolvió un error: {str(datos.get('result'))[:200]}")
    return datos


def consultar(
    carpeta: Path, etiqueta: str, sistema: str, prompt: str,
    modelo: str = MODELO_POR_DEFECTO, esfuerzo: str = ESFUERZO_POR_DEFECTO,
    ejecutor: Ejecutor = ejecutor_claude_cli,
) -> Respuesta:
    datos = ejecutor(sistema, prompt, modelo, esfuerzo)
    uso = datos.get("usage") or {}
    medicion = Medicion(
        tipo="modelo", etiqueta=etiqueta, modelo=modelo, esfuerzo=esfuerzo,
        tokens_entrada=int(uso.get("input_tokens", 0)),
        tokens_salida=int(uso.get("output_tokens", 0)),
        tokens_cache_escritos=int(uso.get("cache_creation_input_tokens", 0)),
        tokens_cache_leidos=int(uso.get("cache_read_input_tokens", 0)),
        costo_usd=float(datos.get("total_cost_usd", 0.0)),
        seg_pared=round(float(datos.get("duration_ms", 0)) / 1000, 3),
    )
    registrar(carpeta, medicion)
    return Respuesta(texto=str(datos.get("result", "")), medicion=medicion)
