"""Revisión humana de la fase 1 y la compuerta que cierra el paso a la fase 2 (decisión 0003)."""
from __future__ import annotations

import hashlib
import html
import json
import os
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

from . import esquema, posiciones
from .lectura import aplicar_decisiones
from .modelos import Bloque, Documento

DOCUMENTO = "documento.json"
REVISION = "revision.json"
FINAL = "documento.final.json"
APROBACION = "aprobacion.json"
MAX_TIMBRE = 200  # caracteres: un número y una fecha caben de sobra
DPI_PAGINA = 150  # nítida hasta unos 1200 px de ancho, para agrandar la página en la interfaz


def crear_carpeta_de_revision(doc: Documento, carpeta: Path, ruta_pdf: Path) -> str | None:
    """Deja la carpeta lista para revisar. Devuelve un aviso si no se pudieron calcular las posiciones."""
    carpeta.mkdir(parents=True, exist_ok=True)
    # Una lectura nueva invalida cualquier revisión anterior de esta carpeta, y también sus posiciones.
    (carpeta / FINAL).unlink(missing_ok=True)
    (carpeta / APROBACION).unlink(missing_ok=True)
    (carpeta / posiciones.ARCHIVO).unlink(missing_ok=True)
    _escribir_json(carpeta / DOCUMENTO, doc.a_dict())
    plantilla = {
        "revisor": "",
        "paginas_revisadas": [],
        "decisiones": {d.id: "" for d in doc.dudas},
        "timbres": {t.id: "" for t in doc.timbres},
        "timbres_descartados": [],
        # Párrafos después del último subapartado de una letra: "padre" (vuelven a la letra) o "sub" (decisión 0012).
        "apartados": {d.bloque: "" for d in esquema.armar(doc.bloques).dudas},
        "notas": "",
    }
    _escribir_json(carpeta / REVISION, plantilla)
    _renderizar_paginas(ruta_pdf, carpeta / "paginas", doc)
    (carpeta / "revision.html").write_text(_html_de_revision(doc), encoding="utf-8")
    # Las posiciones solo sirven para marcar cada bloque sobre la página: si fallan, la revisión sigue igual.
    try:
        posiciones.escribir(ruta_pdf, carpeta, doc.sha256_pdf)
    except (ValueError, RuntimeError, OSError) as error:
        return (f"sin posiciones ({error}): la interfaz no marcará los bloques en la página. "
                "Prueba con 'rca-abierto posiciones <pdf> <carpeta>'.")
    return None


def n_paginas(carpeta: Path) -> int:
    return _cargar_documento(carpeta / DOCUMENTO).n_paginas


def marcar_paginas(carpeta: Path, paginas: list[int]) -> None:
    total = n_paginas(carpeta)
    fuera = [p for p in paginas if not 1 <= p <= total]
    if fuera:
        raise ValueError(f"páginas fuera de rango (el documento tiene {total}): {_rangos(fuera[:5])}")
    revision = _leer_json(carpeta / REVISION)
    revision["paginas_revisadas"] = sorted(set(revision["paginas_revisadas"]) | set(paginas))
    _escribir_json(carpeta / REVISION, revision)


def fijar_decision(carpeta: Path, duda: str, valor: str) -> None:
    """Anota (o borra, con "") la decisión de una duda. No toca la compuerta."""
    doc = _cargar_documento(carpeta / DOCUMENTO)
    if duda not in {d.id for d in doc.dudas}:
        raise ValueError(f"no existe la duda {duda}")
    if valor not in ("unir", "separar", ""):
        raise ValueError(f"decisión inválida '{valor}': debe ser 'unir' o 'separar'")
    revision = _leer_json(carpeta / REVISION)
    revision["decisiones"][duda] = valor
    _escribir_json(carpeta / REVISION, revision)


def fijar_timbre(carpeta: Path, timbre: str, texto: str, descartar: bool = False) -> None:
    """Anota (o borra, con "") lo que dice un timbre, o lo descarta si la imagen no trae texto.

    Lo escribe una persona: ningún modelo transcribe (0002). Descartar deja constancia en vez de obligar
    a inventar un texto ("n/a") que entraría al documento como si fuera de la RCA.
    """
    doc = _cargar_documento(carpeta / DOCUMENTO)
    if timbre not in {t.id for t in doc.timbres}:
        raise ValueError(f"no existe el timbre {timbre}")
    texto = _normalizar_timbre(texto)
    if descartar and texto:
        raise ValueError("para descartar un timbre, deja el texto vacío")
    revision = _leer_json(carpeta / REVISION)
    revision.setdefault("timbres", {})[timbre] = texto
    descartados = set(revision.get("timbres_descartados", [])) - {timbre}
    if descartar:
        descartados.add(timbre)
    revision["timbres_descartados"] = sorted(descartados)
    _escribir_json(carpeta / REVISION, revision)


