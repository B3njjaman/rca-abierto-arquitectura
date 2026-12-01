"""Alinea las filas de la planilla de una RCA con los bloques de su lectura (hito 3 y 7 del plan de la fase 2).

Sirve para saber cuántos compromisos trae cada bloque y para tener una referencia de clasificación.
`alineacion.json` guarda solo ids, nunca textos ni etiquetas de la planilla (decisión 0005). Aun así la carpeta
de la lectura tiene que estar fuera de un repositorio: el HTML de revisión sí lleva el texto de las filas.
"""
from __future__ import annotations

import dataclasses
import hashlib
import html
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

from .. import revision
from . import literal, medir
from .construir import _escribir_json, verificar_salida_fuera_del_repo
from .normalizar import normalizar_texto

VERSION = 1
ARCHIVO = "alineacion.json"
HTML = "alineacion_revision.html"
UMBRAL_APROXIMADO = 0.8
MAX_CANDIDATOS = 3
MAX_CANDIDATOS_EXACTOS = 10
MAX_TRAMO = 8  # bloques seguidos que puede abarcar una fila partida
MIN_COBERTURA_RCA = 0.30
MIN_PALABRAS = 5  # una fila más corta no se confirma con un solo bloque ni cuenta para detectar la RCA
# Fichas: una planilla puede unir las celdas de contenido de una ficha («Forma de cumplimiento», «Indicador que acredita su
# cumplimiento»...) y poner rótulos propios entre ellas. Ver docs/decisiones/0022.
ROTULO_MAX_PALABRAS = 6  # un bloque así de corto es un rótulo; un trozo así de corto que agrega la planilla, también
MAX_FICHA = 12  # bloques seguidos que puede abarcar una ficha
MAX_AGREGADO = 0.15  # parte de la fila que pueden ocupar los rótulos agregados por la planilla
MIN_COBERTURA_FICHA_PARCIAL = 0.6  # desde aquí una ficha que no se confirma se le muestra a la persona
CONJUNTOS_ALINEABLES = ("validacion", "prueba")
ESTADOS = ("confirmada", "ambigua", "ausente", "revisada")
# Por qué una fila de la matriz no calza con la lectura (la decide una persona al revisar).
CAUSAS = ("parafrasis", "otro_documento", "lector")
USO_ETIQUETAS = "etiquetas"  # la alineación sirve para medir la fase 2
USO_LECTURA = "lectura"  # solo para medir el lector: puede venir de entrenamiento, que la skill ya vio
# Transcripción literal (0023): cuánto de cada fila está copiado tal cual en la lectura y en otros documentos del
# mismo expediente (ICE, Adendas, anexos). Se guarda solo la fracción, nunca el texto.
PRINCIPAL = "principal"
UNION = "union"
SOLO_EN_OTROS = "solo_en_otros"
_RESERVADOS = (PRINCIPAL, UNION, SOLO_EN_OTROS)
_NOMBRE_OTRO = re.compile(r"[a-z][a-z0-9_]{0,29}")


