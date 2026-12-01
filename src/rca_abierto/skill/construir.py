"""Arma la carpeta de la skill de una organización desde su planilla."""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import modelo as modelo_local
from .normalizar import normalizar_texto
from .particion import (
    CONJUNTOS, PROPORCIONES_POR_DEFECTO, UMBRAL_POR_DEFECTO, contar_repetidos_en_rca, grupo_mas_grande,
    particionar_detallado, repetidos_entre_conjuntos,
)
from .planilla import leer_mapa, leer_planilla

VERSION = "v0"
MAX_EJEMPLOS_POR_SUBTIPO = 8
MIN_FILAS_COMBINACION = 3
FRACCION_GRUPO_GRANDE = 0.30
CAMPOS_EJEMPLO = ("texto", "ubicacion", "clave_ubicacion", "tipo", "subtipo", "resolucion")


def raiz_del_repositorio() -> Path | None:
    """La carpeta que contiene el pyproject.toml de este paquete, o None si no se instaló desde un repo."""
    for carpeta in Path(__file__).resolve().parents:
        if (carpeta / "pyproject.toml").is_file():
            return carpeta
    return None


def _con_git(salida: Path) -> Path | None:
    """Un ancestro (desde el existente más cercano) que tenga `.git`, carpeta o archivo de worktree."""
    actual = salida.resolve()
    while not actual.exists() and actual != actual.parent:
        actual = actual.parent
    for carpeta in (actual, *actual.parents):
        if (carpeta / ".git").exists():
            return carpeta
    return None


def verificar_salida_fuera_del_repo(salida: Path) -> None:
    destino = salida.resolve()
    raiz = raiz_del_repositorio()
    if raiz is not None and (destino == raiz or raiz in destino.parents):
        raise ValueError(
            f"la carpeta de salida {destino} está dentro del repositorio ({raiz}): la skill tiene datos de una "
            "organización y nunca puede quedar ahí (decisión 0005). Elige una carpeta fuera del repositorio."
        )
    repo = _con_git(salida)
    if repo is not None:
        raise ValueError(
            f"la carpeta de salida {destino} está dentro de un repositorio git (hay un .git en {repo}): la skill "
            "tiene datos de una organización y no puede quedar ahí (decisión 0005)."
        )


def _version_paquete() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("rca-abierto")
    except PackageNotFoundError:
        return "desconocida"


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for trozo in iter(lambda: f.read(1 << 20), b""):
            h.update(trozo)
    return h.hexdigest()


def construir_vocabulario(entrenamiento: list[dict]) -> dict:
    combinaciones = Counter((f["tipo"], f["subtipo"]) for f in entrenamiento)
    return {
        "tipos": dict(sorted(Counter(f["tipo"] for f in entrenamiento).items())),
        "subtipos": dict(sorted(Counter(f["subtipo"] for f in entrenamiento).items())),
        "combinaciones": [
            {"tipo": t, "subtipo": s, "filas": n, "pocas_filas": n < MIN_FILAS_COMBINACION}
            for (t, s), n in sorted(combinaciones.items())
        ],
    }


def elegir_ejemplos(entrenamiento: list[dict], semilla: int, maximo: int = MAX_EJEMPLOS_POR_SUBTIPO) -> list[dict]:
    """Hasta `maximo` ejemplos por subtipo, rotando entre las claves de ubicación para variarlas."""
    azar = random.Random(semilla)
    por_subtipo: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for f in entrenamiento:
        por_subtipo[f["subtipo"]][f["clave_ubicacion"]].append(f)
    ejemplos = []
    for subtipo in sorted(por_subtipo):
        colas = []
        for clave in sorted(por_subtipo[subtipo]):
            filas = list(por_subtipo[subtipo][clave])
            azar.shuffle(filas)
            colas.append(filas)
        elegidos = []
        while len(elegidos) < maximo and any(colas):
            for cola in colas:
                if cola and len(elegidos) < maximo:
                    elegidos.append(cola.pop())
        ejemplos.extend(elegidos)
    return ejemplos


def _escribir_jsonl(ruta: Path, filas: list[dict]) -> None:
    with ruta.open("w", encoding="utf-8") as f:
        for fila in filas:
            f.write(json.dumps(fila, ensure_ascii=False) + "\n")


