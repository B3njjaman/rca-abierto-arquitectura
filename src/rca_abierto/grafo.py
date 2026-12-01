"""El flujo de la fase 2 como grafo de LangGraph (decisión 0006).

La lógica de cada paso vive en funciones que no importan LangGraph (`etiquetas.etiquetar`, `etiquetas.revision`);
aquí solo se orquestan. LangGraph es un extra opcional (`pip install -e ".[grafo]"`) y se importa dentro de las
funciones: el resto del paquete funciona sin él.

    preparar -> clasificar_local -> (un nodo `lote` por lote, en paralelo, con Send) -> juntar -> guardar
             -> revisar_persona (pausa con interrupt) -> compuerta_etiquetas -> fin
                                  ^------ si la compuerta trae problemas ------'

El estado guarda solo datos serializables (los dicts de `.a_dict()`). El checkpointer es un SQLite en la
carpeta de la lectura (`grafo.sqlite`): si el proceso se corta, al volver a correr siguen solo los pasos
que no terminaron (los lotes ya consultados no se repiten).
"""
from __future__ import annotations

import dataclasses
import hashlib
import operator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

ARCHIVO_CHECKPOINT = "grafo.sqlite"
PASO_PERSONA = "revisar_persona"
PROVEEDOR = "anthropic"
PERFIL_PUBLICO = "publico"
CONCURRENCIA = 4  # lotes a la vez por defecto: cada uno lanza un `claude -p`


@dataclass
class Funciones:
    """Un campo por paso. Los `*_desde_dict` reconstruyen lo que el estado guarda como dict."""

    cargar_perfil: Callable[[Any], Any]  # nombre ("publico") o carpeta -> Perfil
    preparar: Callable[..., Any]
    perfil_para_modelo: Callable[..., Any]
    clasificar_local: Callable[..., Any]
    consultar_lote: Callable[..., Any]
    juntar: Callable[..., Any]
    guardar: Callable[..., Any]
    compuerta_etiquetas: Callable[[Path], list[str]]
    preparacion_desde_dict: Callable[[dict], Any]
    resultado_desde_dict: Callable[[dict], Any]
    respuesta_desde_dict: Callable[[dict], Any]
    etiquetas_desde_dict: Callable[[dict], Any]


def funciones_reales() -> Funciones:
    """Las funciones de verdad. Se importan aquí dentro: el módulo no depende de ellas hasta que se usan."""
    from . import perfiles
    from .etiquetas import etiquetar, revision
    from .etiquetas.formato import Etiquetas, Respuesta

    return Funciones(
        cargar_perfil=perfiles.cargar,
        preparar=etiquetar.preparar,
        perfil_para_modelo=etiquetar.perfil_para_modelo,
        clasificar_local=etiquetar.clasificar_local,
        consultar_lote=etiquetar.consultar_lote,
        juntar=etiquetar.juntar,
        guardar=etiquetar.guardar,
        compuerta_etiquetas=revision.compuerta,
        preparacion_desde_dict=etiquetar.Preparacion.desde_dict,
        resultado_desde_dict=etiquetar.ResultadoLote.desde_dict,
        respuesta_desde_dict=lambda datos: Respuesta(**datos),
        etiquetas_desde_dict=Etiquetas.desde_dict,
    )


class Estado(TypedDict, total=False):
    # parámetros de la corrida
    carpeta: str
    perfil: str
    modelo: str | None
    muestra: float
    semilla: int
    # lo que va saliendo de cada paso (todo serializable)
    prep: dict
    clasificador: dict
    resultados: Annotated[list, operator.add]  # un dict por lote; los nodos en paralelo se suman
    etiquetas: dict
    ruta_etiquetas: str
    pendientes: int
    problemas: list
    paso: str


PARAMETROS = ("carpeta", "perfil", "modelo", "muestra", "semilla")


def a_dict(objeto: Any) -> dict:
    """El dict serializable de un objeto: su `.a_dict()` o, si es un dataclass, `asdict`."""
    if hasattr(objeto, "a_dict"):
        return objeto.a_dict()
    if dataclasses.is_dataclass(objeto):
        return dataclasses.asdict(objeto)
    raise TypeError(f"{type(objeto).__name__} no se puede guardar en el estado del grafo")


def _perfil_modelo(f: Funciones, estado: Estado, perfil_salida):
    return f.perfil_para_modelo(perfil_salida, PROVEEDOR) if estado.get("modelo") else None


