"""Interfaz de revisión: un servidor local que sirve la página y guarda lo que la persona decide.

Solo escucha en 127.0.0.1, exige un token al azar en cada petición y comprueba la
cabecera Host, para que ninguna otra página abierta en el navegador pueda
mandarle órdenes (CSRF y DNS rebinding).
"""
from __future__ import annotations

import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import consumo, conversacion, correcciones, posiciones, remisiones, revision
from .etiquetas import formato as formato_etiquetas
from .etiquetas import revision as etiquetas_rev
from .revision import APROBACION, DOCUMENTO, FINAL

MAX_CUERPO = 64 * 1024
_CAMPOS_PROPUESTA = ("compromiso", "tipo", "subtipo", "confianza", "nivel")
_NOMBRE_PAGINA = re.compile(r"[pt]\d{3,}\.png")  # páginas (p001.png) y recortes de timbre (t001.png)
_CSP = "default-src 'self'; img-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'"


def estado(carpeta: Path, a_ciegas: bool = False) -> dict:
    datos = _estado_de_la_lectura(carpeta)
    etiquetas = _estado_de_etiquetas(carpeta, a_ciegas)
    if etiquetas is not None:  # sin etiquetas.json el estado es el de siempre
        datos["etiquetas"] = etiquetas
    return datos


def _estado_de_la_lectura(carpeta: Path) -> dict:
    doc = revision._cargar_documento(carpeta / DOCUMENTO)
    rev = revision.leer_revision(carpeta)
    dudas_por_bloque: dict[str, list[str]] = {}
    for d in doc.dudas:
        dudas_por_bloque.setdefault(d.bloque_a, []).append(d.id)
        dudas_por_bloque.setdefault(d.bloque_b, []).append(d.id)
    casillas = {c.bloque_marca: {"opcion": c.opcion, "opciones": c.opciones} for c in doc.casillas}
    escritos = rev.get("timbres", {})
    descartados = set(rev.get("timbres_descartados", []))
    paginas = []
    for n in range(1, doc.n_paginas + 1):
        propios, siguen = revision.bloques_de_pagina(doc, n)
        paginas.append({
            "n": n,
            "revisada": n in rev["paginas_revisadas"],
            "sin_texto": n in doc.paginas_sin_texto,
            "quitados": [{"id": e.id, "texto": e.texto, "motivo": e.motivo} for e in doc.eliminados if e.pagina == n],
            "timbres": [{"id": t.id, "texto": escritos.get(t.id, ""), "descartado": t.id in descartados,
                         "imagen": f"{t.id}.png"}
                        for t in doc.timbres if t.pagina == n],
            "bloques": [{"id": b.id, "texto": b.texto, "pagina_inicio": b.pagina_inicio, "pagina_fin": b.pagina_fin,
                         "dudas": dudas_por_bloque.get(b.id, []), "casilla": _casilla_de(b, casillas),
                         "uniones": b.uniones, "fila": b.fila, "columna": b.columna, "partes": b.partes}
                        for b in propios],
            "continuaciones": [{"id": b.id, "pagina_inicio": b.pagina_inicio, "partes": revision.partes_en_pagina(b, n)}
                               for b in siguen],
        })
    return {
        "fuente": doc.fuente,
        "sha256_pdf": doc.sha256_pdf,
        "n_paginas": doc.n_paginas,
        "paginas": paginas,
        "dudas": [{"id": d.id, "a": d.bloque_a, "b": d.bloque_b, "motivo": d.motivo, "regla": d.regla,
                   "decision": rev["decisiones"].get(d.id, "")} for d in doc.dudas],
        "correcciones": [c.__dict__ for c in correcciones.listar(carpeta)],
        "tipos": correcciones.TIPOS,
        "causas": correcciones.CAUSAS,
        "consumo": consumo.resumen(carpeta),
        "esquema": revision.esquema_de(carpeta).a_dict(),
        "remisiones": remisiones.de_los_bloques(doc.bloques),
        "compuerta": revision.compuerta(carpeta),
        "aprobada": (carpeta / APROBACION).exists() and not revision.compuerta(carpeta),
        "chat": conversacion.estado(carpeta),
        "tipos_chat": conversacion.TIPOS,
    }