def fijar_apartado(carpeta: Path, bloque: str, valor: str) -> None:
    """Anota (o borra, con "") si los párrafos de una duda de apartado vuelven a la letra o siguen en el subapartado."""
    doc = _cargar_documento(carpeta / DOCUMENTO)
    if bloque not in {d.bloque for d in esquema.armar(doc.bloques).dudas}:
        raise ValueError(f"no hay una duda de apartado que empiece en {bloque}")
    if valor not in (*esquema.DECISIONES, ""):
        raise ValueError(f"decisión de apartado inválida '{valor}': debe ser 'padre' o 'sub'")
    revision = _leer_json(carpeta / REVISION)
    revision.setdefault("apartados", {})[bloque] = valor
    _escribir_json(carpeta / REVISION, revision)


def esquema_de(carpeta: Path) -> esquema.Esquema:
    """El árbol de apartados de la lectura con las decisiones que lleva la persona.

    Se arma sobre documento.json, el mismo que muestra la interfaz. En el documento final un bloque
    conserva el id de su primera parte, así que su apartado es el de ese id.
    """
    doc = _cargar_documento(carpeta / DOCUMENTO)
    return esquema.armar(doc.bloques, _decisiones_de_apartado(_leer_json(carpeta / REVISION)))


def _decisiones_de_apartado(revision: dict) -> dict[str, str]:
    """Las decisiones de apartado válidas. Una revisión anterior a los apartados (2026-10-28) no las trae.

    Un valor raro escrito a mano cuenta como "sin decidir": la interfaz sigue abriendo y muestra la duda
    pendiente, y no se aprueba ni se abre la compuerta hasta que la persona decida.
    """
    apartados = revision.get("apartados", {})
    if not isinstance(apartados, dict):
        return {}
    return {k: v for k, v in apartados.items() if isinstance(k, str) and v in esquema.DECISIONES}


def _apartados_sin_decision(arbol: esquema.Esquema) -> list[str]:
    return [d.bloque for d in arbol.dudas if not d.decision]


def _normalizar_timbre(texto: str) -> str:
    """Espacios colapsados, sin caracteres de control y con largo máximo: lo mismo por la interfaz o a mano."""
    texto = " ".join(texto.split())
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in texto):
        raise ValueError("el texto del timbre trae caracteres de control o de dirección: escríbelo a mano")
    if len(texto) > MAX_TIMBRE:
        raise ValueError(f"el texto del timbre es demasiado largo (máximo {MAX_TIMBRE} caracteres)")
    return texto


def fijar_pagina(carpeta: Path, pagina: int, revisada: bool) -> None:
    total = n_paginas(carpeta)
    if not 1 <= pagina <= total:
        raise ValueError(f"páginas fuera de rango (el documento tiene {total}): {pagina}")
    revision = _leer_json(carpeta / REVISION)
    marcadas = set(revision["paginas_revisadas"])
    marcadas = marcadas | {pagina} if revisada else marcadas - {pagina}
    revision["paginas_revisadas"] = sorted(marcadas)
    _escribir_json(carpeta / REVISION, revision)


def leer_revision(carpeta: Path) -> dict:
    return _leer_json(carpeta / REVISION)


def aplicar_revision(carpeta: Path) -> Documento:
    doc = _cargar_documento(carpeta / DOCUMENTO)
    revision = _leer_json(carpeta / REVISION)
    decisiones = {d: v for d, v in revision["decisiones"].items() if v}
    pendientes = [d.id for d in doc.dudas if d.id not in decisiones]
    if pendientes:
        raise ValueError(f"dudas sin decisión: {', '.join(pendientes)}")
    transcripciones, descartados = _transcripciones(doc, revision)
    final = aplicar_decisiones(doc, decisiones, transcripciones, descartados)
    _escribir_json(carpeta / FINAL, final.a_dict())
    return final


