"""Etiquetar los bloques de una lectura firmada (hito 4, decisión 0014).

Funciones sueltas y sin LangGraph, para que el grafo de la decisión 0006 las llame tal cual:
preparar -> clasificar_local -> consultar_lote (uno por lote) -> juntar -> guardar.

- Nada corre sobre una lectura sin firmar (0003): preparar y guardar piden `revision.compuerta`.
- El modelo solo elige etiquetas por id; el código nunca guarda texto suyo (0002).
- Lo que contenga etiquetas o predicciones de un perfil privado se escribe fuera de un repo git, y solo
  viaja a un proveedor si el perfil tiene su permiso (0005, 0016).
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import random
import re
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .. import consumo, modelo as modelo_ia, perfiles, remisiones, revision
from ..modelo import Ejecutor, ejecutor_claude_cli
from ..modelos import Bloque, Documento
from ..perfiles import Perfil
from ..skill import modelo as modelo_local
from ..skill.construir import verificar_salida_fuera_del_repo
from ..skill.normalizar import clave_ubicacion, normalizar_texto
from . import formato, prompt
from .formato import EtiquetaBloque, Etiquetas, Respuesta

PROVEEDOR = "anthropic"  # a quien viajan las instrucciones y los ejemplos
MAX_EJEMPLOS_POR_BLOQUE = 3
MAX_EJEMPLOS_POR_LOTE = 15
CARPETA_MODELO = "modelo"


@dataclass
class Lote:
    numero: int
    apartado: str | None  # id del apartado más profundo (a014…); None si el bloque no está en ninguno
    ids: list[str]  # en orden de lectura


@dataclass
class Preparacion:
    carpeta: str
    perfil_salida: dict  # Perfil.resumen()
    bloques: list[EtiquetaBloque]  # sin respuestas
    lotes: list[Lote]
    sha256_documento_final: str
    sha256_aprobacion_lectura: str
    apartados: dict[str, dict] = field(default_factory=dict)  # id -> tipo, marca y titulo, para la ruta del prompt
    parametros: dict = field(default_factory=dict)  # los máximos de lote con que se armó

    def a_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def desde_dict(cls, d: dict) -> Preparacion:
        return cls(**{**d, "bloques": [EtiquetaBloque(**b) for b in d["bloques"]],
                      "lotes": [Lote(**lote) for lote in d["lotes"]]})


@dataclass
class ResultadoLote:
    numero: int
    respuestas: dict[str, Respuesta]  # solo las válidas
    intentos: dict[str, int]  # id -> llamadas que lo incluyeron
    problemas: list[str]  # los de la última llamada, para la bitácora
    llamadas: int
    costo_usd: float
    tokens_entrada: int
    tokens_salida: int

    def a_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def desde_dict(cls, d: dict) -> ResultadoLote:
        return cls(**{**d, "respuestas": {k: Respuesta(**v) for k, v in d["respuestas"].items()}})


# ---- preparar ----

def _proteger(carpeta: Path, perfil_salida: Perfil, rehacer: bool) -> None:
    """Las protecciones de preparar y guardar: firma, nada firmado que rehacer y nada privado dentro de un repo."""
    problemas = revision.compuerta(carpeta)
    if problemas:
        raise ValueError("la lectura no está firmada, así que no se puede etiquetar (decisión 0003): "
                         + "; ".join(problemas))
    if (carpeta / formato.APROBACION).exists():
        raise ValueError(f"{formato.APROBACION} existe: las etiquetas ya están firmadas y no se rehacen")
    if (carpeta / formato.ARCHIVO).exists() and not rehacer:
        raise ValueError(f"ya existe {formato.ARCHIVO}; usa --rehacer para reemplazarlo")
    if not perfil_salida.publico:
        verificar_salida_fuera_del_repo(carpeta)


def preparar(carpeta: Path, perfil_salida: Perfil, *, rehacer: bool = False,
             max_bloques_por_lote: int = 40, max_caracteres_por_lote: int = 12000,
             juntar_apartados: bool = False) -> Preparacion:
    """`juntar_apartados` arma lotes con bloques de varios apartados: menos preguntas, para el modo manual."""
    if max_bloques_por_lote < 1 or max_caracteres_por_lote < 1:
        raise ValueError("los máximos por lote deben ser al menos 1")
    _proteger(carpeta, perfil_salida, rehacer)
    final = revision._cargar_documento(carpeta / revision.FINAL)
    arbol = revision.esquema_de(carpeta)
    abren = {a.bloque for a in arbol.apartados}
    inciertos = {a.bloque for a in arbol.avisos} | {b for d in arbol.dudas for b in d.bloques}
    bloques = []
    apartado_de: dict[str, str | None] = {}
    for b in final.bloques:
        ruta = list(arbol.ruta.get(b.id, []))
        apartado_de[b.id] = ruta[-1] if ruta else None
        bloques.append(EtiquetaBloque(
            id=b.id, apartado=apartado_de[b.id], ruta=ruta, ruta_incierta=b.id in inciertos,
            titulo=b.id in abren, remisiones=[list(t) for t in remisiones.buscar(b.texto)]))
    lotes = armar_lotes(final.bloques, {} if juntar_apartados else apartado_de, max_bloques_por_lote,
                        max_caracteres_por_lote)
    return Preparacion(
        carpeta=str(carpeta), perfil_salida=perfil_salida.resumen(), bloques=bloques, lotes=lotes,
        sha256_documento_final=revision._huella(carpeta / revision.FINAL),
        sha256_aprobacion_lectura=revision._huella(carpeta / revision.APROBACION),
        apartados={a.id: {"tipo": a.tipo, "marca": a.marca, "titulo": a.titulo} for a in arbol.apartados},
        parametros={"max_bloques_por_lote": max_bloques_por_lote, "max_caracteres_por_lote": max_caracteres_por_lote,
                    **({"juntar_apartados": True} if juntar_apartados else {})})


def armar_lotes(bloques: list[Bloque], apartado_de: dict[str, str | None], max_bloques: int,
                max_caracteres: int) -> list[Lote]:
    """Bloques consecutivos del mismo apartado, partidos por tamaño. Cada bloque va en un solo lote.

    Las celdas de una misma fila de tabla forman una unidad que no se separa; una unidad más grande que el
    máximo va sola.
    """
    unidades: list[list[Bloque]] = []
    for b in bloques:
        if unidades and b.fila is not None and unidades[-1][-1].fila == b.fila:
            unidades[-1].append(b)
        else:
            unidades.append([b])
    lotes: list[Lote] = []
    actual: list[Bloque] = []
    letras = 0
    for unidad in unidades:
        apartado = apartado_de.get(unidad[0].id)
        tamano = sum(len(b.texto) for b in unidad)
        cabe = (actual and apartado_de.get(actual[0].id) == apartado
                and len(actual) + len(unidad) <= max_bloques and letras + tamano <= max_caracteres)
        if actual and not cabe:
            lotes.append(Lote(len(lotes) + 1, apartado_de.get(actual[0].id), [b.id for b in actual]))
            actual, letras = [], 0
        actual += unidad
        letras += tamano
    if actual:
        lotes.append(Lote(len(lotes) + 1, apartado_de.get(actual[0].id), [b.id for b in actual]))
    return lotes


def perfil_para_modelo(perfil_salida: Perfil, proveedor: str = PROVEEDOR) -> Perfil:
    """El perfil que puede ver el modelo: el mismo si tiene permiso para ese proveedor; si no, el público."""
    return perfil_salida if perfil_salida.puede_ir_a(proveedor) else perfiles.cargar(perfiles.PUBLICO)


# ---- lo que se lee de la lectura ya preparada ----

def _bloques_finales(prep: Preparacion) -> dict[str, Bloque]:
    """Los bloques del documento final, solo si la lectura sigue firmada y es la misma de la preparación.

    Se comprueba la compuerta completa cada vez (0003): al retomar una corrida, la lectura pudo cambiar
    de una forma que las dos huellas no ven (por ejemplo, revision.json).
    """
    carpeta = Path(prep.carpeta)
    problemas = revision.compuerta(carpeta)
    if problemas:
        raise ValueError("la lectura no está firmada o cambió después de firmarla: " + "; ".join(problemas))
    if (revision._huella(carpeta / revision.FINAL) != prep.sha256_documento_final
            or revision._huella(carpeta / revision.APROBACION) != prep.sha256_aprobacion_lectura):
        raise ValueError("la lectura cambió después de preparar las etiquetas: vuelve a preparar")
    return dict(_bloques_de_la_huella(str(carpeta / revision.FINAL), prep.sha256_documento_final))


@functools.lru_cache(maxsize=4)
def _bloques_de_la_huella(ruta: str, huella: str) -> dict[str, Bloque]:
    """El documento final ya parseado, una vez por proceso y huella. Los bloques no se modifican."""
    final: Documento = revision._cargar_documento(Path(ruta))
    return {b.id: b for b in final.bloques}


def ubicacion_de(ruta: list[str], apartados: dict[str, dict]) -> str:
    """«Considerando 4» o «Resuelvo 3» si la ruta pasa por esa parte y un ordinal bajo ella; si no, ''."""
    dentro = ""
    for id_ in ruta:
        a = apartados.get(id_)
        if not a:
            continue
        if a["tipo"] == "parte":
            marca = normalizar_texto(a["marca"])
            dentro = marca.capitalize() if marca in ("considerando", "resuelvo") else ""
        elif dentro and a["tipo"] == "ordinal":
            m = re.match(r"\d+", a["marca"])
            if m:
                return f"{dentro} {m.group()}"
    return ""


# ---- clasificador local ----

def _carpeta_modelo(perfil: Perfil) -> Path | None:
    if perfil.publico:
        return None
    carpeta = Path(perfil.origen) / CARPETA_MODELO
    return carpeta if carpeta.is_dir() else None


@functools.lru_cache(maxsize=2)
def _cargar_modelo_cacheado(carpeta: str, huella: str):
    """Carga el modelo y comprueba que sea el mismo cuya huella anotó el perfil (y que van a llevar las etiquetas)."""
    if perfiles._huella_modelo(Path(carpeta).parent) != huella:
        raise ValueError("el modelo del perfil cambió desde que se cargó el perfil: vuelve a correr el comando")
    return modelo_local.cargar(Path(carpeta))


def _cargar_modelo(perfil: Perfil, carpeta: Path):
    """Clasificador y buscador, una vez por proceso y por huella de contenido del modelo."""
    return _cargar_modelo_cacheado(str(carpeta), perfil.sha256_modelo)


def clasificar_local(prep: Preparacion, perfil_salida: Perfil) -> dict[str, Respuesta]:
    """El par tipo/subtipo del clasificador local, con su probabilidad. Solo existe en un perfil privado."""
    carpeta_modelo = _carpeta_modelo(perfil_salida)
    if carpeta_modelo is None:
        return {}
    textos = _bloques_finales(prep)
    modelo, _ = _cargar_modelo(perfil_salida, carpeta_modelo)
    ids = [b.id for b in prep.bloques]
    filas = [{"texto": textos[b.id].texto,
              "clave_ubicacion": clave_ubicacion(ubicacion_de(b.ruta, prep.apartados))} for b in prep.bloques]
    salida: dict[str, Respuesta] = {}
    for id_, (tipo, subtipo, prob) in zip(ids, modelo.predecir_par_con_probabilidad(filas)):
        if perfil_salida.permitido(tipo, subtipo):
            salida[id_] = Respuesta(compromiso=None, tipo=tipo, subtipo=subtipo, confianza=prob,
                                    vocabulario=perfil_salida.nombre, nivel="clasificador")
    return salida


# ---- consultar al modelo ----

def _ejemplos(prep: Preparacion, lote: Lote, perfil_modelo: Perfil, textos: dict[str, Bloque]) -> list[dict]:
    """Hasta 3 ejemplos parecidos por bloque (15 por lote) del buscador del perfil. Solo si puede ir al proveedor."""
    carpeta_modelo = _carpeta_modelo(perfil_modelo)
    if carpeta_modelo is None or not perfil_modelo.puede_ir_a(PROVEEDOR):
        return []
    _, buscador = _cargar_modelo(perfil_modelo, carpeta_modelo)
    por_id = {b.id: b for b in prep.bloques}
    candidatos = []
    for id_ in lote.ids:
        ubicacion = ubicacion_de(por_id[id_].ruta, prep.apartados)
        candidatos.append(buscador.parecidos(textos[id_].texto, ubicacion, k=MAX_EJEMPLOS_POR_BLOQUE))
    elegidos: list[dict] = []
    vistos: set[tuple[str, str, str]] = set()
    for rango in range(MAX_EJEMPLOS_POR_BLOQUE):  # primero el más parecido de cada bloque, luego el segundo…
        for parecidos in candidatos:
            if len(elegidos) >= MAX_EJEMPLOS_POR_LOTE:
                return elegidos
            if rango < len(parecidos):
                e = parecidos[rango]
                clave = (e["texto"], e["tipo"], e["subtipo"])
                if clave not in vistos:
                    vistos.add(clave)
                    elegidos.append({"texto": e["texto"], "tipo": e["tipo"], "subtipo": e["subtipo"]})
    return elegidos


def _apartados(prep: Preparacion, bloque: EtiquetaBloque) -> list[dict]:
    return [{"marca": prep.apartados[a]["marca"], "titulo": prep.apartados[a]["titulo"]}
            for a in bloque.ruta if a in prep.apartados]


def consultar_lote(prep: Preparacion, lote: Lote, perfil_modelo: Perfil, *, modelo: str = "haiku",
                   ejecutor: Ejecutor = ejecutor_claude_cli, max_reintentos: int = 2) -> ResultadoLote:
    """Una consulta por lote, con reintentos solo de los ids que faltan o vinieron inválidos."""
    textos = _bloques_finales(prep)
    por_id = {b.id: b for b in prep.bloques}
    primero = por_id[lote.ids[0]]
    apartados = _apartados(prep, primero)
    # Un lote que junta apartados lleva la ruta de cada bloque; uno normal, una sola al comienzo.
    mixto = prep.parametros.get("juntar_apartados", False) and any(por_id[i].ruta != primero.ruta for i in lote.ids)
    incierta = any(por_id[i].ruta_incierta for i in lote.ids)
    ejemplos = _ejemplos(prep, lote, perfil_modelo, textos)
    sistema = prompt.sistema(perfil_modelo)

    respuestas: dict[str, Respuesta] = {}
    intentos: dict[str, int] = {}
    problemas: list[str] = []
    llamadas = entrada = salida = 0
    costo = 0.0
    exitos = 0
    ultimo_error: ValueError | OSError | None = None
    for _ in range(1 + max_reintentos):
        pendientes = [i for i in lote.ids if i not in respuestas]
        if not pendientes:
            break
        notas = [p for p in problemas if not _de_un_id_resuelto(p, lote.ids, set(pendientes))]
        mensaje = prompt.prompt(
            None if mixto else apartados, incierta,
            [prompt.BloquePrompt(id=i, texto=textos[i].texto, titulo=por_id[i].titulo,
                                 remision=bool(por_id[i].remisiones), fila=textos[i].fila,
                                 ruta=prompt.ruta_en_texto(_apartados(prep, por_id[i])) if mixto else None)
             for i in pendientes],
            ejemplos=ejemplos, problemas=notas)
        for i in pendientes:
            intentos[i] = intentos.get(i, 0) + 1
        llamadas += 1
        try:
            r = modelo_ia.consultar(Path(prep.carpeta), "etiquetar", sistema, mensaje, modelo=modelo,
                                    esfuerzo="low", ejecutor=ejecutor)
        except (ValueError, OSError) as error:  # el CLI falló o no respondió: se cuenta el intento y se vuelve a probar
            ultimo_error = error
            problemas = [f"la llamada falló: {error}"]
            continue
        exitos += 1
        costo += r.medicion.costo_usd
        entrada += r.medicion.tokens_entrada
        salida += r.medicion.tokens_salida
        validas, problemas = formato.validar_lote(r.texto, pendientes, perfil_modelo)
        respuestas.update(validas)
    if exitos == 0 and ultimo_error is not None:
        if isinstance(ultimo_error, OSError):
            raise ValueError(f"no se pudo lanzar el modelo: {ultimo_error}") from ultimo_error
        raise ultimo_error  # ninguna llamada respondió: es un fallo del respaldo, no del modelo
    return ResultadoLote(numero=lote.numero, respuestas=respuestas, intentos=intentos,
                         problemas=problemas, llamadas=llamadas,
                         costo_usd=round(costo, 6), tokens_entrada=entrada, tokens_salida=salida)


def _de_un_id_resuelto(problema: str, ids: list[str], pendientes: set[str]) -> bool:
    id_, _, _ = problema.partition(":")
    return id_ in ids and id_ not in pendientes


# ---- juntar ----

def juntar(prep: Preparacion, resultados: list[ResultadoLote], clasificador: dict[str, Respuesta],
           perfil_salida: Perfil, perfil_modelo: Perfil | None, *, modelo: str | None,
           muestra: float = 0.1, semilla: int = 0, umbral_clasificador: float = 0.5,
           max_reintentos: int = 2) -> Etiquetas:
    """La propuesta de cada bloque y la cola de revisión de una persona."""
    if not 0.0 <= muestra <= 1.0:
        raise ValueError("la muestra debe estar entre 0 y 1")
    del_modelo: dict[str, Respuesta] = {}
    intentos: dict[str, int] = {}
    for r in resultados:
        del_modelo.update(r.respuestas)
        intentos.update(r.intentos)

    bloques = []
    for base in prep.bloques:
        b = deepcopy(base)
        b.respuestas, b.motivos = {}, []
        rm, rc = del_modelo.get(b.id), clasificador.get(b.id)
        if rm:
            b.respuestas["modelo"] = rm
        if rc:
            b.respuestas["clasificador"] = rc
        b.intentos = intentos.get(b.id, 0)
        b.propuesta = _proponer(b, rm, rc, perfil_salida, umbral_clasificador)
        b.revisar = bool(b.motivos)
        bloques.append(b)

    libres = sorted(b.id for b in bloques if not b.revisar)
    sorteados = set(random.Random(semilla).sample(libres, round(muestra * len(libres))))
    for b in bloques:
        if b.id in sorteados:
            b.motivos.append("muestra")
            b.revisar = True

    llamadas = sum(r.llamadas for r in resultados)
    return Etiquetas(
        fecha=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        perfil_salida=perfil_salida.resumen(),
        perfil_modelo=perfil_modelo.resumen() if perfil_modelo and modelo else None,
        modelo=modelo, sha256_documento_final=prep.sha256_documento_final,
        sha256_aprobacion_lectura=prep.sha256_aprobacion_lectura,
        parametros={
            "muestra": muestra, "semilla": semilla, "umbral_clasificador": umbral_clasificador,
            "max_bloques_por_lote": prep.parametros.get("max_bloques_por_lote"),
            "max_caracteres_por_lote": prep.parametros.get("max_caracteres_por_lote"),
            **({"juntar_apartados": True} if prep.parametros.get("juntar_apartados") else {}),
            "max_reintentos": max_reintentos, "modelo": modelo,
            "consumo": {
                "lotes": len(prep.lotes), "llamadas": llamadas,
                "reintentos": sum(max(0, r.llamadas - 1) for r in resultados),
                "tokens_entrada": sum(r.tokens_entrada for r in resultados),
                "tokens_salida": sum(r.tokens_salida for r in resultados),
                "costo_usd": round(sum(r.costo_usd for r in resultados), 6),
            },
        },
        bloques=bloques)


def _motivo(b: EtiquetaBloque, motivo: str) -> None:
    """Cada motivo una sola vez por bloque: los conteos cuentan bloques, no avisos."""
    if motivo not in b.motivos:
        b.motivos.append(motivo)


def _proponer(b: EtiquetaBloque, rm: Respuesta | None, rc: Respuesta | None, perfil_salida: Perfil,
              umbral: float) -> Respuesta:
    """Compromiso del modelo; tipo y subtipo del modelo si habla el vocabulario de salida, si no del clasificador."""
    if rm is None:
        compromiso, nivel, confianza = "duda", "codigo", None
        _motivo(b, "sin_respuesta")
    else:
        compromiso, nivel, confianza = rm.compromiso, "modelo", rm.confianza
        if compromiso == "duda":
            _motivo(b, "duda")
        if rm.confianza == "baja":
            _motivo(b, "confianza_baja")
    tipo = subtipo = None
    if compromiso != "no":
        if rm is not None and rm.vocabulario == perfil_salida.nombre:
            tipo, subtipo = rm.tipo, rm.subtipo
            if rc and rm.tipo is not None and (rc.tipo, rc.subtipo) != (rm.tipo, rm.subtipo):
                _motivo(b, "desacuerdo")
        elif rc is not None:
            tipo, subtipo = rc.tipo, rc.subtipo
            if confianza is None:
                confianza = rc.confianza
            if isinstance(rc.confianza, float) and rc.confianza < umbral:
                _motivo(b, "confianza_baja")
        # Un «si» sin clasificación no está completo: ningún nivel dio el par.
        if compromiso == "si" and tipo is None:
            _motivo(b, "sin_respuesta")
    return Respuesta(compromiso=compromiso, tipo=tipo, subtipo=subtipo, confianza=confianza,
                     vocabulario=perfil_salida.nombre, nivel=nivel)


# ---- guardar y todo en secuencia ----

def archivar_revision(carpeta: Path) -> Path | None:
    """Aparta revision_etiquetas.json si trae decisiones de la persona; devuelve la ruta nueva o None.

    Las decisiones van por id de bloque: sobre propuestas nuevas quedarían aplicadas sin que nadie las viera.
    """
    ruta = carpeta / formato.REVISION
    if not ruta.exists():
        return None
    try:
        decisiones = json.loads(ruta.read_text(encoding="utf-8")).get("decisiones")
    except (ValueError, AttributeError):
        decisiones = True  # ilegible: mejor apartarlo que pisarlo
    if not decisiones:
        return None
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    nuevo = carpeta / f"revision_etiquetas.anterior-{sello}.json"
    n = 2
    while nuevo.exists():  # dos corridas en el mismo segundo: no se pisa un archivo apartado
        nuevo = carpeta / f"revision_etiquetas.anterior-{sello}-{n}.json"
        n += 1
    os.replace(ruta, nuevo)
    return nuevo


def guardar(carpeta: Path, etiquetas: Etiquetas, perfil_salida: Perfil, *, rehacer: bool = False,
            al_archivar: Callable[[Path], None] | None = None) -> Path:
    """Escribe etiquetas.json de forma atómica en la carpeta de la lectura.

    Si ya existe uno igual (el proceso murió después de escribirlo y antes de anotarlo), no hace nada.
    Con `rehacer`, la revisión de la persona se aparta antes de escribir (y se avisa con `al_archivar`).
    """
    destino = carpeta / formato.ARCHIVO
    contenido = json.dumps(etiquetas.a_dict(), ensure_ascii=False, indent=2) + "\n"
    igual = not rehacer and destino.exists() and destino.read_text(encoding="utf-8") == contenido
    _proteger(carpeta, perfil_salida, rehacer or igual)
    if (etiquetas.sha256_documento_final != revision._huella(carpeta / revision.FINAL)
            or etiquetas.sha256_aprobacion_lectura != revision._huella(carpeta / revision.APROBACION)):
        raise ValueError("la lectura cambió después de preparar las etiquetas: no se guardan")
    if etiquetas.perfil_salida != perfil_salida.resumen():
        raise ValueError("las etiquetas son de otro perfil que el indicado")
    if igual:
        return destino
    if rehacer:
        apartada = archivar_revision(carpeta)
        if apartada and al_archivar:
            al_archivar(apartada)
    temporal = carpeta / f"{formato.ARCHIVO}.{os.getpid()}.tmp"
    try:
        temporal.write_text(contenido, encoding="utf-8")
        os.replace(temporal, destino)
    finally:
        temporal.unlink(missing_ok=True)
    return destino


# ---- retomar ----

PARCIAL = "etiquetas_parcial.json"


def _clave_parcial(prep: Preparacion, perfil_modelo: Perfil, modelo: str, consulta: dict) -> str:
    """Huella de todo lo que cambia las respuestas: si algo cambió, lo guardado no sirve."""
    datos = [{k: v for k, v in prep.a_dict().items() if k != "carpeta"}, perfil_modelo.resumen(),
             prompt.sistema(perfil_modelo), modelo, consulta]
    return hashlib.sha256(json.dumps(datos, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _leer_parcial(carpeta: Path, clave: str, prep: Preparacion, perfil_modelo: Perfil) -> dict[int, ResultadoLote]:
    """Los lotes de una corrida que se cortó, si son de esta misma consulta y están completos."""
    try:
        datos = json.loads((carpeta / PARCIAL).read_text(encoding="utf-8"))
        if datos["version"] != 1 or datos["clave"] != clave:
            return {}
        guardados = {r.numero: r for r in map(ResultadoLote.desde_dict, datos["lotes"])}
        return {lote.numero: guardados[lote.numero] for lote in prep.lotes
                if lote.numero in guardados and _completo(guardados[lote.numero], lote, perfil_modelo)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}


def _completo(r: ResultadoLote, lote: Lote, perfil_modelo: Perfil) -> bool:
    """Lo guardado pasa por la misma validación que una respuesta nueva."""
    filas = [{"id": i, "compromiso": x.compromiso, "tipo": x.tipo, "subtipo": x.subtipo, "confianza": x.confianza}
             for i, x in r.respuestas.items()]
    validas, problemas = formato.validar_lote(json.dumps({"etiquetas": filas}), lote.ids, perfil_modelo)
    return not problemas and validas == r.respuestas


def _guardar_parcial(carpeta: Path, clave: str, listos: dict[int, ResultadoLote]) -> None:
    temporal = carpeta / f"{PARCIAL}.{os.getpid()}.tmp"
    try:
        temporal.write_text(json.dumps({"version": 1, "clave": clave, "lotes": [r.a_dict() for r in listos.values()]},
                                       ensure_ascii=False), encoding="utf-8")
        os.replace(temporal, carpeta / PARCIAL)
    finally:
        temporal.unlink(missing_ok=True)


_CLAVES_PREPARAR = {"max_bloques_por_lote", "max_caracteres_por_lote", "juntar_apartados"}
_CLAVES_CONSULTAR = {"max_reintentos"}
_CLAVES_JUNTAR = {"umbral_clasificador"}


def etiquetar(carpeta: Path, perfil_salida: Perfil, *, modelo: str | None = "haiku",
              ejecutor: Ejecutor = ejecutor_claude_cli, muestra: float = 0.1, semilla: int = 0,
              rehacer: bool = False, al_archivar: Callable[[Path], None] | None = None, **kw) -> Etiquetas:
    """Todo en secuencia. `modelo=None` corre sin modelo: solo el código y el clasificador local."""
    desconocidas = set(kw) - _CLAVES_PREPARAR - _CLAVES_CONSULTAR - _CLAVES_JUNTAR
    if desconocidas:
        raise TypeError(f"parámetros desconocidos: {', '.join(sorted(desconocidas))}")
    prep = preparar(carpeta, perfil_salida, rehacer=rehacer, **{k: v for k, v in kw.items() if k in _CLAVES_PREPARAR})
    with consumo.medir(carpeta, "etiquetar_clasificador"):
        clasificador = clasificar_local(prep, perfil_salida)
    perfil_modelo = perfil_para_modelo(perfil_salida) if modelo else None
    consulta = {k: v for k, v in kw.items() if k in _CLAVES_CONSULTAR}
    resultados = []
    if modelo:
        clave = _clave_parcial(prep, perfil_modelo, modelo, consulta)
        listos = _leer_parcial(carpeta, clave, prep, perfil_modelo)
        for lote in prep.lotes:
            if lote.numero not in listos:
                listos[lote.numero] = consultar_lote(prep, lote, perfil_modelo, modelo=modelo, ejecutor=ejecutor,
                                                     **consulta)
                # Se guarda lote a lote: si algo se corta, la próxima corrida sigue desde aquí.
                _guardar_parcial(carpeta, clave, listos)
            resultados.append(listos[lote.numero])
    etiquetas = juntar(prep, resultados, clasificador, perfil_salida, perfil_modelo, modelo=modelo,
                       muestra=muestra, semilla=semilla, **consulta,
                       **{k: v for k, v in kw.items() if k in _CLAVES_JUNTAR})
    guardar(carpeta, etiquetas, perfil_salida, rehacer=rehacer, al_archivar=al_archivar)
    (carpeta / PARCIAL).unlink(missing_ok=True)
    return etiquetas
