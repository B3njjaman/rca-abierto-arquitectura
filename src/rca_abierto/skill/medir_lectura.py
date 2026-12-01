"""Mide el lector (fase 1) contra la matriz de referencia, que es obra de personas (hito de medir la lectura).

Parte de `alineacion.json` (qué bloques calzan con qué fila) y explica las filas que no calzaron: cuáles el lector
partió o cortó mal, cuáles la matriz parafrasea y cuáles ni siquiera están en el documento. Sirve para saber cuánto
del desacuerdo es del lector y cuánto de la referencia.

Regla del contrato (decisión 0005): de la matriz solo salen cifras. Ni lo que se imprime ni `medicion_lectura.json`
llevan textos, etiquetas ni ids de filas.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .. import revision
from . import alinear
from .construir import _escribir_json, verificar_salida_fuera_del_repo
from .normalizar import normalizar_texto

VERSION = 1
ARCHIVO = "medicion_lectura.json"
UMBRAL_LITERAL = 0.95  # fracción de trigramas de la fila en una ventana seguida de la lectura
UMBRAL_CASI = 0.70
MIN_PALABRAS_TRIGRAMA = 3
MAX_BLOQUES_CORTOS = 8  # los tramos que `alinear` sabe confirmar llegan hasta aquí
# Un bloque que termina así cierra su frase: el siguiente es otro párrafo o ítem, no una frase partida.
CIERRE = re.compile(r"[.;:!?)\]»\"”…]\s*$")
CAUSAS_AUTOMATICAS = ("literal", "casi_literal", "dispersas", "no_esta", "muy_corta")


def _trigramas(palabras: list[str]) -> list[tuple[str, ...]]:
    return [tuple(palabras[i:i + 3]) for i in range(len(palabras) - 2)]


class IndiceTrigramas:
    """Los trigramas de palabras de la lectura entera, como texto seguido y sin mirar los cortes de bloque."""

    def __init__(self, bloques_normalizados: list[str]):
        self.bloque_de_palabra: list[int] = []
        palabras: list[str] = []
        for k, texto in enumerate(bloques_normalizados):
            trozo = texto.split()
            palabras += trozo
            self.bloque_de_palabra += [k] * len(trozo)
        self.posiciones: dict[tuple[str, ...], list[int]] = defaultdict(list)
        for i, t in enumerate(_trigramas(palabras)):
            self.posiciones[t].append(i)

    @staticmethod
    def _recortar(golpes: list[tuple[int, int]], ini: int, fin: int) -> tuple[int, int]:
        """Acota la ventana al tramo que logra la cobertura: suelta de los extremos los golpes repetidos.

        Un trigrama suelto (un encabezado repetido, por ejemplo) que cae dentro de la ventana, antes o después del
        tramo real, no debe contar los bloques que hay entre él y el tramo.
        """
        veces = Counter(j for _, j in golpes[ini:fin + 1])
        while ini < fin and veces[golpes[ini][1]] > 1:
            veces[golpes[ini][1]] -= 1
            ini += 1
        while fin > ini and veces[golpes[fin][1]] > 1:
            veces[golpes[fin][1]] -= 1
            fin -= 1
        return ini, fin

    def clasificar(self, texto_normalizado: str) -> tuple[str, int | None]:
        """Por qué no calzó una fila: (causa, bloques que abarca) y solo `literal` trae el segundo.

        - literal: ≥ 0,95 de sus trigramas en una ventana seguida de 1,5 × su largo + 3 palabras;
        - casi_literal: ≥ 0,70 en esa ventana;
        - dispersas: menos de 0,70 seguido pero ≥ 0,70 repartido por la lectura (otro orden, p. ej. tablas);
        - no_esta: menos de 0,70 en total (paráfrasis u otro documento);
        - muy_corta: menos de 3 palabras, no hay trigramas.
        """
        palabras = texto_normalizado.split()
        trigramas = _trigramas(palabras)
        if len(palabras) < MIN_PALABRAS_TRIGRAMA:
            return "muy_corta", None
        golpes = sorted((pos, j) for j, t in enumerate(trigramas) for pos in self.posiciones.get(t, ()))
        if not golpes:
            return "no_esta", None
        en_total = len({j for _, j in golpes}) / len(trigramas)
        ventana = int(1.5 * len(palabras)) + 3
        en_ventana: Counter = Counter()
        mejor, mejor_ab, a = 0, (0, 0), 0
        for b, (pos_b, j_b) in enumerate(golpes):
            en_ventana[j_b] += 1
            while pos_b - golpes[a][0] > ventana:
                j_a = golpes[a][1]
                en_ventana[j_a] -= 1
                if not en_ventana[j_a]:
                    del en_ventana[j_a]
                a += 1
            if len(en_ventana) > mejor:
                mejor, mejor_ab = len(en_ventana), (a, b)
        mejor /= len(trigramas)
        if mejor >= UMBRAL_LITERAL:
            ini, fin = self._recortar(golpes, *mejor_ab)
            return "literal", len(set(self.bloque_de_palabra[golpes[ini][0]:golpes[fin][0] + 3]))
        if mejor >= UMBRAL_CASI:
            return "casi_literal", None
        if en_total >= UMBRAL_CASI:
            return "dispersas", None
        return "no_esta", None


def _rango_de_bloques(n: int) -> str:
    return "1" if n == 1 else "2-8" if n <= MAX_BLOQUES_CORTOS else ">8"


def _rango_de_filas(n: int) -> str:
    return "4+" if n >= 4 else str(n)


def medir_lectura(lectura: Path, skill: Path, *, confirmo_prueba_final: bool = False) -> dict:
    """Escribe `medicion_lectura.json` en la carpeta de la lectura y devuelve las cifras."""
    verificar_salida_fuera_del_repo(lectura)
    alineacion = alinear.leer_alineacion(lectura, para_medir_lectura=True)
    ruta_documento = lectura / alineacion["documento"]
    if not ruta_documento.is_file() or alinear._sha256(ruta_documento) != alineacion["sha256_documento"]:
        raise ValueError("la lectura cambió después de alinear; vuelve a correr 'alinear'")
    doc = revision._cargar_documento(ruta_documento)
    orden = {b.id: k for k, b in enumerate(doc.bloques)}
    # Todo lo que se puede comprobar sin la matriz va antes de abrirla: con la prueba, abrirla se anota y un
    # fallo posterior no debe dejar esa apertura anotada.
    sin_bloques = sum(1 for f in alineacion["filas"] if f["estado"] == "confirmada" and not f["bloques"])
    if sin_bloques:
        raise ValueError(f"filas confirmadas sin bloques: {sin_bloques}; la alineación está dañada, "
                         "vuelve a correr 'alinear'")
    desconocidos = sum(1 for f in alineacion["filas"] for b in set(f["bloques"]) if b not in orden)
    if desconocidos:
        raise ValueError(f"bloques que no están en la lectura: {desconocidos}; vuelve a correr 'alinear'")

    filas_matriz = alinear.leer_filas(
        skill, alineacion["conjunto"], uso="medir_lectura", rca=alineacion["rca"],
        confirmo_prueba_final=confirmo_prueba_final, solo_lectura=True)
    textos = {f["id"]: f["texto"] for f in filas_matriz if f["rca"] == alineacion["rca"]}
    faltan = [f for f in alineacion["filas"] if f["fila"] not in textos]
    if faltan:
        raise ValueError(f"la alineación no calza con la matriz: faltan {len(faltan)} filas; "
                         "vuelve a correr 'alinear'")
    indice = IndiceTrigramas([normalizar_texto(b.texto) for b in doc.bloques])

    filas = {"total": len(alineacion["filas"]), "en_1_bloque": 0, "en_varios_bloques_todos_de_tabla": 0,
             "en_varios_bloques_con_alguno_fuera_de_tabla": 0, "ambiguas": 0, "ausentes": 0,
             "revisadas_sin_bloques": 0}
    automatica = dict.fromkeys(CAUSAS_AUTOMATICAS, 0)
    ambiguas = dict.fromkeys(CAUSAS_AUTOMATICAS, 0)
    abarca = {"1": 0, "2-8": 0, ">8": 0}
    humana = dict.fromkeys((*alinear.CAUSAS, "sin_decidir"), 0)
    humana_con_bloques = dict.fromkeys(alinear.CAUSAS, 0)
    cortes = dict.fromkeys(("tabla_cierra", "tabla_abierta", "texto_cierra", "texto_abierta"), 0)
    celdas = {"misma_fila_del_lector": 0, "2": 0, "3": 0, "4+": 0}
    filas_por_bloque: Counter = Counter()
    confirmadas = revisadas_con_bloques = sin_bloque = 0

    for f in alineacion["filas"]:
        estado, ids = f["estado"], f["bloques"]
        if estado == "ambigua":
            filas["ambiguas"] += 1
            ambiguas[indice.clasificar(normalizar_texto(textos[f["fila"]]))[0]] += 1
            continue
        if estado in ("confirmada", "revisada") and ids:
            confirmadas += estado == "confirmada"
            revisadas_con_bloques += estado == "revisada"
            if f.get("causa") in alinear.CAUSAS:
                humana_con_bloques[f["causa"]] += 1
            for b in set(ids):
                filas_por_bloque[b] += 1
            # En el orden del documento, para que «el bloque de arriba» de cada corte sea el de arriba.
            bloques = [doc.bloques[k] for k in sorted(orden[b] for b in set(ids))]
            if len(bloques) == 1:
                filas["en_1_bloque"] += 1
                continue
            todos_de_tabla = all(b.fila is not None for b in bloques)
            filas["en_varios_bloques_todos_de_tabla" if todos_de_tabla
                  else "en_varios_bloques_con_alguno_fuera_de_tabla"] += 1
            for arriba in bloques[:-1]:
                donde = "tabla" if arriba.fila is not None else "texto"
                cierra = "cierra" if CIERRE.search(arriba.texto.rstrip()) else "abierta"
                cortes[f"{donde}_{cierra}"] += 1
            if todos_de_tabla:
                n = len({b.fila for b in bloques})
                celdas["misma_fila_del_lector" if n == 1 else _rango_de_filas(n)] += 1
            continue
        # ausente, o revisada por una persona sin bloques
        filas["ausentes" if estado == "ausente" else "revisadas_sin_bloques"] += 1
        sin_bloque += 1
        humana[f["causa"] if f.get("causa") in alinear.CAUSAS else "sin_decidir"] += 1
        causa, n_bloques = indice.clasificar(normalizar_texto(textos[f["fila"]]))
        automatica[causa] += 1
        if causa == "literal":
            abarca[_rango_de_bloques(n_bloques)] += 1

    partes = {"confirmadas": confirmadas, "revisadas_con_bloques": revisadas_con_bloques,
              "ausentes_literales": automatica["literal"], "ambiguas_literales": ambiguas["literal"]}
    en_techo = sum(partes.values())
    compartidos = Counter(_rango_de_filas(n) for n in filas_por_bloque.values() if n >= 2)
    resultado = {
        "version": VERSION,
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rca": alineacion["rca"],
        "conjunto": alineacion["conjunto"],
        "uso": alineacion.get("uso", alinear.USO_ETIQUETAS),
        "preliminar": alineacion["preliminar"],
        "documento": alineacion["documento"],
        "sha256_documento": alineacion["sha256_documento"],
        "filas": filas,
        "sin_bloque": {
            "total": sin_bloque,
            "causa_automatica": automatica,
            "literal_bloques_que_abarca": abarca,
            "causa_humana": humana,
        },
        "ambiguas_por_causa": ambiguas,
        "causa_humana_con_bloques": humana_con_bloques,
        "cortes_interiores": cortes,
        "filas_en_celdas_de_tabla": celdas,
        "bloques_con_2_o_mas_filas": {"total": sum(compartidos.values()), "2": compartidos["2"],
                                      "3": compartidos["3"], "4+": compartidos["4+"]},
        # Lo más que el lector podría calzar: lo ya calzado más el texto que el lector sí tiene seguido
        # (literal) en filas que no calzaron, sin bloque o ambiguas.
        "techo": {"filas": en_techo, "de": filas["total"],
                  "fraccion": round(en_techo / filas["total"], 4) if filas["total"] else 0.0,
                  "suma": "confirmadas + revisadas con bloques + ausentes literales + ambiguas literales",
                  "partes": partes},
    }
    _escribir_json(lectura / ARCHIVO, resultado)
    return resultado


def resumen(r: dict) -> list[str]:
    """Líneas para la consola: solo cifras. La clave de la RCA queda solo en el JSON, que es privado."""
    f, sb, c = r["filas"], r["sin_bloque"], r["cortes_interiores"]
    a, h, b = sb["causa_automatica"], sb["causa_humana"], r["bloques_con_2_o_mas_filas"]
    ca, ce, hb = sb["literal_bloques_que_abarca"], r["filas_en_celdas_de_tabla"], r["causa_humana_con_bloques"]
    am = r["ambiguas_por_causa"]
    return [
        f"Medición del lector ({r['conjunto']})"
        + (": solo para medir la lectura" if r["uso"] == alinear.USO_LECTURA else "")
        + (": PRELIMINAR (la lectura no está firmada)" if r["preliminar"] else ""),
        f"filas {f['total']}: en 1 bloque {f['en_1_bloque']}, en varios solo de tabla "
        f"{f['en_varios_bloques_todos_de_tabla']}, en varios con alguno fuera de tabla "
        f"{f['en_varios_bloques_con_alguno_fuera_de_tabla']}, ambiguas {f['ambiguas']}, ausentes {f['ausentes']} "
        f"(más {f['revisadas_sin_bloques']} revisadas sin bloques)",
        f"sin bloque {sb['total']}, causa automática: literal y seguido {a['literal']} "
        f"(abarca 1 bloque {ca['1']}, 2-8 {ca['2-8']}, más de 8 {ca['>8']}), casi literal {a['casi_literal']}, "
        f"dispersas {a['dispersas']}, no está {a['no_esta']}, muy corta {a['muy_corta']}",
        f"ambiguas, causa automática: literal {am['literal']}, casi literal {am['casi_literal']}, "
        f"dispersas {am['dispersas']}, no está {am['no_esta']}, muy corta {am['muy_corta']}",
        f"sin bloque, causa de la persona: paráfrasis {h['parafrasis']}, otro documento {h['otro_documento']}, "
        f"lector {h['lector']}, sin decidir {h['sin_decidir']}; con bloques: paráfrasis {hb['parafrasis']}, "
        f"otro documento {hb['otro_documento']}, lector {hb['lector']}",
        f"cortes interiores: tabla cierra {c['tabla_cierra']}, tabla abierta {c['tabla_abierta']}, "
        f"texto cierra {c['texto_cierra']}, texto abierta {c['texto_abierta']} (posible corte de más del lector)",
        f"filas en varias celdas de tabla: en una misma fila del lector {ce['misma_fila_del_lector']}, "
        f"en 2 filas {ce['2']}, en 3 filas {ce['3']}, en 4 o más {ce['4+']}",
        f"bloques con 2 o más filas de la matriz {b['total']} (2: {b['2']}, 3: {b['3']}, 4+: {b['4+']})",
        f"techo del lector {r['techo']['fraccion']:.1%} ({r['techo']['filas']} de {r['techo']['de']}): "
        f"{r['techo']['suma']}",
    ]