def aprobar(carpeta: Path, revisor: str) -> dict:
    revisor = revisor.strip()
    if not revisor:
        raise ValueError("falta el nombre del revisor")
    final_ruta = carpeta / FINAL
    if not final_ruta.exists():
        raise ValueError(f"falta {FINAL}: corre primero 'aplicar'")
    doc = _cargar_documento(carpeta / DOCUMENTO)
    final = _cargar_documento(final_ruta)
    revision = _leer_json(carpeta / REVISION)

    decisiones = {d: v for d, v in revision["decisiones"].items() if v}
    sin_decision = [d.id for d in doc.dudas if d.id not in decisiones]
    if sin_decision:
        raise ValueError(f"dudas sin decisión: {', '.join(sin_decision)}")
    transcripciones, descartados = _transcripciones(doc, revision)
    if not _corresponde(aplicar_decisiones(doc, decisiones, transcripciones, descartados), final_ruta):
        raise ValueError(f"{FINAL} está desactualizado respecto de {REVISION}: corre 'aplicar' otra vez")

    faltan = [p for p in range(1, doc.n_paginas + 1) if p not in revision["paginas_revisadas"]]
    if faltan:
        raise ValueError(f"faltan páginas por revisar: {_rangos(faltan)} (de {doc.n_paginas})")
    arbol = esquema.armar(doc.bloques, _decisiones_de_apartado(revision))
    pendientes = _apartados_sin_decision(arbol)
    if pendientes:
        raise ValueError(f"apartados sin decisión: {', '.join(pendientes)}")

    aprobacion = {
        "revisor": revisor,
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fuente": doc.fuente,
        "sha256_pdf": doc.sha256_pdf,
        "sha256_documento": _huella(carpeta / DOCUMENTO),
        "sha256_documento_final": _huella(final_ruta),
        "sha256_revision": _huella(carpeta / REVISION),
        "n_paginas": doc.n_paginas,
        "paginas_revisadas": revision["paginas_revisadas"],
        "paginas_sin_texto": doc.paginas_sin_texto,
        "bloques": len(final.bloques),
        "dudas_resueltas": len(final.dudas),
        "timbres_transcritos": len(final.timbres),
        "apartados": len(arbol.apartados),
        "dudas_de_apartado_resueltas": len(arbol.dudas),
        "notas": revision.get("notas", ""),
    }
    _escribir_json(carpeta / APROBACION, aprobacion)
    return aprobacion


def compuerta(carpeta: Path) -> list[str]:
    """Devuelve los problemas que mantienen cerrada la fase 2. Lista vacía: está abierta.

    No se fía de lo que dicen los archivos sobre sí mismos: recalcula el documento
    final a partir de documento.json y las decisiones, y exige que sea idéntico.
    Límite conocido: aprobacion.json no está firmado criptográficamente, así que
    quien pueda escribir en la carpeta puede falsificarla. La compuerta protege
    contra descuidos y cambios posteriores, no contra alguien que quiera engañar.
    """
    aprobacion_ruta = carpeta / APROBACION
    final_ruta = carpeta / FINAL
    if not aprobacion_ruta.exists():
        return [f"falta {APROBACION}: ninguna persona aprobó la lectura"]
    if not final_ruta.exists():
        return [f"falta {FINAL}"]
    try:
        aprobacion = _leer_json(aprobacion_ruta)
        doc = _cargar_documento(carpeta / DOCUMENTO)
        final = _cargar_documento(final_ruta)
        return _problemas(carpeta, aprobacion, doc, final)
    except ValueError as error:
        return [str(error)]
    except (KeyError, TypeError, AttributeError) as error:
        return [f"no se pudo leer {APROBACION}: estructura inválida ({error!r})"]


def _problemas(carpeta: Path, aprobacion: dict, doc: Documento, final: Documento) -> list[str]:
    problemas: list[str] = []
    if _huella(carpeta / FINAL) != aprobacion["sha256_documento_final"]:
        problemas.append(f"la huella de {FINAL} no coincide: el documento cambió después de aprobarlo")
    if _huella(carpeta / DOCUMENTO) != aprobacion["sha256_documento"]:
        problemas.append(f"la huella de {DOCUMENTO} no coincide: la lectura cambió después de aprobarla")

    if _huella(carpeta / REVISION) != aprobacion["sha256_revision"]:
        problemas.append(f"la huella de {REVISION} no coincide: se cambiaron decisiones o páginas después de aprobar")

    decisiones = {d.id: d.decision for d in final.dudas}
    try:  # los timbres se leen de revision.json, que firma la aprobación, y no del final que se está verificando
        transcripciones, descartados = _transcripciones(doc, _leer_json(carpeta / REVISION))
    except ValueError as error:
        transcripciones, descartados = None, None
        problemas.append(str(error))
    if any(v is None for v in decisiones.values()) or {d.id for d in doc.dudas} - set(decisiones):
        problemas.append("hay dudas sin decisión")
    elif transcripciones is not None and not _corresponde(
            aplicar_decisiones(doc, decisiones, transcripciones, descartados), carpeta / FINAL):
        problemas.append(f"{FINAL} no corresponde a {DOCUMENTO} con sus decisiones")

    pendientes = _apartados_sin_decision(esquema.armar(doc.bloques, _decisiones_de_apartado(_leer_json(carpeta / REVISION))))
    if pendientes:
        problemas.append(f"hay apartados sin decisión: {', '.join(pendientes)}")

    if doc.n_paginas < 1 or aprobacion["n_paginas"] != doc.n_paginas:
        problemas.append("el número de páginas de la aprobación no coincide con el documento")
    faltan = [p for p in range(1, doc.n_paginas + 1) if p not in aprobacion["paginas_revisadas"]]
    if faltan:
        problemas.append(f"faltan páginas por revisar: {_rangos(faltan)}")
    if not isinstance(aprobacion["revisor"], str) or not aprobacion["revisor"].strip():
        problemas.append("la aprobación no tiene revisor")
    return problemas


