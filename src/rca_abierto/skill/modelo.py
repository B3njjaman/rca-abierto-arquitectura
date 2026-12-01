"""Clasificador local (TF-IDF + regresión logística) y buscador de parecidos. Se entrena solo con entrenamiento."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .normalizar import clave_ubicacion

CAMPOS_FILA = ("id", "texto", "ubicacion", "clave_ubicacion", "tipo", "subtipo", "resolucion")


def texto_entrada(texto: str, clave: str) -> str:
    """El texto más un token con la clave de ubicación."""
    return f"{texto} ubic_{clave.replace(' ', '_')}"


def _entradas(filas: list[dict]) -> list[str]:
    return [texto_entrada(f["texto"], f["clave_ubicacion"]) for f in filas]


def _crear_vectorizador():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion

    return FeatureUnion([
        ("palabras", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)),
        ("caracteres", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, lowercase=True)),
    ])


def _matriz(vectorizador, entradas: list[str]):
    from sklearn.preprocessing import normalize

    return normalize(vectorizador.transform(entradas))


def _clasificador(etiquetas: list[str]):
    from sklearn.dummy import DummyClassifier
    from sklearn.linear_model import LogisticRegression

    if len(set(etiquetas)) < 2:
        return DummyClassifier(strategy="most_frequent")
    return LogisticRegression(class_weight="balanced", max_iter=2000)


def mejor_par(clases_tipo, clases_subtipo, proba_tipo, proba_subtipo,
              combinaciones: list[tuple[str, str]], con_puntaje: bool = False) -> tuple[list, int]:
    """Por fila, la combinación permitida que maximiza P(tipo)·P(subtipo).

    Devuelve los pares y cuántas filas habrían recibido, por separado, una combinación no permitida.
    Con `con_puntaje`, cada par trae además ese producto: (tipo, subtipo, P) y el conteo queda en 0.
    """
    import numpy as np

    combinaciones = sorted(combinaciones)
    indice_tipo = {c: i for i, c in enumerate(clases_tipo)}
    indice_subtipo = {c: i for i, c in enumerate(clases_subtipo)}
    ti = np.array([indice_tipo[t] for t, _ in combinaciones])
    si = np.array([indice_subtipo[s] for _, s in combinaciones])
    puntajes = proba_tipo[:, ti] * proba_subtipo[:, si]
    elegidos = puntajes.argmax(axis=1)  # empates: la primera en orden alfabético
    if con_puntaje:
        return [(*combinaciones[i], float(puntajes[f, i])) for f, i in enumerate(elegidos)], 0
    permitidas = set(combinaciones)
    no_permitidos = sum(
        (clases_tipo[a], clases_subtipo[b]) not in permitidas
        for a, b in zip(proba_tipo.argmax(axis=1), proba_subtipo.argmax(axis=1))
    )
    return [combinaciones[i] for i in elegidos], int(no_permitidos)


@dataclass
class Modelo:
    vectorizador: object
    clf_tipo: object
    clf_subtipo: object
    combinaciones: list[tuple[str, str]]

    def predecir_par(self, filas: list[dict]) -> tuple[list[tuple[str, str]], int]:
        """Pares (tipo, subtipo) permitidos y cuántas veces la predicción por separado no lo era."""
        x = _matriz(self.vectorizador, _entradas(filas))
        return mejor_par(self.clf_tipo.classes_, self.clf_subtipo.classes_, self.clf_tipo.predict_proba(x),
                         self.clf_subtipo.predict_proba(x), self.combinaciones)

    def predecir_par_con_probabilidad(self, filas: list[dict]) -> list[tuple[str, str, float]]:
        """Por fila, el par permitido que maximiza P(tipo)·P(subtipo) y ese producto."""
        if not filas:
            return []
        x = _matriz(self.vectorizador, _entradas(filas))
        pares, _ = mejor_par(self.clf_tipo.classes_, self.clf_subtipo.classes_, self.clf_tipo.predict_proba(x),
                             self.clf_subtipo.predict_proba(x), self.combinaciones, con_puntaje=True)
        return pares

    def predecir(self, filas: list[dict]) -> tuple[list[str], list[str]]:
        """Devuelve (tipos, subtipos) para filas con `texto` y `clave_ubicacion`."""
        x = _matriz(self.vectorizador, _entradas(filas))
        return list(self.clf_tipo.predict(x)), list(self.clf_subtipo.predict(x))


@dataclass
class Buscador:
    vectorizador: object
    matriz: object
    filas: list[dict]

    def parecidos(self, texto: str, ubicacion: str, k: int = 5) -> list[dict]:
        """Las k filas de entrenamiento más parecidas por coseno, con su similitud."""
        import numpy as np

        if not self.filas:
            return []
        clave = clave_ubicacion(ubicacion)
        x = _matriz(self.vectorizador, [texto_entrada(texto, clave)])
        similitudes = (self.matriz @ x.T).toarray().ravel()
        orden = np.argsort(-similitudes, kind="stable")[:k]
        return [{**self.filas[i], "similitud": round(float(similitudes[i]), 4)} for i in orden]


def entrenar(filas_entrenamiento: list[dict]) -> tuple[Modelo, Buscador]:
    if not filas_entrenamiento:
        raise ValueError("no hay filas de entrenamiento")
    vectorizador = _crear_vectorizador()
    vectorizador.fit(_entradas(filas_entrenamiento))
    x = _matriz(vectorizador, _entradas(filas_entrenamiento))
    tipos = [f["tipo"] for f in filas_entrenamiento]
    subtipos = [f["subtipo"] for f in filas_entrenamiento]
    clf_tipo = _clasificador(tipos).fit(x, tipos)
    clf_subtipo = _clasificador(subtipos).fit(x, subtipos)
    filas = [{c: f.get(c, "") for c in CAMPOS_FILA} for f in filas_entrenamiento]
    combinaciones = sorted({(f["tipo"], f["subtipo"]) for f in filas_entrenamiento})
    return Modelo(vectorizador, clf_tipo, clf_subtipo, combinaciones), Buscador(vectorizador, x, filas)


def guardar(carpeta: Path, modelo: Modelo, buscador: Buscador) -> None:
    import joblib

    carpeta.mkdir(parents=True, exist_ok=True)
    joblib.dump(modelo.vectorizador, carpeta / "vectorizador.joblib")
    joblib.dump(modelo.clf_tipo, carpeta / "tipo.joblib")
    joblib.dump(modelo.clf_subtipo, carpeta / "subtipo.joblib")
    (carpeta / "combinaciones.json").write_text(
        json.dumps(modelo.combinaciones, ensure_ascii=False), encoding="utf-8")
    joblib.dump({"matriz": buscador.matriz, "filas": buscador.filas}, carpeta / "buscador.joblib")


def cargar(carpeta: Path) -> tuple[Modelo, Buscador]:
    import joblib

    vectorizador = joblib.load(carpeta / "vectorizador.joblib")
    combinaciones = [tuple(c) for c in json.loads((carpeta / "combinaciones.json").read_text(encoding="utf-8"))]
    modelo = Modelo(vectorizador, joblib.load(carpeta / "tipo.joblib"), joblib.load(carpeta / "subtipo.joblib"),
                    combinaciones)
    datos = joblib.load(carpeta / "buscador.joblib")
    return modelo, Buscador(vectorizador, datos["matriz"], datos["filas"])