def _leer_json(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _sha256(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


# ---------------------------------------------------------------- lectura del conjunto

def leer_filas(skill: Path, conjunto: str, *, uso: str, rca: str | None = None,
               confirmo_prueba_final: bool = False, anotar: bool = True, solo_lectura: bool = False) -> list[dict]:
    """Filas de `validacion`, o de `prueba` solo con confirmación (y queda anotado).

    `entrenamiento` solo con `solo_lectura`: el lector nunca vio la matriz, pero la skill sí, así que esas filas
    no sirven para medir la fase 2. `anotar=False` es para un segundo paso de la misma corrida que ya anotó la
    apertura.
    """
    if conjunto == "entrenamiento":
        if not solo_lectura:
            raise ValueError("no se alinea ni se mide la fase 2 con entrenamiento: la skill ya vio esas filas y la "
                             "medición no valdría; para medir solo el lector usa --solo-lectura")
        return medir.leer_conjunto(skill, "entrenamiento")
    if conjunto not in CONJUNTOS_ALINEABLES:
        raise ValueError(f"conjunto desconocido: {conjunto!r} (usa validacion, prueba o entrenamiento con "
                         "--solo-lectura)")
    if conjunto == "validacion":
        return medir.leer_conjunto(skill, "validacion")
    if not confirmo_prueba_final:
        raise ValueError("la prueba está congelada: solo se abre con --confirmo-prueba-final y queda anotado "
                         "en el manifiesto")
    ruta = skill / "prueba.jsonl"
    filas = [json.loads(linea) for linea in ruta.read_text(encoding="utf-8").splitlines() if linea.strip()]
    if anotar:
        anotar_prueba_abierta(skill, uso, rca)
    return filas


def anotar_prueba_abierta(skill: Path, uso: str, rca: str | None) -> None:
    ruta = skill / "manifiesto.json"
    manifiesto = _leer_json(ruta)
    from .probar import huella_del_modelo

    # La huella del modelo deja saber después si una cifra de prueba sigue siendo a ciegas (skill probar).
    manifiesto.setdefault("prueba_abierta", []).append({
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "uso": uso, "rca": rca or "",
        "huella_modelo": huella_del_modelo(skill / "modelo")})
    _escribir_json(ruta, manifiesto)


def completar_rca_anotada(skill: Path, rca: str) -> None:
    """Pone la RCA detectada en la última anotación de prueba abierta, que se hizo antes de saberla."""
    ruta = skill / "manifiesto.json"
    manifiesto = _leer_json(ruta)
    manifiesto["prueba_abierta"][-1]["rca"] = rca
    _escribir_json(ruta, manifiesto)


def _documento(lectura: Path) -> tuple[Path, bool]:
    """El archivo del documento y si la alineación contra él es preliminar (la lectura aún no está firmada)."""
    if not revision.compuerta(lectura):
        return lectura / revision.FINAL, False
    ruta = lectura / revision.DOCUMENTO
    if not ruta.is_file():
        raise ValueError(f"no hay {revision.DOCUMENTO} en {lectura}: corre primero 'leer'")
    return ruta, True


# ---------------------------------------------------------------- alineación

def _con_limites(texto: str) -> str:
    return f" {texto} "


def _detectar_rca(filas: list[dict], documento: str, conjunto: str) -> str:
    """La RCA cuyas filas aparecen en mayor *fracción* en el documento; en un empate, la que tiene más encontradas.

    Solo cuentan filas de al menos MIN_PALABRAS palabras: una frase corta está en cualquier documento. Elegir por
    cantidad favorecería a las RCAs con más filas aunque su cobertura fuera pobre.
    """
    por_rca: dict[str, list[str]] = {}
    for f in filas:
        norm = normalizar_texto(f["texto"])
        if len(norm.split()) >= MIN_PALABRAS:
            por_rca.setdefault(f["rca"], []).append(norm)
    lleno = _con_limites(documento)
    mejor, mejor_fraccion, mejor_clave = None, 0.0, (-1.0, -1, "")
    for clave, textos in sorted(por_rca.items()):
        n = sum(1 for t in textos if _con_limites(t) in lleno)
        fraccion = n / len(textos)
        if (fraccion, n, clave) > mejor_clave:
            mejor, mejor_fraccion, mejor_clave = clave, fraccion, (fraccion, n, clave)
    if mejor is None or mejor_fraccion < MIN_COBERTURA_RCA:
        raise ValueError(f"esta lectura no corresponde a ninguna RCA de {conjunto}")
    return mejor


def _tramos_exactos(norm: str, bloques: list[str]) -> list[list[int]]:
    """Tramos mínimos de 2 o más bloques seguidos que contienen la fila y cuyos bloques interiores ella contiene."""
    primera = norm.split()[0]
    lleno = _con_limites(norm)
    tramos = []
    for i, b in enumerate(bloques):
        if f" {primera} " not in _con_limites(b):
            continue
        for j in range(i + 1, min(i + MAX_TRAMO, len(bloques))):
            if lleno not in _con_limites(" ".join(bloques[i:j + 1])):
                continue
            minimo = (lleno not in _con_limites(" ".join(bloques[i:j]))
                      and lleno not in _con_limites(" ".join(bloques[i + 1:j + 1])))
            interiores = all(_con_limites(b2) in lleno for b2 in bloques[i + 1:j] if b2)
            if minimo and interiores:
                tramos.append(list(range(i, j + 1)))
            break
    return tramos


def _alinear_fila(norm: str, bloques: list[str], ids: list[str]) -> dict:
    if not norm:
        return {"estado": "ausente", "bloques": [], "candidatos": [], "metodo": "sin_texto"}
    lleno = _con_limites(norm)
    exactos = [i for i, b in enumerate(bloques) if lleno in _con_limites(b)]
    if len(exactos) == 1:
        if len(norm.split()) < MIN_PALABRAS:  # una frase corta cabe por casualidad en cualquier bloque: que la vea una persona
            return {"estado": "ambigua", "bloques": [], "metodo": "texto_corto", "candidatos": [ids[exactos[0]]]}
        return {"estado": "confirmada", "bloques": [ids[exactos[0]]], "candidatos": [], "metodo": "bloque_unico"}
    if len(exactos) > 1:
        return {"estado": "ambigua", "bloques": [], "metodo": "varios_exactos",
                "candidatos": [ids[i] for i in exactos[:MAX_CANDIDATOS_EXACTOS]]}
    tramos = _tramos_exactos(norm, bloques)
    if len(tramos) == 1:
        return {"estado": "confirmada", "bloques": [ids[i] for i in tramos[0]], "candidatos": [], "metodo": "tramo"}
    if len(tramos) > 1:
        vistos = list(dict.fromkeys(ids[i] for t in tramos for i in t))
        return {"estado": "ambigua", "bloques": [], "metodo": "varios_tramos",
                "candidatos": vistos[:MAX_CANDIDATOS_EXACTOS]}
    palabras = set(norm.split())
    puntajes = []
    for i, b in enumerate(bloques):
        fraccion = len(palabras & set(b.split())) / len(palabras)
        if fraccion >= UMBRAL_APROXIMADO:
            puntajes.append((-fraccion, i))
    if puntajes:
        puntajes.sort()
        return {"estado": "ambigua", "bloques": [], "metodo": "aproximado",
                "candidatos": [ids[i] for _, i in puntajes[:MAX_CANDIDATOS]]}
    # Las fichas van al final: solo miran filas que con los métodos anteriores quedaban ausentes (0022, aditivo).
    fichas = _fichas(norm, bloques)
    confirmables = [f for f in fichas if f["confirmable"]]
    if len(confirmables) == 1:
        f = confirmables[0]
        return {"estado": "confirmada", "bloques": [ids[i] for i in f["contenido"]], "candidatos": [],
                "metodo": "ficha", "rotulos": [ids[i] for i in f["rotulos"]], "palabras_agregadas": f["agregadas"]}
    if len(confirmables) > 1:  # el mismo texto en dos fichas: que elija la persona
        vistos = list(dict.fromkeys(ids[i] for f in confirmables for i in f["contenido"]))
        return {"estado": "ambigua", "bloques": [], "metodo": "varias_fichas",
                "candidatos": vistos[:MAX_CANDIDATOS_EXACTOS]}
    parciales = [f for f in fichas if len(f["contenido"]) >= 2 and f["cobertura"] >= MIN_COBERTURA_FICHA_PARCIAL]
    if parciales:
        mejor = max(parciales, key=lambda f: (f["cobertura"], -f["contenido"][0]))
        return {"estado": "ambigua", "bloques": [], "metodo": "ficha_parcial",
                "candidatos": [ids[i] for i in mejor["contenido"][:MAX_CANDIDATOS_EXACTOS]]}
    return {"estado": "ausente", "bloques": [], "candidatos": [], "metodo": "sin_candidatos"}


def _buscar(palabras: list[str], sub: list[str], desde: int) -> int:
    n = len(sub)
    for p in range(desde, len(palabras) - n + 1):
        if palabras[p:p + n] == sub:
            return p
    return -1


def _fichas(norm: str, bloques: list[str]) -> list[dict]:
    """Fichas de bloques seguidos cuyo texto está, en orden, dentro de la fila (decisión 0022).

    Desde cada bloque de contenido (más de ROTULO_MAX_PALABRAS palabras) que está en la fila se recorren los
    siguientes:
    - uno de contenido que está en la fila, después del anterior, la cubre; si no está, cierra la ficha;
    - uno corto (un rótulo) cubre la fila solo si va pegado al anterior; si no, se salta: la planilla lo cambió
      o lo omitió. Así una frase genérica no adelanta la búsqueda.

    Confirmable: dos celdas de contenido o más, nada sobrante al comienzo ni al final de la fila (eso puede ser
    otro compromiso) y, entre celdas, solo trozos de ROTULO_MAX_PALABRAS palabras o menos que sumen a lo más
    MAX_AGREGADO de la fila. Los bloques cortos cubiertos van aparte, en «rotulos»: nunca en «contenido».
    """
    palabras = norm.split()
    lleno = _con_limites(norm)
    resultado, vistas = [], set()
    for i, b in enumerate(bloques):
        if len(b.split()) <= ROTULO_MAX_PALABRAS or _con_limites(b) not in lleno:
            continue
        cursor, tramos = 0, []
        for k in range(i, min(i + MAX_FICHA, len(bloques))):
            sub = bloques[k].split()
            if not sub:
                continue
            if len(sub) <= ROTULO_MAX_PALABRAS:
                if tramos and palabras[cursor:cursor + len(sub)] == sub:
                    tramos.append((k, cursor, cursor + len(sub)))
                    cursor += len(sub)
                continue
            p = _buscar(palabras, sub, cursor)
            if p < 0:
                break
            tramos.append((k, p, p + len(sub)))
            cursor = p + len(sub)
        contenido = tuple(k for k, ini, fin in tramos if fin - ini > ROTULO_MAX_PALABRAS)
        if contenido in vistas:
            continue
        vistas.add(contenido)
        bordes = tramos[0][1] + len(palabras) - tramos[-1][2]
        interiores = [tramos[n + 1][1] - tramos[n][2] for n in range(len(tramos) - 1)]
        agregadas = bordes + sum(interiores)
        resultado.append({
            "contenido": list(contenido),
            "rotulos": [k for k, ini, fin in tramos if fin - ini <= ROTULO_MAX_PALABRAS],
            "agregadas": agregadas,
            "cobertura": 1 - agregadas / len(palabras),
            "confirmable": (len(contenido) >= 2 and bordes == 0
                            and max(interiores, default=0) <= ROTULO_MAX_PALABRAS
                            and agregadas <= MAX_AGREGADO * len(palabras)),
        })
    return resultado


def _piso(c: float) -> float:
    """Tres decimales sin redondear hacia arriba: una fila al 0,9496 no pasa a «entera» por el redondeo."""
    return math.floor(c * 1000) / 1000


def _cuentas_literal(filas: list[dict]) -> dict:
    """Filas enteras, casi y poca en cada documento (y en la unión, si hay otros). Una alineación vieja no trae nada."""
    claves = list(dict.fromkeys(k for f in filas for k in (f.get("literal") or {})))
    cuentas: dict = {k: {n: 0 for n in literal.NIVELES} for k in claves}
    for f in filas:
        for k, c in (f.get("literal") or {}).items():
            cuentas[k][literal.nivel(c)] += 1
    if UNION in cuentas:
        cuentas[SOLO_EN_OTROS] = sum(
            1 for f in filas if literal.nivel(f["literal"][UNION]) == "entera"
            and literal.nivel(f["literal"][PRINCIPAL]) != "entera")
    return cuentas


def _validar_otros(otros: dict[str, Path]) -> None:
    for nombre in otros:
        if nombre in _RESERVADOS or not _NOMBRE_OTRO.fullmatch(nombre):
            raise ValueError(f"nombre de documento no válido: {nombre!r} (minúsculas, números y _, hasta 30; "
                             f"no {', '.join(_RESERVADOS)})")


def _texto_de_lectura(lectura: Path, ocr: bool = False) -> tuple[literal.Texto, dict]:
    """El texto corrido de una lectura y lo que se anota de ella: nombre del archivo, huella y si está firmada."""
    ruta, preliminar = _documento(lectura)
    doc = revision._cargar_documento(ruta)
    texto = literal.Texto.de(" ".join(normalizar_texto(b.texto) for b in doc.bloques), ocr=ocr)
    return texto, {"documento": ruta.name, "sha256_documento": _sha256(ruta), "preliminar": preliminar}


def calcular_cuentas(filas: list[dict], n_bloques: int, fraccion_repetidas: float) -> dict:
    """Cuentas agregadas de la alineación: estados y multiplicidad. Sin textos ni etiquetas."""
    por_estado = {e: 0 for e in ESTADOS}
    filas_por_bloque: dict[str, int] = {}
    partidas = sin_bloque = 0
    for f in filas:
        por_estado[f["estado"]] += 1
        if f["estado"] in ("confirmada", "revisada") and f["bloques"]:
            for b in f["bloques"]:
                filas_por_bloque[b] = filas_por_bloque.get(b, 0) + 1
            partidas += len(f["bloques"]) > 1
        elif f["estado"] == "ausente" or (f["estado"] == "revisada" and not f["bloques"]):
            sin_bloque += 1
    distribucion = {"2": 0, "3": 0, "4+": 0}
    for n in filas_por_bloque.values():
        if n >= 2:
            distribucion["4+" if n >= 4 else str(n)] += 1
    return {
        "filas": len(filas),
        "por_estado": por_estado,
        "bloques_del_documento": n_bloques,
        "bloques_con_1_fila": sum(1 for n in filas_por_bloque.values() if n == 1),
        "bloques_con_2_o_mas_filas": sum(distribucion.values()),
        "distribucion_filas_por_bloque": distribucion,
        "bloques_sin_fila": n_bloques - len(filas_por_bloque),
        "filas_partidas_en_2_o_mas_bloques": partidas,
        "filas_sin_bloque": sin_bloque,
        "fraccion_filas_con_texto_repetido": fraccion_repetidas,
        "literal": _cuentas_literal(filas),
    }


def _fraccion_repetidas(filas: list[dict]) -> float:
    textos = [normalizar_texto(f["texto"]) for f in filas]
    cuenta: dict[str, int] = {}
    for t in textos:
        cuenta[t] = cuenta.get(t, 0) + 1
    return round(sum(1 for t in textos if cuenta[t] > 1) / len(textos), 4) if textos else 0.0


def construir_alineacion(lectura: Path, skill: Path, *, rca: str | None = None, conjunto: str = "validacion",
                         confirmo_prueba_final: bool = False, solo_lectura: bool = False,
                         otros: dict[str, Path] | None = None, tolerar_ocr: bool = True) -> dict:
    """Alinea las filas de una RCA con los bloques de su lectura.

    `otros` son lecturas de otros documentos del expediente (ICE, Adendas, anexos), por nombre: de ellos solo se
    anota cuánto de cada fila traen copiado tal cual (0023). El estado de cada fila sigue siendo el de la lectura.
    Con `tolerar_ocr` (0024), esa cifra literal tolera los errores de OCR que trae la planilla; el estado de las
    filas no cambia.
    """
    otros = dict(otros or {})
    _validar_otros(otros)
    verificar_salida_fuera_del_repo(lectura)
    ruta_documento, preliminar = _documento(lectura)
    textos_otros = {nombre: _texto_de_lectura(carpeta, ocr=tolerar_ocr) for nombre, carpeta in otros.items()}
    manifiesto = _leer_json(skill / "manifiesto.json")
    filas = leer_filas(skill, conjunto, uso="alinear", rca=rca, confirmo_prueba_final=confirmo_prueba_final,
                       solo_lectura=solo_lectura)
    doc = revision._cargar_documento(ruta_documento)
    bloques = [normalizar_texto(b.texto) for b in doc.bloques]
    ids = [b.id for b in doc.bloques]
    if rca is None:
        rca = _detectar_rca(filas, " ".join(bloques), conjunto)
        if conjunto == "prueba":
            completar_rca_anotada(skill, rca)
    de_entrenamiento = (manifiesto.get("rcas") or {}).get("entrenamiento")
    if not isinstance(de_entrenamiento, list):
        # Sin la lista no se puede saber si la RCA ya la vio la skill: no se mide a ciegas con un dato que falta.
        raise ValueError("el manifiesto de la skill no trae rcas.entrenamiento: no se puede comprobar que la RCA "
                         "no sea de entrenamiento; reconstruye la skill")
    if rca in de_entrenamiento and conjunto != "entrenamiento":
        raise ValueError("esa RCA está en entrenamiento: la skill ya la vio y la medición no valdría")
    de_la_rca = [f for f in filas if f["rca"] == rca]
    if not de_la_rca:
        raise ValueError(f"la RCA indicada no tiene filas en {conjunto}")
    documentos = {PRINCIPAL: literal.Texto.de(" ".join(bloques), ocr=tolerar_ocr),
                  **{nombre: texto for nombre, (texto, _) in textos_otros.items()}}
    comun = None
    if tolerar_ocr:
        # No es un error de OCR una palabra que aparece en algún documento del expediente ni una que la planilla usa
        # en otras RCAs del conjunto (es una palabra real): esas no se corrigen (0024). Queda en memoria.
        lexico = frozenset(literal.doblar_ocr(w) for f in filas if f["rca"] != rca
                           for w in normalizar_texto(f["texto"]).split())
        comun = literal.Vocabulario.unir(list(documentos.values()), lexico)
        documentos = {n: dataclasses.replace(t, vocabulario=comun) for n, t in documentos.items()}
    resultado_filas = []
    for f in de_la_rca:
        norm = normalizar_texto(f["texto"])
        r = _alinear_fila(norm, bloques, ids)
        palabras = norm.split()
        cobertura = {nombre: _piso(literal.cobertura(palabras, texto)) for nombre, texto in documentos.items()}
        if textos_otros:
            cobertura[UNION] = _piso(literal.cobertura_union(palabras, list(documentos.values())))
        fila = {"fila": f["id"], **r, "literal": cobertura}
        if comun is not None:  # solo posiciones: evaluar corrige las mismas palabras, sin guardar texto de la planilla
            fila["ocr"] = [i for i, c in enumerate(literal.corregidas_ocr(palabras, comun)) if c]
        resultado_filas.append(fila)
    corregidas = sum(len(f.get("ocr", ())) for f in resultado_filas)
    alineacion = {
        "version": VERSION,
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rca": rca,
        "conjunto": conjunto,
        "uso": USO_LECTURA if solo_lectura else USO_ETIQUETAS,
        "preliminar": preliminar,
        "documento": ruta_documento.name,
        "sha256_documento": _sha256(ruta_documento),
        "otros": [{"nombre": nombre, **datos} for nombre, (_, datos) in textos_otros.items()],
        "tolerancia_ocr": {"activa": tolerar_ocr, "palabras_corregidas": corregidas},
        "filas": resultado_filas,
        "decisiones": [],
        "cuentas": calcular_cuentas(resultado_filas, len(ids), _fraccion_repetidas(de_la_rca)),
    }
    _escribir_json(lectura / ARCHIVO, alineacion)
    return alineacion


def es_solo_lectura(alineacion: dict) -> bool:
    """La alineación se hizo para medir el lector (uso lectura o conjunto entrenamiento), no la fase 2."""
    return alineacion.get("uso") == USO_LECTURA or alineacion.get("conjunto") == "entrenamiento"


def leer_alineacion(lectura: Path, *, para_medir_lectura: bool = False) -> dict:
    """La alineación guardada. Por defecto rechaza la hecha solo para medir el lector (cierra por omisión).

    Quien mide la fase 2 (`evaluar` y los que vengan) la lee así; solo `medir-lectura` y la revisión humana
    piden `para_medir_lectura=True`.
    """
    ruta = lectura / ARCHIVO
    if not ruta.is_file():
        raise ValueError(f"no hay {ARCHIVO} en {lectura}: corre primero 'alinear'")
    datos = _leer_json(ruta)
    if datos.get("version") != VERSION:
        raise ValueError(f"versión de {ARCHIVO} desconocida: {datos.get('version')!r}")
    nombre = datos.get("documento")
    if not isinstance(nombre, str) or nombre in ("", ".", "..") or Path(nombre).name != nombre:
        raise ValueError(f"{ARCHIVO} trae un documento que no es un nombre de archivo simple")
    if not para_medir_lectura and es_solo_lectura(datos):
        raise ValueError("esta alineación es solo para medir la lectura (uso lectura o conjunto entrenamiento): "
                         "la skill ya vio esas filas y no sirve para medir la fase 2; alinea de nuevo con "
                         "validacion o prueba")
    return datos


# ---------------------------------------------------------------- revisión humana

def _hash_csp(contenido: str) -> str:
    import base64

    return "sha256-" + base64.b64encode(hashlib.sha256(contenido.encode("utf-8")).digest()).decode("ascii")


_ESTILO = """body{font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:1rem auto;padding:0 1rem}
.fila{border:1px solid #888;border-radius:6px;padding:.7rem;margin:1rem 0}
.texto{white-space:pre-wrap;background:#8881;padding:.4rem;border-radius:4px}
.cand{margin:.4rem 0 .4rem 1rem}.meta{font-size:.85em;opacity:.75}
button{font:inherit;padding:.4rem .9rem}"""

_SCRIPT = """const decididas = {};
function marcar(fila) {
  const caja = document.querySelector('[data-fila="' + fila + '"]');
  const ids = [];
  caja.querySelectorAll('input.cand:checked').forEach(c => ids.push(c.value));
  caja.querySelectorAll('input.otros').forEach(o => o.value.split(',').forEach(v => { v = v.trim(); if (v) ids.push(v); }));
  decididas[fila] = ids;
}
const causas = {};
const ningunos = {};
function limpiar(fila) {
  if (!causas[fila] && !ningunos[fila] && !(decididas[fila] && decididas[fila].length)) delete decididas[fila];
}
function ninguno(fila, caja) {
  const cont = document.querySelector('[data-fila="' + fila + '"]');
  if (caja.checked) cont.querySelectorAll('input.cand').forEach(c => { c.checked = false; });
  decididas[fila] = caja.checked ? [] : decididas[fila];
  if (caja.checked) ningunos[fila] = true; else { delete ningunos[fila]; marcar(fila); }
  limpiar(fila);
}
document.addEventListener('change', e => {
  const fila = e.target.closest('[data-fila]');
  if (!fila) return;
  const id = fila.getAttribute('data-fila');
  if (e.target.classList.contains('causa')) {
    if (e.target.value) { causas[id] = e.target.value; if (!(id in decididas)) decididas[id] = []; }
    else { delete causas[id]; limpiar(id); }
    return;
  }
  if (e.target.classList.contains('ninguno')) { ninguno(id, e.target); return; }
  fila.querySelector('input.ninguno').checked = false;
  delete ningunos[id];
  marcar(id);
  limpiar(id);
});
document.getElementById('descargar').addEventListener('click', () => {
  const datos = {version: 1, decisiones: {}};
  for (const f in decididas) {
    datos.decisiones[f] = {bloques: decididas[f]};
    if (causas[f]) datos.decisiones[f].causa = causas[f];
    if (ningunos[f]) datos.decisiones[f].ninguno = true;
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(datos, null, 2)], {type: 'application/json'}));
  a.download = 'alineacion_decisiones.json';
  a.click();
});"""


def _html_fila(fila: dict, texto: str, bloques: dict) -> str:
    candidatos = []
    for i, bid in enumerate(fila["candidatos"]):
        b = bloques[bid]
        candidatos.append(
            f'<div class="cand"><label><input type="checkbox" class="cand" value="{html.escape(bid, quote=True)}"> '
            f'<b>{html.escape(bid)}</b></label> '
            f'<span class="meta">página {html.escape(str(b.pagina_inicio))}</span>'
            f'<div class="texto">{html.escape(b.texto)}</div></div>')
    return (f'<section class="fila" data-fila="{html.escape(fila["fila"], quote=True)}">'
            f'<h2>Fila {html.escape(fila["fila"])}</h2>'
            f'<div class="texto">{html.escape(texto)}</div>'
            f'<p class="meta">Marca el bloque que la contiene (uno, o varios si la fila quedó partida).</p>'
            + "".join(candidatos) +
            '<p><label>Otros ids de bloque (separados por coma): <input type="text" class="otros"></label></p>'
            '<p><label><input type="checkbox" class="ninguno"> Ninguno: la fila no está en esta lectura</label></p>'
            '<p><label>¿Por qué no calza? <select class="causa"><option value="">(sin decidir)</option>'
            '<option value="parafrasis">Paráfrasis: la idea está en la RCA con otras palabras</option>'
            '<option value="otro_documento">Otro documento: no está en esta RCA</option>'
            '<option value="lector">Lector: está, pero la lectura la perdió, la cortó o la cambió</option>'
            '</select></label> <span class="meta">(puede ir junto con bloques)</span></p>'
            '</section>')


def escribir_revision_html(lectura: Path, skill: Path, *, confirmo_prueba_final: bool = False,
                           anotar: bool = True) -> Path:
    """Escribe `alineacion_revision.html`: las filas ambiguas y ausentes, sin predicciones ni etiquetas de nadie.

    Con la prueba, abrirla se anota en el manifiesto; `anotar=False` es para cuando `construir_alineacion` ya la
    anotó en esta misma corrida (una corrida de `alinear` es una sola apertura).
    """
    verificar_salida_fuera_del_repo(lectura)
    alineacion = leer_alineacion(lectura, para_medir_lectura=True)
    filas = leer_filas(skill, alineacion["conjunto"], uso="alinear_revision", rca=alineacion["rca"],
                       confirmo_prueba_final=confirmo_prueba_final, anotar=anotar,
                       solo_lectura=alineacion.get("uso") == USO_LECTURA)
    textos = {f["id"]: f["texto"] for f in filas if f["rca"] == alineacion["rca"]}
    doc = revision._cargar_documento(lectura / alineacion["documento"])
    bloques = {b.id: b for b in doc.bloques}
    pendientes = [f for f in alineacion["filas"] if f["estado"] in ("ambigua", "ausente")]
    cuerpo = "".join(_html_fila(f, textos[f["fila"]], bloques) for f in pendientes
                     if f["fila"] in textos and all(c in bloques for c in f["candidatos"]))
    contenido = (
        f"<h1>Revisión de la alineación</h1><p>{len(pendientes)} filas por revisar. El contenido viene de un PDF "
        "y de una planilla: se muestra como texto. Cuando termines, descarga el archivo de decisiones.</p>"
        f'{cuerpo}<p><button id="descargar" type="button">Descargar decisiones</button></p>')
    csp = (f"default-src 'none'; style-src '{_hash_csp(_ESTILO)}'; script-src '{_hash_csp(_SCRIPT)}'; "
           "base-uri 'none'; form-action 'none'")
    pagina = (f'<!doctype html><html lang="es"><head><meta charset="utf-8">'
              f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
              f'<meta name="viewport" content="width=device-width, initial-scale=1">'
              f'<title>Revisión de la alineación</title><style>{_ESTILO}</style></head>'
              f'<body>{contenido}<script>{_SCRIPT}</script></body></html>')
    ruta = lectura / HTML
    ruta.write_text(pagina, encoding="utf-8")
    return ruta


def aplicar_decisiones(lectura: Path, archivo: Path) -> dict:
    """Marca como `revisada` cada fila decidida por una persona. Valida filas y bloques antes de tocar nada."""
    verificar_salida_fuera_del_repo(lectura)
    alineacion = leer_alineacion(lectura, para_medir_lectura=True)
    ruta_documento = lectura / alineacion["documento"]
    if _sha256(ruta_documento) != alineacion["sha256_documento"]:
        raise ValueError("la lectura cambió después de alinear; vuelve a correr 'alinear'")
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8"))
        decisiones = datos["decisiones"]
        if datos.get("version") != 1 or not isinstance(decisiones, dict):
            raise ValueError
        asignadas = {str(fila): list(v["bloques"]) for fila, v in decisiones.items()}
        causas = {str(fila): v.get("causa") or None for fila, v in decisiones.items()}  # opcional; "" es sin causa
        ningunos = {str(fila): v.get("ninguno") is True for fila, v in decisiones.items()}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError(f"{archivo.name} no tiene el formato de decisiones de la alineación") from None
    malas = [c for c in causas.values() if c is not None and (not isinstance(c, str) or c not in CAUSAS)]
    if malas:
        raise ValueError(f"causas que no son {', '.join(CAUSAS)}: {len(malas)}")
    filas = {f["fila"]: f for f in alineacion["filas"]}
    desconocidas = sorted(set(asignadas) - set(filas))
    if desconocidas:
        raise ValueError(f"filas que no están en la alineación: {len(desconocidas)}")
    ids = {b.id for b in revision._cargar_documento(ruta_documento).bloques}
    malos = {b for bloques in asignadas.values() for b in bloques if not isinstance(b, str) or b not in ids}
    if malos:
        raise ValueError(f"bloques que no existen en la lectura: {len(malos)}")
    # Una decisión sin bloques, sin causa y sin «ninguno» explícito es una fila que la persona tocó y dejó sin decidir.
    vacias = {f for f, b in asignadas.items() if not b and not causas[f] and not ningunos[f]}
    for fila, bloques in asignadas.items():
        if fila in vacias:
            continue
        filas[fila].update(estado="revisada", bloques=list(dict.fromkeys(bloques)), metodo="decision_humana")
        for campo in ("rotulos", "palabras_agregadas"):  # eran de la ficha automática, no de la decisión
            filas[fila].pop(campo, None)
        if causas[fila]:  # una decisión sin causa deja la que la fila ya tuviera
            filas[fila]["causa"] = causas[fila]
    alineacion["decisiones"].append({
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sha256_archivo": _sha256(archivo), "filas": len(asignadas) - len(vacias),
        "sin_decidir": len(vacias)})
    alineacion["cuentas"] = calcular_cuentas(
        alineacion["filas"], alineacion["cuentas"]["bloques_del_documento"],
        alineacion["cuentas"]["fraccion_filas_con_texto_repetido"])
    _escribir_json(lectura / ARCHIVO, alineacion)
    return alineacion


def resumen_cuentas(alineacion: dict) -> list[str]:
    """Líneas para la consola: solo cifras, nunca textos ni etiquetas."""
    c = alineacion["cuentas"]
    e = c["por_estado"]
    d = c["distribucion_filas_por_bloque"]
    return [
        f"RCA {alineacion['rca']} ({alineacion['conjunto']})"
        + (": solo para medir la lectura" if alineacion.get("uso") == USO_LECTURA else "")
        + (": PRELIMINAR (la lectura no está firmada)" if alineacion["preliminar"] else ""),
        f"filas {c['filas']}: confirmadas {e['confirmada']}, revisadas {e['revisada']}, "
        f"ambiguas {e['ambigua']}, ausentes {e['ausente']}",
        f"bloques del documento {c['bloques_del_documento']}: con 1 fila {c['bloques_con_1_fila']}, "
        f"con 2 o más {c['bloques_con_2_o_mas_filas']} (2: {d['2']}, 3: {d['3']}, 4+: {d['4+']}), "
        f"sin fila {c['bloques_sin_fila']}",
        f"filas partidas en 2 o más bloques {c['filas_partidas_en_2_o_mas_bloques']}, "
        f"filas sin bloque {c['filas_sin_bloque']}",
        f"filas con texto repetido en la RCA {c['fraccion_filas_con_texto_repetido']:.1%}",
        *_lineas_literal(c.get("literal") or {}, alineacion.get("otros") or [], alineacion.get("tolerancia_ocr")),
    ]


def _lineas_literal(lit: dict, otros: list[dict], ocr: dict | None = None) -> list[str]:
    if not lit:
        return []
    sin_firmar = {o["nombre"] for o in otros if o.get("preliminar")}
    partes = [f"{k}{' (sin firmar)' if k in sin_firmar else ''}: entera {v['entera']}, casi {v['casi']}, "
              f"poca {v['poca']}" for k, v in lit.items() if isinstance(v, dict)]
    lineas = [f"transcripción literal (rachas de {literal.RACHA} palabras) · " + " · ".join(partes)]
    if "solo_en_otros" in lit:
        lineas.append(f"filas enteras solo en otros documentos: solo en otros {lit['solo_en_otros']}")
    lineas.append(linea_ocr(ocr))
    return lineas


def linea_ocr(ocr: dict | None, contra: str = "") -> str:
    """Si la cifra literal tolera los errores de OCR de la planilla (0024). Una alineación anterior no lo hacía."""
    if ocr and ocr.get("activa"):
        return (f"tolerando errores de OCR de la planilla: {ocr['palabras_corregidas']} palabras corregidas"
                f"{contra} (solo para medir)")
    return "sin tolerancia a errores de OCR de la planilla"