def _corresponde(recalculado: Documento, ruta_final: Path) -> bool:
    """El documento final guardado es idéntico al que resulta de rehacer las decisiones.

    Un final escrito antes de que existiera `Bloque.uniones` (2026-10-26) no trae ese campo:
    se compara sin él, para no invalidar aprobaciones anteriores. Uno nuevo se compara completo.
    """
    guardado = _leer_json(ruta_final)
    esperado = recalculado.a_dict()
    normalizado = Documento.desde_dict(guardado).a_dict()
    if all("uniones" in b for b in guardado["bloques"]):
        return esperado == normalizado
    return _sin_uniones(esperado) == _sin_uniones(normalizado)


def _transcripciones(doc: Documento, revision: dict) -> tuple[dict[str, str], set[str]]:
    """Lo que la persona escribió para cada timbre y los que descartó. Falta uno: no se aplica ni se aprueba.

    Lo escrito a mano en revision.json pasa por la misma validación que lo escrito en la interfaz.
    Una revisión anterior a los timbres (2026-10-26) no trae las claves y su documento no tiene timbres.
    """
    ids = {t.id for t in doc.timbres}
    escritas: dict[str, str] = {}
    for k, v in revision.get("timbres", {}).items():
        if k in ids and isinstance(v, str):
            texto = _normalizar_timbre(v)
            if texto:
                escritas[k] = texto
    descartados = {k for k in revision.get("timbres_descartados", []) if k in ids and k not in escritas}
    faltan = [t.id for t in doc.timbres if t.id not in escritas and t.id not in descartados]
    if faltan:
        raise ValueError(f"timbres sin transcribir: {', '.join(faltan)}")
    return escritas, descartados


def _sin_uniones(doc: dict) -> dict:
    return {**doc, "bloques": [{k: v for k, v in b.items() if k != "uniones"} for b in doc["bloques"]]}


def _cargar_documento(ruta: Path) -> Documento:
    try:
        return Documento.desde_dict(_leer_json(ruta))
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f"no se pudo leer {ruta.name}: estructura inválida ({error!r})") from error


