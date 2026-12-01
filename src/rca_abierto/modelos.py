from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

_ID_DE_TIMBRE = re.compile(r"t\d{3,}")


@dataclass
class Crudo:
    """Un bloque de texto tal como sale de una página, antes de limpiar y coser."""

    id: str
    pagina: int
    y0: float
    y1: float
    texto: str
    en_tabla: bool = False  # el bloque está en una celda de una tabla con bordes dibujados
    x0: float = 0.0  # límites horizontales: sirven para emparejar bloques por columna entre páginas
    x1: float = 595.0
    celda_arriba: float | None = None  # borde de arriba de la celda dibujada que lo contiene: identifica la fila
    celda_izquierda: float | None = None  # borde izquierdo de esa celda: identifica la columna
    invisible: bool = False  # letra de menos de 3 puntos: no se ve en la página (el sello de una firma digital)
    letra_blanca: bool = False  # el texto no se ve porque la letra es blanca (con invisible=True)
    celda_columna: int | None = None  # lugar de ese borde entre los verticales dibujados de su tabla (desde 1)
    fila_dibujada: bool = True  # la celda tiene un borde de arriba dibujado; si no, no se sabe dónde empieza la fila


@dataclass
class Eliminado:
    """Algo que se quitó del documento. Nada desaparece sin quedar registrado."""

    id: str
    pagina: int
    texto: str
    motivo: str


@dataclass
class Bloque:
    """Un párrafo, ítem o tramo de texto con ID estable.

    El ID es el del primer bloque crudo que lo compone, así que no cambia cuando
    se le une otro bloque.
    """

    id: str
    pagina_inicio: int
    pagina_fin: int
    texto: str
    partes: list[str]
    # Cada unión, entre páginas o dentro de una, con el motivo en palabras: {"a": crudo, "b": crudo, "motivo": ...}.
    # Sirve para que una persona revise por qué el código unió y lo corrija si está mal.
    uniones: list[dict[str, str]] = field(default_factory=list)
    # Si es una celda de tabla: la fila ("p003-f04", la de la página donde empieza) y la columna (1, 2…).
    # Las celdas con la misma fila son una fila del PDF, por ejemplo "Vida útil" | "43 años.".
    fila: str | None = None
    columna: int | None = None


@dataclass
class Duda:
    """Un corte de página que el código no se atreve a decidir solo."""

    id: str
    bloque_a: str
    bloque_b: str
    regla: str  # lo que el código cree: "misma" o "distinta"
    motivo: str
    decision: str | None = None  # "unir" o "separar", la pone una persona


@dataclass
class Casilla:
    """Una marca (X) que el texto lineal no asocia a su opción: se recupera por posición."""

    id: str
    pagina: int
    bloque_marca: str  # el bloque que contiene la marca, tal como está en el documento
    opcion: str  # el texto de la opción que tiene la marca justo encima
    bloque_opcion: str
    opciones: list[str]  # las opciones de esa misma línea, por ejemplo ["Si", "No"]


@dataclass
class Timbre:
    """Texto que la página trae como imagen dentro de un campo de firma: el número y la fecha de la resolución.

    El PDF no lo trae como texto y ningún modelo lo transcribe (decisión 0002): lo escribe una persona.
    """

    id: str
    pagina: int
    x0: float
    y0: float
    x1: float
    y1: float
    campo: str  # nombre del campo de firma que lo contiene
    texto: str | None = None  # lo que escribió la persona que revisa
    descartado: bool = False  # la persona vio que la imagen no trae texto (un adorno, una raya)

    def __post_init__(self) -> None:
        # El id se usa como nombre de archivo (paginas/t001.png) y en una URL: no puede traer rutas.
        if not isinstance(self.id, str) or not _ID_DE_TIMBRE.fullmatch(self.id):
            raise ValueError(f"id de timbre inválido: {self.id!r}")


@dataclass
class Documento:
    fuente: str
    sha256_pdf: str
    n_paginas: int
    paginas_sin_texto: list[int] = field(default_factory=list)
    bloques: list[Bloque] = field(default_factory=list)
    eliminados: list[Eliminado] = field(default_factory=list)
    dudas: list[Duda] = field(default_factory=list)
    casillas: list[Casilla] = field(default_factory=list)
    timbres: list[Timbre] = field(default_factory=list)

    def a_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def desde_dict(cls, datos: dict) -> Documento:
        return cls(
            fuente=datos["fuente"],
            sha256_pdf=datos["sha256_pdf"],
            n_paginas=datos["n_paginas"],
            paginas_sin_texto=list(datos["paginas_sin_texto"]),
            bloques=[Bloque(**b) for b in datos["bloques"]],
            eliminados=[Eliminado(**e) for e in datos["eliminados"]],
            dudas=[Duda(**d) for d in datos["dudas"]],
            casillas=[Casilla(**c) for c in datos.get("casillas", [])],
            timbres=[Timbre(**t) for t in datos.get("timbres", [])],
        )
