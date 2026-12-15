# rca-abierto

**Convierte una Resolución de Calificación Ambiental (RCA) chilena en PDF en una matriz de exigencias en Excel, con el texto literal, apoyo de IA y una persona que revisa y firma.**

El código copia el texto literal del PDF y la IA nunca lo escribe. La IA propone qué es un compromiso, su tipo y las columnas de análisis. El programa valida las listas cerradas y las citas, y una persona revisa el resultado. Este repositorio trae el programa, un PDF inventado para probarlo y la [arquitectura](#arquitectura). No incluye RCAs reales ni datos de ninguna empresa.

## Contenido

- [Usar en Windows sin instalar nada](#usar-en-windows-sin-instalar-nada)
- [Qué IA usar](#qué-ia-usar)
- [La matriz](#la-matriz)
- [La ficha del proyecto](#la-ficha-del-proyecto)
- [Instalar con Python](#instalar-con-python)
- [Usar los comandos](#usar-los-comandos)
- [Datos y privacidad](#datos-y-privacidad)
- [Si algo falla](#si-algo-falla)
- [Arquitectura](#arquitectura)
- [Licencias](#licencias)

## Usar en Windows sin instalar nada

Para Windows de 64 bits. Python viene incluido y no necesitas permisos de administrador. Si es un equipo de trabajo, confirma antes con TI que puedes usarlo.

1. Descarga [rca-abierto-portable-win64.zip](https://github.com/B3njjaman/rca-abierto-arquitectura/releases/latest/download/rca-abierto-portable-win64.zip).
2. Haz clic derecho en el ZIP, elige **Extraer todo…** y usa una carpeta corta, como `Documentos\rca`. No lo abras desde dentro del ZIP.
3. En la carpeta extraída, haz doble clic en **`iniciar.bat`**.
4. Arrastra el PDF a la ventana y presiona Enter. Para probar, usa `ejemplos\rca_ejemplo.pdf`.
5. Se abre el revisor en el navegador. Decide las dudas y recorre cada página con **Revisada y siguiente**. Después abre **Cierre** (arriba a la derecha), presiona **Aplicar decisiones**, escribe tu nombre y presiona **Aprobar lectura**. Vuelve a la ventana y presiona Enter.
6. [Elige la IA](#qué-ia-usar). En el modo **Etiquetas** del revisor, decide los bloques pendientes y recorre también los demás (lee antes el aviso de abajo). Firma en **Cierre** con **Firmar etiquetas** y vuelve a la ventana.
7. Si tienes la [ficha del proyecto](#la-ficha-del-proyecto), arrástrala. Se abre el Excel.

> **Revisa también los «no».** Con IA, el revisor te pide decidir las dudas, las respuestas poco seguras y una muestra. Lo demás se acepta con tu firma. Si la IA dice «no» por error en un bloque que no te pidió revisar, esa exigencia **no llega a la matriz**. Antes de firmar, recorre todos los bloques.

Puedes cerrar la ventana cuando quieras. Para seguir, abre `iniciar.bat`, arrastra el mismo PDF y elige la misma IA: las preguntas que ya se respondieron por completo no se repiten. Los resultados quedan en la carpeta `salida`.

## Qué IA usar

| | 1. Un chat de IA | 2. Una API | 3. Claude Code | 4. Ninguna |
|---|---|---|---|---|
| **Qué necesitas** | Acceso a un chat autorizado | Dirección, modelo y clave de una API compatible con OpenAI (chat completions) | [Claude Code](https://code.claude.com/docs/en/setup) instalado y con la sesión iniciada | Nada |
| **Cómo funciona** | Copias cada pregunta en el chat y pegas la respuesta | Automático | Automático | Decides y completas todo a mano |
| **Qué recibe la IA** | El texto del PDF y la lista de áreas | Lo mismo | Lo mismo | Nada |

**El chat no necesita instalación ni clave.** Se abre una página en tu navegador que te guía. Al empezar te pide abrir un chat nuevo y pegar primero las instrucciones; después pegas cada pregunta en ese mismo chat y devuelves la respuesta a la página. Si abres otro chat, vuelve a pegar las instrucciones: siempre están en la página. Usa un chat por documento. Con una RCA de 33 páginas, las instrucciones tienen unos 11.000 caracteres y la pregunta más larga, unos 12.000. Un reintento con correcciones o un bloque muy largo puede pasar de 15.000: la página muestra el largo de cada mensaje y avisa cuando pasa de esa cifra. Microsoft documenta un límite de 18.000 caracteres por mensaje en Copilot, pero cambia sin aviso y otros chats aceptan menos. No se ha probado en Copilot. Junta varios apartados por pregunta para que copies menos veces: una RCA de unos 700 bloques pide unas 20 preguntas para etiquetar, más una por cada 10 o 12 exigencias para la matriz. El programa revisa cada respuesta y, si algo no sirve, te da una nueva pregunta con la corrección.

La API puede ser de cualquier servicio que autorice tu organización. La clave se escribe sin mostrarse y no se guarda. Para usarla con los comandos, define las variables `RCA_IA_URL`, `RCA_IA_MODELO` y `RCA_IA_CLAVE`. Para Azure OpenAI, usa la URL completa, que termina en `/chat/completions?api-version=…`. La clave va en la cabecera `api-key` si la dirección termina en `azure.com`, en `Ocp-Apim-Subscription-Key` si termina en `azure-api.net` (Azure API Management) y como `Authorization: Bearer` en las demás. Si tu organización usa otra, define `RCA_IA_ENCABEZADO` con `api-key`, `Ocp-Apim-Subscription-Key` o `Authorization` antes de abrir `iniciar.bat`. Mientras espera cada respuesta, la ventana muestra en qué pregunta va y avisa cada 30 segundos si la IA sigue trabajando. La conexión por API solo se ha probado con un servidor de prueba: antes de usarla con una RCA, pruébala con el PDF de ejemplo.

Usa solo una IA que tu organización autorice para ese documento. La calidad depende del modelo. El flujo completo se probó con el PDF de ejemplo de dos formas: con Claude Code y con la página para copiar y pegar, con un programa que enviaba las preguntas a Claude y pegaba las respuestas. Con una RCA de 33 páginas, la página para copiar y pegar se probó en un chat de Claude que conserva la conversación: 19 preguntas para etiquetar y 23 para la matriz, y todas las filas salieron con propuesta de la IA. No se ha probado en otros chats. Tampoco se ha medido cuánto acierta con RCAs reales en ninguna de estas opciones.

## La matriz

El Excel tiene 31 columnas y 4 de control. Cada fila es un bloque que la persona firmó como compromiso. **Un bloque puede traer más de una exigencia**: si es así, sepáralas al revisar.

| Quién la completa | Columnas |
|---|---|
| El programa, desde el PDF | Transcripción Literal, Fuente, ID Exigencia |
| La persona que firma (con o sin IA) | Tipo de Exigencia |
| La IA propone | Nombre Exigencia, Componente 1 a 3, Elemento 2 y 3, Área 1 a 3, Obra, instalación o actividad 1 a 3, Restricción ambiental, Antecedentes Complementarios, Fase del proyecto, Riesgo Inherente, Frecuencia, Verificadores Propuestos |
| La ficha | Compañía, Proyecto, Instrumento o Documento, Gerencia y Superintendencia (según el Componente 1) |
| Una persona | Fecha inicio, Fecha Fin, Responsable. Estado de cumplimiento parte en «No iniciado» |
| Control | Página, Verificación literal, Requiere revisión, Nota revisión |

- **La IA no puede cambiar la transcripción.** El código la copia de la lectura firmada. «Verificación literal» dice «OK» si Excel conserva ese texto completo y «Revisar» si no. No compara de nuevo con la imagen del PDF: eso lo revisas al firmar la lectura.
- **Los componentes, elementos, fases, frecuencias y riesgos salen de listas cerradas.** Las áreas salen de la ficha. Las obras, restricciones y antecedentes deben estar copiados palabra por palabra del mismo bloque.
- **El nombre y los verificadores son texto redactado por la IA.** Revísalos con especial cuidado, igual que el riesgo.
- **Si la IA no da una respuesta válida después de 3 intentos, la fila sale igual** para completarla a mano. Todas las filas parten con «Requiere revisión» en «Sí».

También se crean `matriz.csv` y `matriz.json` con las mismas filas. En el CSV, los textos que parecen fórmulas (los que empiezan con `=`, `+`, `-` o `@`) llevan un apóstrofo delante.

**Si repites la matriz, no se pierde lo que ya completaste:** la versión anterior queda al lado, como `matriz_anterior_<fecha>.xlsx`. La matriz nueva parte desde cero y no copia tus cambios. Si alguno de los archivos está abierto en Excel, no se cambia ninguno: ciérralo y repite el paso.

## La ficha del proyecto

Es un archivo con los datos que no salen del PDF. Copia `ejemplos\ficha_ejemplo.json`, ábrelo con el Bloc de notas y cambia los valores:

```json
{
  "compania": "Compañía de Ejemplo",
  "proyecto": "Proyecto de Ejemplo",
  "instrumento": "RCA N° 000/2000",
  "prefijo_id": "EJ",
  "areas": ["Área de operación", "Caminos"],
  "organizacion": {
    "Medio Físico": { "gerencia": "Gerencia de ejemplo", "superintendencia": "Superintendencia de ejemplo" }
  }
}
```

Todo es opcional. Sin ficha, esas columnas quedan vacías; el instrumento es el nombre del PDF y los ID empiezan con `EX`. En `organizacion` puedes usar `Medio Físico`, `Medio Biótico`, `Medio Humano` y `Medio Construido / Infraestructura`. **No subas al repositorio una ficha con datos reales.** Git ignora los archivos que se llaman `ficha*.json`, salvo el de ejemplo.

## Instalar con Python

Si ya tienes [Python](https://www.python.org/downloads/) 3.10 o superior e internet, también puedes clonar el repositorio:

```powershell
git clone https://github.com/B3njjaman/rca-abierto-arquitectura.git
cd rca-abierto-arquitectura
.\instalar.bat
.\iniciar.bat
```

Sin Git, baja el [ZIP del código](https://github.com/B3njjaman/rca-abierto-arquitectura/archive/refs/heads/main.zip), extráelo y ejecuta `instalar.bat`.

<details>
<summary>Mac o Linux</summary>

```bash
git clone https://github.com/B3njjaman/rca-abierto-arquitectura.git
cd rca-abierto-arquitectura
python3 -m venv .venv
.venv/bin/python -m pip install --no-deps -r requisitos.txt
.venv/bin/python -m pip install --no-deps .
.venv/bin/rca-abierto asistente
```

En los comandos de abajo, cambia `.\rca.bat` por `.venv/bin/rca-abierto` y usa `/` en las rutas. Esta versión se probó solo en Windows.

</details>

## Usar los comandos

El asistente hace estos pasos por ti. Para hacerlos por separado, abre PowerShell en la carpeta. En el revisor, decide lo pendiente y ciérralo con `Ctrl+C`.

```powershell
# 1. Leer, revisar y firmar la lectura (también se puede firmar en el revisor)
.\rca.bat leer "C:\ruta\mi_rca.pdf" --salida salida\mi_rca
.\rca.bat revisar salida\mi_rca
.\rca.bat aplicar salida\mi_rca
.\rca.bat aprobar salida\mi_rca --revisor "Tu nombre"

# 2. Etiquetar con una IA (manual, api o claude) o con --sin-modelo, revisar y firmar
.\rca.bat etiquetar salida\mi_rca --ia manual
.\rca.bat revisar salida\mi_rca
.\rca.bat aprobar-etiquetas salida\mi_rca --revisor "Tu nombre"

# 3. Escribir la matriz con una IA (manual, api o claude) o con --ia no
.\rca.bat matriz salida\mi_rca --destino salida\mi_rca_matriz --ficha ficha_mi_proyecto.json --ia manual
```

`.\rca.bat exportar salida\mi_rca --destino salida\mi_rca_final` escribe solo los candidatos con su texto, sin las columnas de la matriz.

## Datos y privacidad

- El revisor y la página para copiar y pegar corren en tu equipo (`127.0.0.1`) y no quedan abiertos a la red.
- **A la IA que elijas le llegan todo el texto del PDF al etiquetar y, para la matriz, el texto de los compromisos y la lista de áreas.** La compañía, el proyecto y las gerencias de la ficha no se envían, salvo que aparezcan en el PDF o en las áreas.
- Los resultados quedan en `salida/`. Git ignora esa carpeta, las fichas y matrices en JSON (si empiezan con `ficha` o `matriz`), los PDF (salvo el ejemplo) y las planillas. Esto no impide subirlos a mano.
- El chat y los diagnósticos del revisor son opcionales y usan Claude Code.
- Un perfil privado solo funciona con `--ia claude` o `--sin-modelo`, porque su permiso no cubre otros servicios.

## Si algo falla

| Mensaje o problema | Qué hacer |
|---|---|
| Windows, SmartScreen o el antivirus bloquean un archivo | Pide a TI que lo revise y autorice. No desactives las protecciones. El hash del ZIP está en la [página de la versión](https://github.com/B3njjaman/rca-abierto-arquitectura/releases/latest). |
| Las rutas son demasiado largas al extraer | Extrae en una carpeta más corta, como `Documentos\rca`. |
| Dice que falta Python o que ejecutes `instalar.bat` | Usa el ZIP portable. El ZIP del código no trae Python. |
| Error de conexión, proxy o certificado al usar `instalar.bat` | Usa el ZIP portable o pide a TI acceso a `pypi.org` y `files.pythonhosted.org`. |
| No se encontró el comando `claude` | Instala Claude Code o elige otra IA. |
| La API responde 401, 403 o 404 | Revisa la clave y sus permisos. Si es 404, revisa la dirección y el nombre del modelo. |
| El chat no acepta un mensaje tan largo | La página muestra cuántos caracteres tiene cada uno. Si tu chat acepta menos, pega el texto en el Bloc de notas, guárdalo como `.txt` y adjúntalo en el chat con este mensaje: «Sigue lo que dice el archivo». |
| La IA responde algo que no es JSON o no sigue el formato | Probablemente el chat perdió las instrucciones. Abre un chat nuevo, pega las instrucciones y después la pregunta. |
| El chat corta una respuesta larga | Pégala igual: el programa vuelve a pedir lo que falta. |
| Hay páginas sin texto | El PDF está escaneado: pásalo primero por OCR. |
| No deja firmar | El mensaje dice qué falta. Vuelve al revisor y complétalo. |
| No se pudo escribir la matriz | Cierra `matriz.xlsx` y `matriz.csv` en Excel y repite el último paso. Las respuestas de la IA ya están guardadas. |
| La ventana dice «sigue esperando la respuesta» | La IA está trabajando. Con la API, cada pregunta puede tardar hasta 3 minutos; con Claude Code, hasta 2. |
| «Ocurrió un error inesperado» | Repite el paso: lo avanzado queda guardado. Si se repite, envía a quien te pasó el programa el archivo `rca-abierto-error.txt`; la ventana dice dónde quedó. Antes revisa que no traiga datos que no puedas compartir. |

## Arquitectura

### Principios

1. **La IA no escribe la transcripción.** Al etiquetar, elige etiquetas de una lista cerrada por ID de bloque. Para la matriz, propone otras columnas. El código siempre copia la transcripción del documento, así que la literalidad no depende de la IA.
2. **Cada fase termina en una compuerta.** Sin una lectura firmada no corre el etiquetado, y sin etiquetas firmadas no se exporta. Si un archivo cambia después de la firma, la compuerta se cierra.
3. **Nada desaparece en silencio.** Todo lo que se quita del PDF queda listado con su motivo.
4. **Del nivel más barato al más caro.** Primero el código, después un clasificador local, luego un modelo de lenguaje y al final una persona.
5. **Encontrar y clasificar se miden por separado.** Saber si un bloque es un compromiso y saber de qué tipo es son dos problemas distintos.
6. **Los datos de una organización se quedan en su equipo.** Solo salen con permiso escrito y con instrucciones aprobadas por una persona.

### El flujo por fases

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
  c2 --> sal["candidatos con<br/>el texto literal"]
  sal --> m["matriz en Excel<br/>la IA propone columnas y el código las valida"]
  m --> r["una persona revisa<br/>cada fila"]
  sal -.-> f3["Fase 3 · marcar el tramo<br/>exacto de cada compromiso"]

  classDef persona stroke:#d9822b,stroke-width:2px
  classDef pendiente stroke:#888,stroke-dasharray:4 3
  class l2,e2,r persona
  class f3 pendiente
```

Naranja: lo hace una persona. Punteado: diseñado, sin construir.

### Fase 1: de PDF a bloques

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

### Fase 2: la cascada de etiquetado

```mermaid
flowchart TD
  L[("lectura firmada<br/>bloques con ID")] --> C["1 · Código<br/>título, remisión,<br/>ruta del apartado, lotes"]
  C --> K["2 · Clasificador local<br/>tipo y subtipo<br/>(solo con perfil privado)"]
  K --> H["3 · Modelo de lenguaje<br/>un lote por apartado<br/>(varios si se copia y pega)"]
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

### El mismo flujo como grafo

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

### Perfiles: público y privado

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

### Medición

1. **Alinear.** Cruza las filas de una matriz hecha por personas con los bloques de la lectura. Cada fila queda confirmada, ambigua o ausente.
2. **Medir el lector.** Revisa cuántas filas calzan con uno o varios bloques y por qué no calzan las demás.
3. **Medir encontrar.** Usa apartados sorteados que una persona etiquetó completos sin ver la propuesta del modelo, para que esa propuesta no influya en la referencia.
4. **Medir clasificar.** Compara el tipo y el subtipo con la referencia.
5. **Medir la literalidad.** Busca tramos de palabras seguidas iguales y separa las filas exactas de las que traen texto de más, de menos, solo un trozo o nada de la matriz.
6. **Hacer la prueba final.** Se confirma de forma explícita y cada apertura queda registrada.

Las mediciones corren en el equipo, y los comandos muestran solo cifras.

### Componentes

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
| `ia` | Conecta con una API o con la página local para copiar y pegar. |
| `matriz` | Pide, valida y guarda las propuestas de la IA, y escribe la matriz. |
| `asistente` | Guía a la persona desde el PDF hasta la matriz. |
| `consumo` | Registra tiempo, tokens y costo por paso. |
| `grafo` | Orquesta la fase 2 con LangGraph. |

### Archivos entre etapas

| Archivo | Qué guarda |
|---|---|
| `documento.json` | Bloques con ID y texto sin corregir, además de lo eliminado y su motivo |
| `posiciones.json` | Posición de cada bloque en la página |
| `revision.json` | Decisiones de la persona sobre la lectura |
| `documento.final.json` | Documento con las decisiones aplicadas; de aquí se copia el texto que se exporta |
| `aprobacion.json` | Firma de la lectura |
| `etiquetas.json` | Propuesta de la cascada; la revisión no la modifica |
| `revision_etiquetas.json` | Decisiones de la persona sobre las etiquetas |
| `etiquetas_parcial.json` | Respuestas de la IA mientras se etiqueta, para retomar si algo se corta. Se borra al terminar |
| `matriz_propuestas.json` | Propuestas válidas de la IA para la matriz, para retomar sin volver a preguntar |
| `alineacion.json` | Relación entre las filas de referencia y los bloques, sin textos |
| `consumo.jsonl` | Consumo de cada paso |

### Límites del diseño

- Los PDF escaneados necesitan OCR antes de la lectura.
- En páginas con varias columnas, el orden de lectura puede salir mal.
- Las tablas anidadas y las celdas que ocupan varias filas se aproximan por fila.
- Las firmas no son criptográficas. Las compuertas detectan descuidos y cambios posteriores, pero no impiden una falsificación deliberada.
- La fase 3 y la propuesta automática de nuevas versiones del perfil están diseñadas, pero no construidas.

## Licencias

[MIT](LICENSE), © 2026 Benjamín Campos.

El código de este repositorio es MIT, pero usa componentes con otras licencias. [PyMuPDF](https://pymupdf.readthedocs.io/) tiene licencia AGPL-3.0 o comercial de Artifex: **antes de usarlo en tu empresa, revísala con el área legal o de TI.** **El ZIP portable completo se distribuye bajo AGPL-3.0**, porque incluye PyMuPDF. Ese ZIP no trae `pymupdf.layout` ni `pymupdf4llm`, que vienen dentro de PyMuPDF y este programa no usa. `instalar.bat` instala PyMuPDF completo desde PyPI, pero no numpy, onnxruntime ni otras dependencias que esas partes necesitan. En `LICENCIAS_TERCEROS.txt` están la licencia que declara cada componente y los enlaces al código fuente. También trae una DLL de Microsoft Visual C++, sin modificar. Los comentarios que citan decisiones numeradas se refieren a documentación interna que no está en este repositorio.
