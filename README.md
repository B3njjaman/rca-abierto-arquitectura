# rca-abierto · arquitectura

**Cómo pasar una Resolución de Calificación Ambiental (RCA) chilena en PDF a una matriz de compromisos con texto literal, con una persona que firma cada fase.**

Este repositorio contiene solo la arquitectura. No incluye código, datos, RCAs ni planillas.

## Contenido

- [Principios](#principios)
- [El flujo por fases](#el-flujo-por-fases)
- [Fase 1: de PDF a bloques](#fase-1-de-pdf-a-bloques)
- [Fase 2: la cascada de etiquetado](#fase-2-la-cascada-de-etiquetado)
- [El mismo flujo como grafo](#el-mismo-flujo-como-grafo)
- [Perfiles: público y privado](#perfiles-público-y-privado)
- [Medición](#medición)
- [Componentes](#componentes)
- [Archivos entre etapas](#archivos-entre-etapas)
- [Límites del diseño](#límites-del-diseño)
- [Licencia](#licencia)

## Principios

1. **El modelo no escribe el texto.** Elige etiquetas de una lista cerrada por ID de bloque, y el código copia el texto del documento. Así, la literalidad no depende del modelo.
2. **Cada fase termina en una compuerta.** Sin una lectura firmada no corre el etiquetado, y sin etiquetas firmadas no se exporta. Si un archivo cambia después de la firma, la compuerta se cierra.
3. **Nada desaparece en silencio.** Todo lo que se quita del PDF queda listado con su motivo.
4. **Del nivel más barato al más caro.** Primero el código, después un clasificador local, luego un modelo de lenguaje y al final una persona.
5. **Encontrar y clasificar se miden por separado.** Saber si un bloque es un compromiso y saber de qué tipo es son dos problemas distintos.
6. **Los datos de una organización se quedan en su equipo.** Solo salen con permiso escrito y con instrucciones aprobadas por una persona.

## El flujo por fases

```mermaid
flowchart TD
  pdf[/"RCA en PDF"/] --> f1
  subgraph f1["Fase 1 · leer"]
    l1["extraer, limpiar y coser<br/>(código, sin modelo)"] --> l2["revisión página a página<br/>y decisión de cada duda"]
  end
  f1 --> c1{{"compuerta<br/>lectura firmada"}}
  c1 --> f2
  subgraph f2["Fase 2 · etiquetar"]
    e1["cada bloque: compromiso<br/>sí, no o duda; tipo y subtipo"] --> e2["revisión de la cola<br/>y etiquetado a ciegas"]
  end
  f2 --> c2{{"compuerta<br/>etiquetas firmadas"}}
  c2 --> sal["candidatos en CSV y JSON<br/>con el texto literal"]
  sal -.-> f3["Fase 3 · marcar el tramo<br/>exacto de cada compromiso"]

  classDef persona stroke:#d9822b,stroke-width:2px
  classDef pendiente stroke:#888,stroke-dasharray:4 3
  class l2,e2 persona
  class f3 pendiente
```

Naranja: lo hace una persona. Punteado: diseñado, sin construir.

## Fase 1: de PDF a bloques

```mermaid
flowchart TD
  pdf[/"RCA en PDF"/] --> ext["extraer<br/>texto por página con su posición"]
  ext -.->|"página sin texto"| ocr["aviso: necesita OCR"]
  ext --> lim["limpiar<br/>números de página, encabezados y pies<br/>repetidos, texto invisible"]
  lim -.->|"con su motivo"| eli[("eliminados")]
  lim --> cos{{"coser: ¿el bloque que cierra<br/>sigue en el siguiente?"}}
  cos -->|"es evidente"| une["se unen"]
  cos -->|"no está claro"| duda["duda<br/>la decide una persona"]
  cos -->|"no"| sep["quedan separados"]
  une --> tab
  duda --> tab
  sep --> tab
  tab["ubicar en tablas<br/>fila y columna de cada celda"] --> doc[("documento.json<br/>un ID por bloque")]

  classDef persona stroke:#d9822b,stroke-width:2px
  class duda persona
```

- **Costura.** Usa señales del castellano: una frase no termina en «de», «la», «que» ni «N°», y un bloque que sigue en minúscula suele continuar el anterior.
- **Tablas.** Se leen por los bordes que dibuja el PDF y se cosen por columna.
- **Apartados.** El árbol sale de las marcas de numeración («4.3», «a)», «a.1)», «ii)»), sin cambiar el texto.
- **Remisiones.** Una oración como «Para mayor detalle, ver…» se marca dentro del bloque, sin partirlo.
- **Revisión.** Un servidor local muestra la página original junto al texto y lleva a la persona a cada duda. Escucha solo en `127.0.0.1` y exige un token al azar.

## Fase 2: la cascada de etiquetado

```mermaid
flowchart TD
  L[("lectura firmada<br/>bloques con ID")] --> C["1 · Código<br/>título, remisión,<br/>ruta del apartado, lotes"]
  C --> K["2 · Clasificador local<br/>tipo y subtipo<br/>(solo con perfil privado)"]
  K --> H["3 · Modelo de lenguaje<br/>un lote por apartado<br/>etiquetas por ID"]
  H --> V{{"Contabilidad<br/>ids exactos, valores de la lista,<br/>pares permitidos"}}
  V -->|"válido"| P
  V -->|"inválido: se pregunta<br/>de nuevo, con tope"| H
  V -->|"sigue inválido"| P
  P["4 · Persona<br/>revisa la cola y firma"] --> S[("etiquetas firmadas")]

  classDef persona stroke:#d9822b,stroke-width:2px
  classDef modelo stroke:#3b82d6,stroke-width:2px
  class P persona
  class K,H modelo
```

- **Contabilidad.** Cada respuesta debe traer los ids exactos del lote, sin repetidos ni sobrantes, con valores de la lista cerrada y pares de tipo y subtipo permitidos.
- **Qué revisa la persona.** Las dudas, las respuestas con confianza baja, los desacuerdos entre niveles, lo que no tuvo respuesta válida y una muestra sorteada del resto.
- **Texto como dato.** El texto de los bloques va delimitado en el mensaje al modelo, y cualquier instrucción que traiga dentro se ignora.
- **Candidato, no fila.** Un bloque marcado puede traer varios compromisos. Separarlos es la fase 3.

## El mismo flujo como grafo

La fase 2 también corre como grafo de LangGraph, con lotes en paralelo y una pausa en la persona. La lógica está en funciones que no dependen de LangGraph; el grafo solo las orquesta.

```mermaid
flowchart TD
  ini((inicio)) --> pre["preparar"]
  pre --> cl["clasificar_local"]
  cl -->|"un envío por lote"| lo["lote (en paralelo)"]
  cl -->|"sin lotes"| ju["juntar"]
  lo --> ju
  ju --> gu["guardar"]
  gu --> re["revisar_persona<br/>(pausa)"]
  re --> co{{"compuerta_etiquetas"}}
  co -->|"cerrada"| re
  co -->|"abierta"| fin((fin))

  classDef persona stroke:#d9822b,stroke-width:2px
  class re persona
```

## Perfiles: público y privado

| | Perfil público | Perfil privado |
|---|---|---|
| **De dónde sale** | DS 40/2012, Reglamento del SEIA | La matriz de compromisos de la organización |
| **Dónde vive** | Junto al código | En una carpeta de la organización, fuera del repositorio |
| **Qué incluye** | Vocabulario con citas legales e instrucciones | Vocabulario, instrucciones, ejemplos, clasificador local y buscador |
| **Modelo externo** | Se puede usar | Solo con permiso escrito e instrucciones aprobadas |

El perfil público tiene cuatro tipos: norma, condición o exigencia, medida y seguimiento.

El perfil privado se construye y se aprueba así:

```mermaid
flowchart TD
  M[("matriz de la<br/>organización")] --> C["construir<br/>reparte las RCAs por proyecto:<br/>entrenamiento, validación, prueba"]
  C --> P["perfil vN<br/>instrucciones, vocabulario, ejemplos,<br/>clasificador local y buscador"]
  P --> MD{{"medir en validación<br/>(solo cifras)"}}
  MD --> A["una persona lo<br/>revisa y lo aprueba"]
  A --> E["la cascada usa<br/>el perfil aprobado"]
  E --> F["la persona corrige<br/>y firma las etiquetas"]
  F -.-> K["proponer vN+1<br/>con las correcciones firmadas"]
  K -.-> MD

  classDef persona stroke:#d9822b,stroke-width:2px
  classDef pendiente stroke:#888,stroke-dasharray:4 3
  class A,F persona
  class K pendiente
```

Todas las RCAs de un mismo proyecto quedan en el mismo conjunto, para no medir con algo que ya se vio. El clasificador local usa TF-IDF con regresión logística y corre en el equipo. La aprobación guarda la huella de las instrucciones: si cambian, deja de valer.

## Medición

1. **Alinear.** Cruza las filas de una matriz hecha por personas con los bloques de la lectura. Cada fila queda confirmada, ambigua o ausente.
2. **Medir el lector.** Revisa cuántas filas calzan con uno o varios bloques y por qué no calzan las demás.
3. **Medir encontrar.** Usa apartados sorteados que una persona etiquetó completos sin ver la propuesta del modelo, para que esa propuesta no influya en la referencia.
4. **Medir clasificar.** Compara el tipo y el subtipo con la referencia.
5. **Medir la literalidad.** Busca tramos de palabras seguidas iguales y separa las filas exactas de las que traen texto de más, de menos, solo un trozo o nada de la matriz.
6. **Hacer la prueba final.** Se confirma de forma explícita y cada apertura queda registrada.

Las mediciones corren en el equipo, y los comandos muestran solo cifras.

## Componentes

| Componente | Responsabilidad |
|---|---|
| `lectura` | Extrae, limpia y cose el PDF. Entrega bloques con ID. |
| `esquema` | Arma el árbol de apartados con las marcas de numeración. |
| `remisiones` | Detecta remisiones dentro de los bloques. |
| `posiciones` | Ubica cada bloque en su página para mostrarlo en el revisor. |
| `revision` | Guarda las decisiones sobre la lectura y controla su compuerta. |
| `servidor` y `web` | Interfaz local de revisión. |
| `correcciones` y `conversacion` | Guardan los errores que marca la persona y su diagnóstico, sin cambiar el documento. |
| `perfiles` | Cargan el perfil público o uno privado y controlan cuál puede salir del equipo. |
| `etiquetas` | Cascada, formato, contabilidad, revisión, sorteo, evaluación y exportación. |
| `skill` | Construcción, aprobación y medición de perfiles privados, además de la alineación y la literalidad. |
| `modelo` | Llama al modelo de lenguaje y mide cada llamada. |
| `consumo` | Registra tiempo, tokens y costo por paso. |
| `grafo` | Orquesta la fase 2 con LangGraph. |

## Archivos entre etapas

| Archivo | Qué guarda |
|---|---|
| `documento.json` | Bloques con ID y texto sin corregir, además de lo eliminado y su motivo |
| `posiciones.json` | Posición de cada bloque en la página |
| `revision.json` | Decisiones de la persona sobre la lectura |
| `documento.final.json` | Documento con las decisiones aplicadas; de aquí se copia el texto que se exporta |
| `aprobacion.json` | Firma de la lectura |
| `etiquetas.json` | Propuesta de la cascada; la revisión no la modifica |
| `revision_etiquetas.json` | Decisiones de la persona sobre las etiquetas |
| `alineacion.json` | Relación entre las filas de referencia y los bloques, sin textos |
| `consumo.jsonl` | Consumo de cada paso |

## Límites del diseño

- Los PDF escaneados necesitan OCR antes de la lectura.
- En páginas con varias columnas, el orden de lectura puede salir mal.
- Las tablas anidadas y las celdas que ocupan varias filas se aproximan por fila.
- Las firmas no son criptográficas. Las compuertas detectan descuidos y cambios posteriores, pero no impiden una falsificación deliberada.
- La fase 3 y la propuesta automática de nuevas versiones del perfil están diseñadas, pero no construidas.

## Licencia

[MIT](LICENSE), © 2026 Benjamín Campos.
