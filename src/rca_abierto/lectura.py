"""Fase 1: del PDF a bloques con ID, sin ruido y con los cortes de página cosidos.

Ninguna función de este módulo corrige el texto. Las únicas normalizaciones son las
de las decisiones 0002 y 0010: un salto de línea dentro de un párrafo pasa a ser un
espacio (salvo tras el guion de una palabra cortada) y un superíndice numérico se
escribe como superíndice.

"""
from __future__ import annotations

import copy
import hashlib
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

import pymupdf

from .esquema import empieza_item, es_marca, es_vineta
from .modelos import Bloque, Casilla, Crudo, Documento, Duda, Eliminado, Timbre

ZONA_BORDE = 0.12  # el 12 % de arriba y de abajo de la página
FONDO = 0.85       # un bloque que termina más abajo llegó al fondo de la página
TOPE = 0.15        # un bloque que empieza más arriba está al tope de la página
LARGO_DE_PARRAFO = 40  # un texto más corto que esto sin punto es una etiqueta, no una frase cortada
LARGO_MAXIMO_DE_PIE = 250  # un "pie de firma" más largo que esto trae contenido: no se borra
MARGEN_DE_CORTE = 1.0  # puntos: un borde tiene que caer así de adentro del span para partirlo
MARCO = 0.85       # una línea vertical más larga que esta fracción de la página es el marco, no una celda
LETRA_INVISIBLE = 3.0  # puntos: una letra más chica no se ve al leer la página (el sello de la firma digital)
BLANCO = 0xFFFFFF  # color de letra de un span blanco
CASI_BLANCO = 0.85  # luminancia (0 a 1) desde la cual un relleno se confunde con el papel y la letra blanca no se ve (por ejemplo, un color pálido)
JUNTO = 3.0        # puntos: dos trozos de la misma página más cerca que esto no tienen espacio de párrafo entre ellos
JUNTO_EN_CELDA = 6.0  # puntos: en una celda, los párrafos pueden ir casi pegados; más lejos hay una línea en blanco
MISMO_BORDE = 1.5  # puntos: dos bordes más cerca que esto son el mismo borde
FUERA_DEL_MARGEN = 3.0  # puntos: un trozo que empieza más a la derecha del margen izquierdo no está alineado a la izquierda
LINEA_CORTA = 10.0  # puntos: en un texto justificado, una línea que termina más antes del margen derecho cierra su párrafo
JUSTIFICADO_MINIMO = 3  # líneas que llegan al margen derecho para dar por justificado un bloque (y un tercio o más)
ANCHO_DE_PARRAFO = 200.0  # puntos: un bloque más angosto (un timbre de firma) no se trata como texto justificado
ALTO_DE_TIMBRE = 30.0  # puntos: un timbre es una línea de texto en imagen; un sello o un logo es más alto
ALTO_MINIMO_DE_TIMBRE = 4.0  # puntos: una imagen más baja es una raya, no texto
SANGRIA = 40.0     # puntos: fuera de tablas, el trozo siguiente de un mismo párrafo empieza a lo más así de corrido
TITULO_CORTO = 0.7  # una línea con marca que llega a menos de esta fracción del ancho del texto es un título
AL_BORDE_DE_CELDA = 8.0  # puntos: una línea que termina así de cerca del borde derecho de su celda se cortó por falta de espacio
SANGRIA_FRANCESA = 25.0  # puntos: el texto de una viñeta empieza a lo más así después del guion
SUPERINDICE_RELATIVO = 0.85  # un superíndice es más chico que la letra de su línea; si no, es texto subido

# Solo el pie que pone el SEA: su frase completa o la dirección del validador. Una obligación que
# hable de "validar las firmas" no es el pie.
_FIRMA = re.compile(r"validador\.sea\.gob\.cl|para validar las firmas de este document[oó]", re.IGNORECASE)
_NUMERO_DE_PAGINA = re.compile(r"^(?:p[áa]g(?:ina|\.)?\s*)?\d+(?:\s*(?:de|/)\s*\d+)?$", re.IGNORECASE)
_CIERRE = re.compile(r"[.;:!?)\]»\"”…]\s*$")
_APERTURAS = "«\"“(¿¡"
# Inicio de un ítem de lista o de un título numerado: "f) ", "a. ", "a.2) ", "i.1) ", "ii) ", "(1) ",
# "1. ", "4.3.1) ", "- ", "• ". Una viñeta pegada («-Transporte») no la reconoce esta expresión: usar _es_item.
_ENUMERADOR = re.compile(r"^(?:\(?(?:[a-z]|[ivxlc]{1,4}|\d+)(?:\.\d+)*[.)]|[-–—•▪●])\s", re.IGNORECASE)
_MARCA = re.compile(r"^[\[\(]\s*[xX✓✔]\s*[\]\)]$|^[xX]$")  # "[X]", "(X)", "X"
# Una palabra cortada al final de la línea con su guion ("mina-" y "planta"): el salto no es un espacio.
_GUION_DE_CORTE = re.compile(r"[^\W\d_][-‐]$")
# Una viñeta con guion (corto o largo) o «•», con o sin espacio antes de la letra: «- Transporte», «-Transporte».
_VINETA_FRANCESA = re.compile(r"^\s*[-–—•▪●]\s*\S")
_MARCAS_DE_VINETA = frozenset("-–—•▪●")
# Un guion pegado a una letra o a un número ("Til-", "(2010-", "N° 1-"): si lo que sigue empieza en
# mayúscula o con un dígito es un nombre o un rango partido en dos líneas ("Til-Til", "2010-2017").
_GUION_DE_NOMBRE = re.compile(r"[^\W_][-‐]$")
_SUPERINDICE = re.compile(r"[0-9+\-−=()]+")
_A_SUPERINDICE = str.maketrans("0123456789+-−=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾")
# Una frase no termina en una palabra de enlace: si el texto acaba así, sigue en otra parte.
# Cuenta en minúscula ("de", "la"), o en un título todo en mayúsculas ("…SIGNIFICATIVA DE"). Una
# mayúscula suelta en un texto normal identifica algo ("Alternativa A", "sector E"): no es enlace.
_ENLACES = frozenset("""
a al ante bajo con contra de del desde durante e el en entre hacia hasta la las lo los mediante o para por
que se según sin sobre su sus tras u un una unos unas y n° nº inciso letra numeral""".split())
_ENLACES_EN_MAYUSCULA = frozenset({"N°", "Nº"})
# Abreviaturas que terminan en punto sin cerrar la frase: después puede venir «4°» o «a)» sin ser un ítem.
_ABREVIATURAS = frozenset("art arts inc incs núm num n° nº pág págs cap res ex sr sra dr ing lit ord".split())


class Bordes(NamedTuple):
    """Bordes de celda dibujados en una página."""

    verticales: list[tuple[float, float, float]]  # (x, y0, y1)
    horizontales: list[tuple[float, float, float]]  # (y, x0, x1)


class Celda(NamedTuple):
    izquierda: float  # x del borde izquierdo
    arriba: float  # y del borde de arriba: identifica la fila
    con_techo: bool = True  # False si no hay una línea horizontal arriba y "arriba" es el inicio del borde vertical
    columna: int = 0  # lugar del borde izquierdo entre los bordes verticales distintos de su tabla (desde 1)


class Unidad(NamedTuple):
    """Un trozo de texto de la página, ya separado del pie de firma y de las celdas vecinas."""

    x0: float
    y0: float
    x1: float
    y1: float
    texto: str
    celda: Celda | None
    invisible: bool = False
    letra_blanca: bool = False  # invisible porque la letra es blanca y no hay un relleno oscuro debajo


# ---- lectura ----

def leer(ruta_pdf: str | Path) -> Documento:
    ruta = Path(ruta_pdf)
    crudos, alturas, sin_texto, n_paginas, timbres = extraer(ruta)
    limpios, eliminados = limpiar(crudos, alturas, n_paginas)
    bloques, dudas = coser(limpios, alturas)
    ubicar_en_tablas(bloques, limpios)
    return Documento(
        fuente=ruta.name,
        sha256_pdf=hashlib.sha256(ruta.read_bytes()).hexdigest(),
        n_paginas=n_paginas,
        paginas_sin_texto=sin_texto,
        bloques=bloques,
        eliminados=eliminados,
        dudas=dudas,
        casillas=detectar_casillas(limpios),
        timbres=timbres,
    )


