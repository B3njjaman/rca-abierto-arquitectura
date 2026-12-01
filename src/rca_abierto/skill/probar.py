"""La prueba final del clasificador local (`skill probar`).

`prueba.jsonl` también lo lee `alinear.leer_filas`, solo con `--confirmo-prueba-final`, y deja anotada cada apertura
en el manifiesto; `medir.py` no puede pedir `prueba`. La prueba se abre una sola vez, al final. Cada apertura queda anotada en el manifiesto con la huella del
modelo; si el modelo cambia después de abrirla, la cifra ya no es a ciegas y se marca así.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import consumo
from . import modelo as modelo_local
from .construir import _escribir_json, verificar_salida_fuera_del_repo
from .medir import evaluar_conjunto, leer_conjunto

USO = "skill probar"


def huella_del_modelo(carpeta_modelo: Path) -> str:
    """sha256 de todos los archivos del modelo (nombre y contenido, en orden), para saber si cambió."""
    h = hashlib.sha256()
    for ruta in sorted(p for p in carpeta_modelo.rglob("*") if p.is_file()):
        h.update(ruta.relative_to(carpeta_modelo).as_posix().encode("utf-8") + b"\0")
        with ruta.open("rb") as f:
            for trozo in iter(lambda: f.read(1 << 20), b""):
                h.update(trozo)
    return h.hexdigest()


def _leer_prueba(carpeta: Path) -> list[dict]:
    ruta = carpeta / "prueba.jsonl"
    return [json.loads(linea) for linea in ruta.read_text(encoding="utf-8").splitlines() if linea.strip()]


def probar_skill(carpeta: Path, *, confirmo_prueba_final: bool) -> dict:
    """Mide sobre prueba, escribe metricas_prueba.json y anota la apertura en el manifiesto."""
    if not confirmo_prueba_final:
        raise ValueError(
            "la prueba se abre una sola vez, al final, cuando el modelo y las instrucciones ya no van a cambiar. "
            "Después de abrirla ya no es a ciegas: cualquier ajuste posterior se hace mirando esa cifra. "
            "Si estás seguro, repite con --confirmo-prueba-final."
        )
    verificar_salida_fuera_del_repo(carpeta)
    ruta_manifiesto = carpeta / "manifiesto.json"
    pared, cpu = time.perf_counter(), time.process_time()
    entrenamiento = leer_conjunto(carpeta, "entrenamiento")
    validacion = leer_conjunto(carpeta, "validacion")
    # Todo lo que puede fallar sin mirar la prueba va antes: si el modelo no carga, la prueba sigue cerrada.
    modelo, _ = modelo_local.cargar(carpeta / "modelo")
    huella = huella_del_modelo(carpeta / "modelo")
    manifiesto = json.loads(ruta_manifiesto.read_text(encoding="utf-8"))
    # Cualquier apertura anterior cuenta (skill probar, alinear o evaluar con la prueba): si alguna se hizo con
    # otro modelo, o no dejó su huella, esta cifra ya no es a ciegas. Con el mismo modelo la cifra es la misma:
    # repetirla no le enseña nada al modelo.
    anteriores = manifiesto.get("prueba_abierta", [])
    a_ciegas = all(isinstance(a, dict) and a.get("huella_modelo") == huella for a in anteriores)
    fecha = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # La apertura se anota ANTES de leer la prueba: si algo falla después, igual queda constancia.
    apertura = {"id": uuid.uuid4().hex, "fecha": fecha, "uso": USO, "huella_modelo": huella,
                "a_ciegas": a_ciegas, "estado": "abierta"}
    manifiesto.setdefault("prueba_abierta", []).append(apertura)
    _escribir_json(ruta_manifiesto, manifiesto)

    prueba = _leer_prueba(carpeta)
    if not prueba:
        raise ValueError("el conjunto de prueba está vacío; no hay nada que medir")
    rcas_prueba = {f["rca"] for f in prueba}
    for nombre, otro in (("entrenamiento", entrenamiento), ("validacion", validacion)):
        cruzadas = rcas_prueba & {f["rca"] for f in otro}
        if cruzadas:
            raise ValueError(f"las RCAs de prueba y {nombre} se cruzan ({len(cruzadas)}); "
                             "la skill está mal armada y no se puede probar")

    resultado = {"fecha": fecha, "conjunto": "prueba", "a_ciegas": a_ciegas,
                 **evaluar_conjunto(entrenamiento, prueba, modelo)}
    if not a_ciegas:
        resultado["aviso"] = ("la prueba ya se abrió antes con otro modelo (o sin dejar su huella): "
                              "esta cifra ya no es a ciegas")
    resultado["seg_pared"] = round(time.perf_counter() - pared, 3)
    resultado["seg_cpu"] = round(time.process_time() - cpu, 3)

    consumo.registrar(carpeta, consumo.Medicion(tipo="local", etiqueta="skill_probar",
                                                seg_pared=resultado["seg_pared"], seg_cpu=resultado["seg_cpu"]))
    _escribir_json(carpeta / "metricas_prueba.json", resultado)
    # Se vuelve a leer el manifiesto: otro uso (alinear) pudo agregar entradas. La apertura se busca por su id.
    manifiesto = json.loads(ruta_manifiesto.read_text(encoding="utf-8"))
    for a in manifiesto.get("prueba_abierta", []):
        if isinstance(a, dict) and a.get("id") == apertura["id"]:
            a["estado"] = "medida"
    _escribir_json(ruta_manifiesto, manifiesto)
    return resultado
