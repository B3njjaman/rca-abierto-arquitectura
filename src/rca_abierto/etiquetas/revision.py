"""Revisión humana de las etiquetas de la fase 2 y la compuerta que cierra el paso a la exportación (decisión 0014).

La persona revisa en el mismo revisor y deja sus decisiones en `revision_etiquetas.json`; la propuesta de la
cascada (`etiquetas.json`) no se toca. Al firmar se anotan las huellas de lo que se firmó, igual que en la
lectura (`revision.py`). Todo se apoya en una lectura firmada: si su compuerta está cerrada, esta también.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .. import perfiles, revision as lectura
from ..perfiles import Perfil
from .formato import APROBACION, ARCHIVO, COMPROMISO, REVISION, Etiquetas, EtiquetaBloque, Respuesta

VERSION = 1
MAX_EN_MENSAJE = 8  # ids que se nombran en un problema; el resto se cuenta


# ---- lectura de los archivos ----

def cargar(carpeta: Path) -> Etiquetas:
    ruta = carpeta / ARCHIVO
    if not ruta.exists():
        raise ValueError(f"falta {ARCHIVO}: corre primero 'etiquetar'")
    try:
        return Etiquetas.desde_dict(lectura._leer_json(ruta))
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"no se pudo leer {ARCHIVO}: estructura inválida ({error!r})") from error


def perfil_de(etiquetas: Etiquetas) -> Perfil:
    """El perfil con que se etiquetó; falla si su vocabulario cambió desde entonces."""
    return perfiles.desde_resumen(etiquetas.perfil_salida)


def _revision_vacia() -> dict:
    return {"version": VERSION, "decisiones": {}, "apartados_completos": [], "bloques_asistidos": [], "notas": ""}


def leer_revision(carpeta: Path) -> dict:
    """Las decisiones de la persona; vacías si todavía no hay archivo. Una estructura rara falla con un mensaje."""
    ruta = carpeta / REVISION
    if not ruta.exists():
        return _revision_vacia()
    datos = lectura._leer_json(ruta)
    if not isinstance(datos, dict):
        raise ValueError(f"{REVISION} no es un objeto JSON")
    datos = {**_revision_vacia(), **datos}
    decisiones, completos = datos["decisiones"], datos["apartados_completos"]
    if not isinstance(decisiones, dict) or not all(isinstance(k, str) and isinstance(v, dict) for k, v in decisiones.items()):
        raise ValueError(f"{REVISION}: 'decisiones' debe ser un objeto de objetos")
    if not isinstance(completos, list) or not all(isinstance(a, str) for a in completos):
        raise ValueError(f"{REVISION}: 'apartados_completos' debe ser una lista de textos")
    asistidos = datos["bloques_asistidos"]
    if not isinstance(asistidos, list) or not all(isinstance(a, str) for a in asistidos):
        raise ValueError(f"{REVISION}: 'bloques_asistidos' debe ser una lista de textos")
    for bid, d in decisiones.items():
        if d.get("compromiso") not in COMPROMISO or not all(isinstance(d.get(c), (str, type(None))) for c in ("tipo", "subtipo")):
            raise ValueError(f"{REVISION}: la decisión de {bid} no tiene la forma esperada")
    return datos


def final(etiquetas: Etiquetas, revision: dict) -> dict[str, Respuesta]:
    """La etiqueta que vale para cada bloque: la decisión de la persona o, si no hay, la propuesta.

    Un bloque sin ninguna de las dos (o con una propuesta que no decide compromiso) no aparece.
    """
    vocabulario = etiquetas.perfil_salida.get("nombre", "")
    resultado: dict[str, Respuesta] = {}
    for b in etiquetas.bloques:
        d = revision["decisiones"].get(b.id)
        if d:
            resultado[b.id] = Respuesta(compromiso=d["compromiso"], tipo=d.get("tipo"), subtipo=d.get("subtipo"),
                                        vocabulario=vocabulario, nivel="persona")
        elif b.propuesta is not None and b.propuesta.compromiso is not None:
            resultado[b.id] = b.propuesta
    return resultado


# ---- lo que hace la persona ----

def fijar(carpeta: Path, bloque: str, compromiso: str, tipo: str | None = None, subtipo: str | None = None,
          a_ciegas: bool = False) -> None:
    """Anota (o borra, con "") la decisión de la persona sobre un bloque. No toca la compuerta.

    `a_ciegas` dice si la persona decidió sin ver la propuesta del modelo: solo esas decisiones sirven como
    referencia para medir (una decisión asistida tiende a aceptar la propuesta).
    """
    etiquetas = cargar(carpeta)
    _bloque(etiquetas, bloque)
    _anotar(carpeta, etiquetas, leer_revision(carpeta), bloque, compromiso, tipo, subtipo, a_ciegas)


def aceptar(carpeta: Path, bloque: str) -> None:
    """La persona acepta la propuesta tal cual: queda como decisión suya, con el mismo control que cualquier otra."""
    etiquetas = cargar(carpeta)
    propuesta = _bloque(etiquetas, bloque).propuesta
    if propuesta is None or propuesta.compromiso is None:
        raise ValueError(f"el bloque {bloque} no tiene una propuesta que aceptar")
    _anotar(carpeta, etiquetas, leer_revision(carpeta), bloque, propuesta.compromiso, propuesta.tipo, propuesta.subtipo,
            a_ciegas=False)


def fijar_apartado_completo(carpeta: Path, apartado: str, completo: bool) -> None:
    """La persona declara que etiquetó todos los bloques de un apartado (sirve para medir «encontrar» con positivos y negativos).

    Solo se marca si cada bloque cuyo apartado o ruta lo incluye ya tiene una decisión suya.
    """
    etiquetas = cargar(carpeta)
    revision = leer_revision(carpeta)
    ids = _bloques_del_apartado(etiquetas, apartado)
    if not ids:
        raise ValueError(f"no existe el apartado {apartado} en {ARCHIVO}")
    completos = set(revision["apartados_completos"])
    if completo:
        faltan = [i for i in ids if i not in revision["decisiones"]]
        if faltan:
            raise ValueError(f"el apartado {apartado} tiene bloques sin decisión: {_lista(faltan)}")
        completos.add(apartado)
    else:
        completos.discard(apartado)
    revision["apartados_completos"] = sorted(completos)
    _guardar(carpeta, etiquetas, revision)


def _anotar(carpeta: Path, etiquetas: Etiquetas, revision: dict, bloque: str, compromiso: str,
            tipo: str | None, subtipo: str | None, a_ciegas: bool = False) -> None:
    if compromiso == "":
        revision["decisiones"].pop(bloque, None)
        # Sin su decisión el bloque ya no está etiquetado: los apartados que lo contienen dejan de estar completos.
        revision["apartados_completos"] = [a for a in revision["apartados_completos"]
                                           if bloque not in _bloques_del_apartado(etiquetas, a)]
    else:
        tipo, subtipo = _texto_o_nada(tipo, "tipo"), _texto_o_nada(subtipo, "subtipo")
        _validar(perfil_de(etiquetas), compromiso, tipo, subtipo)
        # Quien ya decidió un bloque viendo la propuesta no puede volver a decidirlo a ciegas: ya la vio.
        previa = revision["decisiones"].get(bloque)
        if previa is not None and previa.get("a_ciegas") is not True:
            _anotar_asistido(revision, bloque)
        a_ciegas = bool(a_ciegas) and bloque not in revision["bloques_asistidos"]
        if not a_ciegas:
            _anotar_asistido(revision, bloque)
        revision["decisiones"][bloque] = {"compromiso": compromiso, "tipo": tipo, "subtipo": subtipo,
                                          "a_ciegas": a_ciegas, "fecha": _ahora()}
    _guardar(carpeta, etiquetas, revision)


def _anotar_asistido(revision: dict, bloque: str) -> None:
    """El bloque queda marcado para siempre como visto con la propuesta, aunque después se borre su decisión."""
    revision["bloques_asistidos"] = sorted({*revision["bloques_asistidos"], bloque})


def _validar(perfil: Perfil, compromiso: str, tipo: str | None, subtipo: str | None) -> None:
    """Las mismas reglas que valida el código a las respuestas del modelo (formato.validar_lote)."""
    if compromiso not in COMPROMISO:
        raise ValueError(f"compromiso inválido {compromiso!r}: debe ser {', '.join(COMPROMISO)}")
    if compromiso == "no" and (tipo or subtipo):
        raise ValueError("un «no» no lleva tipo ni subtipo")
    if (compromiso == "si" or (compromiso == "duda" and (tipo or subtipo))) and not perfil.permitido(tipo, subtipo):
        raise ValueError(f"combinación no permitida ({tipo!r}, {subtipo!r}) en el vocabulario de «{perfil.nombre}»"
                         + ("" if compromiso == "duda" else ": un «sí» necesita un tipo y un subtipo permitidos"))


def _texto_o_nada(valor, nombre: str) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ValueError(f"'{nombre}' debe ser texto")
    return valor.strip() or None


def _bloque(etiquetas: Etiquetas, bloque: str) -> EtiquetaBloque:
    for b in etiquetas.bloques:
        if b.id == bloque:
            return b
    raise ValueError(f"no existe el bloque {bloque}")


def _bloques_del_apartado(etiquetas: Etiquetas, apartado: str) -> list[str]:
    return [b.id for b in etiquetas.bloques if b.apartado == apartado or apartado in b.ruta]


def _guardar(carpeta: Path, etiquetas: Etiquetas, revision: dict) -> None:
    _proteger_privado(carpeta, etiquetas)
    lectura._escribir_json(carpeta / REVISION, revision)


def _proteger_privado(carpeta: Path, etiquetas: Etiquetas) -> None:
    """Con un perfil privado nada se escribe dentro de un repositorio git (decisiones 0005 y 0016)."""
    if not etiquetas.perfil_salida.get("publico"):
        from ..skill.construir import verificar_salida_fuera_del_repo

        verificar_salida_fuera_del_repo(carpeta)


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _lista(ids: list[str]) -> str:
    resto = len(ids) - MAX_EN_MENSAJE
    return ", ".join(ids[:MAX_EN_MENSAJE]) + (f" y {resto} más" if resto > 0 else "")


# ---- firma y compuerta ----

def aprobar(carpeta: Path, revisor: str) -> dict:
    revisor = revisor.strip()
    if not revisor:
        raise ValueError("falta el nombre del revisor")
    de_la_lectura = lectura.compuerta(carpeta)
    if de_la_lectura:
        raise ValueError("la lectura no está aprobada, así que las etiquetas no se pueden firmar: "
                         + "; ".join(de_la_lectura))
    etiquetas = cargar(carpeta)
    perfil = perfil_de(etiquetas)
    _proteger_privado(carpeta, etiquetas)
    if not (carpeta / REVISION).exists():  # nada que decidir: la firma igual lleva la huella de un archivo
        lectura._escribir_json(carpeta / REVISION, _revision_vacia())
    revision = leer_revision(carpeta)
    problemas = _problemas_de_contenido(carpeta, etiquetas, revision, perfil)
    if problemas:
        raise ValueError("no se pueden firmar las etiquetas: " + "; ".join(problemas))

    finales = final(etiquetas, revision)
    por_la_persona = [b.id for b in etiquetas.bloques if b.id in revision["decisiones"]]
    aprobacion = {
        "version": VERSION,
        "revisor": revisor,
        "fecha": _ahora(),
        "perfil": etiquetas.perfil_salida,
        "sha256_etiquetas": lectura._huella(carpeta / ARCHIVO),
        "sha256_revision_etiquetas": lectura._huella(carpeta / REVISION),
        "sha256_documento_final": lectura._huella(carpeta / lectura.FINAL),
        "bloques": len(etiquetas.bloques),
        "si": sum(1 for r in finales.values() if r.compromiso == "si"),
        "no": sum(1 for r in finales.values() if r.compromiso == "no"),
        "decididos_por_persona": len(por_la_persona),
        "aceptados_sin_revisar": sum(1 for b in etiquetas.bloques if not b.revisar and b.id not in revision["decisiones"]),
        "apartados_completos": revision["apartados_completos"],
        "notas": revision.get("notas", ""),
    }
    lectura._escribir_json(carpeta / APROBACION, aprobacion)
    return aprobacion


def compuerta(carpeta: Path) -> list[str]:
    """Devuelve los problemas que mantienen cerrada la exportación. Lista vacía: está abierta.

    No se fía de lo que dice la aprobación: recalcula la de la lectura, las huellas y todo el contenido.
    Límite conocido, el mismo de la lectura: la aprobación no está firmada criptográficamente, así que
    quien pueda escribir en la carpeta puede falsificarla. Protege contra descuidos y cambios posteriores.
    """
    problemas = [f"lectura: {p}" for p in lectura.compuerta(carpeta)]
    ruta = carpeta / APROBACION
    if not ruta.exists():
        return [f"falta {APROBACION}: ninguna persona aprobó las etiquetas", *problemas]
    try:
        aprobacion = lectura._leer_json(ruta)
        etiquetas = cargar(carpeta)
        revision = leer_revision(carpeta)
        problemas += _problemas_de_firma(carpeta, aprobacion)
        problemas += _problemas_de_contenido(carpeta, etiquetas, revision, perfil_de(etiquetas))
    except (ValueError, OSError) as error:
        problemas.append(str(error))
    except (KeyError, TypeError, AttributeError) as error:
        problemas.append(f"no se pudo leer {APROBACION}: estructura inválida ({error!r})")
    return problemas


def _problemas_de_firma(carpeta: Path, aprobacion: dict) -> list[str]:
    if not isinstance(aprobacion, dict):
        return [f"{APROBACION} no es un objeto JSON"]
    problemas = []
    for clave, archivo in (("sha256_etiquetas", ARCHIVO), ("sha256_revision_etiquetas", REVISION),
                           ("sha256_documento_final", lectura.FINAL)):
        if not (carpeta / archivo).exists():
            problemas.append(f"falta {archivo}")
        elif lectura._huella(carpeta / archivo) != aprobacion.get(clave):
            problemas.append(f"la huella de {archivo} no coincide: cambió después de aprobar las etiquetas")
    if not isinstance(aprobacion.get("revisor"), str) or not aprobacion["revisor"].strip():
        problemas.append("la aprobación de las etiquetas no tiene revisor")
    return problemas


def _problemas_de_contenido(carpeta: Path, etiquetas: Etiquetas, revision: dict, perfil: Perfil) -> list[str]:
    """Lo que debe cumplirse para firmar, mirando los archivos tal como están ahora."""
    problemas: list[str] = []
    if lectura._huella(carpeta / lectura.FINAL) != etiquetas.sha256_documento_final:
        problemas.append(f"la huella de {lectura.FINAL} no coincide con la que se etiquetó: "
                         f"el documento cambió, hay que volver a etiquetar")
    ids_documento = [b.id for b in lectura._cargar_documento(carpeta / lectura.FINAL).bloques]
    ids = [b.id for b in etiquetas.bloques]
    repetidos = sorted({i for i in ids if ids.count(i) > 1})
    if repetidos:
        problemas.append(f"bloques repetidos en {ARCHIVO}: {_lista(repetidos)}")
    faltan, sobran = [i for i in ids_documento if i not in set(ids)], [i for i in ids if i not in set(ids_documento)]
    if faltan:
        problemas.append(f"falta en {ARCHIVO} el bloque de {lectura.FINAL}: {_lista(faltan)}")
    if sobran:
        problemas.append(f"{ARCHIVO} trae bloques que no están en {lectura.FINAL}: {_lista(sobran)}")

    ajenas = [i for i in revision["decisiones"] if i not in set(ids)]
    if ajenas:
        problemas.append(f"hay decisiones para bloques que no existen: {_lista(ajenas)}")
    for bid, d in revision["decisiones"].items():
        try:
            _validar(perfil, d["compromiso"], d.get("tipo"), d.get("subtipo"))
        except ValueError as error:
            problemas.append(f"decisión de {bid}: {error}")

    finales = final(etiquetas, revision)
    sin_etiqueta = [b.id for b in etiquetas.bloques if b.id not in finales]
    sin_decision = [b.id for b in etiquetas.bloques if b.revisar and b.id not in revision["decisiones"]]
    en_duda = [i for i, r in finales.items() if r.compromiso == "duda"]
    if sin_etiqueta:
        problemas.append(f"bloques sin etiqueta (ni propuesta ni decisión): {_lista(sin_etiqueta)}")
    if sin_decision:
        problemas.append(f"bloques por revisar sin decisión: {_lista(sin_decision)}")
    if en_duda:
        problemas.append(f"bloques que terminan en duda: {_lista(en_duda)}")
    for b in etiquetas.bloques:
        r = finales.get(b.id)
        if r is not None and r.compromiso == "si" and b.id not in revision["decisiones"] and not perfil.permitido(r.tipo, r.subtipo):
            problemas.append(f"la propuesta de {b.id} es un «sí» con una combinación no permitida ({r.tipo!r}, {r.subtipo!r})")

    for apartado in revision["apartados_completos"]:
        ids_apartado = _bloques_del_apartado(etiquetas, apartado)
        if not ids_apartado:
            problemas.append(f"el apartado {apartado} figura completo pero no existe")
            continue
        sin = [i for i in ids_apartado if i not in revision["decisiones"]]
        if sin:
            problemas.append(f"el apartado {apartado} figura completo pero tiene bloques sin decisión: {_lista(sin)}")
    return problemas