def _casilla_de(bloque, casillas: dict[str, dict]) -> dict | None:
    return next((casillas[parte] for parte in bloque.partes if parte in casillas), None)


def _estado_de_etiquetas(carpeta: Path, a_ciegas: bool) -> dict | None:
    """Lo que necesita el modo Etiquetas del revisor; None si la carpeta no tiene etiquetas.json.

    A ciegas (la persona etiqueta sin ver al modelo) no sale ni la propuesta, ni las respuestas, ni los motivos,
    ni qué bloques mandó la cascada a revisión, ni los conteos de lo que propuso.
    """
    if not (carpeta / formato_etiquetas.ARCHIVO).exists():
        return None
    try:
        etiquetas = etiquetas_rev.cargar(carpeta)
        rev = etiquetas_rev.leer_revision(carpeta)
        perfil = etiquetas_rev.perfil_de(etiquetas)
        alias = _alias_de_bloques(carpeta)
    except (ValueError, OSError) as error:
        return {"error": str(error)}
    decisiones = rev["decisiones"]
    bloques = {}
    for b in etiquetas.bloques:
        item = {"apartado": b.apartado, "ruta": b.ruta, "ruta_incierta": b.ruta_incierta, "titulo": b.titulo,
                "remisiones": b.remisiones, "decision": decisiones.get(b.id)}
        if not a_ciegas:
            p = b.propuesta
            item.update(propuesta={c: getattr(p, c) for c in _CAMPOS_PROPUESTA} if p else None,
                        revisar=b.revisar, motivos=b.motivos)
        bloques[b.id] = item
    conteos = {"bloques": len(bloques), "decididos": sum(1 for b in etiquetas.bloques if b.id in decisiones)}
    if a_ciegas:
        conteos["sin_decision"] = conteos["bloques"] - conteos["decididos"]
        problemas = ["Modo a ciegas: no se firma aquí. Abre el revisor sin --a-ciegas para revisar y firmar."]
    else:
        finales = etiquetas_rev.final(etiquetas, rev)
        conteos.update(
            por_revisar=sum(1 for b in etiquetas.bloques if b.revisar and b.id not in decisiones),
            si=sum(1 for r in finales.values() if r.compromiso == "si"),
            no=sum(1 for r in finales.values() if r.compromiso == "no"),
            duda=sum(1 for r in finales.values() if r.compromiso == "duda"),
            sin_etiqueta=len(bloques) - len(finales))
        problemas = etiquetas_rev.compuerta(carpeta)
    def nombre(clave: str) -> str:  # la etiqueta legible, si el perfil la trae
        return (perfil.descripciones.get(clave) or {}).get("etiqueta") or clave

    return {
        "a_ciegas": a_ciegas,
        "perfil": {"nombre": perfil.nombre, "publico": perfil.publico},
        "vocabulario": {
            "tipos": [{"id": t, "etiqueta": nombre(t)} for t in perfil.tipos],
            "subtipos": [{"id": s, "etiqueta": nombre(s)} for s in perfil.subtipos],
            "combinaciones": [[t, s] for t in perfil.tipos for s in perfil.subtipos if (t, s) in perfil.combinaciones],
        },
        "bloques": bloques,
        "alias": alias,
        "apartados_completos": rev["apartados_completos"],
        "conteos": conteos,
        "compuerta": problemas,
        "aprobada": (carpeta / formato_etiquetas.APROBACION).exists() and not problemas,
    }


