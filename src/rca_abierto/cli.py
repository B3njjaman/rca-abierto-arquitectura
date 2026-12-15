from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
import traceback
import webbrowser
from pathlib import Path

from . import consumo, conversacion, informe, posiciones, revision
from . import servidor as servidor_local
from .etiquetas import exportar as etiquetas_exportar
from .etiquetas import formato
from .etiquetas import revision as etiquetas_revision
from .lectura import leer
from .texto import como_texto


REGISTRO_DE_ERRORES = "rca-abierto-error.txt"
MAX_MENSAJE_EN_REGISTRO = 200  # caracteres del mensaje de un error inesperado que quedan en el registro
_CONEXIONES = ("claude", "api", "manual")
_AYUDA_IA = ("claude: Claude Code con la sesión de este PC; api: un servicio compatible con OpenAI (variables RCA_IA_URL, "
             "RCA_IA_CLAVE y RCA_IA_MODELO); manual: copias cada pregunta en un chat autorizado y pegas la respuesta")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rca-abierto", description="Compromisos ambientales de una RCA.")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("asistente", help="guía paso a paso, del PDF a la matriz (se puede cerrar y retomar)")
    p.add_argument("pdf", type=Path, nargs="?")

    p = sub.add_parser("leer", help="fase 1: PDF a bloques y carpeta de revisión")
    p.add_argument("pdf", type=Path)
    p.add_argument("--salida", type=Path, required=True, help="carpeta de trabajo (no se versiona)")

    p = sub.add_parser("revisar", help="abre la interfaz de revisión en el navegador")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--puerto", type=int, default=0, help="0 elige uno libre")
    p.add_argument("--sin-navegador", action="store_true")
    p.add_argument("--a-ciegas", action="store_true",
                   help="modo Etiquetas sin la propuesta del modelo: la persona etiqueta sin verla (necesita etiquetas.json)")

    p = sub.add_parser("posiciones", help="escribe posiciones.json en una carpeta ya leída (para marcar cada bloque en la página)")
    p.add_argument("pdf", type=Path, help="el mismo PDF que se leyó")
    p.add_argument("carpeta", type=Path)

    p = sub.add_parser("informe", help="escribe informe.md con marcas, diagnósticos y consumo")
    p.add_argument("carpeta", type=Path)

    p = sub.add_parser("texto", help="escribe documento.txt: el texto de corrido, con cada fila de tabla en una línea")
    p.add_argument("carpeta", type=Path)

    p = sub.add_parser("marcar", help="anota las páginas que ya revisó una persona")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--paginas", required=True, help="por ejemplo 1-12 o 1,3,5-7")

    p = sub.add_parser("aplicar", help="aplica las decisiones de revision.json")
    p.add_argument("carpeta", type=Path)

    p = sub.add_parser("aprobar", help="firma la lectura revisada")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--revisor", required=True)

    p = sub.add_parser("leer-ronda", help="muestra una ronda del chat como datos (JSON en ASCII, sin caracteres invisibles)")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--ronda", type=int, required=True)

    p = sub.add_parser("responder-ronda", help="escribe en el chat la respuesta de la sesión de desarrollo a una ronda")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--ronda", type=int, required=True)
    p.add_argument("--archivo", type=Path, required=True, help="texto de la respuesta (UTF-8)")

    p = sub.add_parser("compuerta", help="comprueba si una fase está aprobada")
    p.add_argument("fase", choices=["lectura", "etiquetas"])
    p.add_argument("carpeta", type=Path)

    p = sub.add_parser("sortear", help="sortea los apartados que se etiquetan a ciegas para medir (una vez)")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--bloques", type=int, default=150, help="bloques que se juntan con los apartados sorteados")
    p.add_argument("--semilla", type=int, default=0)
    p.add_argument("--rehacer", action="store_true", help="vuelve a sortear; el sorteo anterior queda anotado")

    p = sub.add_parser("aprobar-etiquetas", help="firma las etiquetas revisadas (necesita la lectura aprobada)")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--revisor", required=True)

    p = sub.add_parser("exportar", help="escribe candidatos.csv y candidatos.json de unas etiquetas firmadas")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--destino", type=Path, required=True, help="carpeta de salida (con un perfil privado, fuera de todo repositorio)")

    p = sub.add_parser("matriz", help="escribe la matriz de 31 columnas (Excel, CSV y JSON) de unas etiquetas firmadas")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--destino", type=Path, required=True, help="carpeta de salida (con un perfil privado, fuera de todo repositorio)")
    p.add_argument("--ficha", type=Path, help="JSON con los datos del proyecto (compañía, áreas…); ver ejemplos/ficha_ejemplo.json")
    p.add_argument("--ia", choices=[*_CONEXIONES, "no"], default="claude", help=f"{_AYUDA_IA}; no: deja vacías las columnas de la IA")
    p.add_argument("--modelo", default="haiku", help="modelo de Claude (solo con --ia claude)")
    p.add_argument("--rehacer", action="store_true", help="vuelve a preguntar todo a la IA en vez de seguir con lo guardado")

    p = sub.add_parser("skill", help="skill de una organización, armada desde su planilla privada")
    sk = p.add_subparsers(dest="accion", required=True)
    c = sk.add_parser("construir", help="parte la planilla por proyecto y arma la skill v0 fuera del repositorio")
    c.add_argument("--planilla", type=Path, required=True)
    c.add_argument("--mapa", type=Path, required=True, help="JSON con las columnas de la planilla")
    c.add_argument("--salida", type=Path, required=True, help="carpeta fuera del repositorio")
    c.add_argument("--semilla", type=int, default=0)
    c.add_argument("--proporciones", default="0.7,0.15,0.15", help="entrenamiento,validacion,prueba")
    c.add_argument("--umbral", type=float, default=0.6, help="parecido mínimo entre nombres de permiso")
    m = sk.add_parser("medir", help="mide sobre validación: mayorías y clasificador (nunca toca prueba)")
    m.add_argument("--skill", type=Path, required=True)
    pr = sk.add_parser("probar", help="prueba final del clasificador local: abre prueba.jsonl, una sola vez")
    pr.add_argument("--skill", type=Path, required=True)
    pr.add_argument("--confirmo-prueba-final", action="store_true",
                    help="confirma que la prueba se abre una sola vez y que después ya no es a ciegas")
    ins = sk.add_parser("instrucciones", help="escribe el SKILL.md del perfil privado, por plantilla y sin modelo")
    ins.add_argument("--skill", type=Path, required=True)
    ins.add_argument("--rehacer", action="store_true",
                     help="rehace un SKILL.md que ya existe (guarda una copia con fecha y anula la aprobación)")
    ap = sk.add_parser("aprobar", help="anota que una persona revisó el SKILL.md actual (nombre, fecha y huella)")
    ap.add_argument("--skill", type=Path, required=True)
    ap.add_argument("--por", required=True, help="nombre de quien revisó el SKILL.md")

    p = sub.add_parser("grafo", help="fase 2 como grafo de LangGraph (extra grafo): corre, pausa en la persona y retoma")
    gr = p.add_subparsers(dest="accion", required=True)
    c = gr.add_parser("correr", help="arranca el grafo o lo sigue desde donde se cortó")
    c.add_argument("carpeta", type=Path)
    c.add_argument("--perfil", default="publico", help="«publico» o la carpeta de un perfil privado")
    c.add_argument("--sin-modelo", action="store_true", help="solo código y clasificador local")
    c.add_argument("--modelo", default="haiku")
    c.add_argument("--muestra", type=float, default=0.1, help="fracción de lo aceptado que va a revisión")
    c.add_argument("--semilla", type=int, default=0)
    c.add_argument("--paralelo", type=int, default=4, help="lotes consultados a la vez (cada uno es una llamada a claude)")
    r = gr.add_parser("retomar", help="sigue tras la revisión de la persona y mira la compuerta de etiquetas")
    r.add_argument("carpeta", type=Path)

    p = sub.add_parser("etiquetar", help="fase 2: etiqueta cada bloque de una lectura firmada (compromiso, tipo, subtipo)")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--perfil", default="publico", help="'publico' o la carpeta de un perfil privado (fuera de git)")
    p.add_argument("--sin-modelo", action="store_true", help="no llama a ningún modelo: solo código y clasificador local")
    p.add_argument("--ia", choices=_CONEXIONES, default="claude", help=_AYUDA_IA)
    p.add_argument("--modelo", default="haiku", help="modelo de Claude (solo con --ia claude)")
    p.add_argument("--muestra", type=float, default=0.1, help="fracción de lo aceptado que se manda igual a revisión")
    p.add_argument("--semilla", type=int, default=0)
    p.add_argument("--rehacer", action="store_true", help="reemplaza etiquetas.json (nunca unas etiquetas firmadas)")

    p = sub.add_parser("alinear", help="alinea las filas de la planilla con los bloques de una lectura (imprime solo cuentas)")
    p.add_argument("carpeta", type=Path, help="carpeta de la lectura, fuera de un repositorio")
    p.add_argument("--skill", type=Path, required=True)
    p.add_argument("--rca", help="clave de la RCA en la planilla; si falta, se detecta sola")
    p.add_argument("--conjunto", choices=["validacion", "prueba", "entrenamiento"], default="validacion")
    p.add_argument("--confirmo-prueba-final", action="store_true", help="necesario para abrir la prueba; queda anotado")
    p.add_argument("--solo-lectura", action="store_true",
                   help="la alineación sirve solo para medir el lector (obligatoria con entrenamiento); evaluar la rechaza")
    p.add_argument("--otro", action="append", default=[], metavar="NOMBRE=CARPETA",
                   help="lectura de otro documento del expediente (ice, adenda1…): anota cuánto de cada fila trae "
                        "copiado tal cual; se puede repetir")
    p.add_argument("--sin-tolerancia-ocr", action="store_true",
                   help="la cifra literal no tolera los errores de OCR de la planilla (por omisión sí, 0024)")

    p = sub.add_parser("medir-lectura", help="mide el lector contra la matriz de una alineación (imprime solo cifras)")
    p.add_argument("carpeta", type=Path, help="carpeta de la lectura ya alineada, fuera de un repositorio")
    p.add_argument("--skill", type=Path, required=True)
    p.add_argument("--confirmo-prueba-final", action="store_true", help="necesario si la alineación es de prueba")

    p = sub.add_parser("alinear-aplicar", help="aplica las decisiones de alineacion_decisiones.json")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--decisiones", type=Path, required=True)

    p = sub.add_parser("evaluar", help="evalúa encontrar y clasificar; escribe evaluacion.json e imprime cifras")
    p.add_argument("carpeta", type=Path)
    p.add_argument("--skill", type=Path)
    p.add_argument("--mapa", type=Path, help="mapa del vocabulario público al privado")
    p.add_argument("--confirmo-prueba-final", action="store_true", help="necesario si la alineación es de prueba")
    p.add_argument("--literal", action="store_true",
                   help="mide si cada fila producida es un compromiso de la planilla transcrito tal cual (necesita --skill)")

    args = parser.parse_args(argv)
    try:
        return _ejecutar(args)
    except (ValueError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelado. Lo que ya estaba guardado sigue ahí.", file=sys.stderr)
        return 130
    except Exception:  # noqa: BLE001 - la persona ve una explicación; el detalle técnico queda en un archivo
        return _error_inesperado()


def ruta_del_registro() -> Path:
    """En la carpeta local del usuario, no en la de trabajo: esa puede ser un repositorio o estar en OneDrive."""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "rca-abierto" / REGISTRO_DE_ERRORES


def _error_inesperado() -> int:
    """Deja en un archivo local dónde falló y muestra solo qué hacer.

    El archivo lleva el tipo de error, las líneas del programa y un mensaje recortado: el mensaje de una
    excepción puede traer texto del documento, y la persona quizá lo envíe a otra.
    """
    tipo, error, rastro = sys.exc_info()
    nombre = tipo.__name__ if tipo else "Error"
    mensaje = " ".join(str(error).split())
    if len(mensaje) > MAX_MENSAJE_EN_REGISTRO:
        mensaje = mensaje[:MAX_MENSAJE_EN_REGISTRO] + "… (recortado)"
    detalle = "".join(traceback.format_tb(rastro)) + f"{nombre}: {mensaje}\n"
    try:
        ruta = ruta_del_registro()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        # backslashreplace: un carácter que no se puede escribir (p. ej. un sustituto suelto) no tumba al manejador.
        with open(ruta, "a", encoding="utf-8", errors="backslashreplace") as archivo:
            archivo.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{detalle}\n")
        donde = f"El detalle técnico quedó en {ruta}."
    except (OSError, ValueError):
        donde = "No se pudo guardar el detalle técnico."
    print(f"Ocurrió un error inesperado ({nombre}). Lo que ya estaba guardado sigue ahí: puedes repetir el paso.\n"
          f"{donde} Si se repite, envía ese archivo a quien te pasó el programa; antes revisa que no traiga texto "
          "de documentos que no puedas compartir.", file=sys.stderr)
    return 3


def _ejecutar(args: argparse.Namespace) -> int:
    if args.comando == "leer":
        with consumo.medir(args.salida, "leer_pdf"):
            doc = leer(args.pdf)
            aviso = revision.crear_carpeta_de_revision(doc, args.salida, args.pdf)
        print(f"{doc.n_paginas} páginas, {len(doc.bloques)} bloques, {len(doc.eliminados)} elementos quitados, "
              f"{len(doc.dudas)} dudas, {len(doc.timbres)} timbres por transcribir.")
        if doc.paginas_sin_texto:
            print(f"Sin capa de texto (hace falta OCR): páginas {', '.join(map(str, doc.paginas_sin_texto))}.")
        if aviso:
            print(f"Aviso: {aviso}", file=sys.stderr)
        print(f"Abre {args.salida / 'revision.html'} y revisa.")
    elif args.comando == "revisar":
        if not (args.carpeta / revision.DOCUMENTO).exists():
            raise FileNotFoundError(f"no hay {revision.DOCUMENTO} en {args.carpeta}: corre primero 'leer'")
        servidor, url = servidor_local.crear_servidor(args.carpeta, args.puerto, a_ciegas=args.a_ciegas)
        print(f"Interfaz de revisión en {url}\nCtrl+C para cerrar.", flush=True)
        if args.a_ciegas:
            print("Modo a ciegas: en Etiquetas no verás lo que propuso el modelo.", flush=True)
        if not args.sin_navegador:
            webbrowser.open(url)
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            print("\nCerrado.")
        finally:
            servidor.server_close()
    elif args.comando == "posiciones":
        doc = revision._cargar_documento(args.carpeta / revision.DOCUMENTO)
        with consumo.medir(args.carpeta, "posiciones"):
            datos = posiciones.escribir(args.pdf, args.carpeta, doc.sha256_pdf)
        print(f"{len(datos['cajas'])} cajas en {args.carpeta / posiciones.ARCHIVO}.")
    elif args.comando == "informe":
        ruta = args.carpeta / "informe.md"
        ruta.write_text(informe.generar(args.carpeta), encoding="utf-8")
        print(f"Informe escrito en {ruta}.")
    elif args.comando == "texto":
        final = args.carpeta / revision.FINAL
        origen = final if final.exists() else args.carpeta / revision.DOCUMENTO
        if not origen.exists():
            raise FileNotFoundError(f"no hay {revision.DOCUMENTO} en {args.carpeta}: corre primero 'leer'")
        ruta = args.carpeta / "documento.txt"
        ruta.write_text(como_texto(revision._cargar_documento(origen)), encoding="utf-8")
        print(f"Texto escrito en {ruta} (desde {origen.name}).")
    elif args.comando == "marcar":
        paginas = _parsear_paginas(args.paginas, revision.n_paginas(args.carpeta))
        revision.marcar_paginas(args.carpeta, paginas)
        print(f"Páginas marcadas como revisadas: {len(paginas)}.")
    elif args.comando == "aplicar":
        final = revision.aplicar_revision(args.carpeta)
        print(f"{len(final.bloques)} bloques en {revision.FINAL}.")
    elif args.comando == "aprobar":
        aprobacion = revision.aprobar(args.carpeta, args.revisor)
        print(f"Lectura aprobada por {aprobacion['revisor']}: {aprobacion['n_paginas']} páginas, "
              f"{aprobacion['dudas_resueltas']} dudas resueltas.")
    elif args.comando == "leer-ronda":
        print(conversacion.texto_de_ronda(args.carpeta, args.ronda))
    elif args.comando == "responder-ronda":
        if not args.archivo.is_file():
            raise ValueError(f"{args.archivo} no es un archivo")
        if args.archivo.stat().st_size > 4 * conversacion.MAX_RESPUESTA_OPUS:
            raise ValueError("el archivo de respuesta es demasiado grande")
        mensaje = conversacion.responder_ronda(args.carpeta, args.ronda, args.archivo.read_text(encoding="utf-8"))
        print(f"Respuesta {mensaje.id} escrita en el chat de la ronda {args.ronda}.")
    elif args.comando == "compuerta":
        problemas = etiquetas_revision.compuerta(args.carpeta) if args.fase == "etiquetas" else revision.compuerta(args.carpeta)
        if problemas:
            print("Compuerta CERRADA:")
            for problema in problemas:
                print(f"  - {problema}")
            return 1
        print("Compuerta abierta: " + ("las etiquetas están aprobadas." if args.fase == "etiquetas" else "la lectura está aprobada."))
    elif args.comando == "sortear":
        return _ejecutar_sortear(args)
    elif args.comando == "aprobar-etiquetas":
        aprobacion = etiquetas_revision.aprobar(args.carpeta, args.revisor)
        print(f"Etiquetas aprobadas por {aprobacion['revisor']}: {aprobacion['bloques']} bloques, {aprobacion['si']} sí, "
              f"{aprobacion['no']} no, {aprobacion['decididos_por_persona']} decididos por la persona, "
              f"{aprobacion['aceptados_sin_revisar']} aceptados sin revisar.")
    elif args.comando == "exportar":
        destino = etiquetas_exportar.exportar(args.carpeta, args.destino)
        print(f"Candidatos escritos en {destino / 'candidatos.csv'} y {destino / 'candidatos.json'}.")
    elif args.comando == "asistente":
        return _ejecutar_asistente(args)
    elif args.comando == "matriz":
        return _ejecutar_matriz(args)
    elif args.comando == "skill":
        return _ejecutar_skill(args)
    elif args.comando == "grafo":
        return _ejecutar_grafo(args)
    elif args.comando == "etiquetar":
        return _ejecutar_etiquetar(args)
    elif args.comando in ("alinear", "alinear-aplicar", "evaluar", "medir-lectura"):
        return _ejecutar_medicion(args)
    return 0


def _ejecutar_sortear(args: argparse.Namespace) -> int:
    from .etiquetas import sorteo

    r = sorteo.sortear(args.carpeta, bloques=args.bloques, semilla=args.semilla, rehacer=args.rehacer)
    print(f"{len(r['apartados'])} apartados sorteados de {r['candidatos']}, con {r['bloques']} bloques "
          f"(semilla {r['semilla']}). Etiquétalos enteros con 'revisar --a-ciegas' y márcalos completos:")
    for apartado in r["apartados"]:
        print(f"  {_nombre_de_apartado(args.carpeta, apartado)}")
    if r["bloques"] > r["bloques_objetivo"]:
        print(f"  (pasa de {r['bloques_objetivo']} bloques porque cada apartado entra entero)")
    if r["anteriores"]:
        print(f"AVISO: es el sorteo número {len(r['anteriores']) + 1}; los anteriores quedan anotados.")
    if r["decisiones_previas"]:
        print(f"AVISO: ya había {r['decisiones_previas']} decisiones de la persona al sortear; las que caen en "
              "apartados sorteados no las eligió el sorteo (evaluar las cuenta).")
    return 0


def _nombre_de_apartado(carpeta: Path, apartado: str) -> str:
    """«CONSIDERANDO › 7° Que…» para ubicarlo en el índice del revisor; el id si no se puede leer la lectura."""
    try:
        arbol = revision.esquema_de(carpeta)
    except (ValueError, OSError):
        return apartado
    por_id = {a.id: a for a in arbol.apartados}
    a = por_id.get(apartado)
    if a is None:
        return apartado
    padre = por_id.get(a.padre or "")
    titulo = " ".join((a.titulo or "").split())
    if titulo.startswith(a.marca):  # el título empieza con su propia marca: «6°. Que…»
        titulo = titulo[len(a.marca):].lstrip(" .")
    titulo = titulo[:60]
    return f"{padre.marca + ' › ' if padre else ''}{a.marca} {titulo}".strip() + f"  [{apartado}]"


def _ejecutar_grafo(args: argparse.Namespace) -> int:
    from . import grafo

    if args.accion == "correr":
        resultado = grafo.correr(args.carpeta, args.perfil, modelo=None if args.sin_modelo else args.modelo,
                                 muestra=args.muestra, semilla=args.semilla, max_concurrency=args.paralelo)
    else:
        resultado = grafo.retomar(args.carpeta)
    estado = resultado["estado"]
    print(f"Paso: {resultado['paso']}" + (" (terminado)" if resultado["terminado"] else ""))
    print(f"  bloques: {sum(len(l['ids']) for l in estado.get('prep', {}).get('lotes', []))}, "
          f"lotes: {len(estado.get('prep', {}).get('lotes', []))}, consultados: {len(estado.get('resultados', []))}")
    if "pendientes" in estado:
        print(f"  bloques para la persona: {estado['pendientes']}")
    pausa = resultado["pausa"]
    if pausa:
        for problema in pausa.get("problemas", []):
            print(f"  - {problema}")
        print(f"Esperando a la persona: revisa en {args.carpeta}, firma y corre 'grafo retomar'.")
    return 0


def _ejecutar_asistente(args: argparse.Namespace) -> int:
    from . import asistente

    try:
        asistente.correr(Path.cwd(), pdf=args.pdf)
    except (KeyboardInterrupt, EOFError):
        print("\nCerrado. Lo avanzado quedó guardado: abre el asistente con el mismo PDF para seguir.")
    return 0


def _ejecutar_matriz(args: argparse.Namespace) -> int:
    from . import ia, matriz

    ficha = matriz.leer_ficha(args.ficha) if args.ficha else {}
    with ia.conectar(args.ia, args.modelo) as (ejecutor, modelo):
        r = matriz.generar(args.carpeta, args.destino, ficha, ejecutor=ejecutor,
                           modelo=modelo or "ninguno", rehacer=args.rehacer,
                           conexion=args.ia)
    print(f"{r['filas']} filas: {r['con_ia']} con propuestas de la IA y {r['sin_ia']} para completar a mano.")
    if r["problemas"]:
        print(f"AVISO: la IA no dio una respuesta válida para {r['problemas']} filas. Si repites el comando, "
              "pregunta solo por ellas.")
    print(f"Matriz escrita en {args.destino / 'matriz.xlsx'}. Revisa cada fila antes de usarla.")
    print("Si ya había una matriz ahí, quedó guardada como matriz_anterior_<fecha>.")
    return 0


def _ejecutar_etiquetar(args: argparse.Namespace) -> int:
    from collections import Counter

    from . import ia as conexiones
    from . import perfiles
    from .etiquetas import etiquetar as fase_2

    perfil = perfiles.cargar(args.perfil)
    ia = "no" if args.sin_modelo else args.ia
    if not perfil.publico and ia not in ("no", "claude"):
        raise ValueError("un perfil privado solo se puede usar con --ia claude o con --sin-modelo: su autorización "
                         "no cubre otros servicios")
    with conexiones.conectar(ia, args.modelo) as (ejecutor, modelo):
        etiquetas = fase_2.etiquetar(
            args.carpeta, perfil, modelo=modelo, ejecutor=ejecutor or fase_2.ejecutor_claude_cli,
            muestra=args.muestra, semilla=args.semilla, rehacer=args.rehacer,
            juntar_apartados=ia == "manual",  # copiar y pegar una pregunta por apartado no es viable
            **({"max_caracteres_por_lote": conexiones.LOTE_CHAT} if ia == "manual" else {}),
            al_archivar=lambda ruta: print(f"Las decisiones de la persona se apartaron en {ruta.name}; la revisión empieza de cero."))
    # Solo cifras: con un perfil privado nunca se imprime texto de la planilla ni de un ejemplo.
    uso = etiquetas.parametros["consumo"]
    compromisos = Counter(b.propuesta.compromiso for b in etiquetas.bloques)
    motivos = Counter(m for b in etiquetas.bloques for m in b.motivos)
    print(f"{len(etiquetas.bloques)} bloques en {uso['lotes']} lotes; perfil {'publico' if perfil.publico else 'privado'}.")
    print(f"Modelo: {etiquetas.modelo or 'ninguno'}; {uso['llamadas']} llamadas, {uso['reintentos']} reintentos, "
          f"{uso['tokens_entrada']} tokens de entrada, {uso['tokens_salida']} de salida, USD {uso['costo_usd']:.4f}.")
    print(f"Compromiso propuesto: si {compromisos['si']}, no {compromisos['no']}, duda {compromisos['duda']}.")
    revisar = sum(b.revisar for b in etiquetas.bloques)
    detalle = ", ".join(f"{m} {motivos[m]}" for m in formato.MOTIVOS if motivos[m]) or "ninguno"
    print(f"A revisión: {revisar} de {len(etiquetas.bloques)} ({detalle}).")
    print(f"Etiquetas escritas en {args.carpeta / formato.ARCHIVO}.")
    return 0


def _ejecutar_medicion(args: argparse.Namespace) -> int:
    """Alinear, evaluar y medir-lectura: imprimen solo cifras, nunca textos ni etiquetas de la planilla privada."""
    from .skill import alinear

    if args.comando == "alinear":
        otros = {}
        for valor in args.otro:
            nombre, signo, carpeta = valor.partition("=")
            if not signo or not carpeta:
                raise ValueError(f"--otro va como NOMBRE=CARPETA (por ejemplo ice=lecturas/ice), no {valor!r}")
            if nombre in otros:
                raise ValueError(f"--otro repite el nombre {nombre!r}")
            otros[nombre] = Path(carpeta)
        with consumo.medir(args.carpeta, "alinear"):
            alineacion = alinear.construir_alineacion(
                args.carpeta, args.skill, rca=args.rca, conjunto=args.conjunto,
                confirmo_prueba_final=args.confirmo_prueba_final, solo_lectura=args.solo_lectura, otros=otros,
                tolerar_ocr=not args.sin_tolerancia_ocr)
            ruta = alinear.escribir_revision_html(args.carpeta, args.skill,
                                                  confirmo_prueba_final=args.confirmo_prueba_final, anotar=False)
        print("\n".join(alinear.resumen_cuentas(alineacion)))
        print(f"Escrito {alinear.ARCHIVO} y {ruta.name} en {args.carpeta}")
    elif args.comando == "alinear-aplicar":
        alineacion = alinear.aplicar_decisiones(args.carpeta, args.decisiones)
        print("\n".join(alinear.resumen_cuentas(alineacion)))
    elif args.comando == "medir-lectura":
        from .skill import medir_lectura

        with consumo.medir(args.carpeta, "medir_lectura"):
            resultado = medir_lectura.medir_lectura(args.carpeta, args.skill,
                                                    confirmo_prueba_final=args.confirmo_prueba_final)
        print("\n".join(medir_lectura.resumen(resultado)))
        print(f"Escrito {medir_lectura.ARCHIVO} en {args.carpeta}")
    else:
        from .etiquetas.evaluar import evaluar, resumen_corto

        with consumo.medir(args.carpeta, "evaluar"):
            resultado = evaluar(args.carpeta, skill=args.skill, mapa=args.mapa,
                                confirmo_prueba_final=args.confirmo_prueba_final, literal=args.literal)
        print(resumen_corto(resultado))
    return 0


def _ejecutar_skill(args: argparse.Namespace) -> int:
    if args.accion == "construir":
        try:
            proporciones = tuple(float(x) for x in args.proporciones.split(","))
        except ValueError:
            raise ValueError("--proporciones debe ser tres números separados por coma") from None
        from .skill.construir import construir

        t_pared, t_cpu = time.perf_counter(), time.process_time()
        manifiesto = construir(args.planilla, args.mapa, args.salida, args.semilla, proporciones, args.umbral)
        consumo.registrar(args.salida, consumo.Medicion(
            tipo="local", etiqueta="skill_construir", seg_pared=round(time.perf_counter() - t_pared, 3),
            seg_cpu=round(time.process_time() - t_cpu, 3)))
        print(f"Skill {manifiesto['version']} escrita en {args.salida}")
        for conjunto, n in manifiesto["filas"].items():
            print(f"  {conjunto}: {n} filas, {len(manifiesto['resoluciones'][conjunto])} RCAs")
        descartes = manifiesto["filas_descartadas"]
        print("  descartadas: " + (", ".join(f"{m} {n}" for m, n in descartes.items()) or "ninguna"))
        mayor = manifiesto["grupo_mas_grande"]
        print(f"  grupo más grande: {mayor['rcas']} RCAs, {mayor['filas']} filas ({mayor['fraccion']:.1%})")
        if manifiesto["aviso_grupo_grande"]:
            print("  AVISO: un solo grupo pasa del 30 % de las filas (¿nombres encadenados? revisa --umbral); "
                  "la partición puede quedar desbalanceada.")
        print("  textos repetidos entre conjuntos: "
              + ", ".join(f"{par} {n}" for par, n in manifiesto["repetidos_entre_conjuntos"].items()))
    elif args.accion == "medir":
        from .skill.medir import medir_skill, resumen_corto

        print(resumen_corto(medir_skill(args.skill)))
    elif args.accion == "probar":
        from .skill.medir import resumen_corto
        from .skill.probar import probar_skill

        resultado = probar_skill(args.skill, confirmo_prueba_final=args.confirmo_prueba_final)
        print(resumen_corto(resultado))
        if not resultado["a_ciegas"]:
            print(f"AVISO: {resultado['aviso']}; esta cifra NO es a ciegas.")
    elif args.accion == "instrucciones":
        from .skill.instrucciones import generar_instrucciones

        r = generar_instrucciones(args.skill, rehacer=args.rehacer)
        print(f"SKILL.md escrito en {r['ruta']}: {r['tipos']} tipos, {r['subtipos']} subtipos, "
              f"{r['ejemplos']} ejemplos. Generado por plantilla, sin aprobar.")
        if r["copia"]:
            print(f"  Copia del anterior: {r['copia']}")
        if r["aprobacion_anulada"]:
            print("  AVISO: el SKILL.md anterior estaba aprobado; la aprobación se anuló. "
                  "Revísalo y vuelve a correr 'skill aprobar'.")
    elif args.accion == "aprobar":
        from .skill.instrucciones import aprobar_skill_md

        r = aprobar_skill_md(args.skill, args.por)
        print(f"SKILL.md aprobado por {r['aprobado_por']} (huella {r['sha256_skill_md'][:12]}…). "
              "Si lo editas, hay que aprobarlo de nuevo.")
    return 0


def _parsear_paginas(texto: str, total: int) -> list[int]:
    paginas: set[int] = set()
    for trozo in texto.split(","):
        trozo = trozo.strip()
        try:
            inicio, _, fin = trozo.partition("-")
            desde = int(inicio)
            hasta = int(fin) if fin else desde
        except ValueError:
            raise ValueError(f"páginas inválidas: '{trozo}' (usa por ejemplo 1-12 o 1,3,5-7)") from None
        if not 1 <= desde <= hasta <= total:
            raise ValueError(f"páginas fuera de rango (el documento tiene {total}): '{trozo}'")
        paginas.update(range(desde, hasta + 1))
    return sorted(paginas)
