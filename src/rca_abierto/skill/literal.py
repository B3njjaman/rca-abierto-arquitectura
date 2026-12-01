"""Transcripción literal: cuánto de un texto está copiado tal cual en otro (decisión 0023). Funciones puras.

Se compara por rachas: un trozo cuenta como copiado si está en una racha de RACHA palabras seguidas idénticas
(después de normalizar: minúsculas, sin tildes ni puntuación). Así una fila que la planilla armó con trozos de
varios bloques o de varios documentos se reconoce entera, y un retoque suelto («del presente ICE» -> «del ICE»)
solo descuenta las palabras que toca.

Un documento puede compararse tolerando los errores de OCR que trae la planilla (0024): solo para medir, nunca
para escribir texto.
"""
from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import NamedTuple

RACHA = 8  # palabras seguidas iguales para contar un trozo como copiado
ENTERA = 0.95  # desde aquí la fila está entera: deja pasar un retoque cada ~20 palabras
CASI = 0.6  # desde aquí la mayor parte de la fila está copiada (OCR malo, rótulos propios, retoques)
ROTULO_MAX_PALABRAS = 6  # el mismo corte que alinear (0022): una celda así de corta es un rótulo
MIN_PALABRAS = 5  # como en alinear: una fila más corta cabe por casualidad en cualquier texto
NIVELES = ("entera", "casi", "poca")
CLASES = ("exacta", "sobra_texto", "falta_texto", "trozo", "fuera")

# Tolerancia a OCR (0024). Una palabra de la planilla que no está en ningún documento se cambia por la del documento
# solo si: es de letras (nunca una cifra), tiene al menos OCR_MIN_LETRAS, la planilla no la usa en otras RCAs (es una
# palabra real), difiere en una sola edición (una letra cambiada, sobrante o faltante, o dos vecinas invertidas) de
# exactamente una palabra del documento y no es otra forma de esa palabra (`_otra_palabra`).
OCR_MIN_LETRAS = 5
_DOBLAR = str.maketrans({"l": "i", "1": "i", "|": "i", "0": "o"})
_TERMINACION_MAX = 4  # letras al final que pueden cambiar entre dos formas de una palabra: podria/podra
_LETRAS_DE_TERMINACION = frozenset("aeiosnrd")  # las de las terminaciones: -s, -es, -n, -ia, -ra, -ndo, -do


def doblar_ocr(normalizado: str) -> str:
    """Junta las letras que el OCR confunde (l y 1 con i, 0 con o, rn con m). Es una clave para comparar.

    Junta también una cifra con su letra: «10» y «lo» quedan iguales. Nunca junta dos cifras distintas.
    """
    return normalizado.translate(_DOBLAR).replace("rn", "m")


def _borrados(palabra: str) -> set[str]:
    return {palabra[:i] + palabra[i + 1:] for i in range(len(palabra))}