def _escribir_json(ruta: Path, datos: dict) -> None:
    """Escritura atómica: un archivo temporal al lado y `os.replace`, para no dejar un manifiesto a medias."""
    texto = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    descriptor, temporal = tempfile.mkstemp(prefix=f".{ruta.name}.", suffix=".tmp", dir=ruta.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as f:
            f.write(texto)
        os.replace(temporal, ruta)
    except BaseException:
        Path(temporal).unlink(missing_ok=True)
        raise


def _comprobar_dependencias() -> None:
    try:
        import joblib  # noqa: F401
        import openpyxl  # noqa: F401
        import sklearn  # noqa: F401
    except ImportError as error:
        raise ValueError(f"faltan dependencias ({error.name}); instala el extra: pip install -e \".[skill]\"") from None


def _cuentas(crudas: list[dict], completas: list[dict], mapa: dict) -> dict:
    norm = normalizar_texto
    return {
        "resoluciones_distintas_antes": len({f["resolucion"] for f in crudas}),
        "resoluciones_distintas_despues": len({f["resolucion"] for f in completas}),
        "unidades_distintas_antes": len({f.get("unidad", "") for f in crudas if f.get("unidad", "")}),
        "unidades_distintas_despues": len({f["unidad_norm"] for f in completas if f["unidad_norm"]}),
        "unidad_mapeada": bool(mapa["columnas"].get("unidad")),
        "filas_sin_unidad_antes": sum(1 for f in crudas if not norm(f.get("unidad", ""))),
        "filas_sin_unidad": sum(1 for f in completas if not f["unidad_norm"]),
        "filas_repetidas_en_rca": contar_repetidos_en_rca(completas),
    }


def construir(planilla: Path, mapa: Path, salida: Path, semilla: int = 0,
              proporciones: tuple[float, float, float] = PROPORCIONES_POR_DEFECTO,
              umbral: float = UMBRAL_POR_DEFECTO) -> dict:
    """Parte la planilla por proyecto y escribe la skill v0 de una vez (carpeta temporal y renombrar)."""
    verificar_salida_fuera_del_repo(salida)
    _comprobar_dependencias()
    import sklearn

    if salida.is_symlink():
        raise ValueError(f"{salida} es un enlace; indica una carpeta real")
    if salida.exists() and (not salida.is_dir() or any(salida.iterdir())):
        raise ValueError(f"{salida} ya existe y no está vacía; usa una carpeta nueva o vacía")
    mapa_datos = leer_mapa(mapa)
    crudas, descartes = leer_planilla(planilla, mapa_datos)
    if not crudas:
        raise ValueError("la planilla no dejó filas válidas; revisa el mapa y el filtro de instrumento")
    conjuntos, grupos, filas_por_rca = particionar_detallado(crudas, proporciones, semilla, umbral)
    if not conjuntos["entrenamiento"]:
        raise ValueError("el conjunto de entrenamiento quedó vacío")
    for nombre in ("validacion", "prueba"):
        if not conjuntos[nombre]:
            raise ValueError(f"el conjunto de {nombre} quedó con 0 filas (¿pocas RCAs o un grupo enorme?); "
                             "no se arma la skill")
    completas = [f for c in CONJUNTOS for f in conjuntos[c]]
    entrenamiento = conjuntos["entrenamiento"]

    salida.parent.mkdir(parents=True, exist_ok=True)
    temporal = Path(tempfile.mkdtemp(prefix=f".{salida.name}.tmp-", dir=salida.parent))
    try:
        for nombre, f in conjuntos.items():
            _escribir_jsonl(temporal / f"{nombre}.jsonl", f)
        ejemplos = elegir_ejemplos(entrenamiento, semilla)
        _escribir_jsonl(temporal / "ejemplos.jsonl", [{c: e[c] for c in CAMPOS_EJEMPLO} for e in ejemplos])
        _escribir_json(temporal / "vocabulario.json", construir_vocabulario(entrenamiento))
        modelo, buscador = modelo_local.entrenar(entrenamiento)
        modelo_local.guardar(temporal / "modelo", modelo, buscador)

        mayor = grupo_mas_grande(grupos, filas_por_rca)
        manifiesto = {
            "version": VERSION,
            "version_skill": VERSION,
            "version_scikit_learn": sklearn.__version__,
            "version_rca_abierto": _version_paquete(),
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sha256_planilla": _sha256(planilla),
            "sha256_mapa": _sha256(mapa),
            "semilla": semilla,
            "proporciones": list(proporciones),
            "umbral_parecido": umbral,
            "aprobado_por": "",
            "skill_md": "pendiente",
            "permiso_proveedores": "",  # decisión 0016: sin permiso no salen ejemplos privados a ningún modelo externo
            "resoluciones": {c: sorted({f["resolucion"] for f in conjuntos[c]}) for c in CONJUNTOS},
            "rcas": {c: sorted({f["rca"] for f in conjuntos[c]}) for c in CONJUNTOS},
            "filas": {c: len(conjuntos[c]) for c in CONJUNTOS},
            "filas_descartadas": descartes,
            "repetidos_entre_conjuntos": repetidos_entre_conjuntos(conjuntos),
            "grupo_mas_grande": mayor,
            "aviso_grupo_grande": mayor["fraccion"] > FRACCION_GRUPO_GRANDE,
            "cuentas": _cuentas(crudas, completas, mapa_datos),
        }
        _escribir_json(temporal / "manifiesto.json", manifiesto)
        if salida.exists():
            salida.rmdir()  # solo si está vacía: ya se comprobó
        os.replace(temporal, salida)
    except BaseException:
        shutil.rmtree(temporal, ignore_errors=True)
        raise
    return manifiesto