def _alias_de_bloques(carpeta: Path) -> dict[str, str]:
    """El revisor muestra documento.json y las etiquetas son del final: un bloque unido por una decisión (unir)
    desaparece como id propio. Esto dice a cuál bloque del final pertenece cada bloque mostrado que cambió de id."""
    ruta = carpeta / revision.FINAL
    if not ruta.exists():
        return {}
    final = revision._cargar_documento(ruta)
    del_final = {parte: b.id for b in final.bloques for parte in b.partes}
    doc = revision._cargar_documento(carpeta / DOCUMENTO)
    return {b.id: del_final[b.partes[0]] for b in doc.bloques
            if b.partes and del_final.get(b.partes[0], b.id) != b.id}


class _Manejador(BaseHTTPRequestHandler):
    carpeta: Path
    token: str
    puerto: int
    cerrojo: threading.Lock
    en_curso: set[str]  # mensajes que Haiku está respondiendo ahora
    llamadas_al_modelo: threading.BoundedSemaphore
    ejecutor = None  # para pruebas; None usa el CLI de claude
    a_ciegas = False  # el modo Etiquetas no entrega la propuesta del modelo

    server_version = "rca-abierto"
    timeout = 30  # un cliente lento no retiene un hilo para siempre

    def log_message(self, *args) -> None:  # silencio: no ensuciar la terminal
        pass

    def _permitido(self) -> bool:
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{self.puerto}", f"localhost:{self.puerto}"):
            return False
        token = parse_qs(urlparse(self.path).query).get("t", [""])[0]
        return secrets.compare_digest(token.encode("utf-8"), self.token.encode("utf-8"))

    def _responder(self, codigo: int, cuerpo: bytes, tipo: str) -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", _CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _json(self, codigo: int, datos: dict) -> None:
        self._responder(codigo, json.dumps(datos, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        try:
            self._get()
        except Exception as error:  # noqa: BLE001 - el servidor debe contestar, no cortar la conexión
            self._json(500, {"error": f"error interno: {type(error).__name__}"})

    def _get(self) -> None:
        if not self._permitido():
            return self._json(403, {"error": "acceso denegado"})
        ruta = urlparse(self.path).path
        if ruta == "/":
            pagina = resources.files("rca_abierto").joinpath("web/revisor.html").read_bytes()
            return self._responder(200, pagina, "text/html; charset=utf-8")
        if ruta == "/api/estado":
            with self.cerrojo:
                return self._json(200, estado(self.carpeta, self.a_ciegas))
        if ruta == "/api/posiciones":  # no cambian durante la revisión: la interfaz las pide una vez
            doc = revision._cargar_documento(self.carpeta / DOCUMENTO)
            return self._json(200, posiciones.leer(self.carpeta, doc.sha256_pdf))
        if ruta == "/api/chat":  # liviano: la interfaz lo consulta mientras espera la respuesta de una ronda
            with self.cerrojo:
                return self._json(200, conversacion.estado(self.carpeta))
        if ruta.startswith("/paginas/") and ruta.endswith(".png"):
            nombre = ruta.removeprefix("/paginas/")
            archivo = self.carpeta / "paginas" / nombre
            if not _NOMBRE_PAGINA.fullmatch(nombre) or not archivo.is_file():
                return self._json(404, {"error": "no existe"})
            return self._responder(200, archivo.read_bytes(), "image/png")
        self._json(404, {"error": "no existe"})

    def do_POST(self) -> None:
        try:
            self._post()
        except Exception as error:  # noqa: BLE001
            self._json(500, {"error": f"error interno: {type(error).__name__}"})

    def _post(self) -> None:
        if not self._permitido():
            return self._json(403, {"error": "acceso denegado"})
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "Content-Length inválido"})
        if largo < 0:
            return self._json(400, {"error": "Content-Length inválido"})
        if largo > MAX_CUERPO:
            return self._json(413, {"error": "petición demasiado grande"})
        try:
            cuerpo = json.loads(self.rfile.read(largo) or b"{}")
            if not isinstance(cuerpo, dict):
                raise ValueError("el cuerpo debe ser un objeto JSON")
            ruta = urlparse(self.path).path
            if ruta == "/api/chat/responder":
                resultado = self._responder_chat(cuerpo)  # toma el cerrojo solo para leer y guardar
            else:
                with self.cerrojo:
                    resultado = self._accion(ruta, cuerpo)
        except _EnCurso as error:
            return self._json(409, {"error": str(error)})
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError, OSError) as error:
            return self._json(400, {"error": str(error)})
        self._json(200, resultado)

    def _accion(self, ruta: str, cuerpo: dict) -> dict:
        carpeta = self.carpeta
        doc = revision._cargar_documento(carpeta / DOCUMENTO)
        if ruta == "/api/decision":
            revision.fijar_decision(carpeta, str(cuerpo["duda"]), str(cuerpo["valor"]))
        elif ruta == "/api/pagina":
            n, revisada = cuerpo["n"], cuerpo["revisada"]
            if type(n) is not int or type(revisada) is not bool:
                raise ValueError("'n' debe ser un entero y 'revisada' verdadero o falso")
            revision.fijar_pagina(carpeta, n, revisada)
        elif ruta == "/api/apartado":
            bloque, valor = cuerpo["bloque"], cuerpo["valor"]
            if not isinstance(bloque, str) or not isinstance(valor, str):
                raise ValueError("'bloque' y 'valor' deben ser texto")
            revision.fijar_apartado(carpeta, bloque, valor)
        elif ruta == "/api/timbre":
            texto, descartar = cuerpo["texto"], cuerpo.get("descartar", False)
            if not isinstance(texto, str) or type(descartar) is not bool:
                raise ValueError("'texto' debe ser texto y 'descartar' verdadero o falso")
            revision.fijar_timbre(carpeta, str(cuerpo["id"]), texto, descartar)
        elif ruta == "/api/correccion":
            correcciones.agregar(carpeta, str(cuerpo["objetivo"]), str(cuerpo["tipo"]), str(cuerpo.get("comentario", "")), doc)
        elif ruta == "/api/correccion/quitar":
            correcciones.quitar(carpeta, str(cuerpo["id"]))
        elif ruta == "/api/diagnosticar":
            kwargs = {"ejecutor": self.ejecutor} if self.ejecutor else {}
            correcciones.diagnosticar(carpeta, str(cuerpo["id"]), doc, **kwargs)
        elif ruta == "/api/aplicar":
            revision.aplicar_revision(carpeta)
        elif ruta == "/api/aprobar":
            revision.aprobar(carpeta, str(cuerpo["revisor"]))
        elif ruta.startswith("/api/etiquetas/"):
            self._etiquetas(ruta, cuerpo)
        elif ruta == "/api/chat":
            pagina, objetivo = cuerpo.get("pagina"), cuerpo.get("objetivo")
            if pagina is not None and type(pagina) is not int:
                raise ValueError("'pagina' debe ser un entero")
            if objetivo is not None and not isinstance(objetivo, str):
                raise ValueError("'objetivo' debe ser texto")
            creado = conversacion.agregar(carpeta, cuerpo["texto"], doc, pagina=pagina, objetivo=objetivo)
            return {**estado(carpeta, self.a_ciegas), "creado": creado.id}
        elif ruta == "/api/chat/ronda":
            if self.en_curso:  # la respuesta que viene en camino debe entrar en esta ronda
                raise _EnCurso("Haiku todavía está respondiendo: envía la ronda cuando termine")
            conversacion.enviar_ronda(carpeta, doc)
        else:
            raise ValueError("acción desconocida")
        return estado(carpeta, self.a_ciegas)

    def _etiquetas(self, ruta: str, cuerpo: dict) -> None:
        carpeta = self.carpeta
        if ruta == "/api/etiquetas/fijar":
            bloque, compromiso = cuerpo["bloque"], cuerpo["compromiso"]
            tipo, subtipo = cuerpo.get("tipo"), cuerpo.get("subtipo")
            if not isinstance(bloque, str) or not isinstance(compromiso, str):
                raise ValueError("'bloque' y 'compromiso' deben ser texto")
            if any(v is not None and not isinstance(v, str) for v in (tipo, subtipo)):
                raise ValueError("'tipo' y 'subtipo' deben ser texto o nulos")
            etiquetas_rev.fijar(carpeta, bloque, compromiso, tipo, subtipo, a_ciegas=self.a_ciegas)
        elif ruta == "/api/etiquetas/aceptar":
            if self.a_ciegas:
                raise ValueError("a ciegas no hay propuesta que aceptar")
            if not isinstance(cuerpo["bloque"], str):
                raise ValueError("'bloque' debe ser texto")
            etiquetas_rev.aceptar(carpeta, cuerpo["bloque"])
        elif ruta == "/api/etiquetas/apartado":
            apartado, completo = cuerpo["apartado"], cuerpo["completo"]
            if not isinstance(apartado, str) or type(completo) is not bool:
                raise ValueError("'apartado' debe ser texto y 'completo' verdadero o falso")
            etiquetas_rev.fijar_apartado_completo(carpeta, apartado, completo)
        elif ruta == "/api/etiquetas/aprobar":
            if self.a_ciegas:
                raise ValueError("a ciegas no se firma: abre el revisor sin --a-ciegas")
            etiquetas_rev.aprobar(carpeta, str(cuerpo["revisor"]))
        else:
            raise ValueError("acción desconocida")

    def _responder_chat(self, cuerpo: dict) -> dict:
        id_mensaje = cuerpo["id"]
        if not isinstance(id_mensaje, str):
            raise ValueError("'id' debe ser texto")
        with self.cerrojo:
            doc = revision._cargar_documento(self.carpeta / DOCUMENTO)  # antes de marcarlo: si falla, nada queda trabado
            if id_mensaje in self.en_curso:  # otra petición ya le preguntó a Haiku: no se paga dos veces
                raise _EnCurso(f"Haiku ya está respondiendo el mensaje {id_mensaje}")
            self.en_curso.add(id_mensaje)
        try:
            kwargs = {"ejecutor": self.ejecutor} if self.ejecutor else {}
            with self.llamadas_al_modelo:  # como máximo dos llamadas a la vez
                conversacion.responder(self.carpeta, id_mensaje, doc, cerrojo=self.cerrojo, **kwargs)
        finally:
            with self.cerrojo:
                self.en_curso.discard(id_mensaje)
        with self.cerrojo:
            return estado(self.carpeta, self.a_ciegas)