def una_edicion(a: str, b: str) -> bool:
    """`a` y `b` difieren en una sola letra: cambiada, sobrante o faltante, o dos vecinas invertidas."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        distintas = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        return len(distintas) == 1 or (len(distintas) == 2 and distintas[1] == distintas[0] + 1
                                       and a[distintas[0]] == b[distintas[1]] and a[distintas[1]] == b[distintas[0]])
    corta, larga = sorted((a, b), key=len)
    i = 0
    while i < len(corta) and corta[i] == larga[i]:
        i += 1
    return corta[i:] == larga[i + 1:]


class Vocabulario:
    """Las palabras (dobladas) de un documento, para corregir contra ellas las que la planilla leyó mal.

    `lexico` son palabras reales que nunca se corrigen aunque falten en el documento: las que la planilla usa en
    otras RCAs.
    """

    __slots__ = ("palabras", "lexico", "_indice", "_cache")

    def __init__(self, palabras: frozenset[str], lexico: frozenset[str] = frozenset()):
        self.palabras = palabras
        self.lexico = lexico
        self._indice: dict[str, set[str]] | None = None  # se arma al primer uso: borrado -> palabras
        self._cache: dict[str, str] = {}

    @classmethod
    def unir(cls, textos: list[Texto], lexico: frozenset[str] = frozenset()) -> Vocabulario:
        """El de todo un expediente: una palabra que aparece en algún documento no es un error de OCR."""
        return cls(frozenset().union(*(t.palabras for t in textos)), lexico)

    def _candidatas(self, doblada: str) -> set[str]:
        if self._indice is None:
            self._indice = defaultdict(set)
            for p in self.palabras:
                if p.isalpha():
                    for clave in {p} | _borrados(p):
                        self._indice[clave].add(p)
        encontradas = set().union(*(self._indice.get(c, ()) for c in {doblada} | _borrados(doblada)))
        return {c for c in encontradas if una_edicion(doblada, c)}

    def corregir(self, doblada: str, original: str) -> str:
        """La palabra del documento que el OCR leyó como `original`, o `doblada` si no hay una segura."""
        if (doblada in self.palabras or doblada in self.lexico or len(doblada) < OCR_MIN_LETRAS
                or not original.isalpha()):
            return doblada
        if doblada not in self._cache:
            candidatas = self._candidatas(doblada)
            unica = next(iter(candidatas)) if len(candidatas) == 1 else None  # con dos, no se sabe cuál era
            self._cache[doblada] = unica if unica and not _otra_palabra(doblada, unica) else doblada
        return self._cache[doblada]


def _otra_palabra(a: str, b: str) -> bool:
    """`a` y `b` son dos palabras distintas, no una mal leída: una contiene a la otra al comienzo o al final (plural,
    prefijo: camino/caminos, cubiertos/descubiertos) o solo cambia la terminación (podria/podra, informaran/informara).
    Eso lo cambió quien escribió la planilla, no el OCR."""
    if a.startswith(b) or b.startswith(a) or a.endswith(b) or b.endswith(a):
        return True
    comun = len(os.path.commonprefix([a, b]))
    cola_a, cola_b = a[comun:], b[comun:]
    return (max(len(cola_a), len(cola_b)) <= _TERMINACION_MAX
            and set(cola_a + cola_b) <= _LETRAS_DE_TERMINACION)


def corregir_ocr(palabras, vocabulario: Vocabulario, posiciones=None) -> list[str]:
    """Las palabras dobladas, con las mal leídas por el OCR cambiadas por las del documento. Nunca toca cifras.

    Con `posiciones` solo se corrigen esas (las que corrigió la alineación con todo el expediente); las demás solo
    se doblan.
    """
    solo = None if posiciones is None else set(posiciones)
    return [vocabulario.corregir(doblar_ocr(p), p) if solo is None or i in solo else doblar_ocr(p)
            for i, p in enumerate(palabras)]


def corregidas_ocr(palabras, vocabulario: Vocabulario) -> list[bool]:
    """Qué palabras cambian por la del documento, más allá de doblarlas."""
    return [doblar_ocr(p) != c for p, c in zip(palabras, corregir_ocr(palabras, vocabulario))]


@dataclass(frozen=True)
class Texto:
    """Un texto ya normalizado, listo para buscar rachas en él.

    Con `ocr=True` (0024) el texto queda doblado y guarda su vocabulario: lo que se compare contra él se dobla y se
    corrige antes. Es para el documento, nunca para la fila de la planilla. El vocabulario no cuenta para `==` ni
    para el hash: dos textos iguales con distinto vocabulario son iguales.
    """

    palabras: tuple[str, ...]
    rachas: frozenset[tuple[str, ...]]
    lleno: str  # con un espacio a cada lado, para buscar frases cortas con límites de palabra
    vocabulario: Vocabulario | None = field(default=None, compare=False, repr=False)

    @classmethod
    def de(cls, normalizado: str, *, ocr: bool = False) -> Texto:
        if ocr:
            normalizado = doblar_ocr(normalizado)
        palabras = tuple(normalizado.split())
        return cls(palabras, frozenset(_rachas(palabras)), f" {' '.join(palabras)} ",
                   Vocabulario(frozenset(palabras)) if ocr else None)


def _rachas(palabras) -> set[tuple[str, ...]]:
    return {tuple(palabras[i:i + RACHA]) for i in range(len(palabras) - RACHA + 1)}


def _marcas(palabras, destino: Texto) -> list[bool]:
    """Qué palabras caen en alguna racha que también está en `destino`."""
    if destino.vocabulario is not None:
        palabras = corregir_ocr(palabras, destino.vocabulario)
    marca = [False] * len(palabras)
    if len(palabras) < RACHA:  # una frase corta solo cuenta entera
        if palabras and f" {' '.join(palabras)} " in destino.lleno:
            marca = [True] * len(palabras)
        return marca
    for i in range(len(palabras) - RACHA + 1):
        if tuple(palabras[i:i + RACHA]) in destino.rachas:
            marca[i:i + RACHA] = [True] * RACHA
    return marca


def cobertura(palabras, destino: Texto) -> float:
    """Fracción de `palabras` copiada tal cual en `destino`."""
    return sum(_marcas(palabras, destino)) / len(palabras) if palabras else 0.0


def cobertura_union(palabras, destinos: list[Texto]) -> float:
    """Como `cobertura`, pero cada palabra puede venir de cualquiera de los documentos."""
    if not palabras:
        return 0.0
    union = [False] * len(palabras)
    for d in destinos:
        union = [a or b for a, b in zip(union, _marcas(palabras, d))]
    return sum(union) / len(palabras)


def nivel(c: float) -> str:
    return "entera" if c >= ENTERA else ("casi" if c >= CASI else "poca")


def en_orden(a, b) -> float:
    """Parte de las dos listas de palabras que calza en el mismo orden, sobre la más larga.

    Las rachas solo dicen qué trozos están; esto además exige orden y largo parecido: un texto repetido dos veces o
    con trozos cambiados de lugar no es una transcripción tal cual. En textos largos solo cuentan tramos de al menos
    RACHA palabras, como en `cobertura`.
    """
    a, b = list(a), list(b)
    if not a or not b:
        return 0.0
    minimo = RACHA if min(len(a), len(b)) >= RACHA else 1
    tramos = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return sum(t.size for t in tramos if t.size >= minimo) / max(len(a), len(b))


# ---------------------------------------------------------------- filas producidas

class BloqueLiteral(NamedTuple):
    id: str
    texto: str  # normalizado
    celda: bool  # celda de tabla
    apartado: str | None


@dataclass(frozen=True)
class Unidad:
    """Una fila producida: bloques seguidos del documento y su texto (normalizado), copiado tal cual."""

    bloques: tuple[str, ...]
    texto: str


def unidades_por_bloque(bloques: list[BloqueLiteral], producidos: set[str]) -> list[Unidad]:
    """Cada bloque producido es una fila."""
    return [Unidad((b.id,), b.texto) for b in bloques if b.id in producidos]


def unidades_unidas(bloques: list[BloqueLiteral], producidos: set[str]) -> list[Unidad]:
    """Une las celdas producidas seguidas de una misma tabla y apartado, como puede hacer una planilla con una ficha.

    Une a propósito celdas de filas distintas de la tabla: una ficha vertical («Objetivo», «Descripción», «Forma de
    cumplimiento») ocupa una fila de la tabla por campo, y la planilla las copia juntas. El costo es que una tabla de
    un compromiso por fila sale como una sola fila producida si todas sus celdas son «si»: lo mide `sobra_texto`.
    Entre dos celdas producidas puede haber rótulos (celdas no producidas de a lo más ROTULO_MAX_PALABRAS
    palabras, como «Forma de cumplimiento»): entran a la fila porque son texto del documento. Corta la fila un
    bloque que no es celda, una celda larga no producida o un cambio de apartado. Un bloque producido que no es
    celda es una fila sola.
    """
    unidades: list[Unidad] = []
    actual: list[BloqueLiteral] = []
    rotulos: list[BloqueLiteral] = []  # rótulos vistos después de la última celda producida

    def cerrar():
        if actual:
            unidades.append(Unidad(tuple(b.id for b in actual), " ".join(b.texto for b in actual if b.texto)))
        actual.clear()
        rotulos.clear()

    for b in bloques:
        producido = b.id in producidos
        if actual and (not b.celda or b.apartado != actual[-1].apartado):
            cerrar()
        if not producido:
            if actual and b.celda and len(b.texto.split()) <= ROTULO_MAX_PALABRAS:
                rotulos.append(b)
            else:
                cerrar()
            continue
        if not b.celda:
            unidades.append(Unidad((b.id,), b.texto))
            continue
        actual.extend(rotulos)
        rotulos.clear()
        actual.append(b)
    cerrar()
    return unidades


# ---------------------------------------------------------------- evaluación

def _razon(a: int, b: int) -> float:
    return round(a / b, 4) if b else 0.0


def evaluar_unidades(unidades: list[Unidad], filas: list[str], en_documento: list[bool]) -> dict:
    """Compara las filas producidas con las filas de la planilla (textos normalizados). Solo cifras.

    Cada fila producida queda en una clase: `exacta` (la fila producida y una de la planilla se cubren entera la
    una a la otra), `sobra_texto` (trae una fila de la planilla entera y algo más: un bloque con dos compromisos o
    con texto que no es compromiso), `falta_texto` (es parte de una fila de la planilla), `trozo` (comparte solo
    una racha) o `fuera` (nada de la planilla). `en_documento[i]` dice si la fila i está entera en el documento
    leído: la exhaustividad se mide solo sobre esas, porque las demás no se pueden producir desde esta lectura.

    Si una fila producida trae una fila entera y a la vez es parte de otra, cuenta como `sobra_texto`: lo primero es
    que no traiga nada de más. Las filas de la planilla de menos de MIN_PALABRAS palabras («Sí», «Fase 1») caben en
    cualquier texto: se informan aparte (`cortas`) y no entran a ninguna cifra.
    """
    textos = [Texto.de(f) for f in filas]
    medibles = [len(t.palabras) >= MIN_PALABRAS for t in textos]
    por_racha: dict[tuple[str, ...], set[int]] = {}
    cortas: list[int] = []
    for i, t in enumerate(textos):
        if not medibles[i]:
            continue
        if len(t.palabras) < RACHA:
            cortas.append(i)
        for r in t.rachas:
            por_racha.setdefault(r, set()).add(i)
    por_clase = {c: 0 for c in CLASES}
    con_varias = 0
    marcas_filas = [[False] * len(t.palabras) for t in textos]
    en_una = [False] * len(textos)
    exacta = [False] * len(textos)
    for u in unidades:
        tu = Texto.de(u.texto)
        candidatas = {i for r in tu.rachas for i in por_racha.get(r, ())}
        candidatas |= {i for i in cortas if textos[i].lleno in tu.lleno}
        if tu.palabras and len(tu.palabras) < RACHA:  # una fila producida corta no tiene rachas: puede ser un trozo
            candidatas |= {i for i, t in enumerate(textos) if medibles[i] and tu.lleno in t.lleno}
        dentro = fila_en_unidad = unidad_en_fila = False
        n_dentro = 0
        for i in candidatas:
            m = _marcas(textos[i].palabras, tu)
            marcas_filas[i] = [a or b for a, b in zip(marcas_filas[i], m)]
            fila_cubierta = sum(m) / len(m) >= ENTERA
            unidad_cubierta = cobertura(tu.palabras, textos[i]) >= ENTERA
            n_dentro += fila_cubierta
            en_una[i] = en_una[i] or fila_cubierta
            par_exacto = (fila_cubierta and unidad_cubierta
                          and en_orden(tu.palabras, textos[i].palabras) >= ENTERA)
            exacta[i] = exacta[i] or par_exacto
            dentro = dentro or par_exacto
            fila_en_unidad = fila_en_unidad or fila_cubierta
            unidad_en_fila = unidad_en_fila or unidad_cubierta
        clase = ("exacta" if dentro else "sobra_texto" if fila_en_unidad else "falta_texto" if unidad_en_fila
                 else "trozo" if candidatas else "fuera")
        por_clase[clase] += 1
        con_varias += n_dentro >= 2
    filas_cifras = {"cortas": 0, "en_el_documento": 0, "fuera_del_documento": 0, "enteras_exactas": 0,
                    "enteras_en_una": 0, "enteras_repartidas": 0, "a_medias": 0, "no_recuperadas": 0}
    for i, t in enumerate(textos):
        if not medibles[i]:
            filas_cifras["cortas"] += 1
            continue
        if not en_documento[i]:
            filas_cifras["fuera_del_documento"] += 1
            continue
        filas_cifras["en_el_documento"] += 1
        c = sum(marcas_filas[i]) / len(t.palabras)
        filas_cifras["enteras_exactas"] += exacta[i]  # una fila producida es exactamente ella: lo que se busca
        if en_una[i]:
            filas_cifras["enteras_en_una"] += 1
        elif c >= ENTERA:
            filas_cifras["enteras_repartidas"] += 1
        elif c > 0:
            filas_cifras["a_medias"] += 1
        else:
            filas_cifras["no_recuperadas"] += 1
    n = len(unidades)
    enteras = filas_cifras["enteras_en_una"] + filas_cifras["enteras_repartidas"]
    return {
        "unidades": n,
        "por_clase": por_clase,
        "con_compromiso": por_clase["exacta"] + por_clase["sobra_texto"] + por_clase["falta_texto"],
        "unidades_con_2_o_mas_filas": con_varias,
        "precision_exacta": _razon(por_clase["exacta"], n),
        "precision_con_compromiso": _razon(por_clase["exacta"] + por_clase["sobra_texto"] + por_clase["falta_texto"], n),
        "filas": filas_cifras,
        "exhaustividad_exacta": _razon(filas_cifras["enteras_exactas"], filas_cifras["en_el_documento"]),
        "exhaustividad_entera": _razon(enteras, filas_cifras["en_el_documento"]),
        "exhaustividad_en_una": _razon(filas_cifras["enteras_en_una"], filas_cifras["en_el_documento"]),
    }
