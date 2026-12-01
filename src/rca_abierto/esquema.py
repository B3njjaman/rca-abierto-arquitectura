"""Apartados de la RCA: el árbol que arman las marcas de numeración (decisión 0012).

Cada bloque que empieza con una marca abre un apartado: las partes (VISTOS, CONSIDERANDO,
RESUELVO), los ordinales (4°), los numerales (4.3, 4.3.1), las letras (a), las subletras (a.1)
y los romanos (ii). Lo que sigue sin marca va dentro del último apartado abierto. Una marca
cierra los apartados abiertos más profundos que ella: «b)» cierra «a)» y sus subletras.

Ningún texto cambia: el árbol solo dice dentro de qué apartado va cada bloque. En una RCA real
la sangría no sirve (todos los párrafos empiezan en el mismo margen), así que la jerarquía sale
de las marcas y de que cada serie siga en orden. Una marca dentro de una tabla no arma el árbol.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .modelos import Bloque

_PARTE = re.compile(r"^(VISTOS?|CONSIDERANDO|RESUELVO)\s*:?\s*$")
_COMILLAS = "“\"«'‘"
# El orden importa: «i)» puede ser una letra (después de «h)») o el primer romano.
_MARCAS = (
    ("ordinal", re.compile(r"^(\d{1,2})\s*[°º]\.?\s")),
    ("numeral", re.compile(r"^(\d{1,2}(?:\.\d{1,2})+)\.?\s")),
    ("subletra", re.compile(r"^([a-z]\.\d{1,2})\)\s")),
    ("letra", re.compile(r"^([a-z])\)\s")),
    ("romano", re.compile(r"^(i{1,3}|iv|vi{0,3}|ix|x)\)\s")),
)
# Una viñeta: el guion o el guion largo, con espacio o pegado a una mayúscula («-Se instalará…»),
# o sola en su línea (el texto sigue en otra línea de PyMuPDF). «-5 °C» o «-2017)» no lo son.
# Los puntos de lista («•», «▪», «●») no se confunden con un signo: son viñeta aunque vayan pegados.
_VINETA = re.compile(r"^(?:[•▪●]|[-–—](?:\s|$|(?=[A-ZÁÉÍÓÚÑÜ])))")
_ROMANOS = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x")
_PRIMERO = {"ordinal": "1", "letra": "a", "romano": "i"}
_SUBAPARTADOS = ("subletra", "romano")  # los que pueden dejar párrafos en duda al final de una letra
LARGO_DE_TITULO = 90
DECISIONES = ("padre", "sub")


@dataclass
class Apartado:
    id: str  # a001, a002… en orden de lectura
    tipo: str  # parte, ordinal, numeral, letra, subletra o romano
    marca: str  # como se muestra: «CONSIDERANDO», «4°», «4.3», «a)», «a.1)», «ii)»
    bloque: str  # el bloque que lo abre
    pagina: int
    titulo: str  # el comienzo de ese bloque, para el índice; el texto completo está en el bloque
    padre: str | None
    hijos: list[str] = field(default_factory=list)


@dataclass
class DudaDeApartado:
    """Párrafos después del último subapartado de una letra: ¿siguen en él o vuelven a la letra?

    Pasa con «No se considera modificar…» después de a.2): el código no sabe si habla de la
    etapa 2 o del plan minero entero. Mientras nadie decide, vuelven a la letra.
    """

    bloque: str  # el primero de esos párrafos: identifica la duda
    bloques: list[str]
    sub: str  # el apartado del último subapartado (a.2)
    padre: str  # el de su letra (a)
    motivo: str
    decision: str | None = None  # "padre" o "sub", la pone una persona


@dataclass
class Aviso:
    """Algo raro en la numeración que no impide armar el árbol, pero conviene mirar."""

    bloque: str
    tipo: str  # "salto" (falta un número o una letra de la serie) o "sin_padre"
    motivo: str


@dataclass
class Esquema:
    apartados: list[Apartado]
    ruta: dict[str, list[str]]  # bloque -> ids de sus apartados, del más general al más específico
    dudas: list[DudaDeApartado]
    avisos: list[Aviso]

    def a_dict(self) -> dict:
        return asdict(self)


def es_vineta(texto: str) -> bool:
    """El texto empieza con una viñeta."""
    return bool(_VINETA.match(texto.lstrip(_COMILLAS)))


def es_marca(texto: str) -> bool:
    """El texto empieza con una marca de apartado («k.2) », «2°. », «4.3 »), no con una viñeta."""
    t = texto.lstrip(_COMILLAS)
    return any(rx.match(t) for _, rx in _MARCAS)


def empieza_item(texto: str) -> bool:
    """El texto empieza con una marca de apartado o con una viñeta («- » o «-Se»)."""
    t = texto.lstrip(_COMILLAS)
    return bool(_VINETA.match(t)) or any(rx.match(t) for _, rx in _MARCAS)


def armar(bloques: list[Bloque], decisiones: dict[str, str] | None = None) -> Esquema:
    """El árbol de apartados de los bloques, en orden de lectura, con las decisiones de una persona."""
    decisiones = {k: v for k, v in (decisiones or {}).items() if v}
    invalidas = [v for v in decisiones.values() if v not in DECISIONES]
    if invalidas:
        raise ValueError(f"decisión de apartado inválida '{invalidas[0]}': debe ser 'padre' o 'sub'")
    arbol = _Arbol()
    for b in bloques:
        arbol.agregar(b)
    return arbol.terminar(decisiones)


class _Arbol:
    def __init__(self) -> None:
        self.apartados: list[Apartado] = []
        self.por_id: dict[str, Apartado] = {}
        self.pila: list[Apartado] = []  # los apartados abiertos, del más general al más específico
        self.lugar: dict[str, str | None] = {}  # bloque -> el apartado donde va
        self.orden: list[str] = []
        self.texto: dict[str, str] = {}
        self.tabla: set[str] = set()
        self.avisos: list[Aviso] = []

    # ---- armar ----

    def agregar(self, b: Bloque) -> None:
        self.orden.append(b.id)
        self.texto[b.id] = b.texto
        texto = b.texto.strip()
        if b.fila:  # una tabla va entera al apartado abierto: sus marcas no arman el árbol
            self.tabla.add(b.id)
            return self._dejar(b.id)
        parte = _PARTE.match(texto)
        if parte:
            self.pila = []
            return self._abrir("parte", parte.group(1), b)
        marcas = _marcas(texto)
        if not marcas:
            return self._dejar(b.id)
        if self._continuar_serie(marcas, b):
            return
        tipo, valor = marcas[0]
        if tipo == "numeral":
            return self._numeral(valor, b)
        if tipo == "subletra":
            return self._subletra(valor, b)
        primeras = [(t, v) for t, v in marcas if _PRIMERO.get(t) == v]
        if primeras:  # el primero de una serie abre una lista dentro del apartado abierto
            return self._abrir(*primeras[0], b)
        self._salto(tipo, valor, b)

    def _continuar_serie(self, marcas: list[tuple[str, str]], b: Bloque) -> bool:
        """El valor sigue a un apartado abierto de su tipo («5°» después de «4°»): es su hermano.

        Gana la serie abierta más profunda: dentro de «u)», «v)» después de «iv)» sigue los romanos.
        """
        for k in range(len(self.pila) - 1, -1, -1):
            abierto = self.pila[k]
            for tipo, valor in marcas:
                if abierto.tipo == tipo and _siguiente(tipo, _valor(abierto)) == valor:
                    del self.pila[k:]
                    self._abrir(tipo, valor, b)
                    return True
        return False

    def _numeral(self, valor: str, b: Bloque) -> None:
        """«4.3.1» va dentro de «4.3»; «4.3» va dentro de «4.» o del ordinal «4°»."""
        ruta = valor.split(".")
        k = next((k for k in range(len(self.pila) - 1, -1, -1) if _es_padre_de_numeral(self.pila[k], ruta)), None)
        if k is None:
            self.avisos.append(Aviso(b.id, "sin_padre", f"el numeral {valor} no tiene abierto el apartado {'.'.join(ruta[:-1])}"))
            return self._dejar(b.id)
        hermanos = [self.por_id[h] for h in self.pila[k].hijos if self.por_id[h].tipo == "numeral"]
        esperado = int(_valor(hermanos[-1]).split(".")[-1]) + 1 if hermanos else 1
        if int(ruta[-1]) != esperado:
            antes = hermanos[-1].marca if hermanos else self.pila[k].marca
            self.avisos.append(Aviso(b.id, "salto", f"después de {antes} viene {valor}"))
        del self.pila[k + 1:]
        self._abrir("numeral", valor, b)

    def _subletra(self, valor: str, b: Bloque) -> None:
        """«a.1)» va dentro de la letra «a)» abierta."""
        letra = valor.split(".")[0]
        k = next((k for k in range(len(self.pila) - 1, -1, -1)
                  if self.pila[k].tipo == "letra" and _valor(self.pila[k]) == letra), None)
        if k is None:
            self.avisos.append(Aviso(b.id, "sin_padre", f"{valor}) no tiene abierta la letra {letra})"))
            return self._dejar(b.id)
        hermanas = [self.por_id[h] for h in self.pila[k].hijos if self.por_id[h].tipo == "subletra"]
        esperado = int(_valor(hermanas[-1]).split(".")[1]) + 1 if hermanas else 1
        if int(valor.split(".")[1]) != esperado:
            antes = hermanas[-1].marca if hermanas else self.pila[k].marca
            self.avisos.append(Aviso(b.id, "salto", f"después de {antes} viene {valor})"))
        del self.pila[k + 1:]
        self._abrir("subletra", valor, b)

    def _salto(self, tipo: str, valor: str, b: Bloque) -> None:
        """Falta un número o una letra de la serie: va junto al anterior de su tipo y queda el aviso."""
        k = next((k for k in range(len(self.pila) - 1, -1, -1) if self.pila[k].tipo == tipo), None)
        anterior = self.pila[k] if k is not None else None
        esperado = _siguiente(tipo, _valor(anterior)) if anterior else _PRIMERO[tipo]
        if esperado is None:  # después de «z)» o «x)» la serie no sigue
            motivo = f"la serie terminó en {anterior.marca} y viene {_como_marca(tipo, valor)}"
        else:
            motivo = f"se esperaba {_como_marca(tipo, esperado)} y viene {_como_marca(tipo, valor)}"
        if anterior and esperado and _contiene_marca(self.texto[anterior.bloque], tipo, esperado):
            motivo += f"; el {_como_marca(tipo, esperado)} está dentro del bloque {anterior.bloque}"
        self.avisos.append(Aviso(b.id, "salto", motivo))
        if k is not None:
            del self.pila[k:]
        self._abrir(tipo, valor, b)

    def _abrir(self, tipo: str, valor: str, b: Bloque) -> None:
        padre = self.pila[-1] if self.pila else None
        apartado = Apartado(id=f"a{len(self.apartados) + 1:03d}", tipo=tipo, marca=_como_marca(tipo, valor),
                            bloque=b.id, pagina=b.pagina_inicio, titulo=_titulo(b.texto),
                            padre=padre.id if padre else None)
        if padre:
            padre.hijos.append(apartado.id)
        self.apartados.append(apartado)
        self.por_id[apartado.id] = apartado
        self.pila.append(apartado)
        self.lugar[b.id] = apartado.id

    def _dejar(self, bloque: str) -> None:
        self.lugar[bloque] = self.pila[-1].id if self.pila else None

    # ---- terminar ----

    def terminar(self, decisiones: dict[str, str]) -> Esquema:
        dudas = self._dudas(decisiones)
        for duda in dudas:
            if (duda.decision or "padre") == "padre":
                for bloque in duda.bloques:
                    self.lugar[bloque] = duda.padre
        return Esquema(apartados=self.apartados, ruta={b: self._ruta(self.lugar[b]) for b in self.orden},
                       dudas=dudas, avisos=self.avisos)

    def _dudas(self, decisiones: dict[str, str]) -> list[DudaDeApartado]:
        """Los párrafos que siguen al último subapartado de cada letra, si los hay.

        El último subapartado es el más profundo de la cadena de últimos hijos que son subletras o
        romanos: en a) › a.1) › ii), los párrafos que siguen a ii) pueden ser de ii) o de la letra a).
        Si ese último tiene hijos de otro tipo (una lista de letras dentro de a.1), lo que sigue es
        de ellos y no hay nada que preguntar.
        """
        dudas: list[DudaDeApartado] = []
        for letra in (a for a in self.apartados if a.tipo == "letra"):
            ultimo = letra
            while ultimo.hijos and self.por_id[ultimo.hijos[-1]].tipo in _SUBAPARTADOS:
                ultimo = self.por_id[ultimo.hijos[-1]]
            if ultimo is letra or ultimo.hijos:
                continue
            propios = [b for b in self.orden if self.lugar[b] == ultimo.id and b != ultimo.bloque]
            inicio = next((i for i, b in enumerate(propios) if self._es_parrafo(b)), None)
            if inicio is None:
                continue
            cola = propios[inicio:]
            dudas.append(DudaDeApartado(
                bloque=cola[0], bloques=cola, sub=ultimo.id, padre=letra.id, decision=decisiones.get(cola[0]),
                motivo=f"{_parrafos(len(cola))} después de {ultimo.marca}: ¿siguen en {ultimo.marca} o vuelven a {letra.marca}?",
            ))
        return dudas

    def _es_parrafo(self, bloque: str) -> bool:
        return bloque not in self.tabla and not _VINETA.match(self.texto[bloque].lstrip(_COMILLAS))

    def _ruta(self, apartado: str | None) -> list[str]:
        ruta: list[str] = []
        while apartado:
            ruta.append(apartado)
            apartado = self.por_id[apartado].padre
        return ruta[::-1]


def _marcas(texto: str) -> list[tuple[str, str]]:
    t = texto.lstrip(_COMILLAS)
    return [(tipo, m.group(1)) for tipo, rx in _MARCAS if (m := rx.match(t))]


def _valor(apartado: Apartado) -> str:
    return apartado.marca.rstrip("°)") if apartado.tipo != "parte" else apartado.marca


def _siguiente(tipo: str, valor: str) -> str | None:
    if tipo == "ordinal":
        return str(int(valor) + 1)
    if tipo == "letra":
        return chr(ord(valor) + 1) if valor < "z" else None
    if tipo == "romano":
        i = _ROMANOS.index(valor)
        return _ROMANOS[i + 1] if i + 1 < len(_ROMANOS) else None
    return None


def _es_padre_de_numeral(apartado: Apartado, ruta: list[str]) -> bool:
    if apartado.tipo == "numeral":
        return _valor(apartado).split(".") == ruta[:-1]
    return len(ruta) == 2 and apartado.tipo == "ordinal" and _valor(apartado) == ruta[0]


def _como_marca(tipo: str, valor: str | None) -> str:
    if tipo == "ordinal":
        return f"{valor}°"
    if tipo in ("letra", "subletra", "romano"):
        return f"{valor})"
    return str(valor)


def _contiene_marca(texto: str, tipo: str, valor: str) -> bool:
    """La marca que falta está en medio del bloque anterior: dos ítems quedaron en un mismo bloque."""
    patron = {"ordinal": rf"\s{re.escape(valor)}\s*[°º]\.?\s", "letra": rf"\s{re.escape(valor)}\)\s",
              "romano": rf"\s{re.escape(valor)}\)\s"}[tipo]
    return re.search(patron, texto) is not None


def _titulo(texto: str) -> str:
    texto = " ".join(texto.split())
    if len(texto) <= LARGO_DE_TITULO:
        return texto
    corte = texto[:LARGO_DE_TITULO].rsplit(" ", 1)[0].rstrip(" ,;:")
    return corte + "…"


def _parrafos(n: int) -> str:
    return "1 párrafo" if n == 1 else f"{n} párrafos"
