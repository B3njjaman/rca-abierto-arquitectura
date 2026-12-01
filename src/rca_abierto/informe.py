"""Informe de una carpeta de trabajo: marcas de la persona, diagnósticos del modelo y consumo."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from . import consumo, correcciones


def generar(carpeta: Path) -> str:
    marcas = correcciones.listar(carpeta)
    r = consumo.resumen(carpeta)
    t = r["total"]
    lineas = ["# Informe de la revisión", ""]

    lineas += ["## Consumo", "",
               "| Paso | Quién | Veces | Tokens entrada | Tokens salida | Tokens caché | Costo US$ | Seg. pared | Seg. CPU |",
               "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for etiqueta, f in r["por_etiqueta"].items():
        quien = f["modelo"] if f["tipo"] == "modelo" else "código local"
        lineas.append(f"| {etiqueta} | {quien} | {f['veces']} | {f['tokens_entrada']} | {f['tokens_salida']} | "
                      f"{f['tokens_cache_escritos'] + f['tokens_cache_leidos']} | {f['costo_usd']:.4f} | "
                      f"{f['seg_pared']:.1f} | {f['seg_cpu']:.1f} |")
    lineas.append(f"| **Total** | | {t['llamadas_modelo']} llamadas | {t['tokens_entrada']} | {t['tokens_salida']} | "
                  f"{t['tokens_cache_escritos'] + t['tokens_cache_leidos']} | {t['costo_usd']:.4f} | "
                  f"{t['seg_pared']:.1f} | {t['seg_cpu']:.1f} |")
    lineas += ["", "Los tokens de caché son los que el modelo guarda o reutiliza entre llamadas. "
               "El costo lo informa el CLI de Claude. El tiempo de CPU es solo el del proceso de rca-abierto, "
               "no incluye al modelo, que corre en servidores ajenos.", ""]

    lineas += ["## Marcas de la persona", ""]
    if not marcas:
        lineas.append("Ninguna marca.")
    else:
        por_tipo = Counter(c.tipo for c in marcas)
        for tipo, n in por_tipo.most_common():
            lineas.append(f"- {correcciones.TIPOS[tipo]}: {n}")
        lineas += ["", f"Con diagnóstico del modelo: {sum(1 for c in marcas if c.diagnostico)} de {len(marcas)}.", ""]
        por_causa = Counter(c.diagnostico["causa"] for c in marcas if c.diagnostico)
        if por_causa:
            lineas += ["### Causas según el modelo", ""]
            lineas += [f"- {correcciones.CAUSAS[k]}: {n}" for k, n in por_causa.most_common()]
            lineas += ["", "### Propuestas de mejora (a revisar por una persona)", ""]
            for c in marcas:
                if c.diagnostico:
                    lineas.append(f"- **{c.id}** ({c.objetivo}, pág. {c.pagina}, confianza {c.diagnostico['confianza']}): "
                                  f"{c.diagnostico['propuesta']}")
    return "\n".join(lineas) + "\n"
