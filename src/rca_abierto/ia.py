"""Respaldos de IA además del CLI de claude: una API tipo OpenAI y un puente manual de copiar y pegar.

Los dos son un `Ejecutor` (ver modelo.py): reciben (sistema, prompt, modelo, esfuerzo) y devuelven un dict con
`result`, `usage`, `total_cost_usd` y `duration_ms`. Solo biblioteca estándar.

La API manda la clave únicamente al host indicado, sin seguir redirecciones, y nunca la deja en un mensaje de
error. El puente manual escucha solo en 127.0.0.1 y aplica el mismo patrón de seguridad que servidor.py.
"""
from __future__ import annotations

import http.client
import itertools
import json
import os
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Mapping
from urllib.parse import parse_qs, urlsplit, urlunsplit

from .modelo import MODELO_POR_DEFECTO, Ejecutor

MAX_RESPUESTA = 8 * 1024 * 1024  # bytes que se aceptan de la API
MAX_CUERPO = 2 * 1024 * 1024  # bytes que acepta el puente manual en un POST
_LOCALES = ("localhost", "127.0.0.1", "::1")
_PISTAS = {
    401: "revisa la clave", 403: "la clave no tiene permiso", 404: "revisa la URL o el nombre del modelo",
    429: "se alcanzó el límite de uso", 500: "falla del servicio", 502: "falla del servicio",
    503: "falla del servicio", 504: "falla del servicio",
}


# --- API tipo OpenAI ---------------------------------------------------------------------------------------------

def _es_local(host: str | None) -> bool:
    return (host or "").lower() in _LOCALES


def _url_final(url: str) -> str:
    """Agrega /chat/completions a la base si falta, conservando la query."""
    p = urlsplit(url)
    ruta = p.path.rstrip("/")
    if not ruta.endswith("/chat/completions"):
        ruta += "/chat/completions"
    return urlunsplit((p.scheme, p.netloc, ruta, p.query, ""))


# Cabeceras que se pueden pedir con RCA_IA_ENCABEZADO (en minúsculas) y su nombre exacto.
_ENCABEZADOS = {"api-key": "api-key", "ocp-apim-subscription-key": "Ocp-Apim-Subscription-Key",
                "authorization": "Authorization", "bearer": "Authorization"}


def _encabezado(pedido: str | None) -> str | None:
    """El nombre de la cabecera pedida, None si no se pidió, o ValueError si no es una conocida."""
    pedido = (pedido or "").strip()
    if not pedido:
        return None
    nombre = _ENCABEZADOS.get(pedido.lower())
    if nombre is None:
        raise ValueError("RCA_IA_ENCABEZADO debe ser api-key, Ocp-Apim-Subscription-Key o Authorization")
    return nombre


def _cabeceras_de_clave(host: str, clave: str, pedido: str | None = None) -> dict[str, str]:
    """Azure OpenAI usa api-key; Azure API Management, Ocp-Apim-Subscription-Key; el resto, Bearer."""
    if not clave:
        return {}
    nombre = _encabezado(pedido)
    if nombre is None:
        host = host.lower()
        nombre = ("api-key" if host.endswith(".azure.com") else
                  "Ocp-Apim-Subscription-Key" if host.endswith(".azure-api.net") else "Authorization")
    return {nombre: f"Bearer {clave}" if nombre == "Authorization" else clave}


def _validar(url: str, clave: str) -> tuple[str, str]:
    """Devuelve (url completa, host) o ValueError. Nada de lo que diga contiene la clave."""
    try:
        p = urlsplit((url or "").strip())
        host = p.hostname
        p.port  # noqa: B018 - valida el puerto
    except ValueError:
        raise ValueError("la URL de la IA no es válida") from None
    if p.scheme not in ("http", "https") or not host:
        raise ValueError("la URL de la IA debe ser una dirección http(s) completa")
    if "@" in p.netloc:
        raise ValueError("la URL de la IA no puede llevar usuario ni clave incrustados; usa RCA_IA_CLAVE")
    local = _es_local(host)
    if p.scheme == "http" and not local:
        raise ValueError("la URL de la IA debe usar https (http solo se permite en localhost)")
    if not clave and not local:
        raise ValueError("falta la clave de la IA (solo puede faltar si la URL es local)")
    if any(ord(c) < 32 or ord(c) > 126 for c in clave):
        raise ValueError("la clave de la IA tiene caracteres no válidos")
    return _url_final((url or "").strip()), host


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    """Una redirección podría llevarse la clave a otro destino: no se sigue, queda como error HTTP."""

    def redirect_request(self, *args, **kwargs):
        return None