class _EnCurso(Exception):
    """La misma acción ya está corriendo en otra petición."""


def crear_servidor(carpeta: Path, puerto: int = 0, ejecutor=None, a_ciegas: bool = False) -> tuple[ThreadingHTTPServer, str]:
    """Devuelve el servidor (sin arrancar) y la URL con el token.

    `a_ciegas` hace que el modo Etiquetas no entregue lo que propuso el modelo: la persona etiqueta sin verlo.
    """
    if a_ciegas and not (carpeta / formato_etiquetas.ARCHIVO).exists():
        raise ValueError(f"--a-ciegas necesita {formato_etiquetas.ARCHIVO} en {carpeta}: corre primero 'etiquetar'")
    token = secrets.token_urlsafe(24)
    # Una subclase por servidor: dos servidores en el mismo proceso no comparten carpeta ni token.
    manejador = type("Manejador", (_Manejador,), {"carpeta": carpeta, "token": token, "cerrojo": threading.Lock(),
                                                  "a_ciegas": a_ciegas,
                                                  "ejecutor": staticmethod(ejecutor) if ejecutor else None, "puerto": 0,
                                                  "en_curso": set(), "llamadas_al_modelo": threading.BoundedSemaphore(2)})
    servidor_http = type("Servidor", (ThreadingHTTPServer,), {"allow_reuse_address": False, "daemon_threads": True})
    servidor = servidor_http(("127.0.0.1", puerto), manejador)
    manejador.puerto = servidor.server_address[1]
    return servidor, f"http://127.0.0.1:{manejador.puerto}/?t={token}"
