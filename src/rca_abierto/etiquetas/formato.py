"""El formato de las etiquetas de la fase 2 y la contabilidad de lo que responde un modelo (decisión 0014).

Cada bloque de una lectura firmada recibe:
- *compromiso*: si, no o duda;
- *atributos* que pone el código: título y remisiones;
- *tipo y subtipo*, solo si es compromiso, en el vocabulario de un perfil.

Un modelo nunca escribe texto (decisión 0002): solo elige etiquetas para ids que el código le dio.
La contabilidad exige los ids exactos, sin repetidos ni sobrantes, valores de la lista cerrada y
combinaciones permitidas. Lo que no cuadra no se acepta: se pregunta de nuevo o pasa a una persona.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from ..perfiles import Perfil

VERSION = 1
ARCHIVO = "etiquetas.json"
REVISION = "revision_etiquetas.json"
APROBACION = "aprobacion_etiquetas.json"

COMPROMISO = ("si", "no", "duda")
CONFIANZA = ("alta", "media", "baja")
NIVELES = ("clasificador", "modelo")

# Por qué un bloque va a la cola de una persona.
MOTIVOS = (
    "duda",  # el modelo respondió duda
    "confianza_baja",  # el modelo eligió con confianza baja, o el clasificador con probabilidad bajo el umbral
    "desacuerdo",  # el clasificador y el modelo eligieron pares distintos en el mismo vocabulario
    "sin_respuesta",  # ningún nivel dio una respuesta válida (sin modelo, o inválida tras los reintentos)
    "muestra",  # sorteado entre lo aceptado sin revisión, para medir cuánto error se cuela
)

_BLOQUE_DE_CODIGO = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


@dataclass
class Respuesta:
    """Lo que respondió un nivel (o lo que se propone) para un bloque."""

    compromiso: str | None  # si, no o duda; None si el nivel no decide compromiso (el clasificador)
    tipo: str | None = None
    subtipo: str | None = None
    confianza: str | float | None = None  # alta/media/baja del modelo, o probabilidad del par del clasificador
    vocabulario: str = ""  # nombre del perfil en cuyo vocabulario están tipo y subtipo
    nivel: str = ""  # quién lo dijo: clasificador, modelo o persona


@dataclass
class EtiquetaBloque:
    id: str
    apartado: str | None  # el apartado más profundo que lo contiene: es el lote que va junto al modelo
    ruta: list[str]  # ids de sus apartados, del más general al más específico
    ruta_incierta: bool  # el bloque tiene un aviso de numeración o estuvo en una duda de apartado
    titulo: bool  # el bloque abre un apartado
    remisiones: list[list[int]]  # [inicio, fin) de cada «Para mayor detalle, ver…» dentro del texto
    respuestas: dict[str, Respuesta] = field(default_factory=dict)  # nivel -> lo que respondió, antes de la persona
    propuesta: Respuesta | None = None  # lo que propone la cascada, en el vocabulario de salida
    revisar: bool = False
    motivos: list[str] = field(default_factory=list)
    intentos: int = 0  # llamadas al modelo que incluyeron este bloque


@dataclass
class Etiquetas:
    fecha: str
    perfil_salida: dict  # Perfil.resumen() del vocabulario en que quedan las etiquetas
    perfil_modelo: dict | None  # el perfil que vio el modelo (puede ser el público aunque la salida sea privada)
    modelo: str | None  # "haiku", o None si no se llamó a ningún modelo
    sha256_documento_final: str
    sha256_aprobacion_lectura: str
    parametros: dict
    bloques: list[EtiquetaBloque]
    version: int = VERSION

    def a_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def desde_dict(cls, datos: dict) -> Etiquetas:
        if datos.get("version") != VERSION:
            raise ValueError(f"versión de {ARCHIVO} desconocida: {datos.get('version')!r}")
        bloques = []
        for b in datos["bloques"]:
            respuestas = {k: Respuesta(**v) for k, v in b.get("respuestas", {}).items()}
            propuesta = Respuesta(**b["propuesta"]) if b.get("propuesta") else None
            bloques.append(EtiquetaBloque(**{**b, "respuestas": respuestas, "propuesta": propuesta}))
        return cls(**{**datos, "bloques": bloques})


class _ClaveRepetida(ValueError):
    pass


def _sin_claves_repetidas(pares: list[tuple[str, object]]) -> dict:
    claves = [k for k, _ in pares]
    if len(claves) != len(set(claves)):
        raise _ClaveRepetida("la respuesta repite una clave dentro de un objeto")
    return dict(pares)


def _decodificar(texto: str, inicio: int):
    try:
        return json.JSONDecoder(object_pairs_hook=_sin_claves_repetidas).raw_decode(texto, inicio)
    except RecursionError:
        raise ValueError("la respuesta trae un JSON demasiado anidado") from None


def extraer_json(texto: str):
    """El único JSON de una respuesta de modelo, aunque venga en un bloque ```json``` o con texto alrededor.

    Si hay más de una respuesta (dos bloques de código, dos listas seguidas) o un objeto repite una clave,
    no se elige ninguna: la respuesta es ambigua y se pregunta de nuevo.
    """
    bloques = [m.group(1) for m in _BLOQUE_DE_CODIGO.finditer(texto)]
    if len(bloques) > 1:
        raise ValueError("la respuesta trae más de un bloque de código: es ambigua")
    candidato = (bloques[0] if bloques else texto).strip()
    hallados = []
    posicion = 0
    while len(hallados) < 2:
        aperturas = [i for i in (candidato.find("{", posicion), candidato.find("[", posicion)) if i >= 0]
        if not aperturas:
            break
        inicio = min(aperturas)
        try:
            valor, fin = _decodificar(candidato, inicio)
        except _ClaveRepetida as error:
            raise ValueError(str(error)) from None
        except json.JSONDecodeError:
            if not hallados:  # el primer corchete no abría JSON (texto alrededor): sigue buscando
                posicion = inicio + 1
                continue
            posicion = inicio + 1
            continue
        hallados.append(valor)
        posicion = fin
    if not hallados:
        raise ValueError("la respuesta no trae JSON legible")
    if len(hallados) > 1:
        raise ValueError("la respuesta trae más de un JSON: es ambigua")
    return hallados[0]


def _corto(valor: object) -> str:
    """Un valor del modelo para un mensaje de problema: entre comillas y cortado (no es texto del documento)."""
    return repr(valor)[:40]


def validar_lote(texto: str, ids: list[str], perfil: Perfil, vocabulario: str | None = None
                 ) -> tuple[dict[str, Respuesta], list[str]]:
    """Contabilidad de una respuesta del modelo para un lote de ids.

    Devuelve las respuestas válidas por id y la lista de problemas. Un id con algún problema no
    aparece entre las válidas (se pregunta de nuevo). Si la respuesta entera es ilegible, ningún id
    es válido. Solo se leen id, compromiso, tipo, subtipo y confianza: cualquier otro campo se ignora,
    así ningún texto del modelo llega a las etiquetas.
    """
    vocabulario = vocabulario or perfil.nombre
    esperados = set(ids)
    try:
        datos = extraer_json(texto)
    except ValueError as error:
        return {}, [str(error)]
    filas = datos.get("etiquetas") if isinstance(datos, dict) else datos
    if not isinstance(filas, list):
        return {}, ["la respuesta no trae una lista 'etiquetas'"]

    problemas: list[str] = []
    vistos: dict[str, int] = {}
    candidatas: dict[str, Respuesta] = {}
    for fila in filas:
        if not isinstance(fila, dict) or not isinstance(fila.get("id"), str):
            problemas.append("una etiqueta no trae id")
            continue
        bid = fila["id"]  # exacto: « p001-b01 » no es p001-b01
        vistos[bid] = vistos.get(bid, 0) + 1
        if bid not in esperados:
            problemas.append(f"{_corto(bid)}: id que no estaba en el lote")
            continue
        respuesta, problema = _validar_fila(fila, perfil, vocabulario)
        if problema:
            problemas.append(f"{bid}: {problema}")
        else:
            candidatas[bid] = respuesta
    repetidos = sorted(b for b, n in vistos.items() if n > 1 and b in esperados)
    for bid in repetidos:
        problemas.append(f"{bid}: id repetido")
        candidatas.pop(bid, None)
    faltan = [b for b in ids if b not in vistos]
    problemas.extend(f"{b}: falta en la respuesta" for b in faltan)
    return candidatas, problemas


def _texto_o_nada(valor) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return "\x00"  # ni texto ni nulo: no es válido
    valor = valor.strip()
    return valor or None


def _validar_fila(fila: dict, perfil: Perfil, vocabulario: str) -> tuple[Respuesta | None, str | None]:
    compromiso = _texto_o_nada(fila.get("compromiso"))
    compromiso = compromiso.lower() if compromiso else compromiso
    if compromiso not in COMPROMISO:
        return None, f"compromiso inválido {_corto(fila.get('compromiso'))}"
    confianza = _texto_o_nada(fila.get("confianza"))
    confianza = confianza.lower() if confianza else confianza
    if confianza not in CONFIANZA:
        return None, f"confianza inválida {_corto(fila.get('confianza'))}"
    tipo, subtipo = _texto_o_nada(fila.get("tipo")), _texto_o_nada(fila.get("subtipo"))
    if compromiso == "no":
        tipo = subtipo = None  # un «no» no lleva clasificación
    elif compromiso == "si" and not perfil.permitido(tipo, subtipo):
        return None, f"combinación no permitida ({_corto(fila.get('tipo'))}, {_corto(fila.get('subtipo'))})"
    elif compromiso == "duda" and (tipo or subtipo) and not perfil.permitido(tipo, subtipo):
        tipo = subtipo = None  # una duda puede traer un par tentativo; si no es válido, se descarta
    return Respuesta(compromiso=compromiso, tipo=tipo, subtipo=subtipo, confianza=confianza,
                     vocabulario=vocabulario, nivel="modelo"), None