def _abridor(local: bool) -> urllib.request.OpenerDirector:
    manejadores: list = [_SinRedireccion(), urllib.request.HTTPSHandler(context=ssl.create_default_context())]
    if local:
        manejadores.append(urllib.request.ProxyHandler({}))  # sin proxy hacia la propia máquina
    return urllib.request.build_opener(*manejadores)  # sin proxy explícito usa el del sistema


def _texto_de(contenido) -> str:
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        return "".join(
            parte["text"] if isinstance(parte, dict) and isinstance(parte.get("text"), str) else
            parte if isinstance(parte, str) else "" for parte in contenido)
    return ""


def ejecutor_api(url: str, clave: str, modelo_api: str, *, limite: float = 180,
                 encabezado: str | None = None) -> Ejecutor:
    """Ejecutor para una API compatible con OpenAI chat completions. Ignora el modelo y el esfuerzo del Ejecutor.

    `encabezado` elige la cabecera de la clave (api-key, Ocp-Apim-Subscription-Key o Authorization); sin él se
    deduce del host.
    """
    destino, host = _validar(url, clave)
    if not (modelo_api or "").strip():
        raise ValueError("falta el nombre del modelo de la IA")
    cabeceras = {"Content-Type": "application/json", "Accept": "application/json",
                 **_cabeceras_de_clave(host, clave, encabezado)}
    abridor = _abridor(_es_local(host))

    def ejecutor(sistema: str, prompt: str, modelo: str, esfuerzo: str) -> dict:
        cuerpo = json.dumps({"model": modelo_api, "messages": [
            {"role": "system", "content": sistema}, {"role": "user", "content": prompt}]}).encode("utf-8")
        peticion = urllib.request.Request(destino, data=cuerpo, headers=cabeceras, method="POST")
        inicio = time.monotonic()
        try:
            with abridor.open(peticion, timeout=limite) as respuesta:
                datos = _leer_con_limite(respuesta, inicio + limite)
        except urllib.error.HTTPError as error:
            error.close()
            if 300 <= error.code < 400:
                raise ValueError(f"la IA respondió con una redirección ({error.code}) y no se sigue: revisa la URL") from None
            pista = _PISTAS.get(error.code) or ("falla del servicio" if error.code >= 500 else "petición rechazada")
            raise ValueError(f"la IA respondió con error HTTP {error.code}: {pista}") from None
        except TimeoutError:
            raise ValueError(f"la IA no respondió en {limite:g} s") from None
        except urllib.error.URLError as error:
            motivo = error.reason
            if isinstance(motivo, TimeoutError):
                raise ValueError(f"la IA no respondió en {limite:g} s") from None
            if isinstance(motivo, ssl.SSLError):
                raise ValueError("falló la verificación TLS o del certificado de la IA") from None
            raise ValueError("no se pudo conectar con la IA: revisa la URL y la red") from None
        except (OSError, ValueError, http.client.HTTPException):  # p. ej. corte a mitad de la respuesta
            raise ValueError("falló la conexión con la IA") from None
        if len(datos) > MAX_RESPUESTA:
            raise ValueError("la respuesta de la IA es demasiado grande")
        try:
            cruda = json.loads(datos.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise ValueError("la IA no devolvió JSON válido: revisa que la URL sea la de chat completions") from None
        try:
            texto = _texto_de(cruda["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            texto = ""
        if not texto.strip():
            raise ValueError("la IA no devolvió contenido")
        uso = cruda.get("usage") if isinstance(cruda, dict) else None
        uso = uso if isinstance(uso, dict) else {}
        return {
            "result": texto,
            "usage": {"input_tokens": _entero(uso.get("prompt_tokens", uso.get("input_tokens"))),
                      "output_tokens": _entero(uso.get("completion_tokens", uso.get("output_tokens")))},
            "total_cost_usd": 0.0,
            "duration_ms": int((time.monotonic() - inicio) * 1000),
        }

    return ejecutor


def _leer_con_limite(respuesta, fin: float) -> bytes:
    """Lee por partes: el límite es para toda la respuesta, no para cada lectura. Se corta apenas pasa el tamaño."""
    datos = bytearray()
    while len(datos) <= MAX_RESPUESTA:
        if time.monotonic() > fin:
            raise TimeoutError
        parte = respuesta.read1(65536)
        if not parte:
            if respuesta.length:  # el servidor prometió más de lo que mandó
                raise http.client.IncompleteRead(bytes(datos), respuesta.length)
            break
        datos += parte
    return bytes(datos)


def _entero(valor) -> int:
    return valor if isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0 else 0


def configuracion_api(entorno: Mapping[str, str] | None = None) -> tuple[str, str, str]:
    """(url, clave, modelo) desde RCA_IA_URL, RCA_IA_CLAVE y RCA_IA_MODELO. La clave puede faltar si la URL es local."""
    env = os.environ if entorno is None else entorno
    url = (env.get("RCA_IA_URL") or "").strip()
    clave = (env.get("RCA_IA_CLAVE") or "").strip()
    modelo = (env.get("RCA_IA_MODELO") or "").strip()
    try:
        local = bool(url) and _es_local(urlsplit(url).hostname)
    except ValueError:
        local = False
    faltan = [n for n, v in (("RCA_IA_URL", url), ("RCA_IA_MODELO", modelo)) if not v]
    if not clave and not local:
        faltan.append("RCA_IA_CLAVE")
    if faltan:
        raise ValueError("faltan variables de entorno para la IA: " + ", ".join(sorted(faltan)))
    return url, clave, modelo


AVISO_CADA_SEGUNDOS = 30
LIMPIEZA_SEGUNDOS = 10  # tras Ctrl+C, lo que se espera a que la llamada en curso limpie lo suyo


def con_avisos(ejecutor: Ejecutor, *, limpieza: float = LIMPIEZA_SEGUNDOS) -> Ejecutor:
    """Anuncia cada pregunta y, si la respuesta tarda, avisa cada tanto que sigue esperando.

    La llamada corre en un hilo aparte y aquí se espera en turnos cortos: en Windows, una lectura de red
    bloqueada no deja pasar Ctrl+C hasta que termina, y la espera puede ser de varios minutos. Tras Ctrl+C se
    esperan hasta `limpieza` segundos a que la llamada limpie lo suyo; con 0 se sale al instante.
    """
    contador = itertools.count(1)

    def envuelto(sistema: str, prompt: str, modelo: str, esfuerzo: str) -> dict:
        numero, inicio = next(contador), time.monotonic()
        print(f"  Pregunta {numero} a la IA…", flush=True)
        resultado: dict = {}
        listo = threading.Event()

        def llamar() -> None:
            try:
                resultado["ok"] = ejecutor(sistema, prompt, modelo, esfuerzo)
            except BaseException as error:  # noqa: BLE001 - se vuelve a lanzar en el hilo que espera
                resultado["error"] = error
            finally:
                listo.set()

        threading.Thread(target=llamar, daemon=True).start()
        siguiente = inicio + AVISO_CADA_SEGUNDOS
        try:
            while not listo.wait(0.2):
                if time.monotonic() >= siguiente:
                    print(f"  …sigue esperando la respuesta ({time.monotonic() - inicio:.0f} s)", flush=True)
                    siguiente += AVISO_CADA_SEGUNDOS
        except KeyboardInterrupt:
            # El CLI de claude también recibe Ctrl+C y termina: se le da un momento para que borre su carpeta
            # temporal (lleva las instrucciones) antes de que el proceso salga y corte el hilo.
            if limpieza > 0:
                listo.wait(limpieza)
            raise
        if "error" in resultado:
            raise resultado["error"]
        return resultado["ok"]

    return envuelto


@contextmanager
def conectar(ia: str, modelo: str = MODELO_POR_DEFECTO, *, entorno: Mapping[str, str] | None = None):
    """(ejecutor, modelo que queda anotado) para «claude», «api» o «manual»; (None, None) para «no»."""
    from .etiquetas import etiquetar as fase_2

    if ia == "manual":  # la página del puente ya muestra en qué va
        with PuenteManual() as puente:
            yield puente.ejecutor, "manual"
    elif ia == "api":
        url, clave, modelo_api = configuracion_api(entorno)
        env = os.environ if entorno is None else entorno
        # Una llamada HTTP no deja archivos que limpiar: Ctrl+C sale al instante aunque la API siga colgada.
        yield con_avisos(ejecutor_api(url, clave, modelo_api, encabezado=env.get("RCA_IA_ENCABEZADO")),
                         limpieza=0), modelo_api
    elif ia == "claude":
        yield con_avisos(fase_2.ejecutor_claude_cli), modelo
    elif ia == "no":
        yield None, None
    else:
        raise ValueError(f"conexión de IA desconocida: {ia}")


# --- puente manual -------------------------------------------------------------------------------------------------

# Microsoft documenta 18.000 caracteres por mensaje en Copilot (en 2024 se reportaron 16.000); el límite cambia
# sin aviso y otros chats aceptan menos.
# Por eso las instrucciones van una sola vez por chat y cada pregunta lleva solo sus bloques.
LIMITE_CHAT = 15000  # caracteres por mensaje que se buscan en el modo chat
LOTE_CHAT = 9000  # caracteres de texto del documento por pregunta en el modo chat
_INTRO_INSTRUCCIONES = ("Instrucciones para todo este chat. Léelas y responde solo «Listo». En los mensajes siguientes "
                        "te enviaré las preguntas: responde cada una siguiendo estas instrucciones.\n\n")
_INTRO_PREGUNTA = "Responde siguiendo las instrucciones que te di al comienzo de este chat.\n\n"

_PAGINA = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Puente manual de IA</title>
<style nonce="__NONCE__">
:root { --fondo:#f6f7f9; --tarjeta:#fff; --texto:#1b1f24; --suave:#57606a; --borde:#c4cad2; --acento:#0b5cad; --sobre:#fff; --aviso:#fff4d6; --avisotxt:#5c4400; }
@media (prefers-color-scheme: dark) {
  :root { --fondo:#12151a; --tarjeta:#1b2027; --texto:#e7ebf0; --suave:#a3adb8; --borde:#3a424d; --acento:#6db3ff; --sobre:#0b1626; --aviso:#3a3015; --avisotxt:#f3dd9a; }
}
* { box-sizing: border-box; }
body { margin:0; background:var(--fondo); color:var(--texto); font:16px/1.5 system-ui, sans-serif; }
main { max-width: 760px; margin: 0 auto; padding: 16px; }
h1 { font-size: 1.3rem; margin: 0 0 8px; }
section { background:var(--tarjeta); border:1px solid var(--borde); border-radius:10px; padding:14px; margin:12px 0; }
ol { padding-left: 1.3rem; margin: 8px 0; }
.aviso { background:var(--aviso); color:var(--avisotxt); border-radius:8px; padding:10px 12px; }
textarea { width:100%; min-height:9rem; font:inherit; color:var(--texto); background:var(--fondo); border:1px solid var(--borde); border-radius:8px; padding:8px; resize:vertical; }
label { display:block; font-weight:600; margin:10px 0 4px; }
button { font:inherit; min-height:44px; padding:8px 16px; border-radius:8px; border:1px solid var(--acento); background:var(--acento); color:var(--sobre); cursor:pointer; }
button.sec { background:transparent; color:var(--acento); }
button:focus-visible, textarea:focus-visible { outline: 3px solid var(--acento); outline-offset: 2px; }
.fila { display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; }
[hidden] { display:none !important; }
#estado { color:var(--suave); min-height:1.5em; }
</style>
</head>
<body>
<main>
<h1>Puente manual de IA</h1>
<p class="aviso">Usa solo una IA autorizada por tu organización y pega solo documentos que tengas permitido compartir con ella.</p>
<section id="espera" aria-live="polite"><p id="textoEspera">Esperando la siguiente pregunta…</p></section>
<section id="panel" hidden>
<h2 id="titulo">Pregunta</h2>
<p id="pasoChat" class="aviso">Abre un chat nuevo en tu IA autorizada. Copia las instrucciones, pégalas, envíalas y espera que responda; después sigue con la pregunta.</p>
<details id="bloqueInstr">
<summary>Instrucciones. ¿Abriste un chat nuevo? Pégalas primero</summary>
<label for="instrucciones">Instrucciones para la IA <span id="largoInstr"></span></label>
<textarea id="instrucciones" readonly></textarea>
<div class="fila"><button type="button" id="copiarInstr" class="sec">Copiar instrucciones</button></div>
</details>
<ol>
<li>Pulsa «Copiar pregunta», pégala en el mismo chat y espera su respuesta.</li>
<li>Copia la respuesta completa, pégala aquí abajo y pulsa «Enviar respuesta».</li>
</ol>
<label for="pregunta">Pregunta para la IA <span id="largoPreg"></span></label>
<textarea id="pregunta" readonly></textarea>
<div class="fila"><button type="button" id="copiar" class="sec">Copiar pregunta</button></div>
<label for="respuesta">Respuesta de la IA</label>
<textarea id="respuesta" autocomplete="off"></textarea>
<div class="fila"><button type="button" id="enviar">Enviar respuesta</button></div>
</section>
<p id="estado" role="status" aria-live="polite"></p>
</main>
<script nonce="__NONCE__">
(function () {
  var token = new URLSearchParams(location.search).get("t") || "";
  var $ = function (id) { return document.getElementById(id); };
  var mostrada = 0, esperando = true, borradores = {};
  function aviso(t) { $("estado").textContent = t; }
  function ver(panel) { $("panel").hidden = !panel; $("espera").hidden = panel; }
  async function sondear() {
    try {
      var r = await fetch("/estado?t=" + encodeURIComponent(token), { cache: "no-store" });
      if (!r.ok) { aviso("No se pudo consultar el estado (" + r.status + ")."); return; }
      var e = await r.json();
      if (e.cerrado) { $("textoEspera").textContent = "La sesión terminó. Ya puedes cerrar esta pestaña."; ver(false); return; }
      if (e.pregunta !== null && e.numero !== mostrada) {
        mostrada = e.numero;
        $("titulo").textContent = "Pregunta " + e.numero;
        limite = e.limite || 0;
        $("pregunta").value = e.pregunta;
        $("instrucciones").value = e.instrucciones || "";
        $("largoPreg").textContent = largo(e.pregunta);
        $("largoInstr").textContent = largo(e.instrucciones || "");
        $("pasoChat").hidden = !e.nuevo_chat;
        $("bloqueInstr").open = !!e.nuevo_chat;
        $("respuesta").value = borradores[e.numero] || "";
        esperando = false; aviso(""); ver(true);
      } else if (e.pregunta === null && !esperando) {
        esperando = true; $("textoEspera").textContent = "Esperando la siguiente pregunta…"; ver(false);
      }
    } catch (x) { aviso("El proceso terminó o se cortó: vuelve a la ventana de comandos."); }
  }
  var limite = 0;
  function largo(t) {
    var n = "(" + t.length.toLocaleString("es-CL") + " caracteres)";
    return limite && t.length > limite ? n + " · más largo de lo que aceptan algunos chats" : n;
  }
  async function copiar(id, listo) {
    var area = $(id);
    try { await navigator.clipboard.writeText(area.value); aviso(listo); }
    catch (x) {
      area.focus(); area.select();
      var ok = false; try { ok = document.execCommand("copy"); } catch (y) {}
      aviso(ok ? listo : "Quedó seleccionado: cópialo con Ctrl+C.");
    }
  }
  $("respuesta").addEventListener("input", function () { borradores[mostrada] = $("respuesta").value; });
  $("copiar").addEventListener("click", function () { copiar("pregunta", "Pregunta copiada."); });
  $("copiarInstr").addEventListener("click", function () { copiar("instrucciones", "Instrucciones copiadas."); });
  $("enviar").addEventListener("click", async function () {
    var texto = $("respuesta").value;
    if (!texto.trim()) { aviso("Pega primero la respuesta de la IA."); $("respuesta").focus(); return; }
    $("enviar").disabled = true;
    var enviada = mostrada;  // si la siguiente pregunta llega antes que esta respuesta, no se oculta
    try {
      var r = await fetch("/respuesta?t=" + encodeURIComponent(token), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ numero: enviada, respuesta: texto }) });
      if (r.ok) {
        delete borradores[enviada];
        if (mostrada === enviada) {
          $("respuesta").value = "";
          esperando = true; $("textoEspera").textContent = "Esperando la siguiente pregunta…"; ver(false);
        }
        aviso("Respuesta enviada.");
      } else if (r.status === 409) { aviso("Esa pregunta ya no está vigente; espera la siguiente."); }
      else if (r.status === 400) { aviso("La respuesta está vacía o es inválida."); }
      else { aviso("No se pudo enviar (" + r.status + "). Tu texto sigue aquí."); }
    } catch (x) { aviso("No se pudo enviar. Tu texto sigue aquí."); }
    $("enviar").disabled = false;
  });
  sondear(); setInterval(sondear, 1000);
})();
</script>
</body>
</html>
"""


def _csp(nonce: str | None) -> str:
    base = "default-src 'none'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    if nonce:
        base += f"; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'"
    return base


class _Manejador(BaseHTTPRequestHandler):
    server_version = "rca-abierto"
    timeout = 30  # un cliente lento no retiene un hilo para siempre

    def log_message(self, *args) -> None:  # silencio: sin logs de peticiones
        pass

    @property
    def _puente(self) -> "PuenteManual":
        return self.server.puente  # type: ignore[attr-defined]

    def _responder(self, codigo: int, cuerpo: bytes, tipo: str, nonce: str | None = None) -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", _csp(nonce))
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _json(self, codigo: int, datos: dict) -> None:
        self._responder(codigo, json.dumps(datos, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _autorizado(self) -> bool:
        puerto = self.server.server_address[1]
        if self.headers.get("Host", "") not in (f"127.0.0.1:{puerto}", f"localhost:{puerto}"):
            return False
        token = parse_qs(urlsplit(self.path).query).get("t", [""])[0]
        return secrets.compare_digest(token.encode("utf-8"), self._puente._token.encode("utf-8"))

    def do_GET(self) -> None:
        if not self._autorizado():
            return self._json(403, {"error": "prohibido"})
        ruta = urlsplit(self.path).path
        if ruta == "/":
            nonce = secrets.token_urlsafe(16)
            self._responder(200, _PAGINA.replace("__NONCE__", nonce).encode("utf-8"), "text/html; charset=utf-8", nonce)
        elif ruta == "/estado":
            self._json(200, self._puente._estado())
        else:
            self._json(404, {"error": "no existe"})

    def do_POST(self) -> None:
        if not self._autorizado():
            return self._json(403, {"error": "prohibido"})
        if urlsplit(self.path).path != "/respuesta":
            return self._json(404, {"error": "no existe"})
        origen = self.headers.get("Origin")
        if origen is not None and origen != f"http://{self.headers.get('Host')}":
            return self._json(403, {"error": "origen no permitido"})
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self._json(415, {"error": "se espera application/json"})
        try:
            largo = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._json(411, {"error": "falta Content-Length"})
        if largo < 0:
            return self._json(400, {"error": "cuerpo inválido"})
        if largo > MAX_CUERPO:
            return self._json(413, {"error": "cuerpo demasiado grande"})
        try:
            datos = json.loads(self.rfile.read(largo).decode("utf-8"))
            numero, texto = datos["numero"], datos["respuesta"]
            if not isinstance(texto, str) or isinstance(numero, bool) or not isinstance(numero, int):
                raise TypeError
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, RecursionError):
            return self._json(400, {"error": "se espera {numero, respuesta}"})
        if not texto.strip():
            return self._json(400, {"error": "la respuesta está vacía"})
        if not self._puente._recibir(numero, texto):
            return self._json(409, {"error": "esa pregunta ya no es la vigente"})
        self._json(200, {"ok": True})


class _Servidor(ThreadingHTTPServer):
    allow_reuse_address = False  # en Windows, otro programa podría tomar el mismo puerto
    daemon_threads = True


class PuenteManual:
    """IA por copiar y pegar: sirve una página local donde la persona pega la respuesta de un chat autorizado."""

    def __init__(self, *, abrir_navegador: bool = True, puerto: int = 0):
        self._abrir, self._puerto = abrir_navegador, puerto
        self._token = secrets.token_urlsafe(24)
        self._cond = threading.Condition()
        self._serie = threading.Lock()  # una pregunta a la vez
        self._numero = 0
        self._pregunta: str | None = None
        self._instrucciones: str | None = None
        self._nuevo_chat = True
        self._ultimo_sistema: str | None = None
        self._respuesta: str | None = None
        self._cerrado = True
        self._anunciado = False
        self._servidor: ThreadingHTTPServer | None = None
        self._hilo: threading.Thread | None = None

    @property
    def url(self) -> str:
        if self._servidor is None:
            raise ValueError("el puente manual no está abierto")
        return f"http://127.0.0.1:{self._servidor.server_address[1]}/?t={self._token}"

    def __enter__(self) -> "PuenteManual":
        servidor = _Servidor(("127.0.0.1", self._puerto), _Manejador)
        servidor.puente = self  # type: ignore[attr-defined]
        self._servidor, self._cerrado = servidor, False
        self._hilo = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._hilo.start()
        return self

    def __exit__(self, *exc) -> None:
        with self._cond:
            self._cerrado = True
            self._cond.notify_all()
        servidor, self._servidor = self._servidor, None
        if servidor is not None:
            servidor.shutdown()
            servidor.server_close()
        if self._hilo is not None:
            self._hilo.join(5)

    def _estado(self) -> dict:
        with self._cond:
            vigente = self._pregunta is not None
            return {"numero": self._numero, "pregunta": self._pregunta, "cerrado": self._cerrado,
                    "instrucciones": self._instrucciones if vigente else None,
                    "nuevo_chat": self._nuevo_chat if vigente else False, "limite": LIMITE_CHAT}

    def _recibir(self, numero: int, texto: str) -> bool:
        with self._cond:
            if self._pregunta is None or numero != self._numero:
                return False
            self._respuesta, self._pregunta = texto, None
            self._cond.notify_all()
            return True

    def ejecutor(self, sistema: str, prompt: str, modelo: str, esfuerzo: str) -> dict:
        """Publica la pregunta completa y espera la respuesta pegada. Se interrumpe con Ctrl+C."""
        if self._cerrado:
            raise ValueError("el puente manual no está abierto")
        while not self._serie.acquire(timeout=0.2):  # turnos cortos para poder interrumpir con Ctrl+C
            if self._cerrado:
                raise ValueError("el puente manual se cerró antes de recibir la respuesta")
        try:
            inicio = time.monotonic()
            with self._cond:
                if self._cerrado:
                    raise ValueError("el puente manual se cerró antes de recibir la respuesta")
                self._numero += 1
                # Las instrucciones se pegan una vez por chat; si cambian (otra fase), hace falta un chat nuevo.
                self._nuevo_chat = sistema != self._ultimo_sistema
                self._ultimo_sistema = sistema
                self._instrucciones = _INTRO_INSTRUCCIONES + sistema
                self._respuesta, self._pregunta = None, _INTRO_PREGUNTA + prompt
            if not self._anunciado:
                self._anunciado = True
                print(f"Puente manual: abre {self.url} en tu navegador y sigue los pasos de la página.", flush=True)
                if self._abrir:
                    webbrowser.open(self.url)
            with self._cond:
                while self._respuesta is None and not self._cerrado:
                    self._cond.wait(0.2)
                if self._respuesta is None:
                    self._pregunta = None
                    raise ValueError("el puente manual se cerró antes de recibir la respuesta")
                texto, self._respuesta = self._respuesta, None
            return {"result": texto, "usage": {}, "total_cost_usd": 0.0,
                    "duration_ms": int((time.monotonic() - inicio) * 1000)}
        finally:
            with self._cond:
                if self._respuesta is None and self._pregunta is not None:
                    self._pregunta = None  # interrumpido: la pregunta ya no está vigente
            self._serie.release()
