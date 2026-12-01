"""Perfiles de etiquetado (decisión 0016).

- El *público* viene en el paquete: vocabulario con fuente legal (DS 40/2012) e
  instrucciones con ejemplos de RCAs públicas. Puede ir a cualquier modelo.
- El *privado* de una organización es la carpeta que arma `rca-abierto skill construir`,
  fuera del repositorio. Sus etiquetas y ejemplos solo salen del equipo hacia un
  proveedor si el manifiesto trae el permiso escrito de quien es dueño de la planilla.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import date
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

PUBLICO = "publico"
VOCABULARIO = "vocabulario.json"
INSTRUCCIONES = "SKILL.md"
MANIFIESTO = "manifiesto.json"
CAMPOS_PERMISO = ("proveedor", "fecha", "autorizo", "documento")  # documento: dónde consta el permiso (correo, acta)


@dataclass(frozen=True)
class Perfil:
    nombre: str
    version: str
    publico: bool
    origen: str  # "paquete" o la carpeta del perfil privado
    instrucciones: str  # el SKILL.md; vacío si el perfil privado todavía no lo tiene
    tipos: tuple[str, ...]
    subtipos: tuple[str, ...]
    combinaciones: frozenset[tuple[str, str]]
    sha256_vocabulario: str
    sha256_instrucciones: str = ""
    sha256_modelo: str = ""  # archivos de modelo/ del perfil privado; vacío si no tiene
    descripciones: dict[str, dict] = field(default_factory=dict)  # id -> etiqueta, cita y definición (público)
    permisos: tuple[dict, ...] = ()  # permisos escritos para mandar datos a un proveedor (privado)
    skill_aprobada: bool = False  # el SKILL.md actual lo aprobó una persona (privado); ver `skill aprobar`

    def permitido(self, tipo: str | None, subtipo: str | None) -> bool:
        return (tipo, subtipo) in self.combinaciones

    def puede_ir_a(self, proveedor: str) -> bool:
        """¿Se pueden mandar las instrucciones, el vocabulario y los ejemplos de este perfil a ese proveedor?

        Un perfil privado necesita dos cosas: un permiso escrito válido para ese proveedor y que una persona haya
        aprobado el SKILL.md que hay ahora (si se editó después de aprobarlo, hay que aprobarlo de nuevo).
        """
        if self.publico:
            return True
        if not self.skill_aprobada:
            return False
        return any(p["proveedor"].lower() == _visible(proveedor).lower() for p in self.permisos)

    def resumen(self) -> dict:
        """Lo que se anota en etiquetas.json para saber con qué perfil se etiquetó."""
        return {"nombre": self.nombre, "version": self.version, "publico": self.publico, "origen": self.origen,
                "sha256_vocabulario": self.sha256_vocabulario, "sha256_instrucciones": self.sha256_instrucciones,
                "sha256_modelo": self.sha256_modelo}


def desde_resumen(resumen: dict) -> Perfil:
    """Vuelve a cargar el perfil con que se etiquetó y comprueba que no cambió (vocabulario, instrucciones, modelo)."""
    publico, origen = resumen.get("publico"), resumen.get("origen")
    if publico is True and origen == "paquete":
        perfil = cargar(PUBLICO)
    elif publico is False and isinstance(origen, str) and origen not in ("paquete", PUBLICO) and Path(origen).is_absolute():
        perfil = cargar(Path(origen))
    else:
        raise ValueError(f"resumen de perfil incoherente (publico={publico!r}, origen={origen!r})")
    if perfil.publico is not publico:
        raise ValueError("resumen de perfil incoherente: no coincide si es público")
    for campo, que in (("sha256_vocabulario", "el vocabulario"), ("sha256_instrucciones", "las instrucciones"),
                       ("sha256_modelo", "el modelo")):
        if getattr(perfil, campo) != resumen.get(campo):
            raise ValueError(f"{que} del perfil «{perfil.nombre}» cambió desde que se etiquetó: "
                             "vuelve a etiquetar o usa la versión con que se etiquetó")
    return perfil


def cargar(nombre_o_carpeta: str | Path) -> Perfil:
    """«publico» carga el perfil del paquete; cualquier otra cosa es la carpeta de un perfil privado."""
    if str(nombre_o_carpeta) == PUBLICO:
        base = resources.files("rca_abierto.perfiles").joinpath(PUBLICO)
        crudo = base.joinpath(VOCABULARIO).read_bytes()
        instrucciones = base.joinpath(INSTRUCCIONES).read_text(encoding="utf-8")
        return _desde_vocabulario(json.loads(crudo.decode("utf-8")), crudo, instrucciones, publico=True,
                                  origen="paquete", nombre=PUBLICO, permisos=())
    carpeta = Path(nombre_o_carpeta)
    ruta = carpeta / VOCABULARIO
    if not ruta.is_file():
        raise ValueError(f"{carpeta} no es un perfil: falta {VOCABULARIO}")
    crudo = ruta.read_bytes()
    manifiesto = _leer_manifiesto(carpeta)
    instrucciones_ruta = carpeta / INSTRUCCIONES
    instrucciones = instrucciones_ruta.read_text(encoding="utf-8") if instrucciones_ruta.is_file() else ""
    nombre = manifiesto.get("organizacion") or carpeta.parent.name or carpeta.name
    return _desde_vocabulario(json.loads(crudo.decode("utf-8")), crudo, instrucciones, publico=False,
                              origen=str(carpeta.resolve()), nombre=str(nombre), sha256_modelo=_huella_modelo(carpeta),
                              permisos=_permisos(manifiesto.get("permiso_proveedores", "")),
                              version=str(manifiesto.get("version", "")),
                              skill_aprobada=_skill_aprobada(carpeta, manifiesto))


SKILL_APROBADA = "aprobado"


def huella_skill_md(carpeta: Path) -> str:
    """sha256 del SKILL.md tal como está en disco; vacío si no existe."""
    ruta = carpeta / INSTRUCCIONES
    return hashlib.sha256(ruta.read_bytes()).hexdigest() if ruta.is_file() else ""


def _skill_aprobada(carpeta: Path, manifiesto: dict) -> bool:
    """El manifiesto dice «aprobado», nombra a quien aprobó y la huella coincide con el SKILL.md de ahora."""
    huella = huella_skill_md(carpeta)
    return bool(manifiesto.get("skill_md") == SKILL_APROBADA and _visible(manifiesto.get("aprobado_por"))
                and huella and manifiesto.get("sha256_skill_md") == huella)


def _leer_manifiesto(carpeta: Path) -> dict:
    ruta = carpeta / MANIFIESTO
    if not ruta.is_file():
        raise ValueError(f"{carpeta} no es un perfil privado: falta {MANIFIESTO}")
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, dict):
        raise ValueError(f"{MANIFIESTO} no es un objeto JSON")
    return datos


def _visible(valor) -> str:
    """El texto sin caracteres invisibles (de control, de formato como el espacio de ancho cero) ni espacios sobrantes."""
    if not isinstance(valor, str):
        return ""
    limpio = "".join(c for c in valor if unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn"))
    return " ".join(limpio.split())


def _permiso_valido(p) -> dict | None:
    """Un permiso cuenta solo si dice a qué proveedor, cuándo (fecha ISO no futura), quién lo autorizó y dónde consta.

    Validar texto no prueba que quien autoriza sea dueño de la planilla: eso lo responde quien firma el manifiesto.
    Lo que el código sí impide es que un campo de relleno («no es fecha», un espacio invisible) abra la puerta.
    """
    if not isinstance(p, dict):
        return None
    campos = {c: _visible(p.get(c)) for c in CAMPOS_PERMISO}
    if not all(campos.values()):
        return None
    try:
        fecha = date.fromisoformat(campos["fecha"])
    except ValueError:
        return None
    if fecha > date.today() or sum(c.isalpha() for c in campos["autorizo"]) < 2:
        return None
    return campos


def _permisos(valor) -> tuple[dict, ...]:
    """Los permisos válidos del manifiesto. Cualquier otra cosa cuenta como «sin permiso»."""
    candidatos = valor if isinstance(valor, list) else [valor]
    return tuple(p for p in (_permiso_valido(c) for c in candidatos) if p)


def _huella_modelo(carpeta: Path) -> str:
    """Huella de los archivos de modelo/ (nombre y contenido), para saber si el clasificador cambió."""
    modelo = carpeta / "modelo"
    if not modelo.is_dir():
        return ""
    h = hashlib.sha256()
    for ruta in sorted(modelo.rglob("*")):
        if ruta.is_file():
            h.update(ruta.relative_to(modelo).as_posix().encode("utf-8") + b"\0")
            with ruta.open("rb") as f:
                for trozo in iter(lambda: f.read(1 << 20), b""):
                    h.update(trozo)
    return h.hexdigest()


def _desde_vocabulario(datos: dict, crudo: bytes, instrucciones: str, *, publico: bool, origen: str, nombre: str,
                       permisos: tuple[dict, ...], version: str = "", sha256_modelo: str = "",
                       skill_aprobada: bool = False) -> Perfil:
    for clave in ("tipos", "subtipos", "combinaciones"):
        if clave not in datos:
            raise ValueError(f"al vocabulario le falta '{clave}'")
    tipos = tuple(datos["tipos"])
    subtipos = tuple(datos["subtipos"])
    combinaciones = frozenset((c["tipo"], c["subtipo"]) for c in datos["combinaciones"])
    if not tipos or not subtipos or not combinaciones:
        raise ValueError("el vocabulario no trae tipos, subtipos o combinaciones")
    sueltas = [c for c in combinaciones if c[0] not in tipos or c[1] not in subtipos]
    if sueltas:
        # Sin nombrar el par: en un perfil privado son etiquetas de la organización y el error sale por consola.
        raise ValueError(f"el vocabulario trae {len(sueltas)} combinaciones con un tipo o subtipo que no está en él")
    descripciones: dict[str, dict] = {}
    for grupo in ("tipos", "subtipos"):
        for clave, valor in datos[grupo].items():
            if isinstance(valor, dict):
                descripciones[clave] = valor
    return Perfil(
        nombre=nombre, version=version or str(datos.get("version", "")), publico=publico, origen=origen,
        instrucciones=instrucciones, tipos=tipos, subtipos=subtipos, combinaciones=combinaciones,
        sha256_vocabulario=hashlib.sha256(crudo).hexdigest(),
        sha256_instrucciones=hashlib.sha256(instrucciones.encode("utf-8")).hexdigest(), sha256_modelo=sha256_modelo,
        descripciones=descripciones, permisos=permisos,
        skill_aprobada=skill_aprobada,
    )