def construir_grafo(f: Funciones, checkpointer):
    """Arma y compila el StateGraph. LangGraph se importa aquí."""
    langgraph_graph, tipos = _importar_langgraph()
    StateGraph, START, END = langgraph_graph
    Send, interrupt = tipos

    def preparar(estado: Estado) -> dict:
        perfil = f.cargar_perfil(estado["perfil"])
        prep = f.preparar(Path(estado["carpeta"]), perfil)  # incluye la compuerta de la lectura
        return {"prep": a_dict(prep), "paso": "preparar"}

    def clasificar_local(estado: Estado) -> dict:
        perfil = f.cargar_perfil(estado["perfil"])
        prep = f.preparacion_desde_dict(estado["prep"])
        respuestas = f.clasificar_local(prep, perfil)
        return {"clasificador": {id_: a_dict(r) for id_, r in respuestas.items()}, "paso": "clasificar_local"}

    def repartir(estado: Estado):
        prep = f.preparacion_desde_dict(estado["prep"])
        if not estado.get("modelo") or not prep.lotes:
            return "juntar"
        return [Send("lote", {"prep": estado["prep"], "numero": lote.numero, "perfil": estado["perfil"],
                              "modelo": estado["modelo"]}) for lote in prep.lotes]

    def lote(entrada: dict) -> dict:
        prep = f.preparacion_desde_dict(entrada["prep"])
        elegido = next(l for l in prep.lotes if l.numero == entrada["numero"])
        perfil = f.cargar_perfil(entrada["perfil"])
        resultado = f.consultar_lote(prep, elegido, f.perfil_para_modelo(perfil, PROVEEDOR), modelo=entrada["modelo"])
        return {"resultados": [a_dict(resultado)]}

    def juntar(estado: Estado) -> dict:
        perfil = f.cargar_perfil(estado["perfil"])
        prep = f.preparacion_desde_dict(estado["prep"])
        resultados = [f.resultado_desde_dict(r) for r in estado.get("resultados", [])]
        clasificador = {id_: f.respuesta_desde_dict(r) for id_, r in estado["clasificador"].items()}
        etiquetas = f.juntar(prep, resultados, clasificador, perfil, _perfil_modelo(f, estado, perfil),
                             modelo=estado.get("modelo"), muestra=estado["muestra"], semilla=estado["semilla"])
        return {"etiquetas": a_dict(etiquetas), "paso": "juntar"}

    def guardar(estado: Estado) -> dict:
        perfil = f.cargar_perfil(estado["perfil"])
        etiquetas = f.etiquetas_desde_dict(estado["etiquetas"])
        ruta = f.guardar(Path(estado["carpeta"]), etiquetas, perfil)
        pendientes = sum(1 for b in estado["etiquetas"].get("bloques", []) if b.get("revisar"))
        return {"ruta_etiquetas": str(ruta), "pendientes": pendientes, "paso": "guardar"}

    def revisar_persona(estado: Estado) -> dict:
        interrupt({"paso": PASO_PERSONA, "pendientes": estado.get("pendientes", 0),
                   "problemas": estado.get("problemas", []), "etiquetas": estado.get("ruta_etiquetas", "")})
        return {"paso": PASO_PERSONA}

    def compuerta_etiquetas(estado: Estado) -> dict:
        return {"problemas": list(f.compuerta_etiquetas(Path(estado["carpeta"]))), "paso": "compuerta_etiquetas"}

    def tras_la_compuerta(estado: Estado) -> str:
        return PASO_PERSONA if estado["problemas"] else END

    g = StateGraph(Estado)
    g.add_node("preparar", preparar)
    g.add_node("clasificar_local", clasificar_local)
    g.add_node("lote", lote)
    g.add_node("juntar", juntar)
    g.add_node("guardar", guardar)
    g.add_node(PASO_PERSONA, revisar_persona)
    g.add_node("compuerta_etiquetas", compuerta_etiquetas)
    g.add_edge(START, "preparar")
    g.add_edge("preparar", "clasificar_local")
    g.add_conditional_edges("clasificar_local", repartir, ["lote", "juntar"])
    g.add_edge("lote", "juntar")
    g.add_edge("juntar", "guardar")
    g.add_edge("guardar", PASO_PERSONA)
    g.add_edge(PASO_PERSONA, "compuerta_etiquetas")
    g.add_conditional_edges("compuerta_etiquetas", tras_la_compuerta, [PASO_PERSONA, END])
    return g.compile(checkpointer=checkpointer)


def _importar_langgraph():
    try:
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import Send, interrupt
    except ImportError:
        raise ValueError("falta el extra del grafo (langgraph): pip install -e \".[grafo]\"") from None
    return (StateGraph, START, END), (Send, interrupt)


def id_de_hilo(carpeta: Path) -> str:
    """El thread_id sale de la ruta absoluta de la carpeta: la misma lectura siempre retoma el mismo hilo."""
    return "rca-" + hashlib.sha256(str(Path(carpeta).resolve()).encode("utf-8")).hexdigest()[:16]