def extraer(ruta: Path) -> tuple[list[Crudo], dict[int, float], list[int], int, list[Timbre]]:
    crudos: list[Crudo] = []
    alturas: dict[int, float] = {}
    sin_texto: list[int] = []
    timbres: list[Timbre] = []
    try:
        pdf = pymupdf.open(ruta)
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as error:
        raise ValueError(f"no se pudo leer el PDF: {error}") from error
    with pdf:
        if pdf.needs_pass:
            raise ValueError("no se pudo leer el PDF: está cifrado")
        n_paginas = pdf.page_count
        for numero, pagina in enumerate(pdf, start=1):
            alturas[numero] = pagina.rect.height
            # Sin los bytes de las imágenes: los timbres se buscan aparte, solo con su posición.
            # rawdict trae la posición de cada letra: sirve para partir un trozo que cruza un borde de celda.
            detalle = _con_texto(pagina.get_text("rawdict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES))
            k = 0
            visibles = 0  # una página con solo el sello invisible sigue siendo una página sin texto (hace falta OCR)
            for u in _unidades_de_texto(pagina, _bordes_dibujados(pagina), detalle):
                texto = _una_linea(u.texto)
                if not texto:
                    continue
                k += 1
                visibles += not u.invisible
                crudos.append(Crudo(
                    id=f"p{numero:03d}-b{k:02d}", pagina=numero, y0=u.y0, y1=u.y1, texto=texto,
                    en_tabla=u.celda is not None, x0=u.x0, x1=u.x1, celda_arriba=u.celda.arriba if u.celda else None,
                    celda_izquierda=u.celda.izquierda if u.celda else None,
                    celda_columna=u.celda.columna if u.celda else None, invisible=u.invisible, letra_blanca=u.letra_blanca,
                    fila_dibujada=u.celda.con_techo if u.celda else True,
                ))
            if visibles == 0:
                sin_texto.append(numero)
            timbres.extend(_timbres(pagina, numero, primer_numero=len(timbres) + 1))
    return crudos, alturas, sin_texto, n_paginas, timbres


def _con_texto(detalle: dict) -> dict:
    """Agrega a cada span de un rawdict su «text», unido desde sus letras, como lo trae el modo dict."""
    for bloque in detalle["blocks"]:
        for linea in bloque.get("lines", ()):
            for span in linea["spans"]:
                span["text"] = "".join(c["c"] for c in span["chars"])
    return detalle


def _timbres(pagina: pymupdf.Page, numero: int, primer_numero: int) -> list[Timbre]:
    """Las imágenes dentro de un campo de firma: el timbre con el número y la fecha de la resolución.

    Las RCA firmadas en el SEA traen el número y la fecha como imagen en el campo de la firma, no como
    texto. Tiene la forma de una línea de texto: más ancha que alta y de ALTO_MINIMO_DE_TIMBRE a
    ALTO_DE_TIMBRE puntos de alto. El sello redondo de la Firma Electrónica (86 x 86 puntos en una RCA real)
    no trae nada que leer, una raya tampoco, y una imagen fuera de los campos de firma (un logo, un mapa)
    no es un timbre. La misma imagen dibujada dos veces en el mismo lugar es un solo timbre. Si aun así
    la imagen no trae texto, la persona que revisa la descarta.
    """
    firmas = [(w.field_name or "", w.rect) for w in pagina.widgets(types=[pymupdf.PDF_WIDGET_TYPE_SIGNATURE])
              if not w.rect.is_empty]
    if not firmas:
        return []
    timbres: list[Timbre] = []
    vistos: set[tuple[float, float, float, float]] = set()
    for imagen in pagina.get_image_info():
        x0, y0, x1, y1 = (round(v, 1) for v in imagen["bbox"])
        alto = y1 - y0
        if not ALTO_MINIMO_DE_TIMBRE <= alto <= ALTO_DE_TIMBRE or x1 - x0 <= alto or (x0, y0, x1, y1) in vistos:
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        campo = next((nombre for nombre, r in firmas if r.x0 - 2 <= cx <= r.x1 + 2 and r.y0 - 2 <= cy <= r.y1 + 2), None)
        if campo is not None:
            vistos.add((x0, y0, x1, y1))
            timbres.append(Timbre(id=f"t{primer_numero + len(timbres):03d}", pagina=numero,
                                  x0=x0, y0=y0, x1=x1, y1=y1, campo=campo))
    return timbres


def _unidades_de_texto(pagina: pymupdf.Page, bordes: Bordes, dic: dict) -> list[Unidad]:
    """Trozos de texto de la página en orden de lectura.

    Se parte de los bloques de PyMuPDF, en el orden del PDF, y se corrigen tres defectos medidos en
    RCAs reales:
    - un bloque puede juntar un párrafo con el pie de firma: se separa por línea;
    - un bloque puede juntar celdas vecinas de una tabla, incluso en una misma línea: se separa
      por los bordes que dibuja el PDF;
    - el sello de la firma digital es texto de 1 punto, que no se ve, y una letra blanca sin un
      relleno oscuro debajo tampoco: van aparte, al final, y la limpieza los quita con su motivo.
    Solo dentro de una tabla se cambia el orden: por fila y luego por columna, la etiqueta antes que
    el valor. Fuera de las tablas manda el orden del PDF (en dos columnas, una y después la otra).
    """
    bloques = [b for b in pagina.get_text("blocks") if b[6] == 0]
    detalle = [b for b in dic["blocks"] if b["type"] == 0]
    if len(detalle) != len(bloques):  # no deberían diferir; si pasa, se conserva la lectura simple
        detalle = [None] * len(bloques)

    rellenos = _fondos_de_letra_blanca(pagina) if _hay_letra_blanca(detalle) else []
    unidades: list[Unidad] = []
    invisibles: list[Unidad] = []
    for (x0, y0, x1, y1, texto, *_), crudo in zip(bloques, detalle):
        if crudo is None:
            unidades.append(Unidad(x0, y0, x1, y1, texto, _celda((x0 + x1) / 2, (y0 + y1) / 2, bordes)))
            continue
        for tipo, tramo in _tramos(crudo["lines"], rellenos):
            if tipo in ("invisible", "blanco"):
                invisibles.append(Unidad(
                    min(ln["bbox"][0] for ln in tramo), min(ln["bbox"][1] for ln in tramo),
                    max(ln["bbox"][2] for ln in tramo), max(ln["bbox"][3] for ln in tramo),
                    "\n".join(_texto_de_spans(ln["spans"]) for ln in tramo), None, invisible=True,
                    letra_blanca=tipo == "blanco"))
            else:
                unidades.extend(_separar_por_celda(tramo, bordes))
    return _ordenar_tablas(unidades) + invisibles


def _ordenar_tablas(unidades: list[Unidad]) -> list[Unidad]:
    """Ordena por fila y columna cada tramo seguido de unidades de tabla; el resto queda donde está."""
    resultado: list[Unidad] = []
    tabla: list[Unidad] = []
    for u in unidades:
        if u.celda is not None:
            tabla.append(u)
            continue
        resultado.extend(sorted(tabla, key=_orden_en_tabla))
        tabla = []
        resultado.append(u)
    resultado.extend(sorted(tabla, key=_orden_en_tabla))
    return resultado


def _orden_en_tabla(u: Unidad) -> tuple[float, float, float]:
    return round(u.celda.arriba), u.celda.izquierda, u.y0


def _tramos(lineas_pdf: list[dict], rellenos: list[pymupdf.Rect] = ()) -> list[tuple[str, list[dict]]]:
    """Corta un bloque en tramos de líneas seguidas del mismo tipo: pie de firma, texto invisible o contenido.

    Devuelve (tipo, líneas) por tramo, con tipo «pie», «invisible» (letra chica), «blanco» o «texto».
    """
    tramos: list[tuple[str, list[dict]]] = []
    anterior: str | None = None
    for original in lineas_pdf:
        if _FIRMA.search("".join(s["text"] for s in original["spans"])):
            partes = [("pie", original)]
        else:
            partes = _partir_por_visibilidad(original, rellenos)
        for tipo, linea in partes:
            if not tramos or tipo != anterior:
                tramos.append((tipo, []))
            tramos[-1][1].append(linea)
            anterior = tipo
    return tramos


def _es_justificado(lineas: list[dict], derecha: float) -> bool:
    """El texto llega a un margen derecho común: al menos tres líneas, y un tercio de ellas, terminan en él.

    Solo ahí una línea corta dice algo: en un texto alineado a la izquierda todas lo son.
    """
    con_texto = [ln for ln in lineas if _texto_de_spans(ln["spans"]).strip()]
    if not con_texto or derecha - min(ln["bbox"][0] for ln in con_texto) < ANCHO_DE_PARRAFO:
        return False  # un timbre de firma o una columna angosta: sus líneas llegan al borde por casualidad
    llenas = sum(1 for ln in con_texto if derecha - ln["bbox"][2] <= MISMO_BORDE)
    return llenas >= JUSTIFICADO_MINIMO and 3 * llenas >= len(con_texto)


def _termina_parrafo(corta: str, siguiente: str) -> bool:
    """Una línea corta de un texto justificado cierra su párrafo («…suficientes.» / «También se…»),
    salvo que la frase siga a la vista: termina en coma, guion de corte o enlace, es solo la marca de una viñeta
    o de un ítem («-», «a)»: su texto viene abajo), sigue pegada a lo de abajo («2010-» / «2017»),
    o no cierra y lo que viene empieza en minúscula."""
    ultima = corta.split()[-1]
    if corta.endswith(",") or _GUION_DE_CORTE.search(corta) or (ultima.islower() and ultima in _ENLACES):
        return False
    if _pega_sin_espacio(corta, siguiente):
        return False
    if corta == ultima and (corta in _MARCAS_DE_VINETA or _ENUMERADOR.match(corta + " ")):
        return False
    return _cierra_frase(corta) or not siguiente[:1].islower()


def _es_titulo_en_su_linea(texto: str, x1: float, izquierda: float, derecha: float) -> bool:
    """Una línea con marca de apartado que termina bien antes del margen derecho, sin cerrar la frase ni
    acabar en una palabra de enlace: es un título («k.2) Control») y el párrafo que sigue
    es otro trozo."""
    if not es_marca(texto) or _cierra_frase(texto) or x1 - izquierda >= TITULO_CORTO * (derecha - izquierda):
        return False
    return texto.split()[-1].casefold() not in _ENLACES


def _es_item(texto: str) -> bool:
    """El texto empieza un ítem de lista: una enumeración («a) », «1. », «- ») o una viñeta pegada («-Transporte»).

    Es el único reconocedor de «aquí empieza otro ítem» para unir trozos. Un guion pegado a un número o a una
    minúscula («-3,5 °C», «-til») no abre ítem: es un signo o el resto de una palabra (esquema.es_vineta).
    """
    return bool(_ENUMERADOR.match(texto)) or es_vineta(texto)


def _cierra_frase(texto: str) -> bool:
    """La línea termina una frase. El punto de una abreviatura («art.», «N°.», «D.S.», «letra a.») no la termina."""
    if not _CIERRE.search(texto):
        return False
    ultima = texto.split()[-1]
    if not ultima.endswith("."):
        return True
    palabra = ultima.rstrip(".").casefold()
    return not (palabra in _ABREVIATURAS or len(palabra) <= 1 or "." in palabra)


def _partir_por_visibilidad(linea: dict, rellenos: list[pymupdf.Rect]) -> list[tuple[str, dict]]:
    """La línea como (tipo, línea): «texto» lo que se ve, «invisible» (letra de menos de LETRA_INVISIBLE puntos)
    o «blanco» (letra blanca sin un fondo en que se vea) lo que no.

    Se decide span por span: una línea con un trozo blanco y otro visible se parte en dos, y el blanco no
    queda pegado al texto de al lado. Nadie ve esas letras al leer la página. Por ejemplo: «<NUM_RES>» y
    «<FECHA_RESOLUCION>», TimesNewRoman 11 en 0xFFFFFF, se pegaban al texto de al lado. Los spans que son solo
    espacios acompañan a lo visible.
    """
    ocultos: list[dict] = []
    visibles: list[dict] = []
    for span in linea["spans"]:
        if span["text"].strip() and (span["size"] < LETRA_INVISIBLE or _es_blanco_sin_fondo(span, rellenos)):
            ocultos.append(span)
        else:
            visibles.append(span)
    if not ocultos:
        return [("texto", linea)]
    tipo = "invisible" if all(s["size"] < LETRA_INVISIBLE for s in ocultos) else "blanco"
    if not any(s["text"].strip() for s in visibles):
        return [(tipo, linea)]
    return [("texto", _con_spans(linea, visibles)), (tipo, _con_spans(linea, ocultos))]


def _con_spans(linea: dict, spans: list[dict]) -> dict:
    """La misma línea con solo esos spans y su caja ajustada a ellos."""
    cajas = [s["bbox"] for s in spans]
    return dict(linea, spans=spans, bbox=(min(c[0] for c in cajas), min(c[1] for c in cajas),
                                          max(c[2] for c in cajas), max(c[3] for c in cajas)))


def _es_blanco_sin_fondo(span: dict, fondos: list[pymupdf.Rect]) -> bool:
    """Letra blanca cuyo centro no cae sobre ningún fondo en que se vea."""
    if span.get("color") != BLANCO:
        return False
    x0, y0, x1, y1 = span["bbox"]
    centro = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
    return not any(centro in r for r in fondos)


def _hay_letra_blanca(detalle: list) -> bool:
    return any(s.get("color") == BLANCO and s["text"].strip()
               for b in detalle if b is not None for ln in b["lines"] for s in ln["spans"])


def _fondos_de_letra_blanca(pagina: pymupdf.Page) -> list[pymupdf.Rect]:
    """Donde la letra blanca se ve: los rellenos dibujados que no son casi blancos y las imágenes.

    Se borra solo lo que seguro no se ve, y en la duda se conserva. Blanco sobre naranja o verde claro se ve;
    el contenido de una imagen (un banner, un logo) no se mira, así que cuenta todo su rectángulo.
    """
    fondos: list[pymupdf.Rect] = []
    for dibujo in pagina.get_drawings():
        color = dibujo.get("fill")
        if not color or "f" not in (dibujo.get("type") or "") or dibujo.get("fill_opacity", 1) == 0:
            continue
        r, g, b = (color * 3)[:3] if len(color) == 1 else color[:3]
        if 0.299 * r + 0.587 * g + 0.114 * b < CASI_BLANCO:
            fondos.append(pymupdf.Rect(dibujo["rect"]))
    fondos.extend(pymupdf.Rect(imagen["bbox"]) for imagen in pagina.get_image_info())
    return fondos


def _texto_de_spans(spans: list[dict]) -> str:
    """Une los trozos de una línea. Un superíndice numérico se escribe como superíndice.

    Sin eso, "50.000 m³" queda como "50.000 m3" y una llamada a nota ("texto¹") se pega al texto.
    Un superíndice que no es número ("1er") queda igual. PyMuPDF también marca como superíndice un
    texto del mismo tamaño apenas subido ("RCA-2020"): solo cuenta si la letra es más chica que la de
    la línea.
    """
    tamanos = [s.get("size", 0.0) for s in spans if s["text"].strip()]
    letra = max(tamanos, default=0.0)
    partes: list[str] = []
    for s in spans:
        texto = s["text"]
        if (s.get("flags", 0) & pymupdf.TEXT_FONT_SUPERSCRIPT and _SUPERINDICE.fullmatch(texto.strip())
                and s.get("size", letra) < SUPERINDICE_RELATIVO * letra):
            texto = texto.translate(_A_SUPERINDICE)
        partes.append(texto)
    return "".join(partes)


def _partir_en_bordes(linea: dict, bordes: Bordes) -> list[dict]:
    """Los spans de la línea, con cada uno que cruza un borde vertical dibujado partido en el borde.

    A veces el PDF escribe en un solo span el texto de dos celdas («Referencia al ICE» y «Para mayor
    detalle…»; la fila «Fase 1,0 2,0…») y mandar el span entero a la celda
    de su centro deja una palabra en la celda vecina. Cada letra va a la celda donde cae su centro, y los
    espacios que quedan en el corte se quitan. Un span que no cruza ningún borde queda como está.
    """
    if abs(linea.get("dir", (1.0, 0.0))[1]) > 0.1:  # texto girado: el orden por x no es el de lectura
        return linea["spans"]
    spans: list[dict] = []
    for span in linea["spans"]:
        x0, y0, x1, y1 = span["bbox"]
        cruces = _sin_dobles(sorted(
            x for x, v0, v1 in bordes.verticales
            if v0 - 1 <= (y0 + y1) / 2 <= v1 + 1 and x0 + MARGEN_DE_CORTE < x < x1 - MARGEN_DE_CORTE))
        if not cruces or "chars" not in span or len(_bordes_a_la_altura((y0 + y1) / 2, bordes)) < 3:
            spans.append(span)
            continue
        piezas: list[tuple[int, list[dict]]] = []
        for letra in span["chars"]:
            lugar = sum(1 for x in cruces if x < (letra["bbox"][0] + letra["bbox"][2]) / 2)
            if not piezas or piezas[-1][0] != lugar:
                piezas.append((lugar, []))
            piezas[-1][1].append(letra)
        for _, letras in piezas:
            texto = "".join(c["c"] for c in letras)
            if not texto.strip():
                continue
            # Se quitan los espacios sobrantes en el corte y el bbox se ajusta a las letras que quedan.
            ini = len(texto) - len(texto.lstrip())
            fin = len(texto.rstrip())
            letras = letras[ini:fin]
            spans.append(dict(span, text=texto.strip(), chars=letras,
                              bbox=(min(c["bbox"][0] for c in letras), y0, max(c["bbox"][2] for c in letras), y1)))
    return spans


def _separar_por_celda(lineas_pdf: list[dict], bordes: Bordes) -> list[Unidad]:
    """Parte un tramo de líneas en las celdas de tabla que toca, en el orden en que aparecen.

    El texto fuera de tablas queda junto mientras no lo interrumpa una celda, o mientras una línea
    no empiece con una marca de apartado o una viñeta justo después de una frase cerrada (o de «:»), o
    con una viñeta cuando el trozo ya es una lista: ese es otro ítem («2°.» del RESUELVO de una RCA real
    venía pegado al «1°.»; decisión 0012). También lo corta una línea solo de espacios, que termina el
    párrafo, y un título de apartado que ocupa su propia línea. Los trozos de cada línea se toman en el orden del PDF, sin reordenarlos por posición: en un texto girado el
    orden por x está invertido.
    """
    grupos: dict[Celda | tuple[str, int], list[tuple[float, float, float, float, str]]] = {}
    tramo_fuera = 0
    ultima_fuera = ""  # la última línea fuera de tablas, para saber si cerró la frase
    celdas_por_linea = [[(_celda((s["bbox"][0] + s["bbox"][2]) / 2, (s["bbox"][1] + s["bbox"][3]) / 2, bordes), s)
                         for s in _partir_en_bordes(ln, bordes)] for ln in lineas_pdf]
    fuera = [ln for ln, celdas in zip(lineas_pdf, celdas_por_linea) if all(c is None for c, _ in celdas)]
    # Los márgenes salen de las líneas con texto: un espacio suelto más allá del margen
    # no debe correr el borde derecho del texto justificado.
    con_texto = [ln for ln in fuera if _texto_de_spans(ln["spans"]).strip()] or fuera
    izquierda = min((ln["bbox"][0] for ln in con_texto), default=0.0)
    derecha = max((ln["bbox"][2] for ln in con_texto), default=0.0)
    justificado = _es_justificado(fuera, derecha)
    titulo_pendiente = False  # la línea anterior era un título de apartado solo en su línea
    corta_pendiente = False  # la línea anterior, en un texto justificado, terminó antes del margen derecho
    primera_del_trozo: dict[int, str] = {}  # la primera línea de cada trozo fuera de tablas, para saber si es una lista
    for linea, celdas in zip(lineas_pdf, celdas_por_linea):
        if all(celda is None for celda, _ in celdas):
            texto = _texto_de_spans(linea["spans"]).strip()
            if texto and (titulo_pendiente or (corta_pendiente and _termina_parrafo(ultima_fuera, texto))):
                tramo_fuera += 1
            titulo_pendiente = corta_pendiente = False
            # Una viñeta abre trozo si la frase anterior cerró o si la lista ya había empezado en este trozo
            # (cada viñeta es un ítem aunque su línea no cierre). Una línea que solo empieza con
            # «- 2017)» en medio de una frase no entra en ninguno de los dos casos.
            if texto and empieza_item(texto) and (
                    _cierra_frase(ultima_fuera) or (es_vineta(texto) and es_vineta(primera_del_trozo.get(tramo_fuera, "")))):
                tramo_fuera += 1
            ultima_fuera = texto
            if not texto:  # hay PDF que separan los párrafos con una línea de espacios dentro del bloque
                tramo_fuera += 1
                continue
            primera_del_trozo.setdefault(tramo_fuera, texto)
            titulo_pendiente = _es_titulo_en_su_linea(texto, linea["bbox"][2], izquierda, derecha)
            corta_pendiente = justificado and derecha - linea["bbox"][2] > LINEA_CORTA
        else:
            titulo_pendiente = corta_pendiente = False
        por_celda: dict[Celda | tuple[str, int], list[dict]] = {}
        for celda, span in celdas:
            por_celda.setdefault(celda or ("fuera", tramo_fuera), []).append(span)
        for clave, spans in por_celda.items():
            grupos.setdefault(clave, []).append((
                min(s["bbox"][0] for s in spans), min(s["bbox"][1] for s in spans),
                max(s["bbox"][2] for s in spans), max(s["bbox"][3] for s in spans), _texto_de_spans(spans)))
        if any(isinstance(clave, Celda) for clave in por_celda):
            tramo_fuera += 1  # el texto que venga después de una celda es otro trozo
    return [Unidad(min(t[0] for t in g), min(t[1] for t in g), max(t[2] for t in g), max(t[3] for t in g),
                   "\n".join(t[4] for t in g), clave if isinstance(clave, Celda) else None)
            for clave, g in grupos.items() if any(t[4].strip() for t in g)]


# ---- bordes dibujados ----

def _bordes_dibujados(pagina: pymupdf.Page) -> Bordes:
    """Bordes de celda dibujados en la página.

    El marco de la página no es el borde de una celda (las RCA del SEA traen uno invisible): son
    a lo más dos verticales que cubren casi toda la página. Si hay tres o más, es una tabla alta.
    Una horizontal solo cuenta si toca una vertical en un extremo: así un subrayado no parte un
    párrafo.
    """
    verticales: list[tuple[float, float, float]] = []
    horizontales: list[tuple[float, float, float]] = []
    for dibujo in pagina.get_drawings():
        trazo = "s" in (dibujo.get("type") or "")
        for item in dibujo["items"]:
            if item[0] == "l":
                p, q = item[1], item[2]
                if abs(p.x - q.x) < 1 and abs(p.y - q.y) >= 8:
                    verticales.append((p.x, min(p.y, q.y), max(p.y, q.y)))
                elif abs(p.y - q.y) < 1 and abs(p.x - q.x) >= 8:
                    horizontales.append((p.y, min(p.x, q.x), max(p.x, q.x)))
            elif item[0] == "re":
                r = item[1]
                if r.width <= 2.5 and r.height >= 8:  # un borde vertical dibujado como rectángulo delgado
                    verticales.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
                elif r.height <= 2.5 and r.width >= 8:
                    horizontales.append(((r.y0 + r.y1) / 2, r.x0, r.x1))
                elif trazo and r.width > 2.5 and r.height > 2.5:  # un rectángulo con contorno
                    verticales += [(r.x0, r.y0, r.y1), (r.x1, r.y0, r.y1)]
                    horizontales += [(r.y0, r.x0, r.x1), (r.y1, r.x0, r.x1)]

    largas = [v for v in verticales if v[2] - v[1] >= MARCO * pagina.rect.height]
    if len(_sin_dobles(sorted(v[0] for v in largas))) <= 2:
        verticales = [v for v in verticales if v not in largas]

    def toca_vertical(y: float, x: float) -> bool:
        return any(abs(vx - x) <= 2 and vy0 - 2 <= y <= vy1 + 2 for vx, vy0, vy1 in verticales)

    horizontales = [h for h in horizontales if toca_vertical(h[0], h[1]) or toca_vertical(h[0], h[2])]
    return Bordes(verticales, horizontales)


def _celda(cx: float, cy: float, bordes: Bordes) -> Celda | None:
    """La celda de tabla que contiene el punto, o None si no está en una tabla.

    Una tabla tiene al menos dos columnas a esa altura. Un recuadro de una sola columna (las RCA
    encierran secciones enteras de texto corrido en uno) no es una tabla.
    """
    a_la_altura = [(x, y0) for x, y0, y1 in bordes.verticales if y0 - 1 <= cy <= y1 + 1]
    distintos = _bordes_a_la_altura(cy, bordes)
    if len(distintos) < 3:
        return None
    izquierda = [(x, y0) for x, y0 in a_la_altura if x < cx - 1]
    if not izquierda or not any(x > cx + 1 for x, _ in a_la_altura):
        return None
    borde_x, inicio_vertical = max(izquierda)
    de_la_tabla = _bordes_de_la_tabla(cy, bordes, borde_x) or distintos  # sin tabla conectada, los bordes de su altura
    columna = min(range(len(de_la_tabla)), key=lambda i: abs(de_la_tabla[i] - borde_x)) + 1
    arriba = [y for y, x0, x1 in bordes.horizontales if y < cy - 1 and x0 - 1 <= cx <= x1 + 1]
    if not arriba:
        return Celda(borde_x, inicio_vertical, con_techo=False, columna=columna)
    return Celda(borde_x, max(arriba), columna=columna)


def _bordes_a_la_altura(cy: float, bordes: Bordes) -> list[float]:
    """Las x de los bordes verticales distintos dibujados a esa altura, de izquierda a derecha."""
    return _sin_dobles(sorted(x for x, y0, y1 in bordes.verticales if y0 - 1 <= cy <= y1 + 1))


def _bordes_de_la_tabla(cy: float, bordes: Bordes, borde_x: float | None = None) -> list[float]:
    """Las x de los bordes verticales distintos de la tabla de la celda, de izquierda a derecha.

    La tabla son los verticales que se tocan, de arriba abajo, con los de esa altura. Así una fila con
    celdas combinadas numera sus celdas como las demás («Total» sobre las columnas 1 a 4 y «1,0»
    en la 5), y una tabla separada por texto en la misma página no cuenta.
    Solo cuentan los verticales conectados con el borde de la celda por las horizontales que los tocan
    (dos tablas lado a lado no se funden), y una fila de arriba o de abajo solo se suma si sus bordes están
    todos entre los de la tabla, o si los incluye: dos tablas pegadas con columnas distintas no son una.
    """
    desde = [i for i, v in enumerate(bordes.verticales)
             if v[1] - 1 <= cy <= v[2] + 1 and (borde_x is None or abs(v[0] - borde_x) <= MISMO_BORDE)]
    if not desde:
        return []
    conectados = [bordes.verticales[i] for i in _verticales_conectados(bordes, desde)]
    por_bandas = _bordes_por_bandas(cy, bordes, conectados)
    if por_bandas:
        return por_bandas
    tabla = [v for v in conectados if v[1] - 1 <= cy <= v[2] + 1]
    resto = [v for v in conectados if v not in tabla]
    while True:
        arriba, abajo = min(v[1] for v in tabla), max(v[2] for v in tabla)
        vecinos = [v for v in resto if v[1] - 1 <= abajo and v[2] + 1 >= arriba]
        # Cada lado por separado: una fila de arriba compatible no arrastra a la de abajo que no lo es.
        for lado in ([v for v in vecinos if v[1] < arriba - 1], [v for v in vecinos if v[2] > abajo + 1]):
            if lado and _son_compatibles(tabla, lado):
                tabla += lado
                resto = [v for v in resto if v not in lado]
                break
        else:
            interiores = [v for v in vecinos if arriba - 1 <= v[1] and v[2] <= abajo + 1]
            if not interiores:
                return _sin_dobles(sorted(x for x, _, _ in tabla))
            tabla += interiores
            resto = [v for v in resto if v not in interiores]


def _bordes_por_bandas(cy: float, bordes: Bordes, conectados: list[tuple[float, float, float]]) -> list[float]:
    """Los bordes de la tabla, banda por banda entre las horizontales: [] si no hay bandas con que decidirlo.

    Un vertical largo puede cruzar dos tablas pegadas (el borde de afuera dibujado de una vez, revisión de
    Codex del PR #3): mirar sus extremos fundiría las tablas. Se parte de la banda de la celda y se suma la de
    arriba o la de abajo mientras sus bordes sean compatibles con los ya reunidos.
    """
    ys = _sin_dobles(sorted({h[0] for h in bordes.horizontales if any(_toca(h, v) for v in conectados)}))
    bandas = [_sin_dobles(sorted(x for x, y0, y1 in conectados if y0 - 1 <= (a + b) / 2 <= y1 + 1))
              for a, b in zip(ys, ys[1:])]
    propia = next((k for k, (a, b) in enumerate(zip(ys, ys[1:])) if a - 1 <= cy <= b + 1), None)
    if propia is None or len(bandas[propia]) < 2:
        return []
    tabla = list(bandas[propia])
    for paso in (-1, 1):
        k = propia + paso
        while 0 <= k < len(bandas) and len(bandas[k]) >= 2 and _xs_compatibles(tabla, bandas[k]):
            tabla = _sin_dobles(sorted(tabla + bandas[k]))
            k += paso
    return tabla


def _toca(h: tuple[float, float, float], v: tuple[float, float, float]) -> bool:
    """La horizontal (y, x0, x1) toca el vertical (x, y0, y1)."""
    return h[1] - 2 <= v[0] <= h[2] + 2 and v[1] - 2 <= h[0] <= v[2] + 2


def _son_compatibles(tabla: list[tuple[float, float, float]], fila: list[tuple[float, float, float]]) -> bool:
    """Los bordes de una fila están todos entre los de la tabla, o la fila los incluye todos (celdas combinadas)."""
    return _xs_compatibles(_sin_dobles(sorted(x for x, _, _ in tabla)), _sin_dobles(sorted(x for x, _, _ in fila)))


def _xs_compatibles(en_tabla: list[float], en_fila: list[float]) -> bool:
    return all(any(abs(x - y) <= 3 for y in en_tabla) for x in en_fila) or all(
        any(abs(x - y) <= 3 for y in en_fila) for x in en_tabla)


def _verticales_conectados(bordes: Bordes, desde: list[int]) -> list[int]:
    """Los verticales alcanzables desde esos: los que toca una misma horizontal, o los de un mismo borde partido.

    Un vertical que ninguna horizontal toca (una tabla sin líneas de fila) se conecta con los de su altura.
    """
    verticales = bordes.verticales
    toca = _toca
    sueltos = {i for i, v in enumerate(verticales) if not any(toca(h, v) for h in bordes.horizontales)}
    grupos: list[set[int]] = [{i for i, v in enumerate(verticales) if toca(h, v)} for h in bordes.horizontales]
    grupos += [{i, j} for i in range(len(verticales)) for j in range(i + 1, len(verticales))
               if abs(verticales[i][0] - verticales[j][0]) <= MISMO_BORDE
               and verticales[i][1] <= verticales[j][2] + 1 and verticales[j][1] <= verticales[i][2] + 1]
    grupos += [{i, j} for i in sueltos for j in sueltos
               if i < j and verticales[i][1] <= verticales[j][2] + 1 and verticales[j][1] <= verticales[i][2] + 1]
    alcanzados = set(desde)
    cambio = True
    while cambio:
        cambio = False
        for g in grupos:
            if g & alcanzados and not g <= alcanzados:
                alcanzados |= g
                cambio = True
    return sorted(alcanzados)


def _sin_dobles(xs: list[float]) -> list[float]:
    """Posiciones ordenadas sin repetir las que están a menos de 3 puntos: un borde doble cuenta una vez."""
    unicas: list[float] = []
    for x in xs:
        if not unicas or x - unicas[-1] > 3:
            unicas.append(x)
    return unicas


# ---- limpieza ----

def limpiar(crudos: list[Crudo], alturas: dict[int, float], n_paginas: int) -> tuple[list[Crudo], list[Eliminado]]:
    en_borde = {c.id: _en_borde(c, alturas[c.pagina]) for c in crudos}

    paginas_por_clave: dict[str, set[int]] = defaultdict(set)
    for c in crudos:
        if en_borde[c.id] and not c.en_tabla:  # un dato de tabla ("1" en la columna N°) no es un encabezado
            paginas_por_clave[_clave(c.texto)].add(c.pagina)
    minimo = max(2, math.ceil(0.6 * n_paginas))
    repetidas = {k for k, paginas in paginas_por_clave.items() if len(paginas) >= minimo}

    limpios: list[Crudo] = []
    eliminados: list[Eliminado] = []
    for c in crudos:
        motivo = None
        if c.invisible and c.letra_blanca:
            motivo = "texto que no se ve en la página: letra blanca"
        elif c.invisible:
            motivo = "texto que no se ve en la página: letra de menos de 3 puntos, como el sello de la firma digital"
        elif en_borde[c.id] and _FIRMA.search(c.texto) and len(c.texto) <= LARGO_MAXIMO_DE_PIE:
            motivo = "pie de firma del SEA"
        elif en_borde[c.id] and not c.en_tabla and _NUMERO_DE_PAGINA.match(c.texto.strip()):
            # Un número en una celda es un dato (la columna N° o una cantidad), no el folio.
            motivo = "número de página"
        elif en_borde[c.id] and not c.en_tabla and _clave(c.texto) in repetidas:
            motivo = "encabezado o pie repetido"
        if motivo:
            eliminados.append(Eliminado(id=c.id, pagina=c.pagina, texto=c.texto, motivo=motivo))
        else:
            limpios.append(c)
    return limpios, eliminados


# ---- casillas ----

def detectar_casillas(crudos: list[Crudo]) -> list[Casilla]:
    """Asocia cada marca (X) en una tabla a la opción corta que tiene justo encima ("Si", "No").

    El texto de la marca no se toca: la asociación se guarda aparte y una persona la confirma.
    """
    casillas: list[Casilla] = []
    for marca in crudos:
        if not (marca.en_tabla and _MARCA.match(marca.texto.strip())):
            continue
        arriba = [
            o for o in crudos
            if o.pagina == marca.pagina and o.en_tabla and o.id != marca.id and not _MARCA.match(o.texto.strip())
            and len(o.texto.strip()) <= 12 and o.y1 <= marca.y0 + 3 and marca.y0 - o.y1 <= 80 and _se_solapan(o, marca)
        ]
        if not arriba:
            continue
        opcion = max(arriba, key=lambda o: o.y1)
        hermanas = [o.texto.strip() for o in crudos
                    if o.pagina == opcion.pagina and o.en_tabla and abs(o.y0 - opcion.y0) < 3 and len(o.texto.strip()) <= 12
                    and not _MARCA.match(o.texto.strip())]
        casillas.append(Casilla(
            id=f"x{len(casillas) + 1:03d}", pagina=marca.pagina, bloque_marca=marca.id,
            opcion=opcion.texto.strip(), bloque_opcion=opcion.id, opciones=sorted(set(hermanas)),
        ))
    return casillas


# ---- costura entre páginas ----

def coser(crudos: list[Crudo], alturas: dict[int, float]) -> tuple[list[Bloque], list[Duda]]:
    """Une lo evidente, dentro de cada página y entre páginas consecutivas, y marca lo dudoso entre páginas.

    Dentro de la página se une un párrafo que PyMuPDF partió en dos (pasa cuando la sangría cambia):
    trozos seguidos, en la misma columna o celda, sin espacio de párrafo entre ellos y con el texto
    que sigue.

    Entre páginas, los bloques se emparejan por columna: el último de cada columna de una página
    con el primero de la misma columna en la siguiente. Así, en una tabla de
    etiqueta y valor, nunca se cruza la etiqueta de una fila con el valor de otra.
    """
    bloques = [_bloque_nuevo(c) for c in crudos]
    bloque_de = {c.id: bl for c, bl in zip(crudos, bloques)}  # crudo -> bloque que lo contiene hoy
    orden = {c.id: i for i, c in enumerate(crudos)}
    por_pagina: dict[int, list[Crudo]] = defaultdict(list)
    for c in crudos:
        por_pagina[c.pagina].append(c)
    # El margen izquierdo de cada página: donde empieza el texto que no está en una tabla.
    margenes = {n: min((c.x0 for c in cs if not c.en_tabla), default=None) for n, cs in por_pagina.items()}
    columnas_de_fila: dict[tuple[int, int], list[float]] = defaultdict(list)  # (página, fila) -> bordes izquierdos de sus celdas
    for c in crudos:
        if c.celda_arriba is not None and c.celda_izquierda is not None:
            columnas_de_fila[(c.pagina, round(c.celda_arriba))].append(c.celda_izquierda)

    dudas: list[Duda] = []
    absorbidos: set[str] = set()
    for a, c in zip(crudos, crudos[1:]):
        motivo = _sigue_en_la_pagina(bloque_de[a.id].texto, a, c, alturas, margenes.get(a.pagina),
                                     _borde_derecho_de_celda(a, columnas_de_fila))
        if motivo:
            anterior, siguiente = bloque_de[a.id], bloque_de[c.id]
            _unir_bloques(anterior, siguiente, {"a": a.id, "b": c.id, "motivo": motivo})
            absorbidos.add(siguiente.id)
            for parte in siguiente.partes:
                bloque_de[parte] = anterior
    encabezados = _encabezados_repetidos(por_pagina, alturas)
    paginas = sorted(por_pagina)
    for p, q in zip(paginas, paginas[1:]):
        siguientes = [c for c in por_pagina[q] if c.id not in encabezados]
        pares = sorted(_pares_por_columna(por_pagina[p], siguientes), key=lambda par: orden[par[1].id])
        textos_a = [bloque_de[a.id].texto for a, _ in pares]
        veredictos = [
            _juzgar_corte(texto, a, c, hay_hueco=q > p + 1, alto_a=alturas[p], alto_b=alturas[q])
            for texto, (a, c) in zip(textos_a, pares)
        ]
        veredictos = _coherencia_de_fila(pares, textos_a, veredictos)
        for (a, c), v in zip(pares, veredictos):
            anterior = bloque_de[a.id]
            motivo = v.motivo
            if v.accion and any(h.id in encabezados and _se_solapan(h, c) and h.y0 < c.y0 for h in por_pagina[q]):
                motivo += " (se saltó la fila de encabezado que la tabla repite en la página)"
            if v.accion == UNIR:
                siguiente = bloque_de[c.id]
                _unir_bloques(anterior, siguiente, {"a": a.id, "b": c.id, "motivo": motivo})
                absorbidos.add(siguiente.id)
                for parte in siguiente.partes:
                    bloque_de[parte] = anterior
            elif v.accion == DUDAR:
                dudas.append(Duda(id=f"d{len(dudas) + 1:03d}", bloque_a=anterior.id, bloque_b=bloque_de[c.id].id,
                                  regla=v.regla, motivo=motivo))
    return [bl for bl in bloques if bl.id not in absorbidos], dudas


UNIR = "unir"
DUDAR = "dudar"


def _borde_derecho_de_celda(a: Crudo, columnas_de_fila: dict[tuple[int, int], list[float]]) -> float | None:
    """El borde derecho de la celda de a: donde empieza la siguiente celda de su fila, o None si es la última con texto."""
    if a.celda_arriba is None or a.celda_izquierda is None:
        return None
    siguientes = [x for x in columnas_de_fila[(a.pagina, round(a.celda_arriba))] if x > a.celda_izquierda + MISMO_BORDE]
    return min(siguientes, default=None)


def _sigue_en_la_pagina(texto_a: str, a: Crudo, c: Crudo, alturas: dict[int, float],
                        margen: float | None = None, borde_derecho: float | None = None) -> str | None:
    """El motivo para unir dos trozos seguidos de una misma página, o None si son párrafos distintos.

    Hace falta todo esto: misma página, misma columna (o misma celda de tabla), el segundo justo debajo
    del primero sin espacio de párrafo, y el texto que sigue (la frase no cierra y el siguiente sigue en
    minúscula o después de una palabra de enlace). En una RCA real los trozos de un mismo párrafo
    están a 0-1 punto y los párrafos distintos a 7 o más. En algunas celdas todos los párrafos están
    a 5,2 puntos: ahí la distancia no separa nada y decide el texto. «borde_derecho» es el de la celda de a,
    si se conoce: en una celda, la frase solo sigue abajo si la línea se cortó por falta de espacio.
    """
    if a.pagina != c.pagina or a.en_tabla != c.en_tabla or not _se_solapan(a, c):
        return None
    if a.en_tabla and not _misma_celda(a, c):
        return None
    francesa = not a.en_tabla and _es_sangria_francesa(texto_a, a, c)
    derecha = not a.en_tabla and margen is not None and _alineado_a_la_derecha(a, c, margen)
    if not a.en_tabla and not (francesa or derecha) and abs(c.x0 - a.x0) > SANGRIA:
        return None  # un título ancho y un párrafo que empieza a la mitad no son el mismo párrafo
    if not -2 <= c.y0 - a.y1 <= (JUNTO_EN_CELDA if a.en_tabla else JUNTO):
        return None
    s = _senales(texto_a, a, c, alturas[a.pagina], alturas[c.pagina])
    if derecha:
        # Un título alineado a la derecha se parte con el mismo borde derecho: la segunda línea empieza
        # mucho más adentro. Solo sigue si la frase queda abierta en una coma o un enlace.
        if s.sin_cierre and s.enlace and not _es_item(c.texto):
            return (f"en la misma página, alineado a la derecha: el bloque anterior termina en «{s.ultima}» "
                    "y el siguiente sigue debajo con el mismo borde derecho")
        return None
    if francesa and s.sin_cierre and not _es_item(c.texto):
        # Dentro de una viñeta con sangría francesa, una frase sin cerrar seguida de un trozo más adentro
        # es el mismo ítem, empiece como empiece («…faena» / «(sector norte)…»).
        return "en la misma página, en una viñeta con sangría francesa: la frase no cierra y el siguiente sigue más adentro"
    if a.en_tabla and s.sin_cierre and not s.inequivoco and not _es_item(c.texto) and (
            _cortada_por_espacio(texto_a, a, borde_derecho) or c.texto.startswith("(")):
        # En una misma celda, la frase sin cerrar sigue abajo aunque empiece con mayúscula:
        # las etiquetas de fila llevan mayúscula en cada palabra («…cualquier otro» / «Elemento Asociado…»).
        # Una aclaración entre paréntesis no es otra categoría: sigue a su línea aunque esta sea corta.
        return "en la misma celda: la frase no cierra y el siguiente no es un ítem"
    if not s.inequivoco:
        return None
    if not a.en_tabla and len(texto_a) < LARGO_DE_PARRAFO and not s.enlace:
        return None  # fuera de una tabla, una etiqueta corta ("Titular del proyecto") no es medio párrafo
    return "en la misma página, sin espacio de párrafo: " + _por_que_se_une(s)


def _cortada_por_espacio(texto_a: str, a: Crudo, borde_derecho: float | None) -> bool:
    """La línea de una celda llega al borde derecho de su celda: se cortó porque no cabía, no porque terminó.

    Dos etiquetas centradas y apiladas («Categoría A» / «Categoría B») no cierran con punto, pero cada
    una es una categoría y queda lejos del borde. Si no se conoce el borde (la última celda de la fila), decide
    el largo: un texto largo no es una etiqueta.
    """
    if borde_derecho is None:
        return len(texto_a) >= LARGO_DE_PARRAFO
    return borde_derecho - a.x1 <= AL_BORDE_DE_CELDA


def _alineado_a_la_derecha(a: Crudo, c: Crudo, margen: float) -> bool:
    """a y c están alineados a la derecha: mismo borde derecho, a no empieza en el margen izquierdo y c
    empieza mucho más adentro. Un texto justificado también comparte el borde derecho, pero
    empieza en el margen: un título ancho y un párrafo que empieza a la mitad no se unen (Codex, 1d).
    """
    return a.x0 - margen > FUERA_DEL_MARGEN and abs(c.x1 - a.x1) <= MISMO_BORDE and c.x0 - a.x0 > SANGRIA


def _es_sangria_francesa(texto_a: str, a: Crudo, c: Crudo) -> bool:
    """a es una viñeta y c empieza a su derecha, donde empieza el texto después del guion."""
    return bool(_VINETA_FRANCESA.match(texto_a)) and 0 < c.x0 - a.x0 <= SANGRIA_FRANCESA


def _misma_celda(a: Crudo, b: Crudo) -> bool:
    """Misma celda dibujada: mismo borde de arriba y mismo borde izquierdo.

    Sin un borde de arriba dibujado no se sabe dónde termina una fila y empieza la otra: no se afirma.
    """
    if not (a.fila_dibujada and b.fila_dibujada):
        return False
    if a.celda_arriba is None or b.celda_arriba is None:
        return a.celda_arriba is None and b.celda_arriba is None
    if a.celda_izquierda is not None and b.celda_izquierda is not None and abs(a.celda_izquierda - b.celda_izquierda) > 1.5:
        return False
    return abs(a.celda_arriba - b.celda_arriba) <= 1.5


class Veredicto(NamedTuple):
    """Lo que el código decide sobre un corte de página, con el motivo en palabras para la persona que revisa."""

    accion: str | None  # UNIR, DUDAR o None (nada que decidir)
    motivo: str
    regla: str  # lo que el código cree: "misma" o "distinta"


def _encabezados_repetidos(por_pagina: dict[int, list[Crudo]], alturas: dict[int, float]) -> set[str]:
    """Los bloques de la fila de encabezado que una tabla repite arriba de cada página.

    Es la primera fila de tabla de una página, al tope, con dos celdas o más, cuyos textos ya
    aparecieron como una fila en una página anterior. No se borra: solo se salta al buscar lo que
    continúa en esa página.
    """
    vistas: set[tuple[str, ...]] = set()
    repetidos: set[str] = set()
    for n in sorted(por_pagina):
        filas = _filas_de_tabla(por_pagina[n])
        if filas:
            primera = filas[0]
            textos = tuple(sorted(c.texto for c in primera))
            if len(primera) >= 2 and textos in vistas and min(c.y0 for c in primera) <= TOPE * alturas[n]:
                repetidos.update(c.id for c in primera)
        vistas.update(tuple(sorted(c.texto for c in fila)) for fila in filas if len(fila) >= 2)
    return repetidos


def _filas_de_tabla(crudos: list[Crudo]) -> list[list[Crudo]]:
    """Agrupa los bloques de tabla de una página por fila dibujada, de arriba hacia abajo."""
    en_celdas = sorted((c for c in crudos if c.celda_arriba is not None), key=lambda c: c.celda_arriba)
    filas: list[list[Crudo]] = []
    for c in en_celdas:
        if filas and c.celda_arriba - filas[-1][0].celda_arriba <= 1.5:
            filas[-1].append(c)
        else:
            filas.append([c])
    return filas


def _se_solapan(a: Crudo, b: Crudo) -> bool:
    """Dos bloques están en la misma columna si sus límites horizontales comparten al menos la mitad del más angosto."""
    ancho = min(a.x1 - a.x0, b.x1 - b.x0)
    return ancho > 0 and min(a.x1, b.x1) - max(a.x0, b.x0) >= 0.5 * ancho


def _pares_por_columna(pagina_a: list[Crudo], pagina_b: list[Crudo]) -> list[tuple[Crudo, Crudo]]:
    ultimos = [c for c in pagina_a if not any(_se_solapan(c, d) and d.y0 > c.y0 for d in pagina_a)]
    primeros = [c for c in pagina_b if not any(_se_solapan(c, d) and d.y0 < c.y0 for d in pagina_b)]
    pares: list[tuple[Crudo, Crudo]] = []
    usados: set[str] = set()
    for c in primeros:
        candidatos = [a for a in ultimos if a.id not in usados and _se_solapan(a, c)]
        if candidatos:
            a = max(candidatos, key=lambda a: min(a.x1, c.x1) - max(a.x0, c.x0))
            usados.add(a.id)
            pares.append((a, c))
    return pares


def _juzgar_corte(texto_a: str, a: Crudo, c: Crudo, hay_hueco: bool, alto_a: float, alto_b: float) -> Veredicto:
    s = _senales(texto_a, a, c, alto_a, alto_b)
    regla = "misma" if s.geometria else "distinta"
    en_tabla = a.en_tabla or c.en_tabla
    sufijo = ", en una tabla" if en_tabla else ""

    if hay_hueco and (s.sin_cierre or s.minuscula):
        return Veredicto(DUDAR, "hay páginas sin texto entre los dos bloques", regla)
    if s.inequivoco:
        # Fuera de las tablas basta el texto. En una tabla, además, la posición tiene que ser la de un corte.
        if not en_tabla:
            return Veredicto(UNIR, _por_que_se_une(s), regla)
        if s.geometria:
            return Veredicto(UNIR, _por_que_se_une(s) + ", y en la tabla la posición es la de un corte de página", regla)
        return Veredicto(DUDAR, "el texto sigue, pero la posición no es la de un corte de página" + sufijo, regla)
    if s.minuscula:
        return Veredicto(DUDAR, "el bloque anterior cierra la frase pero el siguiente empieza en minúscula" + sufijo, regla)
    if s.sin_cierre and s.enlace:
        return Veredicto(DUDAR, f"el bloque anterior termina en «{s.ultima}» y el siguiente no sigue en minúscula" + sufijo, regla)
    if s.sin_cierre and s.digito:
        return Veredicto(DUDAR, "el bloque anterior no cierra y el siguiente empieza con un número" + sufijo, regla)
    if s.sin_cierre and len(texto_a) >= LARGO_DE_PARRAFO:
        return Veredicto(DUDAR, "el bloque anterior es una frase larga que no cierra" + sufijo, regla)
    return Veredicto(None, "", regla)


class Senales(NamedTuple):
    """Las señales con que se decide un corte, con nombre, para poder explicarlas."""

    sin_cierre: bool  # el bloque anterior no termina en punto, punto y coma, dos puntos…
    minuscula: bool  # el siguiente empieza en minúscula (y no es un ítem de lista)
    digito: bool  # el siguiente empieza con un número (y no es un ítem de lista)
    enlace: bool  # el anterior termina en una palabra de enlace ("de", "la", "N°"…)
    titulo: bool  # el anterior es un título en mayúsculas y el siguiente sigue en mayúsculas
    ultima: str  # la última palabra del anterior
    geometria: bool  # el anterior llega al fondo de su página y el siguiente empieza arriba
    inequivoco: bool  # el texto basta para unir


def _senales(texto_a: str, a: Crudo, c: Crudo, alto_a: float, alto_b: float) -> Senales:
    palabras_a = texto_a.split()
    ultima = palabras_a[-1] if palabras_a else ""
    sin_cierre = not _CIERRE.search(texto_a)
    minuscula, digito = _como_empieza(c.texto)
    en_titulo = texto_a.isupper()  # todas las letras en mayúscula: "5.3. REASENTAMIENTO … DE"
    enlace = ultima.casefold() in _ENLACES and (ultima.islower() or ultima in _ENLACES_EN_MAYUSCULA or en_titulo)
    enlace = enlace or texto_a.rstrip().endswith(",")  # una coma no cierra la frase («…Norte,» / «Sector…»)
    titulo = enlace and en_titulo and c.texto.lstrip(_APERTURAS)[:12].isupper()
    return Senales(
        sin_cierre=sin_cierre, minuscula=minuscula, digito=digito, enlace=enlace, titulo=titulo, ultima=ultima,
        geometria=a.y1 >= FONDO * alto_a and c.y0 <= TOPE * alto_b,
        # Una frase no termina en una palabra de enlace: sigue aunque el siguiente empiece en mayúscula
        # (un nombre propio: «…el» / «Proyecto “Ejemplo…”»).
        inequivoco=sin_cierre and not _es_item(c.texto) and (minuscula or enlace),
    )


def _como_empieza(texto: str) -> tuple[bool, bool]:
    """(empieza en minúscula, empieza con un número), sin contar los ítems de lista ("a) ", "1. ")."""
    if _es_item(texto):
        return False, False
    inicio = texto.lstrip(_APERTURAS)[:1]
    return inicio.islower(), inicio.isdigit()


def _por_que_se_une(s: Senales) -> str:
    if s.minuscula and s.enlace:
        return f"el bloque anterior termina en «{s.ultima}» y el siguiente sigue en minúscula"
    if s.minuscula:
        return "el bloque anterior no cierra la frase y el siguiente sigue en minúscula"
    if s.digito:
        return f"el bloque anterior termina en «{s.ultima}» y el siguiente empieza con un número"
    if s.titulo:
        return f"título en mayúsculas que termina en «{s.ultima}» y sigue en mayúsculas"
    return f"el bloque anterior termina en «{s.ultima}» y el siguiente empieza en mayúscula"


def _coherencia_de_fila(pares: list[tuple[Crudo, Crudo]], textos_a: list[str], veredictos: list[Veredicto]) -> list[Veredicto]:
    """Si una fila de tabla se corta, se cortan todas sus columnas.

    Cuando una columna de la fila se une, se sabe cuál es la fila que sigue en la página siguiente.
    En las otras columnas de esa fila:
    - un bloque que en la página siguiente está en una fila más abajo no es la continuación
      (la celda de la fila cortada quedó vacía): no se pregunta;
    - un bloque que está en la misma fila es la misma celda. Si lo anterior no cierra la frase, se
      une cuando el texto lo permite y si no, queda como duda que sugiere unir. Si cierra, es otro
      párrafo de la misma celda: no hay nada que unir.
    """
    unidos = [(a, c) for (a, c), v in zip(pares, veredictos) if v.accion == UNIR and a.en_tabla and c.en_tabla]
    return [_veredicto_por_fila(a, c, texto_a, v, unidos) for (a, c), texto_a, v in zip(pares, textos_a, veredictos)]


def _veredicto_por_fila(a: Crudo, c: Crudo, texto_a: str, v: Veredicto, unidos: list[tuple[Crudo, Crudo]]) -> Veredicto:
    if v.accion == UNIR or not (a.en_tabla and c.en_tabla):
        return v
    continuaciones = [uc for ua, uc in unidos if ua.id != a.id and _misma_fila(ua, a)]
    if not continuaciones:
        return v
    nada = Veredicto(None, "", v.regla)
    if any(_fila_mas_abajo(c, uc) for uc in continuaciones):
        return nada
    if not any(_misma_fila(uc, c) for uc in continuaciones):
        return v
    if _CIERRE.search(texto_a):
        return nada
    minuscula, digito = _como_empieza(c.texto)
    if minuscula or digito:
        como = "en minúscula" if minuscula else "con un número"
        return Veredicto(UNIR, f"otra columna de esta fila sigue en la página siguiente y este texto sigue {como}", "misma")
    return Veredicto(DUDAR, "otra columna de esta fila sigue en la página siguiente: probablemente es la misma celda", "misma")


def _misma_fila(a: Crudo, b: Crudo) -> bool:
    """Misma fila de tabla: mismo borde de arriba si hay bordes dibujados.

    Si no los hay (solo pasa con bloques armados a mano en las pruebas), la misma altura de inicio.
    """
    if a.celda_arriba is not None and b.celda_arriba is not None:
        return abs(a.celda_arriba - b.celda_arriba) <= 1.5
    return abs(a.y0 - b.y0) <= 6


def _fila_mas_abajo(c: Crudo, continuacion: Crudo) -> bool:
    """c está en una fila dibujada más abajo que la fila que continúa. Sin bordes dibujados no se afirma."""
    if c.celda_arriba is None or continuacion.celda_arriba is None:
        return False
    return c.celda_arriba > continuacion.celda_arriba + 1.5


# ---- filas y columnas de tabla ----

def ubicar_en_tablas(bloques: list[Bloque], crudos: list[Crudo]) -> None:
    """Anota en cada bloque de tabla su fila y su columna, las de la celda donde empieza.

    Una fila son las celdas de una página con el mismo borde de arriba dibujado. La columna es el
    lugar del borde izquierdo de la celda entre los bordes verticales distintos dibujados en su tabla,
    de izquierda a derecha (si el Crudo no la trae, entre los bordes de las celdas con texto del tramo).
    Así "Vida útil" y "43 años." quedan en la misma fila, columnas 1 y 2, y ni una celda izquierda vacía
    ni una celda combinada corren la columna de las demás. Una celda cosida con
    la página siguiente conserva la fila donde empieza.
    Sin borde de arriba dibujado no se inventa la fila: queda sin fila ni columna.
    """
    ubicacion: dict[str, tuple[str, int]] = {}
    por_pagina: dict[int, list[Crudo]] = defaultdict(list)
    for c in crudos:
        por_pagina[c.pagina].append(c)
    for n, de_la_pagina in por_pagina.items():
        con_fila = [c for c in de_la_pagina if c.celda_arriba is not None and c.fila_dibujada]
        numero_de_fila = {c.id: k for k, fila in enumerate(_filas_de_tabla(con_fila), start=1) for c in fila}
        for tabla in _tramos_de_tabla(de_la_pagina):
            izquierdas = _sin_dobles(sorted({_izquierda(c) for c in tabla}))
            for c in tabla:
                if c.id in numero_de_fila:
                    columna = c.celda_columna or min(range(len(izquierdas)), key=lambda i: abs(izquierdas[i] - _izquierda(c))) + 1
                    ubicacion[c.id] = (f"p{n:03d}-f{numero_de_fila[c.id]:02d}", columna)
    for bloque in bloques:
        if bloque.id in ubicacion:
            bloque.fila, bloque.columna = ubicacion[bloque.id]


def _tramos_de_tabla(crudos: list[Crudo]) -> list[list[Crudo]]:
    """Los tramos seguidos de celdas de tabla, en el orden de lectura: cada tramo es una tabla."""
    tramos: list[list[Crudo]] = []
    anterior_en_tabla = False
    for c in crudos:
        if c.en_tabla:
            if not anterior_en_tabla:
                tramos.append([])
            tramos[-1].append(c)
        anterior_en_tabla = c.en_tabla
    return tramos


def _izquierda(c: Crudo) -> float:
    return c.celda_izquierda if c.celda_izquierda is not None else c.x0


# ---- decisiones de la persona ----

def aplicar_decisiones(doc: Documento, decisiones: dict[str, str],
                       transcripciones: dict[str, str] | None = None, descartados: set[str] | None = None) -> Documento:
    """Devuelve una copia del documento con cada duda resuelta y cada timbre escrito o descartado por una persona."""
    invalidas = {d: v for d, v in decisiones.items() if v not in ("unir", "separar")}
    if invalidas:
        valor = next(iter(invalidas.values()))
        raise ValueError(f"decisión inválida '{valor}': debe ser 'unir' o 'separar'")

    final = copy.deepcopy(doc)
    if transcripciones is not None:
        for timbre in final.timbres:
            timbre.descartado = timbre.id in (descartados or set())
            timbre.texto = None if timbre.descartado else (transcripciones.get(timbre.id) or "").strip() or None
    for duda in final.dudas:
        decision = decisiones.get(duda.id)
        if decision is None:
            continue
        duda.decision = decision
        if decision != "unir":
            continue
        a = _bloque_con(final, duda.bloque_a)
        b = _bloque_con(final, duda.bloque_b)
        if final.bloques.index(b) <= final.bloques.index(a) or a.pagina_fin >= b.pagina_inicio:
            raise ValueError(f"los bloques de la duda {duda.id} no están en orden")
        _unir_bloques(a, b, {"a": duda.bloque_a, "b": duda.bloque_b, "motivo": f"decisión de una persona ({duda.id})"})
        final.bloques.remove(b)
    return final


def unir_textos(a: str, b: str) -> str:
    """Una palabra cortada con su guion ("mina-" y "planta") se une sin espacio; en cualquier otro caso, con uno.

    Es la misma regla que dentro de un bloque (_una_linea): un guion suelto ("Etapa 1 -") no pega la
    palabra siguiente. Si el guion pegado a una letra o número va seguido de mayúscula o dígito
    ("Til-" y "Til.", "(2010-" y "2017)"), también se junta sin espacio.
    """
    return a + b if _pega_sin_espacio(a, b) else f"{a} {b}"


def _pega_sin_espacio(a: str, b: str) -> bool:
    """Si b va pegado a a: palabra cortada con guion (b en minúscula) o nombre/rango con guion (B10)."""
    inicio = b[:1]
    if _GUION_DE_CORTE.search(a) and inicio.islower():
        return True
    return bool(_GUION_DE_NOMBRE.search(a)) and (inicio.isupper() or inicio.isdigit())


def _unir_bloques(a: Bloque, b: Bloque, union: dict[str, str]) -> None:
    """Agrega b al final de a y deja anotado por qué se unieron."""
    a.texto = unir_textos(a.texto, b.texto)
    a.pagina_fin = b.pagina_fin
    a.partes.extend(b.partes)
    a.uniones.append(union)
    a.uniones.extend(b.uniones)


def _bloque_nuevo(c: Crudo) -> Bloque:
    return Bloque(id=c.id, pagina_inicio=c.pagina, pagina_fin=c.pagina, texto=c.texto, partes=[c.id])


def _bloque_con(doc: Documento, id_crudo: str) -> Bloque:
    for bloque in doc.bloques:
        if id_crudo in bloque.partes:
            return bloque
    raise ValueError(f"no hay un bloque que contenga {id_crudo}")


def _una_linea(texto: str) -> str:
    """Las líneas de un trozo, en una sola: cada salto pasa a ser un espacio (decisión 0002).

    Salvo tras una palabra cortada con su guion ("mina-" y "planta"): el guion se conserva y no se agrega
    espacio, como ya se hacía entre páginas (decisión 0010). Si lo que sigue empieza en mayúscula, no se
    sabe si es una palabra cortada y se deja el espacio, salvo que el guion siga a una letra o número y
    lo que sigue sea mayúscula o dígito ("Til-" y "Til.", "(2010-" y "2017)"): un nombre o rango partido.
    """
    resultado = ""
    for linea in (ln.strip() for ln in texto.splitlines()):
        if not linea:
            continue
        if resultado and _pega_sin_espacio(resultado, linea):
            resultado += linea
        else:
            resultado = f"{resultado} {linea}" if resultado else linea
    return resultado


def _en_borde(c: Crudo, altura: float) -> bool:
    return c.y0 < ZONA_BORDE * altura or c.y1 > (1 - ZONA_BORDE) * altura


def _clave(texto: str) -> str:
    # Un texto casi sin letras ("1.", "2.") es numeración de una lista, no un encabezado.
    if sum(ch.isalpha() for ch in texto) < 3:
        return texto.casefold().strip()
    return re.sub(r"\d+", "#", texto.casefold()).strip()
