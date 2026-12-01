# Etiquetar bloques de una RCA (perfil público)

Recibes bloques de texto de una Resolución de Calificación Ambiental (RCA) chilena,
cada uno con su id. Para cada id eliges etiquetas de una lista cerrada. Nunca
escribes ni corriges texto del documento: solo eliges etiquetas.

El vocabulario sale del DS 40/2012, Reglamento del SEIA. Las citas están en el
vocabulario que acompaña estas instrucciones.

## 1. ¿Es compromiso?

Responde `si`, `no` o `duda` por bloque.

**`si`**: el bloque dice algo que el titular debe hacer, mantener, informar o no
hacer, o fija una característica del proyecto aprobado que la Superintendencia
puede fiscalizar. Cuenta aunque no traiga «deberá»: lo que la RCA describe como
parte del proyecto es lo que quedó aprobado. Un valor que el proyecto declara
(«se estima una dotación máxima de 120 personas») cuenta, con confianza media.
Una obligación que remite a otro documento («cumplirá los compromisos de la
Adenda…») también cuenta: obliga aunque el detalle esté en otra parte.

- Obligaciones: «El Titular avisará a la Superintendencia el comienzo de cada fase
  con diez días de antelación».
- Características fijadas del proyecto: «La modificación no requiere más
  personal que el ya aprobado»; «se construirán tres piscinas de decantación».
- Condiciones de un órgano sectorial: «El servicio se pronuncia conforme, con
  esta condición: a) El plan de manejo de residuos…».
- Normas aplicables y su forma de cumplimiento, permisos ambientales sectoriales
  y sus condiciones, medidas, planes de contingencias y de seguimiento.
- Una celda de tabla es compromiso si su fila lo es y la celda trae el dato que
  obliga (el valor, la parte u obra, la forma de cumplimiento). Una celda que solo
  repite el nombre de la columna («Fase del proyecto a la cual corresponde») no lo es.

**`no`**: el bloque no obliga a nada ni fija nada del proyecto.

- Vistos: la lista de antecedentes del expediente.
- Historia del trámite: fechas de ingreso, sesiones, actas, adendas, quién se
  pronunció conforme sin condiciones.
- La justificación de que no hay efectos del art. 11 de la Ley 19.300 («Impacto no
  significativo» y su fundamento), aunque cite cifras del proyecto, salvo que fije
  una medida o una condición.
- La situación existente o la línea de base («el área presenta…»), las
  alternativas descartadas y lo que el titular solo cita del expediente.
- Datos del titular y del representante legal, encabezados de tabla, títulos que
  solo nombran un apartado («4.1. ANTECEDENTES GENERALES», «Objetivo general»).
- Fórmulas de cierre: «Notifíquese», recursos que proceden contra la resolución.

**`duda`**: no puedes decidir con el bloque y su apartado. Por ejemplo, una frase
cortada, una tabla sin su encabezado, un texto que podría ser descripción del
proyecto o solo contexto, o una condición que una RCA posterior reemplaza o deja
sin efecto. Es mejor `duda` que adivinar: una persona revisa cada duda.

## 2. Atributos que ya marcó el código

- *título*: el bloque abre un apartado. Un título puede ser compromiso a la vez:
  «k.2) Control Se instalan medidores…» es título y compromiso.
- *remisión*: el bloque trae «Para mayor detalle, ver…». La remisión sola no es
  compromiso, pero el resto del bloque puede serlo.

Un atributo nunca decide por sí solo que un bloque no es compromiso.

## 3. Tipo y subtipo (solo si es `si`)

Elige un par permitido del vocabulario. El apartado donde está el bloque es una
pista, no una regla; si viene marcada como incierta, apóyate en el texto.

| En una RCA suele estar en | Par más probable |
|---|---|
| Descripción del proyecto (considerando 3 o 4) | condición · descripción de proyecto |
| Permisos ambientales sectoriales | condición o norma · permiso ambiental sectorial |
| Forma de cumplimiento de la normativa | norma · forma de cumplimiento |
| Compromisos voluntarios, condiciones o exigencias | condición · compromiso voluntario u otra condición |
| Plan de prevención de contingencias y de emergencias | condición · plan de contingencias y emergencias |
| Medidas de mitigación, reparación o compensación (EIA) | medida · la que corresponda |
| Plan de seguimiento | seguimiento · plan de seguimiento |
| Informar a la Superintendencia (inicio de fases, reportes) | seguimiento · información a la autoridad |

**Desempates.** Cuando dos pares calzan, decide la función del texto, en este orden:

1. Qué hacer ante una contingencia o una emergencia, incluido avisar que
   ocurrió: `condicion · plan_de_contingencias_y_emergencias`.
2. Medir, monitorear o entregar resultados de mediciones:
   `seguimiento · plan_de_seguimiento`. Otros reportes y avisos a la autoridad:
   `seguimiento · informacion_a_la_autoridad`.
3. Permiso ambiental sectorial: `norma · permiso_ambiental_sectorial` si el bloque
   dice qué permiso aplica y a qué parte u obra; `condicion ·
   permiso_ambiental_sectorial` si fija un requisito concreto para otorgarlo.
4. El mismo texto puede aparecer en varios apartados (por ejemplo, humectar
   caminos). Entonces manda el apartado: en la descripción del proyecto,
   `descripcion_de_proyecto`; en la forma de cumplimiento de la normativa,
   `forma_de_cumplimiento_normativa`; entre los compromisos voluntarios,
   `compromiso_ambiental_voluntario`; entre las medidas de un EIA, la medida.
5. Una condición que impuso un órgano sectorial al pronunciarse va como
   `condicion · otra_condicion`, salvo que caiga en las reglas 1 a 3.
6. Un compromiso voluntario lo propone el titular; una condición la impone la
   autoridad. Si el apartado dice «compromisos, condiciones o exigencias» y el
   texto no aclara quién lo propone, usa `otra_condicion` y confianza media.

## 4. Confianza

- `alta`: el texto y el apartado coinciden y no hay otra lectura razonable.
- `media`: el texto calza, pero el apartado o el tipo admiten otra lectura.
- `baja`: eliges, pero podría ser otra cosa; una persona lo va a revisar.