class _Checkpointer:
    """El SqliteSaver de la carpeta (o el que se dé); si lo abrimos nosotros, lo cerramos al salir."""

    def __init__(self, carpeta: Path, dado):
        self.carpeta, self.dado, self.conexion = carpeta, dado, None

    def __enter__(self):
        if self.dado is not None:
            return self.dado
        try:
            import sqlite3

            from langgraph.checkpoint.sqlite import SqliteSaver
        except ImportError:
            raise ValueError("falta el extra del grafo (langgraph-checkpoint-sqlite): "
                             "pip install -e \".[grafo]\"") from None
        self.conexion = sqlite3.connect(str(self.carpeta / ARCHIVO_CHECKPOINT), check_same_thread=False)
        return SqliteSaver(self.conexion)

    def __exit__(self, *_):
        if self.conexion is not None:
            self.conexion.close()


def _pausa(instantanea) -> dict | None:
    for tarea in instantanea.tasks:
        for interrupcion in getattr(tarea, "interrupts", ()):
            return interrupcion.value
    return None


def _resultado(app, config) -> dict:
    instantanea = app.get_state(config)
    pausa = _pausa(instantanea)
    valores = dict(instantanea.values)
    paso = pausa["paso"] if pausa else valores.get("paso", "")  # el nodo en pausa aún no devolvió su "paso"
    return {"terminado": not instantanea.next, "paso": paso, "pausa": pausa,
            "estado": valores}


def _comprobar_carpeta(carpeta: Path) -> None:
    """Antes de abrir el checkpointer: que la carpeta exista y sea de una lectura."""
    if not carpeta.is_dir():
        raise ValueError(f"la carpeta {carpeta} no existe")
    if not (carpeta / "documento.json").is_file():
        raise ValueError(f"{carpeta} no es la carpeta de una lectura: falta documento.json")


def _perfil_para_el_estado(perfil) -> str:
    """«publico» tal cual; una carpeta, resuelta: así retomar desde otro directorio carga el mismo perfil."""
    texto = str(perfil)
    return texto if texto == PERFIL_PUBLICO else str(Path(texto).resolve())


def correr(carpeta: Path, perfil, *, modelo: str | None, muestra: float, semilla: int,
           funciones: Funciones | None = None, checkpointer=None, max_concurrency: int = CONCURRENCIA) -> dict:
    """Arranca el grafo o lo sigue desde donde se cortó. Devuelve el estado, y la pausa si espera a la persona.

    `max_concurrency` limita cuántos lotes se consultan a la vez (cada uno es un `claude -p`).
    """
    if max_concurrency < 1:
        raise ValueError("--paralelo debe ser al menos 1")
    carpeta = Path(carpeta)
    _comprobar_carpeta(carpeta)
    f = funciones or funciones_reales()
    inicial: Estado = {"carpeta": str(carpeta), "perfil": _perfil_para_el_estado(perfil), "modelo": modelo,
                       "muestra": muestra, "semilla": semilla, "resultados": []}
    with _Checkpointer(carpeta, checkpointer) as saver:
        app = construir_grafo(f, saver)
        config = {"configurable": {"thread_id": id_de_hilo(carpeta)}, "max_concurrency": max_concurrency}
        instantanea = app.get_state(config)
        if not instantanea.values:
            app.invoke(inicial, config)
        else:
            distintos = [k for k in PARAMETROS if instantanea.values.get(k) != inicial[k]]
            if distintos:
                raise ValueError(f"esta lectura ya tiene una corrida con otros parámetros ({', '.join(distintos)}); "
                                 f"borra {ARCHIVO_CHECKPOINT} para empezar de nuevo")
            if instantanea.next and _pausa(instantanea) is None:
                app.invoke(None, config)  # se cortó a medias: sigue desde el último punto guardado
        return _resultado(app, config)


def retomar(carpeta: Path, *, funciones: Funciones | None = None, checkpointer=None) -> dict:
    """Sigue tras la revisión de la persona: mira la compuerta y termina, o vuelve a pausar con los problemas."""
    carpeta = Path(carpeta)
    _comprobar_carpeta(carpeta)
    f = funciones or funciones_reales()
    with _Checkpointer(carpeta, checkpointer) as saver:
        app = construir_grafo(f, saver)
        config = {"configurable": {"thread_id": id_de_hilo(carpeta)}}
        if _pausa(app.get_state(config)) is None:
            raise ValueError(f"no hay una revisión pendiente en {carpeta}: corre primero 'grafo correr'")
        from langgraph.types import Command

        app.invoke(Command(resume=True), config)
        return _resultado(app, config)