def _huella(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def _leer_json(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _escribir_json(ruta: Path, datos: dict) -> None:
    ruta.write_bytes((json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def _rangos(paginas: list[int]) -> str:
    return ", ".join(str(p) for p in paginas)


def _renderizar_paginas(ruta_pdf: Path, destino: Path, doc: Documento) -> None:
    """Una imagen por página y un recorte grande de cada timbre, para que la persona lo lea bien."""
    destino.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(ruta_pdf) as pdf:
        for numero, pagina in enumerate(pdf, start=1):
            pagina.get_pixmap(dpi=DPI_PAGINA).save(destino / f"p{numero:03d}.png")
        for t in doc.timbres:
            pagina = pdf[t.pagina - 1]
            recorte = (pymupdf.Rect(t.x0, t.y0, t.x1, t.y1) + (-4, -4, 4, 4)) & pagina.rect
            if recorte.is_empty:
                continue  # la interfaz mostrará el timbre sin imagen; la persona lo lee en la página completa
            pagina.get_pixmap(dpi=220, clip=recorte).save(destino / f"{t.id}.png")


def bloques_de_pagina(doc: Documento, n: int) -> tuple[list[Bloque], list[Bloque]]:
    """Los bloques que empiezan en la página n y los que vienen cosidos desde una página anterior.

    Un bloque cosido se muestra completo una sola vez, en su primera página; en las siguientes
    basta un aviso de que su comienzo sigue ese bloque.
    """
    propios = [b for b in doc.bloques if b.pagina_inicio == n]
    siguen = [b for b in doc.bloques if b.pagina_inicio < n <= b.pagina_fin]
    return propios, siguen


def partes_en_pagina(b: Bloque, n: int) -> list[str]:
    return [p for p in b.partes if p.startswith(f"p{n:03d}-")]


def _html_de_revision(doc: Documento) -> str:
    esc = html.escape
    dudas_por_bloque = {}
    for d in doc.dudas:
        dudas_por_bloque.setdefault(d.bloque_a, []).append(d)
        dudas_por_bloque.setdefault(d.bloque_b, []).append(d)

    secciones = []
    for n in range(1, doc.n_paginas + 1):
        items = []
        for e in (e for e in doc.eliminados if e.pagina == n):
            items.append(f'<li class="quitado"><b>Quitado ({esc(e.motivo)}):</b> {esc(e.texto)}</li>')
        propios, siguen = bloques_de_pagina(doc, n)
        for b in siguen:
            partes = ", ".join(partes_en_pagina(b, n))
            inicio = f"El comienzo de esta página ({esc(partes)}) sigue el bloque" if partes else \
                "Esta página no aporta texto propio al bloque"
            items.append(f'<li class="quitado">{inicio} <code>{esc(b.id)}</code> de la página {b.pagina_inicio}; '
                         'su texto completo está allá.</li>')
        for b in propios:
            etiquetas = []
            if b.fila:
                etiquetas.append(f"tabla: fila {b.fila}, columna {b.columna}")
            if b.pagina_inicio != b.pagina_fin:
                etiquetas.append(f"cosido automáticamente, págs. {b.pagina_inicio} a {b.pagina_fin}")
            for d in dudas_por_bloque.get(b.id, []):
                etiquetas.append(f"duda {d.id}: {d.motivo} (el código cree: {d.regla})")
            clase = "bloque duda" if any(t.startswith("duda") for t in etiquetas) else "bloque"
            nota = "".join(f"<div class='etq'>{esc(t)}</div>" for t in etiquetas)
            items.append(f'<li class="{clase}"><code>{esc(b.id)}</code> {esc(b.texto)}{nota}</li>')
        aviso = ""
        if n in doc.paginas_sin_texto:
            aviso = '<p class="aviso">Esta página no tiene capa de texto: hace falta OCR.</p>'
        for t in (t for t in doc.timbres if t.pagina == n):
            aviso += (f'<p class="aviso">Timbre {esc(t.id)}: texto en imagen dentro de la firma (número o fecha). '
                      f'Escríbelo en la interfaz (<code>rca-abierto revisar</code>). '
                      f'<img src="paginas/{esc(t.id)}.png" alt="Timbre {esc(t.id)}" style="max-width:260px"></p>')
        secciones.append(
            f'<section><h2>Página {n}</h2>{aviso}<div class="par">'
            f'<img src="paginas/p{n:03d}.png" alt="Página {n} del PDF"><ul>{"".join(items)}</ul></div></section>'
        )

    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>Revisión de lectura · {esc(doc.fuente)}</title>
<style>
body{{font:15px/1.5 system-ui,sans-serif;margin:24px;max-width:1200px}}
h1{{font-size:22px}} h2{{font-size:17px;margin:28px 0 8px}}
.par{{display:grid;grid-template-columns:minmax(0,380px) minmax(0,1fr);gap:20px;align-items:start}}
img{{max-width:100%;border:1px solid #bbb}}
ul{{list-style:none;margin:0;padding:0;display:grid;gap:8px}}
li{{padding:8px 10px;border:1px solid #ccc;border-radius:6px}}
li.quitado{{background:#f3f3f3;color:#555}} li.duda{{border-color:#b26a00;background:#fff4e0}}
.etq{{font-size:13px;color:#7a4a00;margin-top:4px}} code{{color:#555;margin-right:6px}}
.aviso{{background:#ffe3e3;padding:6px 10px;border-radius:6px}}
@media(max-width:800px){{.par{{grid-template-columns:1fr}}}}
</style></head><body>
<h1>Revisión de lectura: {esc(doc.fuente)}</h1>
<p>Compara cada página con el texto extraído. Resuelve las dudas en <code>revision.json</code>
(<code>"unir"</code> o <code>"separar"</code>), escribe los timbres en la interfaz, marca las páginas con
<code>rca-abierto marcar</code> y firma con <code>rca-abierto aprobar</code>.</p>
{"".join(secciones)}
</body></html>
"""
