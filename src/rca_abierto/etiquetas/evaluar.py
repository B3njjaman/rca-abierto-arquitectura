"""Evalúa lo que respondió cada nivel antes de la corrección humana (hito 7 del plan de la fase 2).

Dos preguntas, por separado:
- *Encontrar*: ¿es compromiso? Se mide solo en apartados que una persona dio por completos, porque la planilla
  trae únicamente compromisos y no dice qué bloques no lo son.
- *Clasificar*: tipo, subtipo y par. Contra la persona, y contra la planilla de la organización cuando hay una
  alineación firmada de la lectura.

`evaluacion.json` y todo lo que se imprime son agregados: sin textos ni ids de filas de la planilla.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .. import consumo, perfiles
from .. import revision as revision_lectura
from ..skill import alinear, medir, metricas
from ..skill import literal as transcripcion
from ..skill.construir import _escribir_json, verificar_salida_fuera_del_repo
from ..skill.mapa_vocabulario import cargar_mapa
from ..skill.normalizar import normalizar_texto
from . import formato, sorteo

ARCHIVO = "evaluacion.json"
NIVELES_ENCONTRAR = ("modelo", "propuesta")
NIVELES_CLASIFICAR = ("clasificador", "modelo", "propuesta")
ETIQUETA_CONSUMO = "etiquetar"


def _leer(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _respuesta(bloque: formato.EtiquetaBloque, nivel: str) -> formato.Respuesta | None:
    return bloque.propuesta if nivel == "propuesta" else bloque.respuestas.get(nivel)


def _razon(numerador: int, denominador: int) -> float:
    return round(numerador / denominador, 4) if denominador else 0.0


# ---------------------------------------------------------------- encontrar

def _metricas_encontrar(pares: list[tuple[str, str | None]]) -> dict:
    """`pares` son (decisión humana si|no, respuesta del nivel). «duda» y sin respuesta se informan aparte."""
    tp = sum(1 for r, p in pares if r == "si" and p == "si")
    fp = sum(1 for r, p in pares if r == "no" and p == "si")
    fn = sum(1 for r, p in pares if r == "si" and p == "no")
    tn = sum(1 for r, p in pares if r == "no" and p == "no")
    precision, exhaustividad = _razon(tp, tp + fp), _razon(tp, tp + fn)
    evaluados = tp + fp + fn + tn
    return {
        "bloques": len(pares),
        "evaluados": evaluados,
        "duda": sum(1 for _, p in pares if p == "duda"),
        "duda_sobre_si": sum(1 for r, p in pares if r == "si" and p == "duda"),  # dudó donde la persona dijo sí
        "duda_sobre_no": sum(1 for r, p in pares if r == "no" and p == "duda"),  # y donde dijo no
        "sin_respuesta": sum(1 for _, p in pares if p is None),
        "matriz": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision": precision,
        "exhaustividad": exhaustividad,  # sobre los compromisos a los que el nivel respondió si o no
        # La estricta: un «duda» o una falta de respuesta ante un compromiso real cuenta como no encontrado.
        "exhaustividad_contando_dudas": _razon(tp, sum(1 for r, _ in pares if r == "si")),
        "f1": round(2 * precision * exhaustividad / (precision + exhaustividad), 4)
        if precision + exhaustividad else 0.0,
        "exactitud": _razon(tp + tn, evaluados),
        "exactitud_sobre_todos": _razon(tp + tn, len(pares)),
    }


ETIQUETA_ASISTIDA = "asistida: sesgada hacia la propuesta, no sirve como medición"
SIN_COMPLETOS = "ningún apartado está declarado completo"
SIN_COMPLETOS_A_CIEGAS = "ningún apartado completo tiene todas sus decisiones a ciegas"


def _por_marca(revision: dict) -> tuple[dict, dict]:
    """(decisiones a ciegas, decisiones asistidas). Una decisión sin marca es asistida: no se sabe si vio la propuesta."""
    ciegas, asistidas = {}, {}
    for i, d in revision.get("decisiones", {}).items():
        (ciegas if d.get("a_ciegas") is True else asistidas)[i] = d
    return ciegas, asistidas


def _completos_por_marca(etiquetas: formato.Etiquetas, decisiones: dict, completos: list[str]) -> tuple[list, list]:
    """(apartados completos con todas sus decisiones a ciegas, los demás).

    Un apartado mezclado no sirve como referencia ni siquiera en su parte ciega: la persona eligió qué decidir a
    ciegas, y medir solo esa parte deja los casos fáciles.
    """
    ciegos, mezclados = [], []
    for a in completos:
        ids = [b.id for b in etiquetas.bloques if a in b.ruta]
        # Un bloque sin decisión no es asistido: queda el aviso de siempre en encontrar.
        asistido = any(i in decisiones and decisiones[i].get("a_ciegas") is not True for i in ids)
        (mezclados if asistido else ciegos).append(a)
    return ciegos, mezclados


def _aplicar_sorteo(lectura: Path, etiquetas: formato.Etiquetas, ciegos: list[str], mezclados: list[str],
                    decisiones: dict) -> tuple[list, dict | None, list]:
    """(apartados de referencia, cifras del sorteo o None, avisos). Sin sorteo, los apartados los eligió la persona.

    La cobertura (sorteados completos a ciegas / sorteados) va con la cifra: dejar sin completar un sorteado
    difícil también sesga la referencia.
    """
    sorteado = sorteo.leer(lectura)
    if sorteado is None:
        return ciegos, None, ["los apartados de referencia no se sortearon (rca-abierto sortear): los eligió la "
                              "persona y pueden no representar el documento"]
    sorteo.verificar(sorteado, etiquetas)
    elegidos = list(sorteado["apartados"])
    candidatos = sorteo.candidatos(etiquetas)
    dentro = [a for a in ciegos if a in elegidos]
    fuera = [a for a in ciegos if a not in elegidos and a in candidatos]  # solo apartados del mismo nivel
    ids_sorteados = _ids_en_completos(etiquetas, elegidos)
    anteriores = sum(1 for i, d in decisiones.items()
                     if i in ids_sorteados and d.get("a_ciegas") is True
                     and str(d.get("fecha", "")) < str(sorteado.get("fecha", "")))
    info = {"apartados": len(elegidos), "completos_a_ciegas": len(dentro),
            "cobertura": round(len(dentro) / len(elegidos), 3) if elegidos else 0.0,
            "sorteados_con_asistidas": sum(1 for a in elegidos if a in mezclados),
            "fuera_del_sorteo": len(fuera), "decisiones_anteriores_al_sorteo": anteriores,
            "sorteos": 1 + len(sorteado.get("anteriores", []))}
    avisos = []
    if anteriores:
        avisos.append(f"{anteriores} decisiones a ciegas en apartados sorteados son anteriores al sorteo: "
                      "el sorteo no las eligió")
    if info["sorteados_con_asistidas"]:
        avisos.append(f"{info['sorteados_con_asistidas']} apartados sorteados tienen decisiones asistidas y salen de "
                      f"la referencia (cobertura {info['cobertura']:.0%})")
    if fuera:
        avisos.append(f"{len(fuera)} apartados completos a ciegas quedan fuera del sorteo: no entran a la referencia")
    if len(elegidos) > len(dentro):
        avisos.append(f"faltan {len(elegidos) - len(dentro)} de {len(elegidos)} apartados sorteados por completar "
                      "a ciegas")
    if info["sorteos"] > 1:
        avisos.append(f"se sorteó {info['sorteos']} veces (los sorteos anteriores están en {sorteo.ARCHIVO})")
    return dentro, info, avisos


def _ids_en_completos(etiquetas: formato.Etiquetas, completos: list[str]) -> set[str]:
    return {b.id for b in etiquetas.bloques if any(a in b.ruta for a in completos)}


def _encontrar(etiquetas: formato.Etiquetas, decisiones: dict, completos: list[str],
               clase: str = "a ciegas", sin_completos: str = SIN_COMPLETOS) -> dict:
    """Encontrar sobre las `decisiones` dadas (a ciegas, o las asistidas para informarlas aparte)."""
    if not decisiones:
        return {"disponible": False, "motivo": f"no hay decisiones {clase}"}
    if not completos:
        return {"disponible": False, "motivo": sin_completos}
    avisos, bloques_de = [], {a: [] for a in completos}
    for bloque in etiquetas.bloques:
        for a in completos:
            if a in bloque.ruta:
                bloques_de[a].append(bloque)
    sin_decision = 0
    for a in completos:
        faltan = sum(1 for b in bloques_de[a] if decisiones.get(b.id, {}).get("compromiso") not in ("si", "no", "duda"))
        sin_decision += faltan
        if faltan:
            avisos.append(f"el apartado {a} está declarado completo pero {faltan} de sus {len(bloques_de[a])} "
                          "bloques no tienen decisión")
        if not bloques_de[a]:
            avisos.append(f"el apartado {a} está declarado completo pero no hay bloques suyos en etiquetas.json")
    unicos = {b.id: b for a in completos for b in bloques_de[a]}
    humano_si_no = {i: decisiones[i]["compromiso"] for i in unicos
                    if decisiones.get(i, {}).get("compromiso") in ("si", "no")}
    resultado = {
        "disponible": True,
        "apartados_completos": completos,
        "bloques_en_apartados_completos": len(unicos),
        "bloques_con_decision_si_no": len(humano_si_no),
        "bloques_con_decision_duda": sum(1 for i in unicos if decisiones.get(i, {}).get("compromiso") == "duda"),
        "bloques_sin_decision": sum(1 for i in unicos if i not in humano_si_no
                                    and decisiones.get(i, {}).get("compromiso") != "duda"),
        "avisos": avisos,
        "niveles": {},
    }
    for nivel in NIVELES_ENCONTRAR:
        def pares(ids):
            salida = []
            for i in ids:
                r = _respuesta(unicos[i], nivel)
                salida.append((humano_si_no[i], r.compromiso if r else None))
            return salida

        por_apartado = {a: _metricas_encontrar(pares([b.id for b in bloques_de[a] if b.id in humano_si_no]))
                        for a in completos}
        resultado["niveles"][nivel] = {**_metricas_encontrar(pares(list(humano_si_no))),
                                       "por_apartado": por_apartado}
    return resultado


# ---------------------------------------------------------------- clasificar contra la persona

def _exactitudes(reales: list[tuple[str, str]], predichos: list[tuple[str | None, str | None]]) -> dict:
    n = len(reales)
    con_par = [(r, p) for r, p in zip(reales, predichos) if p[0] is not None and p[1] is not None]
    aciertos = {
        "tipo": sum(1 for r, p in con_par if r[0] == p[0]),
        "subtipo": sum(1 for r, p in con_par if r[1] == p[1]),
        "par": sum(1 for r, p in con_par if r == p),
    }
    return {
        "bloques": n,
        "con_par": len(con_par),
        "sin_par": n - len(con_par),
        **{f"exactitud_{k}": _razon(v, len(con_par)) for k, v in aciertos.items()},
        **{f"exactitud_{k}_sobre_todos": _razon(v, n) for k, v in aciertos.items()},
    }


def _contra_persona(etiquetas: formato.Etiquetas, decisiones: dict, completos: list[str],
                    clase: str = "a ciegas", sin_completos: str = SIN_COMPLETOS) -> dict:
    """Clasificar contra las `decisiones` dadas, solo en bloques de apartados completos (como encontrar).

    La cola de revisión no es una muestra del documento: medir sobre ella sesga la cifra.
    """
    salida_nombre = etiquetas.perfil_salida.get("nombre")
    if not decisiones:
        return {"disponible": False, "motivo": f"no hay decisiones {clase}"}
    if not completos:
        return {"disponible": False, "motivo": sin_completos}
    en_completos = _ids_en_completos(etiquetas, completos)
    humanos = {i: d for i, d in decisiones.items()
               if i in en_completos and d.get("compromiso") == "si" and d.get("tipo") and d.get("subtipo")}
    resultado = {"disponible": bool(humanos), "bloques_si_con_par": len(humanos), "niveles": {}, "omitidos": {}}
    por_id = {b.id: b for b in etiquetas.bloques}
    for nivel in NIVELES_CLASIFICAR:
        reales, predichos, otro_vocabulario, sin_respuesta = [], [], 0, 0
        for i, d in humanos.items():
            bloque = por_id.get(i)
            r = _respuesta(bloque, nivel) if bloque else None
            if r is None:
                sin_respuesta += 1
            elif r.vocabulario != salida_nombre:
                otro_vocabulario += 1
            else:
                reales.append((d["tipo"], d["subtipo"]))
                predichos.append((r.tipo, r.subtipo))
        if reales:
            resultado["niveles"][nivel] = {**_exactitudes(reales, predichos), "sin_respuesta": sin_respuesta,
                                           "otro_vocabulario": otro_vocabulario}
        else:
            resultado["omitidos"][nivel] = ("responde en otro vocabulario" if otro_vocabulario
                                            else "no respondió en los bloques con decisión «si»")
    return resultado


# ---------------------------------------------------------------- clasificar contra la planilla

def _par_predicho(r: formato.Respuesta, privado: str, mapa: dict | None) -> tuple[str, object]:
    """(estado, dato) con que se compara la respuesta de un nivel con el par de la planilla.

    - «directo»: el nivel habló el vocabulario privado; el dato es su (tipo, subtipo).
    - «mapeado»: habló el público y el mapa lo lleva a un conjunto de pares privados; el dato es ese conjunto.
      Acertar es que el par de la planilla esté en el conjunto: una cota superior (un subtipo público admite
      varios pares), que se informa aparte y no entra al F1.
    """
    if r.vocabulario == privado:
        return "directo", (r.tipo, r.subtipo)
    if r.vocabulario == perfiles.PUBLICO and mapa is not None:
        if r.subtipo is None:
            return "directo", (None, None)
        admitidos = mapa.get(r.subtipo)
        if not admitidos:
            return "no_mapeable", None
        return "mapeado", admitidos
    return "otro_vocabulario", None


def _alineacion_medible(lectura: Path, etiquetas: formato.Etiquetas) -> tuple[dict | None, dict | None]:
    """La alineación si sirve para medir la fase 2; si no, el motivo. Se revisa antes de abrir la planilla."""
    ruta = lectura / alinear.ARCHIVO
    if not ruta.is_file():
        return None, {"disponible": False, "motivo": f"no hay {alinear.ARCHIVO}: corre 'alinear' primero"}
    alineacion = alinear.leer_alineacion(lectura, para_medir_lectura=True)
    if alinear.es_solo_lectura(alineacion):  # antes de abrir la planilla: esas filas ya las vio la skill
        return None, {"disponible": False, "motivo": "la alineación es solo para medir la lectura (uso lectura o "
                      "entrenamiento): la skill ya vio esas filas y no sirve para medir la fase 2; vuelve a alinear "
                      "con validacion o prueba"}
    if alineacion["preliminar"]:
        return None, {"disponible": False, "motivo": "la alineación es preliminar (la lectura no estaba firmada): "
                      "no vale para cifras finales; vuelve a alinear con la lectura firmada"}
    if alineacion.get("sha256_documento") != etiquetas.sha256_documento_final:
        raise ValueError("la alineación se hizo sobre otra versión de la lectura: vuelve a alinear "
                         "(el documento con que se etiquetó no es el que se alineó)")
    return alineacion, None


def _contra_planilla(lectura: Path, etiquetas: formato.Etiquetas, skill: Path, mapa: dict | None,
                     confirmo_prueba_final: bool) -> dict:
    alineacion, sin_cifras = _alineacion_medible(lectura, etiquetas)
    if alineacion is None:
        return sin_cifras
    privado = perfiles.cargar(skill).nombre
    cuentas = alineacion["cuentas"]
    usables = [f for f in alineacion["filas"] if f["estado"] in ("confirmada", "revisada") and f["bloques"]]
    filas = alinear.leer_filas(skill, alineacion["conjunto"], uso="evaluar", rca=alineacion["rca"],
                               confirmo_prueba_final=confirmo_prueba_final)
    planilla = {f["id"]: f for f in filas if f["rca"] == alineacion["rca"]}
    por_id = {b.id: b for b in etiquetas.bloques}
    vistos = {normalizar_texto(f["texto"]) for f in medir.leer_conjunto(skill, "entrenamiento")}

    # Una fila usable sin su dato o sin su bloque no se descarta en silencio: se cuenta y se muestra.
    comparables, sin_dato, sin_bloque = [], 0, 0
    for f in usables:
        real_fila, bloque = planilla.get(f["fila"]), por_id.get(f["bloques"][0])
        if real_fila is None:
            sin_dato += 1
        elif bloque is None:
            sin_bloque += 1
        else:
            comparables.append((real_fila, bloque))
    resultado = {
        "disponible": True,
        "conjunto": alineacion["conjunto"],
        "cobertura": {
            "filas": cuentas["filas"],
            "usadas": len(usables),
            "comparables": len(comparables),
            "filas_sin_dato": sin_dato,
            "filas_sin_bloque_en_etiquetas": sin_bloque,
            "ambiguas_sin_revisar": cuentas["por_estado"]["ambigua"],
            "ausentes": cuentas["por_estado"]["ausente"],
            "aviso": ("hay filas ambiguas o ausentes sin revisar: la cifra no cubre toda la RCA"
                      if cuentas["por_estado"]["ambigua"] or cuentas["por_estado"]["ausente"] else ""),
        },
        "niveles": {},
    }
    for nivel in NIVELES_CLASIFICAR:
        directas: list[tuple[tuple[str, str], tuple[str, str], bool]] = []  # (real, predicho, texto ya visto)
        mapeadas = aciertos_mapa = suma_tamanos = 0
        conteo = {"sin_respuesta": 0, "sin_par": 0, "no_mapeables": 0, "otro_vocabulario": 0}
        for real_fila, bloque in comparables:
            real = (real_fila["tipo"], real_fila["subtipo"])
            r = _respuesta(bloque, nivel)
            if r is None:
                conteo["sin_respuesta"] += 1
                continue
            estado, dato = _par_predicho(r, privado, mapa)
            if estado == "no_mapeable":
                conteo["no_mapeables"] += 1
            elif estado == "otro_vocabulario":
                conteo["otro_vocabulario"] += 1
            elif estado == "mapeado":
                mapeadas += 1
                aciertos_mapa += real in dato
                suma_tamanos += len(dato)
            elif dato[0] is None or dato[1] is None:
                conteo["sin_par"] += 1
            else:
                directas.append((real, dato, normalizar_texto(real_fila["texto"]) in vistos))
        # Con el mapa un subtipo público admite varios pares privados: acertar es "estar en el conjunto", una cota
        # superior que no se mezcla con el acierto directo ni con el F1.
        cota = {"filas": mapeadas, "acierto": _razon(aciertos_mapa, mapeadas),
                "tamano_medio_conjunto": round(suma_tamanos / mapeadas, 2) if mapeadas else 0.0,
                "aviso": "cota superior: cuenta como acierto que el par real esté entre los que admite el subtipo público"}
        resultado["niveles"][nivel] = {"filas": len(directas), **conteo, "cota_superior_mapa": cota}
        if directas:
            resultado["niveles"][nivel].update(_cifras_directas(directas, alineacion["rca"]))
    return resultado


def _cifras_directas(directas: list, rca: str) -> dict:
    reales, predichos = [d[0] for d in directas], [d[1] for d in directas]
    rcas = [rca] * len(directas)
    cifras = {
        "tipo": metricas.resumen([r[0] for r in reales], [p[0] for p in predichos], rcas),
        "subtipo": metricas.resumen([r[1] for r in reales], [p[1] for p in predichos], rcas),
        "par": metricas.resumen([f"{r[0]} | {r[1]}" for r in reales],
                                [f"{p[0]} | {p[1]}" for p in predichos], rcas),
    }
    nuevos = [d for d in directas if not d[2]]
    # Las filas cuyo texto ya estaba en entrenamiento inflan la cifra: se informa también sin ellas (como skill medir).
    cifras["sin_textos_de_entrenamiento"] = {
        "filas": len(nuevos),
        "subtipo": {"exactitud": _razon(sum(1 for r, p, _ in nuevos if r[1] == p[1]), len(nuevos))},
        "par": {"exactitud": _razon(sum(1 for r, p, _ in nuevos if r == p), len(nuevos))},
    }
    return cifras


# ---------------------------------------------------------------- costo

# ---------------------------------------------------------------- transcripción literal (0023)

def _techo(filas_alineacion: list[dict]) -> dict:
    """Cuántas filas de la planilla se pueden producir desde esta lectura, según la cobertura que anotó alinear."""
    t = {"filas": len(filas_alineacion), "enteras_en_la_lectura": 0, "enteras_solo_en_otros": 0, "casi": 0,
         "poca": 0, "sin_dato": 0}
    for f in filas_alineacion:
        lit = f.get("literal")
        if not lit:
            t["sin_dato"] += 1
            continue
        principal = transcripcion.nivel(lit[alinear.PRINCIPAL])
        mejor = transcripcion.nivel(lit.get(alinear.UNION, lit[alinear.PRINCIPAL]))
        if principal == "entera":
            t["enteras_en_la_lectura"] += 1
        elif mejor == "entera":
            t["enteras_solo_en_otros"] += 1
        else:
            t[mejor] += 1
    return t


def _literal(lectura: Path, etiquetas: formato.Etiquetas, skill: Path, confirmo_prueba_final: bool, *,
             anotar: bool) -> dict:
    """¿Cada fila producida es un compromiso de la planilla transcrito tal cual? Solo cifras.

    Una fila producida se arma de dos formas: cada bloque «si» solo, o celdas «si» seguidas de una tabla unidas
    como una ficha. Las dos se miden igual (transcripcion.evaluar_unidades) para ver cuánto falta cortar y unir.
    `anotar=False` solo si la apertura de la prueba ya quedó anotada en esta misma corrida.
    """
    alineacion, sin_cifras = _alineacion_medible(lectura, etiquetas)
    if alineacion is None:
        return sin_cifras
    ruta_documento = lectura / alineacion["documento"]
    if alinear._sha256(ruta_documento) != alineacion["sha256_documento"]:
        raise ValueError("la lectura cambió después de alinear; vuelve a correr 'alinear'")
    filas = alinear.leer_filas(skill, alineacion["conjunto"], uso="evaluar", rca=alineacion["rca"],
                               confirmo_prueba_final=confirmo_prueba_final, anotar=anotar)
    de_la_rca = [f for f in filas if f["rca"] == alineacion["rca"]]
    textos = [normalizar_texto(f["texto"]) for f in de_la_rca]
    doc = revision_lectura._cargar_documento(ruta_documento)
    ruta = {b.id: b.ruta for b in etiquetas.bloques}
    # La misma tolerancia a OCR que usó la alineación (0024), para que el techo y las clases se midan igual: se
    # corrigen solo las palabras que ella corrigió con todo el expediente. Como una corrección exige una sola
    # candidata, contra la lectura sale la misma palabra, o ninguna si la buena estaba en otro documento. Una
    # alineación anterior no la trae: se mide estricto. El texto de los bloques se dobla solo para comparar.
    ocr = bool((alineacion.get("tolerancia_ocr") or {}).get("activa"))
    clave = transcripcion.doblar_ocr if ocr else (lambda t: t)
    bloques = [transcripcion.BloqueLiteral(b.id, clave(normalizar_texto(b.texto)), b.fila is not None,
                                     (ruta.get(b.id) or [None])[-1]) for b in doc.bloques]
    texto_doc = transcripcion.Texto.de(" ".join(b.texto for b in bloques))
    corregidas = 0
    if ocr:
        vocabulario = transcripcion.Vocabulario.unir([texto_doc])
        posiciones = {f["fila"]: f.get("ocr") or [] for f in alineacion["filas"]}
        corregidos = []
        for f, t in zip(de_la_rca, textos):
            palabras = t.split()
            nuevas = transcripcion.corregir_ocr(palabras, vocabulario, posiciones.get(f["id"], []))
            corregidas += sum(transcripcion.doblar_ocr(a) != b for a, b in zip(palabras, nuevas))
            corregidos.append(" ".join(nuevas))
        textos = corregidos
    en_documento = [transcripcion.cobertura(t.split(), texto_doc) >= transcripcion.ENTERA for t in textos]
    por_id = {b.id: b for b in etiquetas.bloques}
    niveles = {}
    for nivel in NIVELES_ENCONTRAR:
        producidos, dudas = set(), 0
        for bid, b in por_id.items():
            r = _respuesta(b, nivel)
            if r is not None and r.compromiso == "si":
                producidos.add(bid)
            dudas += r is not None and r.compromiso == "duda"
        armar = {"bloque": transcripcion.unidades_por_bloque, "unidas": transcripcion.unidades_unidas}
        niveles[nivel] = {"bloques_si": len(producidos), "bloques_duda_fuera": dudas}
        for unidad, fn in armar.items():
            niveles[nivel][unidad] = transcripcion.evaluar_unidades(fn(bloques, producidos), textos, en_documento)
    return {
        "disponible": True,
        "conjunto": alineacion["conjunto"],
        "racha": transcripcion.RACHA,
        "entera_desde": transcripcion.ENTERA,
        "otros_documentos": [o["nombre"] for o in alineacion.get("otros") or []],
        "otros_sin_firmar": [o["nombre"] for o in alineacion.get("otros") or [] if o.get("preliminar")],
        "tolerancia_ocr": {"activa": ocr, "palabras_corregidas": corregidas},
        "techo": _techo(alineacion["filas"]),
        "niveles": niveles,
    }


def _lineas_literal(r: dict) -> list[str]:
    if not r["disponible"]:
        return [f"Transcripción literal: sin cifras ({r['motivo']})"]
    t = r["techo"]
    otros = f" ({', '.join(r['otros_documentos'])})" if r["otros_documentos"] else ""
    lineas = [f"Transcripción literal ({r['conjunto']}, rachas de {r['racha']} palabras): de {t['filas']} filas de "
              f"la planilla, enteras en la lectura {t['enteras_en_la_lectura']}, solo en otros documentos"
              f"{otros} {t['enteras_solo_en_otros']}, casi {t['casi']}, poca {t['poca']}"
              + (f", sin dato {t['sin_dato']} (alineación anterior a 0023: vuelve a alinear)" if t["sin_dato"] else "")]
    if r.get("otros_sin_firmar"):
        lineas.append(f"  AVISO: otros documentos sin firmar ({', '.join(r['otros_sin_firmar'])}): el techo es "
                      "preliminar")
    lineas.append(f"  {alinear.linea_ocr(r.get('tolerancia_ocr'), ' contra la lectura')}")
    for nivel, m in r["niveles"].items():
        for unidad in ("bloque", "unidas"):
            u = m[unidad]
            c, f = u["por_clase"], u["filas"]
            lineas.append(
                f"  {nivel} · {unidad}: {u['unidades']} filas producidas · exactas {c['exacta']} "
                f"({u['precision_exacta']:.1%}), les sobra texto {c['sobra_texto']}, les falta texto "
                f"{c['falta_texto']}, trozo {c['trozo']}, fuera de la planilla {c['fuera']} · de "
                f"{f['en_el_documento']} filas en la lectura: recuperadas exactas {f['enteras_exactas']}, "
                f"enteras en una {f['enteras_en_una']}, repartidas "
                f"{f['enteras_repartidas']}, a medias {f['a_medias']}, no recuperadas {f['no_recuperadas']}")
    return lineas


def _costo(lectura: Path, n_bloques: int, parametros: dict | None = None) -> dict:
    """El costo de la corrida que produjo estas etiquetas (`etiquetas.parametros["consumo"]`).

    `consumo.jsonl` acumula todas las corridas de la carpeta: solo se usa como respaldo, con un aviso, cuando las
    etiquetas no anotaron su propio consumo.
    """
    propio = (parametros or {}).get("consumo")
    if isinstance(propio, dict):
        total = {
            "fuente": "etiquetas.json (la corrida que produjo estas etiquetas)",
            "llamadas": propio.get("llamadas", 0),
            "tokens_entrada": propio.get("tokens_entrada", 0),
            "tokens_salida": propio.get("tokens_salida", 0),
            "tokens_cache_escritos": propio.get("tokens_cache_escritos", 0),
            "tokens_cache_leidos": propio.get("tokens_cache_leidos", 0),
            "costo_usd": round(float(propio.get("costo_usd", 0.0)), 6),
            "bloques": n_bloques,
        }
        total["costo_usd_por_bloque"] = round(total["costo_usd"] / n_bloques, 6) if n_bloques else 0.0
        return total
    medidas = [m for m in consumo.leer_mediciones(lectura) if m.etiqueta == ETIQUETA_CONSUMO]
    total = {
        "fuente": "consumo.jsonl (acumula todas las corridas de la carpeta; puede sobrar costo de corridas anteriores)",
        "llamadas": len(medidas),
        "tokens_entrada": sum(m.tokens_entrada for m in medidas),
        "tokens_salida": sum(m.tokens_salida for m in medidas),
        "tokens_cache_escritos": sum(m.tokens_cache_escritos for m in medidas),
        "tokens_cache_leidos": sum(m.tokens_cache_leidos for m in medidas),
        "costo_usd": round(sum(m.costo_usd for m in medidas), 6),
        "bloques": n_bloques,
    }
    total["costo_usd_por_bloque"] = round(total["costo_usd"] / n_bloques, 6) if n_bloques else 0.0
    return total


# ---------------------------------------------------------------- entrada

def evaluar(lectura: Path, *, skill: Path | None = None, mapa: Path | None = None,
            confirmo_prueba_final: bool = False, literal: bool = False) -> dict:
    """Evalúa `etiquetas.json` de una lectura y escribe `evaluacion.json` (solo agregados).

    Con `literal`, además mide si cada fila producida es un compromiso de la planilla transcrito tal cual (0023).
    """
    if literal and skill is None:
        raise ValueError("--literal necesita --skill: se compara con las filas de la planilla")
    if skill is not None:
        verificar_salida_fuera_del_repo(lectura)
    ruta_etiquetas = lectura / formato.ARCHIVO
    if not ruta_etiquetas.is_file():
        raise ValueError(f"no hay {formato.ARCHIVO} en {lectura}: corre primero 'etiquetar'")
    if mapa is not None and skill is None:
        raise ValueError("--mapa necesita --skill: el mapa se valida contra el perfil privado")
    etiquetas = formato.Etiquetas.desde_dict(_leer(ruta_etiquetas))
    ruta_revision = lectura / formato.REVISION
    revision = _leer(ruta_revision) if ruta_revision.is_file() else None
    sin_revision = {"disponible": False, "motivo": f"no hay {formato.REVISION}: ninguna persona decidió todavía"}
    mapa_cargado = cargar_mapa(mapa, perfiles.cargar(skill)) if mapa is not None else None
    resultado = {
        "version": 1,
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bloques": len(etiquetas.bloques),
        "perfil_salida": etiquetas.perfil_salida.get("nombre"),
    }
    if revision:
        # La referencia son solo las decisiones a ciegas: una persona que ve la propuesta tiende a aceptarla.
        ciegas, asistidas = _por_marca(revision)
        todas = revision.get("decisiones", {})
        completos = list(dict.fromkeys(revision.get("apartados_completos", [])))
        # Solo los apartados completos decididos enteros a ciegas son referencia; los mezclados van con las asistidas.
        ciegos, mezclados = _completos_por_marca(etiquetas, todas, completos)
        motivo = SIN_COMPLETOS_A_CIEGAS if completos else SIN_COMPLETOS
        # Si hay sorteo, la referencia son solo los apartados sorteados: la persona no elige qué se mide.
        ciegos, info_sorteo, avisos_sorteo = _aplicar_sorteo(lectura, etiquetas, ciegos, mezclados, todas)
        if info_sorteo is not None and completos:
            motivo = "ningún apartado sorteado está completo y decidido entero a ciegas"
        resultado["encontrar"] = _encontrar(etiquetas, ciegas, ciegos, sin_completos=motivo)
        resultado["clasificar_contra_persona"] = _contra_persona(etiquetas, ciegas, ciegos, sin_completos=motivo)
        if resultado["encontrar"].get("disponible"):
            resultado["encontrar"]["sorteo"] = info_sorteo
            resultado["encontrar"]["avisos"].extend(avisos_sorteo)
        if mezclados and resultado["encontrar"].get("disponible"):
            resultado["encontrar"]["avisos"].append(
                f"{len(mezclados)} apartados completos tienen decisiones asistidas ({', '.join(mezclados[:8])}): "
                "no entran a la referencia a ciegas")
        if asistidas:
            resultado["asistida"] = {
                "etiqueta": ETIQUETA_ASISTIDA,
                "decisiones": len(asistidas),
                "apartados": len(mezclados),
                "encontrar": _encontrar(etiquetas, todas, mezclados, "asistidas"),
                "clasificar_contra_persona": _contra_persona(etiquetas, todas, mezclados, "asistidas"),
            }
    else:
        resultado["encontrar"] = resultado["clasificar_contra_persona"] = sin_revision
    resultado["clasificar_contra_planilla"] = (
        _contra_planilla(lectura, etiquetas, skill, mapa_cargado, confirmo_prueba_final)
        if skill is not None else {"disponible": False, "motivo": "no se indicó --skill"})
    if literal:
        # Si la comparación contra la planilla ya abrió las filas, la apertura de la prueba ya quedó anotada.
        ya_anotada = resultado["clasificar_contra_planilla"].get("disponible") is True
        resultado["literal"] = _literal(lectura, etiquetas, skill, confirmo_prueba_final, anotar=not ya_anotada)
    resultado["costo"] = _costo(lectura, len(etiquetas.bloques), etiquetas.parametros)
    if mapa_cargado is not None:
        resultado["mapa"] = {"subtipos_publicos_mapeados": len(mapa_cargado)}
    _escribir_json(lectura / ARCHIVO, resultado)
    return resultado


def _lineas_encontrar(e: dict, prefijo: str = "") -> list[str]:
    if not e["disponible"]:
        return [f"{prefijo}Encontrar: sin cifras ({e['motivo']})"]
    lineas = [f"{prefijo}Encontrar: {e['bloques_con_decision_si_no']} bloques con decisión si/no en "
              f"{len(e['apartados_completos'])} apartados completos"]
    for nivel, m in e["niveles"].items():
        lineas.append(f"{prefijo}  {nivel}: precisión {m['precision']:.3f}, exhaustividad {m['exhaustividad']:.3f} "
                      f"(contando dudas {m['exhaustividad_contando_dudas']:.3f}), "
                      f"F1 {m['f1']:.3f}, exactitud {m['exactitud']:.3f} (duda {m['duda']}: "
                      f"sobre si {m['duda_sobre_si']}, sobre no {m['duda_sobre_no']}; "
                      f"sin respuesta {m['sin_respuesta']})")
    lineas.extend(f"{prefijo}  AVISO: {a}" for a in e["avisos"])
    return lineas


def _lineas_persona(p: dict, prefijo: str = "") -> list[str]:
    if not p["disponible"]:
        return [f"{prefijo}Clasificar contra la persona: sin cifras ({p['motivo']})"] if "motivo" in p else []
    lineas = [f"{prefijo}Clasificar contra la persona ({p['bloques_si_con_par']} bloques «si»):"]
    for nivel, m in p["niveles"].items():
        lineas.append(f"{prefijo}  {nivel}: tipo {m['exactitud_tipo']:.3f}, subtipo {m['exactitud_subtipo']:.3f}, "
                      f"par {m['exactitud_par']:.3f} (sin par {m['sin_par']})")
    return lineas


def resumen_corto(r: dict) -> str:
    """Pocas líneas de cifras para la consola. Sin nombres de clases ni textos."""
    lineas = [f"{r['bloques']} bloques"]
    lineas += _lineas_encontrar(r["encontrar"])
    lineas += _lineas_persona(r["clasificar_contra_persona"])
    if "asistida" in r:
        a = r["asistida"]
        lineas.append(f"Decisiones asistidas ({a['decisiones']}), {a['etiqueta']}:")
        lineas += _lineas_encontrar(a["encontrar"], "  ")
        lineas += _lineas_persona(a["clasificar_contra_persona"], "  ")
    pl = r["clasificar_contra_planilla"]
    if not pl["disponible"]:
        lineas.append(f"Contra la planilla: sin cifras ({pl['motivo']})")
    else:
        c = pl["cobertura"]
        lineas.append(f"Contra la planilla ({pl['conjunto']}): {c['usadas']} de {c['filas']} filas usadas, "
                      f"{c['comparables']} comparables (ambiguas sin revisar {c['ambiguas_sin_revisar']}, "
                      f"ausentes {c['ausentes']})")
        if c["filas_sin_bloque_en_etiquetas"] or c["filas_sin_dato"]:
            lineas.append(f"  AVISO: filas usadas que no se pudieron comparar: sin bloque en las etiquetas "
                          f"{c['filas_sin_bloque_en_etiquetas']}, sin dato en la planilla {c['filas_sin_dato']}")
        for nivel, m in pl["niveles"].items():
            cota = m["cota_superior_mapa"]
            if m["filas"]:
                n = m["sin_textos_de_entrenamiento"]
                lineas.append(f"  {nivel}: {m['filas']} filas, subtipo exactitud {m['subtipo']['exactitud']:.3f} "
                              f"F1 macro {m['subtipo']['f1_macro']:.3f}, par {m['par']['exactitud']:.3f} "
                              f"(no mapeables {m['no_mapeables']}, sin par {m['sin_par']}); "
                              f"sin textos vistos en entrenamiento: {n['filas']} filas, "
                              f"subtipo {n['subtipo']['exactitud']:.3f}, par {n['par']['exactitud']:.3f}")
            else:
                lineas.append(f"  {nivel}: sin filas comparables directamente (sin respuesta {m['sin_respuesta']}, "
                              f"no mapeables {m['no_mapeables']}, otro vocabulario {m['otro_vocabulario']})")
            if cota["filas"]:
                lineas.append(f"    vía mapa público-privado, COTA SUPERIOR (no entra al F1): {cota['filas']} filas, "
                              f"acierto {cota['acierto']:.3f}, tamaño medio del conjunto {cota['tamano_medio_conjunto']:.2f}")
    if "literal" in r:
        lineas += _lineas_literal(r["literal"])
    k = r["costo"]
    lineas.append(f"Costo: {k['tokens_entrada']} tokens de entrada, {k['tokens_salida']} de salida, "
                  f"{k['costo_usd']} USD ({k['costo_usd_por_bloque']} USD por bloque)")
    return "\n".join(lineas)
