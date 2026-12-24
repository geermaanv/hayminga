# Roadmap / historial de hayminga.org

Reconstruido a partir de `git log` — sirve para que cualquiera entienda de un vistazo qué existe, por qué, y cuál es el estado actual.

**Leer primero:** `ESTRATEGIA.md` (fases) → aquí (decisiones en contexto) → `PATRONES.md` (restricciones).

---

## Pre-Fase 1: Fundaciones (Etapas 1-5, 2024-junio 2026)

**Contexto:** Sitio estático con scraping manual. Estructura básica del portal + directorio de profesionales.

- **Etapa 1:** Sitio estático (index.html + CNAME, GitHub Pages) + pipeline separado
- **Etapa 2:** Unificación de repos (`a054fb4` / `ece849f`)
- **Etapa 3:** Cambio Claude → Gemini (primario) + Claude (fallback)
- **Etapa 4:** Canales de carga manual (web form, mail intake)
- **Etapa 5:** Directorio de profesionales (doble opt-in)

**Salida:** Dos canales de datos (manual + scraping), sitio funcional pero bajo volumen.

---

## Fase 1: Importación automática (Etapas 6-9.8, agosto 2026 - HOY)

**Objetivo:** Llenar portal de eventos automáticamente (HikerAPI) para alcanzar masa crítica sin depender de entrada manual.

**KPI:** Bajar cantidad de pendientes por corrida (menos ruido en revisión manual).

### Etapa 6: Bugs de datos/infra (15-18 ago)

Encontrados durante escalada:
- Booleans nativos rompen GViz → `"true"`/`"false"` como strings
- GViz header detection unreliable → agregar `&headers=1`
- Fórmula injection (`+`, `=`, `-`) → sanitizar
- Latitud/Longitud formato inconsistente → fallback a centroid
- Eventos sin `Id` → fallan silenciosamente en confirmar

**Decisión:** Arreglaro en paralelo a escalada, no bloquear.

### Etapa 7: Rediseño UI (ago 2026)

Iteración con prototipos en Artifacts antes de código. Toggle Eventos/Directorio, filtros unificados, vista por defecto = Lista.

**Rationale F1:** UI debe ser clara para usuarios nuevos (sin masa crítica, cada usuario importa).

### Etapa 9.5: Curación de duplicados (14 ago)

**Problema encontrado:** Mismo evento en dos posts distintos (shortcode ≠ pero nombre/fecha/provincia ≈) genera duplicados.

- Implementó dedup por shortcode + fuzzy matching por nombre+fecha+provincia
- Si match ambiguo → inserta a `pendiente_confirmacion` con nota (manual merge)
- Botón "Descartar" en `?pendientes` (no elimina fila, solo `Estado=descartado`)

**Rationale F1:** No perder datos, mejor revisar que silenciar.

### Etapa 9.6: HikerAPI + medición de recent vs top (14-15 ago)

**Problem:** Importación tenía dos problemas:
1. Sin monitoreo, no sabíamos si cambios ayudaban o empeoraban
2. `top` endpoint trae posts antiguos (popularidad histórica), no recientes

**Solución:**
- Implementó `v2/hashtag/medias/recent` + atribución por endpoint
- Midió 3 corridas: `recent` trajo 8 eventos, `top` trajo 0
- **Decisión:** Apagar `top` (USAR_TOP=False), guardar fetch_hashtag_posts() como red de seguridad

| Corrida | recent posts | top posts | solo recent | eventos solo recent |
|---------|---|---|---|---|
| 15/08 08:07 | 846 | 629 | 776 | **8** |
| 15/08 20:08 | 874 | 633 | 805 | 0 |

**Rationale F1:** Medir antes de decidir. 42 llamadas/día que no aportan → apagar. Mantener fallback por si v2 se cae.

**TODO:** Revisar ~22/08 si `recent` se mantiene estable. Si sí, `fetch_hashtag_posts()` puede desaparecer.

### Cron bajado a 1x/día (15 ago)

**Problema:** Dos corridas diarias (08:00 + 20:00) con <2 eventos/corrida en promedio = costo inútil de HikerAPI.

**Decisión:** Una sola corrida 07:11 (deja día para revisar `?pendientes`; minuto 7 para evitar congestión de cron).

**Side effect:** Email intake tardaba 24h. **Resuelto:** Separar a `email-intake.yml` cron cada 3h (gratis si cola vacía).

**Rationale F1:** Volumen bajo aún, costo > beneficio de dos corridas. Email intake merece su propio cron.

### Etapa 9.7: País vacío + hashtags candidatos (15 ago)

**Problema 1:** Filtro de país solo actuaba si IA ponía valor explícito. Si dejaba vacío → evento extranjero en pendientes.

**Solución:** `_pais_desde_texto()` en `validate_event_data()` cuando provincia no matchea Y país sigue vacío. Con guarda: si palabra "país" va seguida de número (patrón de calle porteña) → no cuenta.

**Rationale F1:** Mejorar detección temprana (ahora es aún más temprana, en `_detectar_pais_temprana()` antes de descargar).

**Problema 2:** ¿Qué hashtags nuevos agregar? Hoy se hacía a mano.

**Solución:** `candidatos_hashtags.py` - lee `Hashtags_Post` de eventos confirmados, propone nuevos candidatos. Deliberadamente NO auto-agrega (requiere revisión manual para evitar clusters de tema errado, como hongos).

**Rationale F1:** Automatizar descubrimiento, pero mantener control de calidad. Ejemplo: el filtro encontró exactamente el cluster de hongos que ya se había rechazado.

### Etapa 9.8: Duplicados por repost con texto distinto (15 ago)

Gap anterior era shortcode idéntico. Gap actual: **mismo evento en dos posts distintos** (shortcode ≠, texto/fecha ligeramente distinto).

No se persistía `username` en Sheet (tendría que cambiar schema). Solución sin schema change: `find_probable_duplicate()` en `sheets.py` — nombre parecido (tokens compartidos, sin stopwords) + provincia + fecha ±10 días.

Corre solo si clave exacta no matcheó, nunca descarta (inserta a revisión).

**Rationale F1:** No cambiar schema sin poder probar. Señal equivalente sin fricción.

### Optimizaciones de importación (17 ago)

**Detección temprana de país** (`_detectar_pais_temprana()`): Detecta país en caption ANTES de descargar imagen. Si no-argentina → descarta sin desperdicio.

**Descarga diferida de imagen:** `extraer_evento()` ahora recibe `image_url`, descarga solo si necesita (cuando texto es ambiguo).

**Idioma único:** Usa `_parece_ingles()` (regex temprano) como fuente canónica; elimina filtro redundante de JSON de IA.

**Rationale F1:** Bajar pendientes/corrida — automatizar más, detectar antes.

### Instrumentación para decidir con datos (17 ago)

No se tocó la lógica: solo se agregó lo necesario para responder preguntas que hasta ahora se contestaban a ojo.

- **`[METRICA]` en `extraer_evento()`** — cuántos posts se resuelven solo con caption vs. cuántos necesitan la imagen, y en cuántos la imagen efectivamente cambió el resultado. Si la mayoría se resuelve sin imagen, la descarga es desperdicio; si no, está bien como está. `analizar_metricas.py` parsea el log.
- **`[PENDIENTE]` en `procesar_post()`** — por qué cada evento cae a revisión (`confianza_baja`, `sin_fecha`, `sin_ubicacion`...). Hasta ahora se sabía cuántos había, no por qué.
- **`analizar_pendientes.py`** — tasa de publicación (confirmados sobre revisados) y antigüedad promedio de la cola.

Los KPI de ESTRATEGIA pasaron de números absolutos a ratios en la misma vuelta: "menos de 10 pendientes" no escala con el volumen, "menos del 12%" sí.

### Vocabulario de técnicas desde los propios eventos (17 ago)

Para armar el campo de técnicas del Directorio hacía falta una lista, y la tentación era inventarla. Salió de contar los 50 eventos confirmados (`candidatos_tecnicas.py`): permacultura 7, revoques 5, quincha 4, y una cola larga de 12 técnicas con un solo evento.

Cuatro cosas que el conteo mostró y la intuición no:

1. **Permacultura le gana a todo** y agroecología aparece 3 veces: el alcance real es hábitat sustentable, no solo bioconstrucción.
2. **El criterio de `candidatos_hashtags` no se traslada.** Ahí frecuencia 1 = ruido; acá superadobe, earthship y yurta aparecen una vez y son técnicas reales con poca oferta. Filtrar por frecuencia borraría lo más específico. Hay un test que fija ese comportamiento para que nadie lo "corrija" copiando del hermano.
3. **Terminaciones es el cluster más grande** (revoques + pinturas + estucos + pisos + cal) y no estaba en el radar. Es lo que se puede enseñar en una jornada, sin obra.
4. **"Bioarquitectura" con 5 es ruido disfrazado** — es un enfoque, no una técnica. Mismo caso que "bioconstrucción".

Segunda salida del script, tan útil como la primera: los eventos donde no detectó ninguna técnica. Leerlos es el mecanismo de descubrimiento — así apareció "geometrías orgánicas en techos".

### Rediseño del Directorio (17-18 ago)

**El punto de partida, medido:** 45 organizadores distintos en los eventos confirmados (unos 30 reales al deduplicar) y **2 personas en el Directorio**, que eran Germán y Maxi. O sea: cero usuarios. El cuello de botella no era el modelo de datos sino que no había nadie — pero como migrar 2 filas cuesta cero y migrar 200 cuesta caro, convenía cambiar el esquema justo ahora.

**El problema del modelo viejo:** un solo campo `Intereses` mezclaba interés temático, rol y actividad, y no había forma de decir "sé hacer quincha".

**El modelo nuevo, dos bloques:**

- **Técnicas** (hasta 5), cada una con su relación: *la hago para otros / la enseño / la estudio / en obra propia*. Multi-select, porque el que mejor hace quincha suele ser el que la enseña.
- **Qué te interesa**: interés en una **actividad** (construir mi casa, conseguir terreno, formar comunidad, organizar mingas, ofrecer mi espacio, difundir), no en un tema. Incluye al que recién llega —que no puede afirmar "organizo eventos" pero sí "me interesa"— y es la lista de reclutamiento para Fase 3.

**El intereses-vs-servicios que motivó todo se disolvió:** no son dos vocabularios, es uno solo usado de dos lados. "La estudio" es simplemente otra relación con la misma técnica.

**Tres intentos de rankear gente, los tres descartados:** campo de matrícula (polémico en un ambiente donde el saber se transmite en la práctica), "nivel de experiencia" por técnica (autodeclarado, y en cultura de minga los que más saben se subestiman), y un badge *ofrece / en camino* calculado en la tarjeta. El último se detectó recién al ver la tarjeta propia sellada "EN CAMINO". Quedó como regla en PATRONES: el sitio no clasifica personas.

**Lo que se dejó afuera a propósito:** filtros finos por técnica y agrupación en buckets. Con dos personas, un filtro que siempre devuelve vacío es peor que no tenerlo. Los datos se guardan estructurados igual, así el filtro se agrega después sobre datos limpios.

**Consentimiento de novedades:** era un checkbox `checked disabled` — parecía control y no respondía. Ahora es real, con columna `RecibeNovedades` que el resumen semanal respeta.

**Bugs que solo aparecieron probando en el navegador**, ninguno visible leyendo el código: los encabezados nuevos no se creaban en una hoja ya existente (datos escritos sin nombre de columna, GViz devolviendo `undefined`, en silencio); los intereses con coma adentro se partían en dos chips; el cartel de confirmación quedaba fuera de pantalla al alargarse el formulario; y `scrollIntoView` no servía dentro del modal.

---

## Fase 2: Validación por organizador (Próxima)

**Objetivo:** Reducir carga manual, dejar que organizador valide su propio evento.

**Cómo:** Notificar al organizador que originó el evento → "¿Correcto? Sí/No" → automatizado o fallback manual.

**KPI:** 70%+ validado sin intervención manual.

**Decisiones pendientes:**
- Cómo contactar al organizador (email, WhatsApp, Instagram DM)
- Timeout antes de fallback a manual
- UX de validación

---

## Fase 3: Aporte directo (Futura)

**Objetivo:** Organizadores pueblan la base (no scraping, contribución directa).

**Cómo:** Formulario mejorado + WhatsApp + mail intake existente.

**KPI:** 30% de eventos nuevos vienen de aporte directo.

**Hito:** Cuando F2 sea estable + volumen de aporte directo crezca.

---

## Flags temporales activos

- **`REVISION_MANUAL = true`** en `processor.py` + `Code.gs` — mientras esté true, todo va a revisión manual. Pasará a false cuando calidad sea suficiente (Etapa 2).
- **`USAR_TOP = False`** en `hiker_pipeline.py` — apagado porque `recent` aportaba todos los eventos en medición. Se guarda `fetch_hashtag_posts()` como fallback.
- **Cron:** 1x/día a las ~08:07 Argentina. Revisitar si volumen crece.

---

## Decisiones claves: Por qué así

**¿Por qué HikerAPI y no Google Images?**
- Google Images: links cruzados, imágenes ambiguas, sin caption real, poca ubicación
- HikerAPI: datos directos del post (caption completo, fecha real, lat/lng si etiquetó)

**¿Por qué importación agresiva en F1?**
- Sin masa crítica no hay atracción
- Sin atracción no hay organizadores dispuestos a aportar
- Importación es "priming" del mercado hasta que arranque el ciclo virtuoso

**¿Por qué revisión manual (no auto-publicación)?**
- F1 estamos aprendiendo qué es "calidad" en este mercado
- Ruido es bajo en costo (mano de obra) vs beneficio (aprendemos patrones)
- F2 → auto-publicación cuando confianza > threshold

**¿Por qué mantener `fetch_hashtag_posts()` apagado?**
- La medición mostró 0 eventos en 3 corridas
- Pero `v2/hashtag/medias/recent` es endpoint nuevo (riesgo: podría caer o cambiar)
- Mantener fallback es bajo costo (1 línea de código)

---

## Calidad de datos: username, dedup por cuenta, geocoding (21 ago)

Tres cambios encadenados, todos habilitados por lo mismo: persistir el
`username` de Instagram que origina cada evento — dato que HikerAPI ya
traía pero que antes solo vivía en memoria (usado únicamente para el
filtro de `cuentas_excluidas`).

**Username persistido** (`5d0a08f`): columna nueva al final de `Eventos`.
No cuesta ninguna llamada extra. Habilitó los otros dos cambios.

**Cuarta señal de dedup, por cuenta de origen** (`2beeb16`): las tres
señales existentes (shortcode, clave exacta, nombre+provincia+fecha) no
agarraban el caso de la misma cuenta repromocionando el mismo evento con
la fecha extraída distinta — el gap que había quedado abierto desde la
Etapa 9.8 por no tener el username. Verificado en seco contra los 132
eventos ya cargados antes de activarlo: 8 pares candidatos (~6%), la
mayoría duplicados reales. Encontró de paso un caso real
(`@aulaabierta.ambiente` con "Techos y Cubiertas Vivas" cargado dos veces
con fechas separadas por dos meses) y un falso positivo que hubo que
blindar explícitamente (ediciones distintas del mismo taller, tipo
"Módulo II", no son duplicados — `_MARCAS_DE_EDICION`).

**Geocodificación de la dirección extraída** (`f44cff6`): la única fuente
de coordenadas era la ubicación etiquetada en el post, y la mayoría de
los posts no etiqueta nada — 87 de 126 eventos importados quedaban sin
coordenadas, cayendo al centroide de la provincia. Ahora, si no hay
etiqueta pero sí `direccion`, se resuelve con Nominatim (gratis).
Backfill de lo ya cargado: 25 filas completadas, eventos activos
ubicados en el mapa pasaron de 23 a 35. Regla de diseño: ante la duda,
no devolver nada — un pin en el lugar equivocado es peor que ninguno.

## De importación a contacto: la cola de Instagram (21-22 ago)

Con `@hayminga` recién creada, se armó el mecanismo para convertir la
importación en contacto real con organizadores — el puente hacia F3.

**`mensajes_organizadores.py`** (`5d0a08f`): genera el mensaje de
invitación al Directorio para cada cuenta que organizó un evento ya
publicado, citando su propio evento. Deliberadamente no manda nada —
automatizar DMs viola los términos de Instagram, y el valor del mensaje
está en que es personal, no en que sea rápido. 35 cuentas distintas
identificadas (deduplicando por username: el mismo "Aula Abierta"
aparecía escrito de tres formas distintas en el campo `Organizador` de
texto libre).

**Cola de contenido en una hoja nueva** (`5eaff85`, `7090881`): los DMs
más historias por evento y el carrusel semanal, todo en una sola hoja
`Instagram` idempotente por `Clave` (`dm:<username>`,
`historia:<Id>`, `carrusel:2026-W34`). Corre colgada de
`email-intake.yml` (cada 3h) y no del import diario, para que un evento
confirmado tenga su pieza en horas, no en 24h. Regla operativa: las
filas se marcan `descartado`, nunca se borran — borrar libera la clave y
la próxima corrida la recrea.

**`INSTAGRAM.md`** (`11d5c50`): guía paso a paso para alguien sin
experiencia previa en la plataforma. La advertencia que más importa:
con una cuenta nueva, mandar los 35 DM el mismo día se parece a un bot
y puede terminar con la cuenta limitada — ritmo sugerido de 5 a 8 por
día.

**Estado al 25/8: la cola tiene 80 piezas, todas sin tocar.** El código
está listo hace días; lo que falta es la acción humana de sentarse a
mandar los primeros mensajes. Es el pendiente más importante del
proyecto hoy, no uno más de la lista.

## Directorio: de campos estructurados a texto libre (22 ago)

Después de armar el modelo de técnicas con relación (`hago`/`enseño`/
`estudio`/`obra propia`) e intereses por actividad, se lo simplificó
del todo (`ab79500`): un solo campo de texto obligatorio ("Contanos de
vos") más un checkbox de disponibilidad para trabajos.

El argumento no fue solo bajar la fricción del formulario — fue que el
texto libre **descubre vocabulario que los campos estructurados no**:
en Fase 1, con el Directorio vacío, el formulario funciona como
instrumento de investigación, igual que ya se decidió con el campo de
técnica del modelo anterior. Lo que se escriba se puede minar después,
como ya hace `candidatos_tecnicas.py` con los eventos.

Sobrevive un solo dato estructurado, `OfreceServicios`: es el único que
el que busca necesita y el único que no se puede inferir del texto sin
que el sitio termine clasificando personas — la misma regla que ya
había cerrado la discusión del badge ofrece/en camino en PATRONES.md.

**Estado al 25/8: 1 sola fila (la de prueba de Germán).** El modelo ya
no es el problema; el problema es el mismo de siempre — falta gente, y
la vía de entrada son los 35 DM de la cola de Instagram.

## Identidad visual: favicon, comunidad de WhatsApp, "¿Qué es hayminga?" (21-24 ago)

**Reescritura completa de la sección "¿Qué es hayminga?"** (`35410b0`):
revisión párrafo por párrafo con el usuario, resuelta con un prototipo
publicado como Artifact (fuentes y colores reales del sitio embebidos)
antes de tocar `index.html` — nunca se cambió el archivo real en frío.
Cambios de fondo, no solo de redacción: afirmar en vez de aspirar
("es el nexo" en vez de "busca ser"), "saberes" consistente en todo el
texto, comportamiento en vez de identidad ("tenés experiencia
construyendo" en vez de "sos constructor/a"), cierre iterativo con
WhatsApp + mail en vez de un cartel estático de "primera versión". De
rebote, un bug real de producción: los bullets de "Nuestra misión" se
partían en columnas por un `display:flex` mal puesto en el `<li>` —
estaba en el sitio desde antes de esta ronda, no era solo del prototipo.

**Favicon** (`4641566`, `004613e`): del concepto elegido en una ronda de
tres alternativas de marca (todas partiendo del propio vocabulario del
proyecto, no de un ícono de "eco" genérico) — las iniciales de "hay" +
"minga" unidas por una barra que hace de junta de mortero. La
rasterización con la tipografía real (Syne) resultó más difícil de lo
esperado: ni QuickLook ni el navegador sandboxeado esperaban a que
cargara la fuente embebida: la versión final se generó con Chrome
headless real. La primera versión (fondo claro) se perdía en una barra
de pestañas junto a otros favicons — se reemplazó por una de fondo
oscuro, mucho más contraste.

**WhatsApp: de lista de difusión a Comunidad** (`536d86d`, más
`aaa245c`/`b39f282`): la línea de "recibí novedades" quedó marcada por
WhatsApp — el patrón de mandar el mismo mensaje uno por uno a cada
contacto es exactamente lo que el algoritmo antispam detecta. Solución
de raíz, no un parche: una Comunidad de WhatsApp, donde se publica una
vez y llega a todos sin reenvío. Se migraron los dos links de
"novedades" (header y footer); los otros tres links de WhatsApp del
sitio (compartir evento, sugerir/colaborar, botón de compartir) quedan
como línea directa a propósito — son mensajes puntuales a hayminga, no
un canal de difusión.

## Cierre de una pregunta abierta: ¿hace falta la imagen? (25 ago)

Se había instrumentado el pipeline (`[METRICA]` en `extraer_evento()`)
para medir cuántos eventos se resuelven solo con el caption del post
contra cuántos necesitan la imagen — la sospecha era que tal vez se
podía ahorrar la descarga en más casos de los que se hacía. La
instrumentación estuvo puesta 5 días sin que nadie corriera el
análisis. Corrida sobre la semana completa (5 corridas, ~2500
intentos):

- 9.4% se resuelve solo con el caption
- 90.6% necesita la imagen
- de los que necesitaron imagen, en el 48.3% de los casos la imagen
  cambió el resultado respecto del intento solo-texto

**Conclusión: la imagen es crítica, no un desperdicio.** Cierra la
pregunta con datos en vez de dejarla abierta indefinidamente — y
también deja una lección de proceso: instrumentar sin agendar cuándo se
revisa es solo la mitad del trabajo (ver CLAUDE.md, regla de
actualizar ROADMAP).

## Timeout de import-eventos: de día degradado a límite estructural (09/09)

Dos corridas seguidas se cortaron justo a los 60 minutos (el límite
subido de 45 a 60 el 16/08 por un día malo de HikerAPI). La primera
parecía repetir ese patrón: decenas de `504 DEADLINE_EXCEEDED` de
Gemini. Pero la segunda, disparada manualmente media hora después, tuvo
Gemini sano — un solo timeout en toda la corrida — y aun así llegó
apenas a la mitad de `cuentas_seguidas` (74+) antes de cortarse.

**Conclusión: ya no es un día externo degradado, es la lista de cuentas
creciendo.** Hashtags + cuentas necesitan hoy ~100 minutos incluso sin
ningún problema de API. Subir el margen otra vez (60→120) compra
tiempo, pero si la lista sigue creciendo al ritmo de `curar_fuentes.py`
agregando candidatas, va a volver a quedarse corto — la próxima vez
que esto pase, medir si conviene partir el descubrimiento (hashtags y
cuentas) en dos jobs en paralelo en vez de seguir subiendo el número.

Sin pérdida de datos en ninguna de las dos corridas: el guardado es
incremental y los posts no llegados a procesar quedan para la corrida
siguiente (`RETRY` en `processor.py`, no se marcan como vistos).

## Corrección: no era crecimiento gradual, era un bug de altas que se
retroalimenta (12/09)

La entrada anterior quedó corta. Tres corridas más después de subir a
120 min volvieron a cortarse justo en el límite — subir el número solo
pateó el problema unos días. La causa real: `curar_fuentes.py` agregó
**515 cuentas en una sola corrida** el 08/09 (137 → 652, `dc1696e`,
cuentas sin relación al tema tipo `@0zod.boy`), no un crecimiento
orgánico de a poco — y el bug se retroalimenta: más cuentas fuente
generan más consultas de "sugeridas" con más superposición entre sí, así
que la corrida siguiente (11/09, `64fe5f8`) agregó **~2976 más de
golpe** (652 → 3627) antes de que esto se detectara.

El piso `MIN_SUGERENCIAS_PARA_AGREGAR=2` ("sugerida por al menos 2
cuentas nuestras") ya existía justamente para este problema — un
incidente previo sin el piso trajo más de 900 cuentas de golpe — pero
resultó insuficiente: con cientos de cuentas fuente diversas, Instagram
sugiere en común suficientes cuentas genéricas de "vida natural" como
para que un piso de 2 casi no filtre nada.

**Fix:** revertidas todas las altas del bug (`cuentas_seguidas` vuelve a
las 137 de antes del 08/09), piso subido a 3, y sobre todo un tope duro
(`MAX_ALTAS_POR_CORRIDA=15`) que prioriza las más sugeridas y deja el
resto para la corrida siguiente — así una mala tanda de "sugeridas"
nunca vuelve a multiplicar la lista de una vez, incluso si el piso
vuelve a resultar débil. El timeout de 120 min queda como está (no hace
daño tener margen de sobra), pero ya no debería hacer falta con 137
cuentas.

**Lección:** cuando el mismo síntoma vuelve a pasar después de
"arreglarlo" subiendo un número, el número no era la causa — hay que
mirar qué cambió en los datos, no solo en el límite. Y un mecanismo de
alta automática sin tope de volumen es peligroso por diseño: un piso de
calidad débil no solo deja pasar ruido, se multiplica solo.

## Validación de eventos por el organizador vía email (12/09)

El trabajo manual no escala — la cola de `?pendientes` viene subiendo
(43 → 56 en una semana) y no hay tiempo para bajarla a mano. Al mismo
tiempo, la cola de DM a organizadores (`dm_organizador`, para invitarlos
al Directorio) lleva semanas con 35 mensajes preparados y cero enviados:
Instagram prohíbe automatizar DMs, y "alguien tiene que tocarlo a mano
en el teléfono" resultó ser un cuello de botella real, no solo teórico.

**Descubrimiento clave:** HikerAPI ya trae `public_email` en la misma
respuesta de `user/by/username` que se usa hoy para detectar país (sin
llamada extra). Medido con datos reales: **~62% de cobertura** (8 de 13
cuentas de `cuentas_seguidas` al azar tenían el campo poblado), incluso
en cuentas que no son "Business" — mismo patrón que
`public_phone_country_code`.

**Diseño:** en vez de otra cola manual, se reusó el mecanismo que ya
existía en `Code.gs` para el opt-in del Directorio (link de un solo uso
por token, `MailApp.sendEmail` + `doGet()`). Cuando hay email
disponible, el evento no cae en `pendiente_confirmacion` — se le manda
un mail al organizador con "¿confirmás o rechazás?" y queda en un
estado nuevo y transitorio, `pendiente_organizador`. Si no responde en
~5-7 días, cae a `pendiente_confirmacion` de siempre — es un atajo
opcional, no un reemplazo de la revisión manual.

Tope de 10 mails por corrida (`_MAX_VALIDACIONES_ORGANIZADOR_POR_CORRIDA`)
a propósito — mismo espíritu que `MAX_ALTAS_POR_CORRIDA`: después del
incidente de `curar_fuentes.py` la regla en esta parte del proyecto es
"nunca automatizar sin tope de volumen", y además una tanda grande de
mails de golpe desde una cuenta se ve menos genuina que un goteo diario.

**Métricas, no solo automatización:** cada solicitud queda en una hoja
nueva `ValidacionesOrganizador` (Pendiente/Confirmado/Rechazado/Vencido)
para poder responder con datos, no intuición, si el canal vale la pena
— cuántos confirman vs. cuántos nunca responden. Se suma también al
aviso diario de Telegram (duración de la corrida + validaciones
mandadas hoy + acumulado histórico), no solo al resumen semanal.

## Corrección: se sacó el mecanismo de confirmar/rechazar por token (14/09)

La entrada anterior (12/09) todavía pedía "¿confirmás o rechazás?" por
mail con link de un solo uso. Repensándolo: pedirle al organizador que
haga clic para confirmar algo que HikerAPI ya trae con bastante señal de
confianza (email público de la cuenta que posteó) es fricción de más, y
un link roto o un mail a spam deja el evento colgado en
`pendiente_organizador` sin necesidad.

**Cambio de modelo:** el evento se publica directo apenas hay email
disponible (`Estado=confirmado`, `Activo=true`, sin pasar por
`pendiente_confirmacion` ni por ningún estado transitorio nuevo) y el
mail que se manda ya no pide nada — avisa que el evento está publicado,
con link, y dos CTA: sumarse al Directorio (con la razón: te hace
encontrable todo el año, no solo la semana del evento) y taggear a
`@hayminga` la próxima vez para no depender de que lo encontremos por
hashtag. Si algo está mal, el organizador responde el mail y se corrige
a mano — no hay volumen para que eso sea un cuello de botella.

Con esto se cae todo lo que existía solo para sostener el flujo de
click: el estado `pendiente_organizador`, la hoja
`ValidacionesOrganizador` y el desglose de confirmaron/rechazaron/
esperando/vencieron en Telegram. Queda solo el conteo de mails mandados
por corrida (mismo tope de 10) — la métrica que importa ahora no es
"cuántos confirman" sino simplemente si el canal se usa y si llegan
respuestas pidiendo cambios.

**Mail más inteligente, no siempre el mismo texto (14/09):** dos ajustes
para que el mail no le pida a nadie algo que no corresponde. Primero,
`sheets.cargar_emails_directorio()` lee la columna Email del Directorio
antes de armar el mail: si el organizador ya está inscripto, se saca el
párrafo de invitación — invitar de nuevo a quien ya se sumó suena a que
no se le prestó atención. Segundo, `procesar_post()` ya detecta con
regex (`ya_taggeado_hayminga`) si el caption del post traía `#hayminga`
o `@hayminga`; si es así, el mail agradece en vez de pedir que lo haga
la próxima vez.

De paso se resolvió el bug de cobertura que quedó pendiente el 12/09:
`resolver_user_id_pais_y_email()` solo corre para cuentas sin `user_id`
cacheado (para no gastar una llamada paga por cuenta en cada corrida), así
que las cuentas resueltas antes de que existiera el campo `EmailPublico`
nunca lo completaban solas — confirmado en producción con
`@diplomadobioarquitectura` y `@ecoaldea_nakkal`, ambas con email público
real que nunca disparó ningún aviso. En vez de tocar el pipeline diario
(que repetiría el mismo gasto todos los días para siempre), se agregó
`backfill_cuentas_email.py`: script manual de una sola corrida, dry-run
por default, que resuelve solo las cuentas con país o email faltante y
guarda con `sheets.actualizar_cuentas_ids()` (a diferencia de
`guardar_cuentas_ids()`, que solo agrega filas nuevas, este actualiza las
que ya existen).

El aviso diario de Telegram ahora también lista el detalle (email +
nombre del evento) de cada mail mandado ese día, no solo el conteo — es
la idea original del 12/09 ("responder con datos, no intuición, si el
canal sirve") pero sin la infraestructura de estados/hoja que se sacó:
alcanza con guardar la lista en `run_summary.json` para el día.

## El aviso por email ahora corre para todo evento, no solo cuentas_seguidas (16/09)

Probando el flujo en producción (14 y 15/09) salieron 0 avisos en ambas
corridas a pesar de tener 77 cuentas con email ya cacheadas — el motivo
era simple: los eventos nuevos de esos dos días vinieron de hashtag, y
`avisar_evento_publicado` solo estaba cableado para `cuentas_seguidas`
(la única fuente donde la cuenta ya se resolvía gratis de antemano).
Confuso además porque, sin ver el código, "tiene email pero no le
llegó nada" parece un bug.

**Cambio:** `_intentar_publicar_con_email()` centraliza la lógica que
antes vivía solo en el loop de `cuentas_seguidas` y ahora la llaman los
dos loops de descubrimiento (hashtag y cuenta) apenas `procesar_post()`
devuelve un evento. Para hashtag, que no resuelve la cuenta de antemano,
se paga una llamada a HikerAPI por evento — pero por evento YA FILTRADO
Y EXTRAÍDO (unos pocos por día), no por cada uno de los ~800-900 posts
crudos que trae un hashtag antes de descartar la enorme mayoría; el
costo extra es marginal comparado con las 179 llamadas que ya hace la
corrida.

**Sin deduplicación por cuenta, a propósito** (pedido explícito): si a
una cuenta ya se le mandó un aviso — hoy o cualquier día anterior — un
evento nuevo de esa misma cuenta manda el suyo igual. Cada evento es su
propia notificación; no hay lógica de "ya le escribimos, no de nuevo".

**Backfill retroactivo:** el fix de arriba solo aplica hacia adelante —
los eventos de hashtag ya publicados esa semana se quedaron sin aviso
porque en su momento no corría esa lógica. `avisar_organizadores_retroactivo.py`
hace lo mismo que haría el pipeline en vivo pero sobre eventos que ya
están `confirmado`/`Activo=true` (no publica nada de nuevo, solo avisa):
filtra por fecha de descubrimiento (`lunes_de_esta_semana()` por
default), resuelve el email si no está cacheado (mismo costo por evento
que el fix de arriba) y manda el mail. `ya_taggeado` se aproxima con la
columna `Hashtags_Post` en vez del caption completo — solo capta
`#hayminga`, no una mención `@hayminga` suelta, así que en el borde
puede no agradecer cuando correspondería. Dry-run por default,
`--escribir` para mandar de verdad, `--limite=N` como freno manual (el
tope de la corrida diaria no aplica acá, es un script aparte).

**Cobertura real medida (20/09):** corriendo el backfill con
`--desde=2020-01-01` (todos los eventos ya publicados, no solo esta
semana) dio 121 eventos elegibles, 63 con email resoluble — pero solo
**39 cuentas distintas**: varias acumulaban 5-7 eventos cada una (ej.
`centronakkal` con 7), y mandar uno por evento las hubiera bombardeado
con varios mails de golpe en la misma tanda. Se agregó
`--uno-por-cuenta` (usa `un_evento_por_cuenta()`) para este caso: manda
un solo aviso por cuenta, del evento con `Fecha_Descubrimiento` más
reciente — deliberadamente distinto del "sin deduplicación" de arriba,
que sigue siendo la regla para la corrida diaria en vivo. La
deduplicación por cuenta solo tiene sentido para una tanda retroactiva
grande, nunca para el flujo normal.

**Copy revisado (20/09):** tres ajustes al mail — "Ya que estamos:
sumate..." sonaba a ocurrencia tardía, pasó a "Te invitamos a
sumarte..." con "te lleva menos de 90 segundos" (baja la fricción
percibida); se agregó "Hacé clic para darte de alta:" antes del link
del Directorio (el link solo, sin texto que lo introduzca, se perdía);
y el CTA de taggear a @hayminga ahora explica el motivo ("nos permite
automatizar la importación y te asegura que lo publicamos
rápidamente") en vez de solo pedirlo — la razón vende mejor que el
pedido pelado.

## Corrección: revisión del criterio de clasificación, y REVISION_MANUAL nunca frenó a HikerAPI (22/09)

Repasando juntos (Germán y Claude) el criterio completo de qué se
publica solo y qué no, salió a la luz un desfasaje entre la
documentación y el código real: el `CLAUDE.md` decía que
`REVISION_MANUAL=true` hacía que "everything lands as
pendiente_confirmacion", pero eso solo era cierto para el camino de
mail intake (`extract_event_data`, usado por `email_intake.py`).
**`hiker_pipeline.py` — el canal de HikerAPI, que es el volumen
real — nunca chequeó ese flag.** El único gate ahí siempre fue
`confianza != "alta"`, así que cualquier evento de hashtag o cuenta
seguida con confianza alta se viene publicando solo, sin pasar por
`?pendientes`, desde que existe esa lógica — nadie lo notó porque
nadie lo había auditado línea por línea contra la documentación.

No es un bug a revertir: cuando `?pendientes` empezó a acumularse fue
una decisión consciente dejar de depender de revisión manual — el
código ya reflejaba esa decisión, solo que a medias y sin que el
`CLAUDE.md` se enterara. La postura del proyecto de acá en adelante,
dicha explícitamente: **el proceso de importación no puede depender
del trabajo manual de Germán**, por volumen. Se aprovechó para
prolijizar en vez de solo parchear:

- **`CONFIANZA_PUBLICABLE = {"alta", "media"}`** en `processor.py`:
  un solo criterio de publicación para todo el pipeline de Python.
  Antes de esto, "alta y media publican" (pedido explícito — antes
  solo alta lo hacía) hubiera sido un cambio a un umbral que nunca
  se aplicaba parejo entre los dos canales.
- **`REVISION_MANUAL` se borró** de `processor.py`. `extract_event_data()`
  (mail intake) ahora usa el mismo `CONFIANZA_PUBLICABLE` que
  `hiker_pipeline.py` — ya no hay dos criterios de publicación
  distintos sin razón para que difieran.
- El `REVISION_MANUAL` de `Code.gs` (formulario web `+ Nuevo Evento`)
  es un flag distinto, en otro archivo, y queda como está: ese canal
  no tiene `confianza` porque lo completa una persona a mano, no una IA.

**Otros tres ajustes al criterio, del mismo repaso:**

- **Idioma**: `_parece_ingles()` pasó a `_parece_extranjero()`,
  sumando una lista de palabras distintivas de portugués (con
  tildes/ortografía que no existen en español, para no confundir con
  vocabulario romance compartido). Además, se implementó de verdad el
  chequeo post-extracción que el `CLAUDE.md` decía que existía pero
  no estaba en ningún lado: si la IA extrae `idioma` distinto de
  `"es"`, se descarta — defensa en profundidad para cuando el caption
  es muy corto para que el filtro barato lo detecte, pero la imagen sí
  trae texto en otro idioma.
- **Virtual sin país**: antes, un evento virtual donde nunca se pudo
  determinar el país (ni el flyer, ni la cuenta) quedaba en
  `pendiente_confirmacion` para siempre sin activarse nunca — el
  filtro de "no-Argentina" solo disparaba cuando el país SÍ se sabía
  y no coincidía. Ahora se descarta directo: solo se publican
  virtuales de Argentina, y sin ninguna señal de país no hay forma de
  confirmarlo.
- **Agradecimiento post-evento**: el prompt de extracción no decía
  nada sobre distinguir una invitación a algo futuro de un
  agradecimiento/resumen de algo que ya pasó — un post tipo "¡Gracias
  a quienes vinieron al taller del sábado!" podía colar `es_evento=true`
  sin fecha futura y quedar dando vueltas en pendientes. Ahora el
  prompt lo pide explícito.

**Sobre `confianza`:** el campo existía en el schema hacía meses sin
que el prompt le explicara al modelo qué significaba cada nivel — lo
llenaba con criterio propio, sin instrucciones. Ahora el prompt define
los tres niveles en términos de qué tan explícitos están los datos
críticos (nombre, fecha con año, ubicación), no por impresión general —
ver `CLAUDE.md` para el texto exacto.

**Motivo de fondo de esta revisión:** evaluar si conviene clasificar
eventos con Jev (TypeSafe AI, modelo "System One" — ver acceso
confirmado el 21/09) en vez de o además de Gemini. Comparar Jev contra
un prompt de Gemini con estos agujeros no hubiera dicho nada útil — el
criterio tenía que quedar bien definido primero, para dárselo igual a
los dos lados de la comparación.

## Arnés de comparación Jev vs. Gemini (22/09)

Con el criterio ya definido, se armó `src/comparar_jev_gemini.py` para
correr el mismo texto contra los dos lados y ver si coinciden.

**Alcance acotado a clasificación, no a extracción completa:** lo único
que se probó funcionando de la API de Jev es preguntas tipo `choice`
sobre un texto (`state`) — el diagnóstico del 21/09 nunca mandó una
imagen. Las dos preguntas que se comparan (`es_evento`, `confianza`) son
exactamente las que `SYSTEM_PROMPT` ya define para Gemini, copiadas
palabra por palabra a los `criteria` de Jev — coherente con el motivo de
la revisión de arriba. Nombre/fecha/dirección (extracción de campos) queda
afuera: no hay evidencia de que Jev los soporte, y no es lo que dice el
ROADMAP que se quería evaluar ("clasificar eventos").

**Dataset, con una limitación real:** la Sheet no guarda el caption del
post (solo los campos ya extraídos, ver PATRONES.md), así que no hay
manera de recolectar una muestra histórica sin tocar el pipeline en vivo
para loguearlos. Los 7 casos de `CASOS` son ilustrativos, a mano: los dos
primeros son literalmente los captions del diagnóstico del 21/09, el
resto cubre bordes ya documentados (año no escrito → confianza media,
agradecimiento post-evento, evento vago, tema ajeno a bioconstrucción).
Sirve para una primera lectura cualitativa, no para un porcentaje de
acuerdo confiable — eso necesita captions reales, que quedan como
pendiente si esta primera pasada justifica seguir.

`src/jev_client.py` es el cliente mínimo (`TYPESAFE_API_KEY`, endpoint y
payload confirmados en el diagnóstico ya borrado). Corre con
`python -m src.comparar_jev_gemini` (`--guardar RUTA` para el JSON
completo) — no toca la Sheet ni publica nada, solo gasta las llamadas a
Gemini y Jev que hace.

### Primera corrida real, con hallazgos (22/09)

Se corrió dos veces contra las API keys reales (workflow de diagnóstico
temporal, mismo patrón de siempre, ya borrado). La primera corrida
destapó un bug real: la API de Jev no devuelve el string pelado que
asumía el diagnóstico del 21/09, sino un objeto por pregunta
(`{"type":"choice","choice":"si","confidence":0.99,"probabilities":{...}}`).
El script comparaba el string de Gemini contra ese dict entero — nunca
podían coincidir, el "0/3" de la primera corrida no significaba nada.
Corregido (`_jev_clasificar` ahora extrae `choice`), confirmado en la
segunda corrida.

**Cuota de Gemini, un hallazgo aparte:** las dos corridas pegaron en
`429 RESOURCE_EXHAUSTED` en la mayoría de los 7 casos (4/7 fallaron en la
primera, 6/7 en la segunda) — la cuota gratis se agotó entre una corrida
y la siguiente, unos minutos después. Este script comparte
`GEMINI_API_KEY` con el pipeline de producción; correrlo más de una vez
en poco tiempo (o el mismo día que ya corrió `hiker_pipeline`/
`email_intake`) se come la cuota gratuita del día. Para una corrida más
completa hace falta espaciarlo más, o correrlo con billing.

**Con los datos válidos combinados de las dos corridas** (4 de 7 casos
con respuesta de Gemini, los 7 con Jev — Jev nunca falló):

| caso | Gemini | Jev | es_evento | confianza |
|---|---|---|---|---|
| `alta_confianza_completa` | si/alta | si/alta (0.77) | coincide | coincide |
| `virtual_sin_anio` | si/media | si/media (0.92) | coincide | coincide |
| `diagnostico_evento` | si/**alta** | si/**media** (0.99) | coincide | **discrepan** |
| `diagnostico_no_evento` | no/alta | no/baja (0.78) | coincide | discrepan |

`es_evento` coincidió en los 4 casos con datos de los dos lados — señal
positiva, aunque la muestra es chica. `confianza` coincidió solo en los
2 casos "limpios" (todo explícito, o virtual con año faltante — ambos
géneros ya cubiertos por el criterio). Discrepa justo en el caso más
interesante: `diagnostico_evento` es el mismo caption real del
diagnóstico del 21/09 (sin año escrito) — por el criterio propio de
`SYSTEM_PROMPT` ("año no escrito → media"), la respuesta correcta es
media, y es la que dio Jev; Gemini dijo alta, inconsistente con su
propio criterio (el caso `virtual_sin_anio`, con el mismo defecto de
"sin año", sí le dio media). Es decir: en esta muestra chica, Jev aplicó
el criterio de confianza de forma más consistente que Gemini en el
mismo tipo de caso.

**Algo que Gemini no da y Jev sí:** una probabilidad numérica por
respuesta (`confidence`/`probabilities`). En `evento_vago` (el caption
deliberadamente ambiguo) Jev contestó `si` con confidence 0.61 — mucho
más bajo que el resto (0.97-1.0) — el propio modelo "duda" en el caso
diseñado para ser dudoso, una señal que Gemini simplemente no expone.

**No alcanza para decidir.** 4 comparaciones válidas de confianza es
poquísimo, y el dataset sigue siendo a mano, no captions reales. Lo que
sí queda: el arnés funciona, el parseo está corregido y confirmado, y
hay una primera señal (no una conclusión) de que Jev podría ser más
consistente que Gemini clasificando `confianza` en el borde "año no
escrito". Antes de decidir habría que ampliar la muestra sin volver a
pegarle a la cuota gratis de Gemini en el mismo día.

### Segunda corrida, con billing habilitado y muestra ampliada (22/09)

Con billing activado en el proyecto de `GEMINI_API_KEY` (decisión del
mantenedor tras confirmar que el tope de Tier 1 es un límite de gasto,
no un cargo — el costo real de esta corrida es centavos de dólar) y
`CASOS` ampliado de 7 a 11, se corrió de nuevo el mismo workflow
temporal. Sin ningún `429`: **los 11 casos respondieron de los dos
lados**, primera corrida sin ruido de cuota.

**`es_evento`: 9/11 coinciden.** Los 2 discordantes:
- `evento_vago` — caso deliberadamente ambiguo, sin respuesta correcta
  definida; Gemini descartó (`no`), Jev dejó pasar (`si`, confidence
  0.61, la más baja de toda la corrida — el propio modelo "duda" en el
  caso diseñado para dudar).
- `mixto_agradecimiento_y_proximo` — **este es un hallazgo real, no
  ambigüedad de diseño.** El caption agradece un evento pasado y anuncia
  uno futuro concreto ("el próximo para el 14 de noviembre"). Gemini
  clasificó `es_evento=false` con todos los campos en `null`, ignorando
  la mención del evento futuro — justo el borde para el que se escribió
  la instrucción de recap-vs-anuncio en `SYSTEM_PROMPT` (ver más arriba,
  22/09). Jev clasificó `si` (confidence 0.77, `confianza=media` por el
  año inferido). **Acción pendiente, independiente de la evaluación de
  Jev:** revisar `SYSTEM_PROMPT` para que la regla de recap-vs-anuncio
  cubra explícitamente el caso mixto (agradecimiento + anuncio en el
  mismo texto) — tal como está, un post real con esta forma se
  descartaría en producción y el evento nunca llegaría a
  `pendiente_confirmacion`. **Corregido** el mismo día: `SYSTEM_PROMPT`
  ahora dice explícitamente que si el texto agradece algo pasado PERO
  también anuncia un próximo evento concreto, `es_evento=true` con los
  datos de ese evento futuro — no se descarta el post entero. Las
  preguntas de Jev en este mismo script se actualizaron igual, para
  seguir dándole el mismo criterio a los dos lados de la comparación.

**`confianza`: 5/11 coinciden.** De las 6 discrepancias:
- **3 confirman el patrón de la primera corrida**, ahora con más
  evidencia: en `diagnostico_evento` y `virtual_sin_anio` el propio
  criterio de `SYSTEM_PROMPT` pide `media` cuando el año no está escrito
  y hay que inferirlo — Jev acertó las dos veces (`media`), Gemini marcó
  `alta` las dos veces, inconsistente con su propio criterio. Sumado a
  la primera corrida, son **3 de 3 oportunidades** donde Jev aplicó
  correctamente esa regla y Gemini no aplicó ninguna.
- **3 son ambigüedad del criterio, no error de ningún lado:**
  `diagnostico_no_evento`, `agradecimiento_post_evento` y `tema_ajeno`
  son casos con `es_evento=no` en ambos lados — `confianza` no tiene un
  significado definido en `SYSTEM_PROMPT` cuando no hay evento que
  describir (el criterio habla de "nombre, fecha, ubicación", que no
  aplican). Gemini tiende a `alta` (confianza en que no es un evento),
  Jev tiende a `baja`/`media`. Ninguna de las dos lecturas está mal; el
  criterio simplemente no cubre este caso y habría que definirlo si se
  quiere que `confianza` sea comparable también cuando `es_evento=no`.

**Lectura acumulada de las dos corridas:** la señal de la primera
corrida se sostiene y se refuerza con datos limpios (sin fallas de
cuota): en el borde "año no escrito", Jev es más fiel al criterio
explícito que la propia definición le exige a Gemini. Además, esta
corrida encontró un caso real de `es_evento` mal clasificado por Gemini
que **sí importa para producción** más allá de la pregunta Jev-sí/no.
Sigue sin alcanzar para decidir adoptar Jev — 11 casos a mano, no
captions reales — pero ya no es ruido: es la segunda corrida seguida
donde Jev es igual o más consistente que Gemini en el mismo tipo de
borde. Antes de un tercer paso (dataset con captions reales, o
adoptar Jev como segunda opinión en algún punto del pipeline) conviene
primero corregir el hallazgo de `mixto_agradecimiento_y_proximo` en el
prompt de Gemini, porque afecta a producción hoy, con o sin Jev de por
medio.

### Tercera corrida: muestra a 29 casos + prueba contra pendientes reales (22/09)

Con el prompt ya corregido, `CASOS` ampliado de 11 a 29 (más variedad de
técnicas, bordes de dominio, texto informal, datos críticos ausentes) y
un modo nuevo `--pendientes` que corre Jev contra eventos reales de la
Sheet. Sin fallas de cuota otra vez: 29/29 respondieron de los dos
lados.

**El fix del prompt funcionó:** `mixto_agradecimiento_y_proximo` ahora
da `si/media` en Gemini, coincidiendo con Jev — el caso que antes se
perdía entero ya se clasifica bien.

**El patrón "año no escrito" resultó ser inconsistencia, no una regla
rota siempre:** en esta corrida Gemini acertó `media` en 2 de 3 casos
de ese borde (`virtual_sin_anio`, `festival_multidia_sin_anio`) y
falló en el tercero (`diagnostico_evento`, otra vez `alta`). Sumado a
las corridas anteriores (0/3 y 0/2), el panorama real es que Gemini
aplica esta regla de forma no determinística, no que nunca la aplique
— matiza la lectura de las corridas 1 y 2.

**Hallazgo nuevo, y es una señal EN CONTRA de Jev:** en 3 casos sin
nombre de evento claro o sin modalidad explícita
(`nombre_vago_fecha_clara`, `virtual_lugar_generico_baja`,
`domain_permacultura_adyacente`), Jev respondió `es_evento=no` con
más convicción, mientras Gemini seguía diciendo `si` con confianza
`baja`. `PATRONES.md` pide exactamente lo contrario para este dominio
("blocklist, no allowlist, cuando no hay revisión humana después"): si
Jev descarta más fácil ante señal débil, es más probable que pierda
eventos reales en silencio, no menos.

**Bordes de dominio, sin ganador:** `domain_borderline_arquitectura_
sustentable` y `domain_permacultura_adyacente` prueban qué tan ancho
lee cada modelo "bioconstrucción". No hay una respuesta correcta
definida en `SYSTEM_PROMPT` hoy — si se quiere seguir esta línea habría
que definirla primero, igual que se hizo con `confianza` el 22/09.

**La prueba más importante — eventos reales frenados hoy:** `--pendientes
20` encontró solo 4 eventos en `pendiente_confirmacion` con
`confianza=baja` (cola chica, consistente con la meta de <10
pendientes por corrida). **Jev no subiría ninguno: 0/4.** Peor para la
hipótesis de adoptar Jev — en 3 de los 4, Jev directamente respondió
`es_evento=no`, más conservador que Gemini (que los mantiene como
evento, solo que con confianza baja). Contra los casos reales que hoy
dependen de revisión manual, Jev no ofrece ninguna ventaja.

**Conclusión, revisando las tres corridas juntas:** la señal optimista
de la corrida 2 (muestra chica y limpia) no se sostiene al ampliar la
muestra ni al probar contra datos reales. Con evidencia acumulada de
29 casos sintéticos + los 4 casos reales existentes, no hay caso para
adoptar Jev en el pipeline de producción por ahora: en el mejor de los
casos es comparable a Gemini, y en el peor (señal débil, sin revisión
humana después) es más propenso a descartar eventos reales, que es
justo el riesgo que este proyecto más quiere evitar. El resultado de
valor real de todo este ejercicio fue el bug de `SYSTEM_PROMPT`
(`mixto_agradecimiento_y_proximo`, ya corregido) — no Jev en sí. Se
frena la evaluación de Jev acá salvo que aparezca una razón nueva y
concreta para retomarla (por ejemplo, extracción de campos en vez de
solo clasificación, que Jev no soporta hoy).

## Reactivación de curar-fuentes.yml (25/09)

Cron reactivado, dos semanas después de apagarlo por el incidente del
12/09 (`descubrir_candidatos()` infló `cuentas_seguidas` de 137 a
3627 en dos corridas — ver esa entrada más arriba). En esas dos
semanas `cuentas_seguidas` se mantuvo estable en 137, confirmando que
el apagado realmente frenó el problema y no era otra cosa.

Antes de reactivar, se subió `MAX_ALTAS_POR_CORRIDA` de 15 a 25 —
decisión del mantenedor: quería que el descubrimiento avance más
rápido que 15 cuentas por corrida, pero sin volver a la falta de tope
que causó el incidente. `MIN_SUGERENCIAS_PARA_AGREGAR` se dejó en 3
(el piso que salió del fix post-incidente) a propósito: es el filtro
de *calidad* temática, tocarlo era el riesgo real la vez pasada; el
tope es solo el techo de *volumen*, y ahí hay margen para ir más
rápido sin repetir el problema — con 25 el peor caso semanal sigue
siendo chico y revisable a ojo en el diff del commit automático de
`config.json`.

De paso, corregido un desajuste menor de documentación: `CLAUDE.md`
todavía decía `MIN_SUGERENCIAS_PARA_AGREGAR=2` (el valor pre-incidente,
nunca actualizado tras el fix del 12/09 que lo subió a 3).

## Incidente de bajas masivas + unificación del resumen semanal (07/10)

**Dos problemas reportados juntos, dos causas distintas, ninguna de las
dos del lado de Instagram/HikerAPI.**

### 1. Por qué el descubrimiento cayó a ~1 evento/día o menos

Al reactivar `curar-fuentes.yml` el 25/09 (ver entrada anterior), la
corrida del 01/10 dio de baja **85 de 137 cuentas y varios hashtags en
un solo saque** — `curar()` nunca tuvo un tope por corrida (a
diferencia de `descubrir_candidatos()`, que sí lo tiene desde el
incidente de altas de septiembre). La mayoría de esas fuentes se habían
agregado en el mismo lote original y nunca produjeron un evento válido
desde que arrancó el tracking (~mediados de agosto) — así que su
contador de "intentos sin hit" corría en paralelo y cruzó las 50
corridas casi al mismo tiempo para casi todas. En 11 días:
`cuentas_seguidas` 137→43 (-69%), `hashtags` 42→23 (-45%). Eso explica
toda la caída: menos fuentes, menos eventos — las corridas diarias no
tuvieron errores nuevos.

**Restaurado:** `config.json` vuelve a las 137 cuentas / 42 hashtags de
antes de la reactivación (unión con lo agregado después — no había
nada nuevo neto, lo poco que `descubrir_candidatos()` sumó se volvió a
perder en las mismas bajas). Como restaurar `config.json` no toca el
contador viejo en la Sheet, se corrió `resetear_fuentes_stats.py
--escribir` para poner `IntentosSinHit=0` a todo lo restaurado — sin
esto, la próxima corrida las volvía a dar de baja. Corrida real
(workflow de diagnóstico temporal, ya borrado): 177 fuentes reseteadas
sin errores.

**Dos redes de seguridad nuevas en `curar_fuentes.py`:**
- `MAX_BAJAS_POR_CORRIDA=25`, simétrico a `MAX_ALTAS_POR_CORRIDA`: si
  más de 25 cruzan el umbral en una corrida, se priorizan las que
  tienen MÁS intentos sin hit (las más claramente muertas) y el resto
  queda para la próxima — nunca más un 62% de la lista de un saque.
- `hashtags_protegidos`/`cuentas_protegidas` en `config.json`: fuentes
  que `curar()` nunca da de baja sin importar el contador — para
  vocabulario de bajo volumen pero que vale la pena mantener a
  criterio del mantenedor, no del algoritmo.

**`hashtags_protegidos` curado (07/10):** 25 hashtags, en tres grupos —
técnicas constructivas específicas (`adobe`, `tapial`, `quincha`,
`superadobe`, `earthbag`, `cob`, `bta`, `bloquedetierraalivianada`,
`fardosdepaja`, `pajaencofrada`, `pajabarro`, `revoquesnaturales`,
`pinturasnaturales`, `techovivo` — bajo volumen pero alta intención,
no es spam decorativo), paraguas de "construcción en tierra"
normalizados (`construccionentierra`, `construccioncontierra`,
`arquitecturadetierra`) y convocatorias/eventos directos
(`tallerbioconstruccion`, `cursobioconstruccion`, `minga`,
`obrascuela`, `voluntariadobioconstruccion`, `tallerdebarro`,
`cursodebarro`), más la marca propia (`hayminga`). 13 de los 25 no
estaban en `hashtags` todavía — se agregaron ahí también (si no,
"protegido" no significa nada: nunca se busca). Variantes con tilde de
lo mismo (`construcciónentierra`, `tallerbioconstrucción`, etc.) y
`barro` solo quedaron sin proteger a propósito — compitieron en la
curaduría y se descartaron por demasiado genéricas/redundantes.

**Pendiente, señalado al curar la lista:** `minga` es ambiguo en
español rioplatense (uso coloquial = "nada"/"ni en pedo", no tiene que
ver con la convocatoria comunitaria de construcción) — protegerlo
evita que se dé de baja, pero no evita que seleccione posts ruidosos
mientras esté activo. Falta un filtro secundario de keywords en el
parser de hashtags (ej. exigir alguna palabra del dominio en el
caption además del hashtag) antes de confiar en este hashtag para
publicar sin revisión. No implementado todavía.

**`cuentas_protegidas` curado (07/10):** de las 9 candidatas que
sonaban institucionales por el nombre, el mantenedor confirmó 6 como
conocidas/activas: `redprotierraargentina`, `red_biosip`,
`tabi.faud.unc`, `gaiauniversidadpermacultura`, `cooperativacaminantes`,
`comunidadsustentable.red`. Las otras 3 (`redbioca`, `redkopora`,
`germinarong`) quedan sin proteger — no son conocidas, siguen bajo el
algoritmo normal de bajas.

### 2. El mail semanal al Directorio y el de Telegram no eran el mismo proceso

Eran dos implementaciones independientes de la misma lógica: Python
(`enviar_resumen_telegram.py`, vía `enviar-resumen.yml`) armaba y
mandaba el mensaje de Telegram; `Code.gs` tenía su **propia** copia
(`enviarResumenSemanalDirectorio`, con su propio trigger semanal) que
volvía a leer los eventos y volvía a parsear `Fecha_Inicio` para mandar
el mail al Directorio. Las dos copias se desincronizaron sin que nadie
lo notara: el parser de Code.gs (`parsearFechaDDMMYYYY_`) solo entendía
`DD/MM/YYYY`, pero Python escribe `Fecha_Inicio` en ISO (`YYYY-MM-DD`)
desde el mismo commit que agregó el mail (15/08) — así que el mail al
Directorio viene mostrando casi ningún evento real desde hace ~7
semanas (solo los cargados a mano por el formulario web, que sí quedan
en DD/MM/YYYY). Telegram nunca tuvo el problema porque usa
`parse_fecha_flexible`, que ya entendía los dos formatos.

**Corrección — unificar en vez de parchear el parser:** la lección de
la corrección del 25/09 (REVISION_MANUAL/CONFIANZA_PUBLICABLE) y de
este mismo incidente es la misma: dos copias de la misma lógica en dos
lenguajes van a desincronizarse tarde o temprano. En vez de arreglar el
parser de Code.gs para que entienda ambos formatos (lo que deja la
duplicación intacta para la próxima vez), Python pasa a ser la única
fuente de verdad del contenido: arma el texto una sola vez y se lo
manda a Code.gs por el mismo canal de secreto compartido que ya usa
`avisar_evento_publicado` (acción nueva `enviar_resumen_directorio`).
Code.gs ya no vuelve a leer `Eventos` ni a parsear fechas — solo lee la
lista de consentimiento del Directorio y manda el mail. Se borraron
`enviarResumenSemanalDirectorio`, `proximosEventosActivos_`,
`parsearFechaDDMMYYYY_`, `armarCuerpoResumen_` y el trigger semanal
propio (`configurarTriggerResumenSemanal`) — el cron de GitHub Actions
ya dispara los dos envíos en la misma corrida.

**Pendiente manual:** el trigger viejo (`enviarResumenSemanalDirectorio`,
instalado alguna vez desde el editor) sigue registrado en Apps Script
hasta que alguien lo borre a mano desde Triggers (⏰) en
script.google.com — el código ya no tiene esa función, así que de
quedar el trigger solo fallaría en silencio sin romper nada, pero
conviene limpiarlo. También falta desplegar `Code.gs` (Implementar →
Gestionar implementaciones → Nueva versión) para que el canal nuevo
quede activo.

## Frontend mostraba casi ningún evento a fin de mes (31/10)

**Reporte:** "no se ven eventos" en hayminga.org. No era un problema de
datos ni del pipeline — la Sheet tenía 18 eventos activos y futuros
(confirmado leyendo el GViz directo), y `import-eventos.yml` venía
corriendo sin errores.

**Causa real:** `index.html` arrancaba preseleccionando el chip del
"mes actual" (`seleccionarMes(mesActualKey)` al cargar, agregado en
algún momento sin dejar rastro en estos docs — "para no mostrar el
rango completo de 6 meses sin filtrar"). "Mes calendario" es un corte
arbitrario: el 31/10, el mes actual tenía un solo evento (el de ese
mismo día) mientras había 17 más entre el 1/11 y abril — todos
invisibles por defecto detrás de un chip de mes que nadie toca al
entrar. Confirmado con Playwright real (`https://hayminga.org`):
1 card visible por defecto, 18 al limpiar filtros.

**Fix:** sacar el preseleccionado de mes al cargar — la vista por
defecto ya no fuerza ningún chip de mes, equivalente a tocar
"Limpiar" (mismo filtro de `mostrar-pasados` de siempre, por
`Fecha_Fin`/`Fecha_Inicio`). El selector de mes sigue funcionando
igual si el usuario lo usa a propósito; solo cambió qué se ve al
entrar. `poblarPeriodos()` ahora devuelve el array de conteos por mes
que ya calculaba (antes se descartaba), en vez de agregar una
segunda pasada de cálculo para decidir el default.

**Lección:** un filtro "inteligente" por defecto que corta por
calendario (día/semana/mes) tiene un borde que se rompe solo con el
paso del tiempo, sin que nadie toque el código — exactamente el tipo
de bug que no aparece en desarrollo (cualquier día del mes "funciona
a ojo") y solo se nota en producción, en el peor momento del ciclo.
Verificado en vivo con Playwright (Chromium headless) antes y después
del fix, no solo leyendo el código.

**Ajuste (mismo día):** "mostrar todo" como default tenía el problema
simétrico — crece sin límite a medida que se acumulen eventos lejanos
en el tiempo (el ejemplo real ya incluía uno de abril 2027). Default
revisado a **mes actual + el próximo** (`aplicarFiltros(2)`, tope por
`Fecha_Inicio` sumado al filtro de `mostrar-pasados` existente, sin
chip marcado): nunca tiene el borde vacío de fin de mes porque siempre
entra el mes completo que sigue, y no se dispara sin límite si la
agenda crece a futuro. "Limpiar" sigue mostrando todo, sin este tope —
solo cambió el default de carga. 13 eventos visibles de los 18
activos totales con este criterio.

**Hallazgo aparte, mientras se investigaba esto:** el volumen real de
descubrimiento es bajo — 5 eventos nuevos en los últimos 10 días de
`import-eventos.yml` (0,0,0,2,0,0,0,0,3,0), muy por debajo de la meta
de 50+ eventos activos de más abajo. No es un problema de este bug de
UI (que solo afectaba qué se mostraba de lo ya descubierto) — es la
cantidad real que hashtags/cuentas_seguidas están trayendo, aun con
las 137 cuentas restauradas el 07/10 (ver entrada de ese día). Queda
pendiente investigar aparte si hay más margen ahí (fuentes nuevas,
umbrales de confianza, etc.) — no se tocó nada de esto en esta misma
sesión.

## Revisión del embudo de descubrimiento: dónde se pierde el volumen (31/10)

Siguiendo el hallazgo de arriba, se revisó un log real completo
(`import-eventos.yml`, corrida del 30/10, run #41091644078, ~70 min de
pipeline real tras descontar el test suite del mismo job): **6.548
posts crudos** (981 de hashtags + 5.567 de `cuentas_seguidas`) → solo
**2** llegaron a loguearse en `extraer_evento()` (ambos descartados
como solo-texto) → **0** eventos nuevos. El embudo no se rompe en la
IA — se rompe antes, en los filtros deterministas de `procesar_post()`
(duplicado, cuenta excluida, antigüedad >180 días, idioma), que hasta
ahora no tenían ningún contador propio: era imposible saber cuál de
los cuatro se estaba comiendo el 99,97% restante.

**Aparte, sin relación de causa confirmada:** `cuentas_seguidas` pasó
de 137 (restauradas el 07/10) a 655 en `config.json` al 30/10 —
consistente con `MAX_ALTAS_POR_CORRIDA=25`/día acumulando sin pausa
desde la reactivación (25×~21≈518). No es un bug: `UMBRAL_INTENTOS_SIN_HIT=50`
(`curar_fuentes.py`) significa que ninguna cuenta agregada en esas
~3 semanas pudo todavía acumular 50 intentos sin resultado, así que
`curar()` no tuvo forma de depurar nada de ese lote. Queda como
sospecha razonable, no como hallazgo verificado, que ese crecimiento
esté diluyendo el pipeline sin aportar eventos.

**Descartada (31/10):** la idea de pedirle a la comunidad/Directorio
que refiera eventos manualmente — el mantenedor señaló que hoy no hay
nadie para gestionar esas respuestas y que el proyecto todavía no
tiene el volumen/reconocimiento para que la gente se acuerde de
avisar. Como alternativa se investigaron las 6 `cuentas_protegidas`
"institucionales" (redprotierraargentina, red_biosip, tabi.faud.unc,
gaiauniversidadpermacultura, cooperativacaminantes,
comunidadsustentable.red) por si mantienen una agenda propia
scrapeable. Búsqueda web genérica: ninguna aparece (SEO nulo para
este nicho). Chequeo real vía HikerAPI (`revisar_perfiles_protegidos.py`,
corrida única en workflow de diagnóstico temporal, borrado después):
**5 de 6 sí tienen link externo** que la búsqueda web no encontró
(`linktr.ee/redprotierra`, `redbiosip.com`, `gaia.org.ar`, un
Google Form de `cooperativacaminantes`, `comunidadsustentable.com.ar`).
Ninguno es un calendario estructurado, pero `linktr.ee/redprotierra`
linkeaba en vivo al formulario de inscripción del 12° Encuentro
Nacional de Epuyén 2026 — señal real de que estas cuentas anuncian su
evento insignia fuera de Instagram, fuera del radar actual del
pipeline. Sin resolver todavía cómo (o si) integrar esto.

**Hecho (31/10):** se instrumentó `procesar_post()` con un contador
por motivo (`_descartes_pre_ia`: `duplicado`, `cuenta_excluida`,
`post_antiguo`, `idioma_extranjero`, `pais_no_argentina_temprano`),
logueado al final de `run()` y volcado en `run_summary.json`. No
cambia ningún comportamiento — es puramente diagnóstico, para que la
próxima corrida real diga con datos cuál de los cuatro filtros
pre-IA es el que está colapsando el embudo, en vez de seguir
adivinando.

**Resultado de la primera corrida instrumentada (31/10, run #162,
~75 min):** 0 eventos nuevos otra vez. 7.186 posts crudos (1.135
hashtags + 6.051 de 678 cuentas_seguidas). De eso, 1.711 descartados
pre-IA (`post_antiguo`: 1.382 — 81% —, `pais_no_argentina_temprano`:
161, `duplicado`: 111, `idioma_extranjero`: 56, `cuenta_excluida`: 1).
Solo 11 posts llegaron a loguearse en `extraer_evento()`, y los 11
vinieron del canal de **hashtags** — el canal de **cuentas_seguidas
(6.051 posts) no mandó ni un solo post a la IA**. La aritmética no
cierra del todo (quedan ~5.460 posts de cuentas sin explicación clara
en los 5 motivos instrumentados ni en METRICA/errores) — queda
pendiente investigar ese punto ciego específico del canal de cuentas,
posible relación con el campo de fecha del posteo en ese endpoint.

**Hallazgo al revisar por qué (31/10):** `cuentas_seguidas` tenía
**170 de 680 cuentas (25%) de nutrición/cocina/recetas/salud** sin
ninguna relación con bioconstrucción (`victoria_veggie`,
`nutrite.uy`, `romina.nutricion`, etc. — una sin postear hace 1.491
días). Entraron vía `descubrir_candidatos()`: "sugerida por 3+ cuentas
nuestras" no es señal temática (el propio docstring del módulo ya
documentaba un incidente de surf/acroyoga por el mismo motivo).
Verificado antes de tocar nada: ninguna de las 170 produjo jamás un
evento en el Sheet (confirmado, pendiente o descartado) — se podían
sacar sin perder nada.

**Hecho (31/10):**
- `quitar_cuentas_nutricion.py` (one-off, dry-run por default) sacó las
  170 de `config.json` — quedan 510 `cuentas_seguidas`.
- `curar_fuentes.py`: `descubrir_candidatos()` ahora exige señal
  positiva en la bio antes de agregar una candidata (`_parece_relevante()`,
  vocabulario derivado directo de `config.json["hashtags"]` — no hay
  lista aparte para mantener). Al revés que `_parece_extranjero()` en
  `hiker_pipeline.py` (que deja pasar en caso de duda porque perder un
  evento real cuesta más que una llamada de más): acá agregar una
  cuenta mala es gasto recurrente todos los días hasta que `curar()`
  la detecte (mínimo 50 corridas), así que sin bio o sin señal, no se
  agrega. Costo: una llamada a HikerAPI por candidata que ya pasó el
  piso de `MIN_SUGERENCIAS_PARA_AGREGAR` (acotado, no por cada
  sugerida cruda).

**Apagado (31/10, a pedido del mantenedor):** con la última corrida
real mostrando que `cuentas_seguidas` (6.051 posts, 678 cuentas) no
aportó ni un evento, y sin evidencia todavía de que `_parece_relevante()`
alcance para que valga la pena seguir sumando cuentas, se apagó el
llamado a `descubrir_candidatos()` desde `curar_fuentes.py` (queda
comentado, no borrado — fácil de reactivar si en algún momento hay
evidencia de que aporta). `curar()` (las bajas por 50+ intentos sin
hit) sigue corriendo en el cron diario sin cambios — esa limpieza no
tiene el mismo riesgo.

**Hecho (31/10):**
- 20 hashtags nuevos agregados a `config.json` (revisados a mano con
  los datos reales de `candidatos_hashtags.py`, no todos los 54
  candidatos): `regeneracion`/`regeneración`, `sanmarcossierras`,
  `diseñoregenerativo`, `encuentroconstructivo`, `jorgebelanko`,
  `formacionesmatria`, `matriapermacultura`, `bambu`/`bambú`,
  `earthship`, `cubiertaverde`, `diseñocontierra`,
  `diseñopermacultural`, `agroecologia`/`agroecología`,
  `barromundial`, `ahisearmolaescuela`, `arquitecturaregenerativa`,
  `tinyhouse`. Quedaron afuera los genéricos (`arquitectura`,
  `comunidad`, `construccion` suelto, `taller`, `tierra`, `diseño`,
  `diplomatura`, `huerta`) y el cluster de hongos ya conocido
  (`cultivodehongos`, `fungi`, `fungo`, `girgolas`, `hongos`,
  `micelio`).
- `achicar_cuentas_sin_aporte.py` (one-off): a pedido del mantenedor,
  en vez de investigar el punto ciego de la aritmética de cuentas, se
  achicó directo la lista a solo lo que ya demostró aportar. De 510
  `cuentas_seguidas`, apenas **48** aparecían alguna vez como
  `Username` en todo el historial de Eventos (cualquier Estado —
  confirmado, pendiente o descartado). Se mantienen esas 48 más las 6
  `cuentas_protegidas` (2 de las cuales, `gaiauniversidadpermacultura`
  y `comunidadsustentable.red`, tampoco habían aportado nunca, pero
  quedan por la protección explícita) — **cuentas_seguidas queda en
  ~50**, el resto (~460) se sacó.

**Incidente real al correrlo (31/10):** la primera corrida del workflow
temporal imprimió "quedan 50 cuentas_seguidas" y terminó en verde, pero
el workflow tenía `permissions: contents: read` y ningún paso de
commit/push — escribió `config.json` en el runner efímero y el cambio
se perdió al terminar el job. `main` seguía con las 510 cuentas.
Detectado al verificar el archivo real en GitHub después (no asumir
que "corrida exitosa" implica "cambio guardado"). Corregido agregando
el mismo paso de commit que ya usa `curar-fuentes.yml`; confirmado en
la segunda corrida: `cuentas_seguidas` en 50 real en `main`.

## Pedido de referidos al Directorio — "crecer en profesionales" (31/10)

A pedido del mantenedor: en vez de (o además de) que el pipeline
encuentre eventos, usar a la gente que ya está en el Directorio para
que ayude a sumar más gente. Texto revisado varias veces con el
mantenedor antes de tocar código — tenía que ser simple ("gente muy
sencilla", sin la palabra "Directorio", sin listar profesiones) y
amigable, no corporativo.

**Hecho:**
- `Code.gs`: nueva acción `pedir_referido_directorio` (mismo secreto
  que `avisar_evento_publicado`/`enviar_resumen_directorio`). A
  diferencia de `enviarResumenDirectorio_`, manda a TODOS sin filtrar
  por `RecibeNovedades` — decisión explícita: esto no es "novedades",
  es un pedido puntual. Columna nueva `UltimoPedidoReferido` al final
  del Directorio (misma regla de siempre: nuevas columnas al final,
  `getOrCreateSheetWithHeaders_` ya sabe extender el header de una
  hoja existente). Un solo GET + como mucho un SET para toda la
  columna, no uno por fila — aprendida la lección del incidente de
  cuota de Sheets del mismo día (ver más arriba, `limpiar_pendientes_vencidos.py`).
- `pedir_referido_directorio.py`: dry-run por default (vista previa de
  cuántas personas recibirían el mail, de solo lectura — Python nunca
  escribe el Directorio, lo escribe solo Code.gs), `--escribir` le
  pide a Code.gs que mande de verdad. `MESES_COOLDOWN_REFERIDO = 2` en
  ambos lados (Python solo para la vista previa, Code.gs para la
  regla real) — una futura corrida no le repite el pedido a quien ya
  se le pidió hace menos de 2 meses.

**Code.gs desplegado y mail mandado (01/11):** confirmado con dry-run
primero (~5 personas, ninguna con pedido previo) y después con la
corrida real — **mail mandado a 5 personas**.

**Hecho (31/10):** de las 50 `cuentas_seguidas` + `cuentas_protegidas`,
**28 ya tenían email público cacheado** (gratis, de corridas
anteriores) y de esas, solo 1 ya estaba en el Directorio (que hoy
tiene apenas 5 personas) — **27 son contactos nuevos**. Se armó
`pedir_referido_cuentas_instagram.py`: a diferencia del script del
Directorio (donde Code.gs lee y filtra, porque esa hoja es suya),
acá Python ya tiene todo lo necesario (`CuentasIds` es de Python) y
calcula la lista final de emails (con email, no ya en el Directorio,
sin pedido reciente) — Code.gs solo la manda (acción nueva
`enviar_mail_lista`, relay puro sin leer ni escribir ninguna hoja).
Columna nueva `UltimoPedidoReferido` en `CuentasIds` (columna E),
mismo cooldown de 2 meses. Texto distinto al del Directorio — estos
contactos todavía no son miembros, así que el pedido es doble: sumarse
o compartirlo.

**Mail mandado (01/11):** dry-run confirmó las 27 cuentas (con sus
emails reales) antes de mandar — corrida real con `--escribir` mandó
el mail a las 27 y actualizó `CuentasIds!E` para las 27 en un solo
`batchUpdate`.

## Reintento de hashtags con error al final de la corrida (01/11)

Una corrida real tiró error en 13 de 75 hashtags al consultar `recent`
en HikerAPI — incluidos `#bioconstruccion` y `#minga`, que vienen
andando bien hace meses, así que no era que el hashtag dejó de existir
sino intermitencia puntual de la API. Antes, un hashtag que fallaba se
perdía esa corrida entera (`continue` sin registrar el motivo).

**Hecho:** el loop de hashtags de `hiker_pipeline.py`'s `run()` se
extrajo a una closure `_procesar_hashtag(hashtag) -> bool` que devuelve
si falló el fetch de `recent`. Al terminar la primera pasada sobre
todos los hashtags, se reintentan una sola vez los que fallaron. No es
un backoff ni reintento infinito — una sola pasada extra al final,
suficiente para la intermitencia observada.

## "Publicar y que reporten" — invertir la moderación de pendientes (31/10-01/11)

Pregunta del mantenedor: ¿qué pasa si publicamos los pendientes
directamente y agregamos un mecanismo para que cualquiera los reporte
si están mal, en vez de frenarlos en revisión manual que a veces no
llega? Postura explícita: "lo máximo que puede pasar es que no sea
correcto y no pasa nada" — poner la depuración del lado del usuario,
no del filtro previo.

**Alcance acordado:** se publican todos los pendientes salvo
`confianza=baja` (duplicados y país no resuelto ahora publican si la
confianza es alta/media). Los reportes no requieren identificarse —
solo un motivo (ej. "no es de Argentina", "evento duplicado") y texto
libre opcional.

**Hecho (gate de publicación, esta entrada):**
- `processor.py`: `validate_event_data()` ahora calcula
  `activo_salvo_pais` — la misma fórmula de `activo` pero sin exigir
  país resuelto. `extract_event_data()` (canal de mail intake) publica
  igual (`activo=True`, `estado=confirmado`) cuando falta solo el país,
  `activo_salvo_pais` es true y `confianza` está en
  `CONFIANZA_PUBLICABLE` — mismo cambio espejado en
  `hiker_pipeline.py`'s `procesar_post()`, después de los filtros
  duros existentes (evento virtual sin país, país confirmado no
  Argentina), que siguen teniendo prioridad.
- `sheets.py`'s `append_events()`: las dos ramas de duplicado (clave
  exacta y match probable/difuso) ya no fuerzan
  `pendiente_confirmacion` sin condición — solo lo hacen si la
  confianza NO es publicable. Con confianza alta/media se publica
  igual, manteniendo siempre la nota de contexto en la descripción
  (el duplicado sigue siendo visible para quien lo revise después).
- No se tocó nada para `confianza=baja`: sigue yendo 100% a
  `pendiente_confirmacion`, sin excepciones.

**Mecanismo de reporte construido (01/11):** sin hoja nueva —
reutiliza `Eventos`/`?pendientes` tal cual ya existían, a pedido
explícito del mantenedor ("es más de lo mismo, no generar otra hoja").

- 3 columnas nuevas al final de `Eventos` (`Reportes_Cantidad`,
  `Reportes_Tokens`, `Reportes_Motivos`), agregadas a `COLUMNS` en
  `sheets.py` solo para que `ensure_header()` no marque desincronizado
  — Python nunca las lee ni las escribe, son enteramente de `Code.gs`.
- `Code.gs`: nueva acción pública `reportar_evento` (sin secreto, como
  `directorio_alta`) en `reportarEvento_()`. Motivos fijos (6, con
  "No es un evento real" y "No es de bioconstrucción" fusionados en
  uno solo por decisión del mantenedor): país, duplicado, fecha,
  ubicación, no es de bioconstrucción, otro (con texto libre).
- **Sin identificación de quien reporta** (decisión explícita, ver
  pregunta original del mantenedor). Se consideró filtrar por IP
  distinta, pero Apps Script no expone la IP del caller en
  doPost/doGet (confirmado contra la documentación oficial de Web
  Apps: `e` solo trae `queryString`/`parameter`/`parameters`/
  `pathInfo`/`postData`) — en cambio, el frontend genera un token
  random guardado en `localStorage` la primera vez, así un solo click
  repetido no cuenta como varios reportes. Débil (se resetea borrando
  storage o en ventana privada) pero alcanza como disuasivo liviano,
  consistente con el resto del sitio (sin login, sin fricción).
- **Al tercer reporte de tokens distintos** el evento se suspende solo
  (`Activo=false`, `Estado=pendiente_confirmacion`) y entra a la cola
  de revisión de siempre — ningún código nuevo de revisión. La nota
  con los motivos se prepende a `Descripción`, mismo patrón que ya usa
  el aviso de duplicado en `sheets.py`.
- `notificarPendientes()` solo mira filas nuevas desde la última
  corrida (pensado para altas en la cola, no para una fila vieja que
  recién ahora pasa a pendiente) — por eso la suspensión manda un mail
  directo a `germanv@gmail.com` en el momento, en vez de depender de
  ese trigger.
- Frontend: botón discreto "¿Algo no está bien con este evento?" en
  el modal de detalle (no en cada card de la grilla, para no tentar a
  reportar sin abrir el evento primero) → mini-form con el selector de
  motivos + comentario libre opcional, mismo patrón de modal que
  "Quiero contactar" del Directorio.

**Migración del backlog construida (01/11):** `migrar_pendientes_publicables.py`
— mismo patrón que `limpiar_pendientes_vencidos.py` (un solo GET de rango,
dry-run por default, `--escribir` para aplicar, nunca borra filas).
Publica (`Activo=true`, `Estado=confirmado`) todo `pendiente_confirmacion`
con confianza alta/media que además pase los mismos filtros duros que ya
aplica `procesar_post()` a eventos nuevos: país confirmado no-Argentina,
virtual sin país resuelto, fecha ya vencida, o rango de fechas inválido
quedan tal cual estaban (no es un retroceso, solo no se adelantan). Sin
`anio_confirmado` disponible en el backlog (es una señal solo de
extracción, no se persiste) — no se puede replicar esa parte exacta de
`activo_salvo_pais`, pero el resto de los filtros alcanza para no
publicar nada que la política nueva no publicaría igual.

**Corrida real (01/11):** el dry-run contra la planilla encontró 12
pendientes publicables, pero 4 eran reposts del mismo evento que otras
2 filas del lote (el propio pipeline ya los había marcado "posible
duplicado"/"repost" en su Descripción al descubrirlos: "12° Encuentro
Nacional en Patagonia - Red Protierra Argentina" x3, "Manos a la Tierra
- Taller de Bioconstrucción" x3). Publicar los 3 de cada grupo hubiera
puesto cards repetidas del mismo evento en el sitio a la vez — a
diferencia del resto del backlog, acá ya se sabía de antemano que eran
duplicados, no hacía falta esperar un reporte. Se armó
`descartar_duplicados_migracion_pendientes.py` (one-off, mismo patrón
dry-run/`--escribir`) para descartar los 4 reposts por Id antes de
migrar — **resultado: 4 descartados, 8 publicados**.

Esto también mostró un gap real en `find_probable_duplicate()`
(`sheets.py`): el score de solapamiento de nombre ya existía (ratio de
palabras compartidas, umbral 0.6 o 0.99 según si es la misma cuenta),
pero solo servía para marcar y mandar a revisión/publicar, nunca para
descartar solo — así es como terminaron existiendo 3 filas separadas
del mismo evento en primer lugar.

**Descarte automático de duplicados certeros (01/11):** a pedido del
mantenedor, se agregó `_RATIO_CERTEZA_DESCARTE = 0.92` — por encima de
este umbral (bastante más estricto que el 0.6 para solo flaguear), el
repost se descarta directo (`Estado=descartado`) en vez de publicarse o
mandarse a revisión, **sin importar la confianza extraída**: acá lo
que manda es la certeza del duplicado, no la confianza de la
extracción. `find_probable_duplicate()` ahora devuelve
`(evento_existente, es_certero)` en vez de solo el evento. La señal por
cuenta de Instagram (`_RATIO_MINIMO_NOMBRE_MISMA_CUENTA = 0.99`) ya
era lo bastante estricta para matchear, así que cualquier match por esa
vía cuenta como certero directamente.

También se endureció la rama de clave exacta de `append_events()`
(mismo nombre normalizado + fecha + provincia, distinto posteo de
origen): antes publicaba igual con confianza alta/media, ahora se
descarta siempre — es la señal más fuerte posible sin ser literalmente
el mismo post, así que no hay razón para esperar un reporte.

El resguardo existente (`_son_ediciones_distintas`, para no confundir
"Módulo I"/"Módulo II" del mismo curso) se mantiene intacto — el umbral
más estricto es sobre el ratio, no reemplaza ese chequeo.

## Dos incidentes reales tras publicar la migración (01/11)

**Botón de reportar rompía el modal:** `onclick="abrirReportarEvento(" +
JSON.stringify(...) + ")"` metía comillas dobles (las que usa
`JSON.stringify`) dentro de un atributo HTML ya delimitado por comillas
dobles — el navegador cortaba el atributo en la primera comilla de
adentro, rompiendo el resto del modal (el link "Ver publicación
original" incluido) en cualquier evento con nombre con espacio, es
decir, siempre. Corregido con el mismo patrón de escapado que ya usaba
el botón "Quiero contactar" del Directorio (comillas simples + `esc()`
alrededor de cada valor). A pedido del mantenedor, el link de reportar
se sumó también al pie de cada card de la home (al lado de "Ver
publicación"), no solo dentro del modal.

**La migración publicó 2 duplicados de eventos ya confirmados:**
`migrar_pendientes_publicables.py` solo revisaba duplicados DENTRO del
propio lote de pendientes que migraba — nunca cruzó contra eventos que
YA estaban `confirmado` desde antes. "12° Encuentro Nacional en
Patagonia - Red Protierra Argentina" y "Autonomía es Libertad" (mismo
nombre y fecha exactos que otras dos filas confirmadas mucho antes)
quedaron duplicados en el sitio. `corregir_duplicados_post_migracion.py`
los descartó — pero **su primera corrida tenía el mismo bug**: solo
puso `Estado=descartado` y dejó `Activo=true` sin tocar. El frontend
filtra por `Activo`, no por `Estado`, así que los duplicados siguieron
visibles pese a figurar "descartado" en la planilla — el mantenedor lo
reportó de nuevo, se agregó la escritura de `Activo=false` que faltaba
y recién ahí se resolvió de verdad.

**Lección en los dos casos:** verificar el resultado contra la fuente
real (el sitio, la planilla) antes de dar un fix por cerrado, no
alcanza con que el script corra en verde — mismo principio que el
incidente del 31/10 con `achicar_cuentas_sin_aporte.py` ("corrida
exitosa" no es "cambio guardado", ver más arriba), ahora aplicado a
"la fila dice lo que yo esperaba" en vez de "lo que el sitio realmente
muestra".

## Descarte automático de duplicados — la señal más fuerte, no la única (01/11)

`find_probable_duplicate()` (gap señalado más arriba) también tiene un
límite conocido que el umbral de certeza no resuelve: solo compara
contra eventos ya registrados en el Sheet. Un evento que ya estaba
`confirmado` ANTES de que `migrar_pendientes_publicables.py` corriera
sí entra en esa comparación (es parte de `existentes`), así que en
teoría el camino normal de `append_events()` lo hubiera agarrado — el
problema real fue que la migración no pasa por `append_events()` en
absoluto, solo flipea `Estado`/`Activo` de filas ya escritas, sin
re-correr ninguna detección de duplicados. Si en el futuro se vuelve a
correr una migración o corrección masiva de este tipo, conviene
cruzarla contra `find_probable_duplicate()`/`event_dedupe_key()` antes
de escribir, no asumir que "ya pasó los filtros alguna vez" sigue
siendo cierto.

## Hashtags con 404 persistente nunca detectados por curar_fuentes.py (02/11)

Revisión de la corrida del 02/11: 10 hashtags dieron 404 tanto en el
intento inicial como en el reintento del 01/11 — `#arteytierra`,
`#pajaencofrada`, `#techovivo`, `#obrascuela`,
`#voluntariadobioconstruccion`, `#tallerdebarro`, `#cursodebarro`,
`#formacionesmatria`, `#bambú`, `#ahisearmolaescuela`. Caso confirmado
con evidencia directa: `bambu` (sin tilde) está en `config.json` y
funciona todos los días; `bambú` (con tilde) es el mismo hashtag
duplicado y es uno de los que falla siempre — ese caso puntual se
explica solo. Para los otros 9 no hay confirmación oficial de qué
significa el 404 (no se encontró documentación de HikerAPI al
respecto, y no hay credenciales ni acceso directo a Instagram desde
acá para probar) — la inferencia es indirecta: el mismo patrón de
consulta funciona para ~65 hashtags más todos los días, así que no es
un bug genérico, y las 10 fallas se repitieron igual en dos corridas
reales separadas.

**Causa raíz real encontrada:** el loop de hashtags (y el de
`cuentas_seguidas`, mismo patrón) hacía `return`/`continue` en el
error de fetch ANTES de registrar el intento en `fuentes_resultados`
— una fuente que siempre tira error nunca acumulaba `IntentosSinHit`
en `FuentesStats`, así que `curar_fuentes.py` nunca la iba a detectar,
sin importar cuántas corridas pasaran. Corregido: ahora se registra el
intento sin hit antes del corte por error, en los dos loops.

**Decisión del mantenedor:** sacar los 10 ahora en vez de esperar a
que el mecanismo recién arreglado los detecte solo (50+ corridas) —
costo de estar equivocado es bajo, se re-agregan fácil a `config.json`.
`cuentas_seguidas` quedó en 65 hashtags (antes 75).

## Dos hallazgos de revisión visual del sitio (02/11)

**Eventos largos parecían vencidos en la home:** la card de la grilla
solo mostraba `Fecha_Inicio`, nunca `Fecha_Fin` — un voluntariado de
meses (inicio 1/9, fin 28/2/2027) o un curso en etapas (inicio 8/9, fin
3/11) se veían como eventos de septiembre ya pasados el 2/11, aunque
el filtro de "ya pasó" (que sí mira `Fecha_Fin`) los dejaba pasar
correctamente — no era un bug de filtrado, era que la fecha real nunca
se mostraba. Se agregó `formatRangoFechaCorta()` (fecha corta, con
rango "1 sept → 28 feb 2027" cuando fin ≠ inicio) para la card de la
grilla — el modal de detalle ya mostraba el rango completo, esto lo
iguala.

**Faltaba un motivo de reporte para "no tiene imagen":** varias cards
muestran el placeholder 🏠 en vez de la foto real del evento (`img`
vacío o el link de Drive roto) — se agregó "Falta la foto o imagen" a
la lista de motivos fijos del mecanismo de reporte (`index.html` +
`MOTIVOS_REPORTE_VALIDOS` en `Code.gs`).

## Directorio: borrador + confirmar/rechazar, en vez de pedir el formulario desde cero (11/2026)

Con el Directorio en 7 personas y la cola de 93 DM a organizadores
vieja (ver sección de Instagram más arriba), surgió una idea más
simple que mandar el DM de invitación de siempre: en vez de pedirle al
organizador que llene el formulario desde cero, armar el perfil
nosotros con datos que ya están disponibles (qué evento publicó, su
bio pública de Instagram — gratis, misma llamada que ya se paga para
`EmailPublico`) y mandarle un link para que solo diga "sí", "con
cambios" o "no". Decisión del mantenedor: tiene que ser opt-in
explícito, nunca publicar el borrador sin que la persona lo confirme
— a diferencia de un evento (un hecho ya público), un perfil del
Directorio es una afirmación sobre una persona (`PATRONES.md`: "el
sitio no clasifica personas"), así que presumir consentimiento no
corresponde acá aunque sí se usa ese criterio para Eventos.

**Piloto de solo lectura, primer paso:** `armar_perfiles_organizadores.py`
reusa el agrupado por cuenta de `mensajes_organizadores.py` (se le
agregaron `provincia` y `evento_citado` al dict que ya devolvía),
filtra gratis por cuentas con `EmailPublico` ya cacheado en
`CuentasIds` que no estén ya en el Directorio, y solo para ese
subconjunto acotado (`--limite`, default 10) llama a HikerAPI para
traer `biography`/`full_name` y armar el borrador. No escribe nada
todavía — es el paso de "mirar los datos antes de decidir" (ver
`ESTRATEGIA.md`).

**Mecanismo de confirmación, reusando el formulario público en vez de
construir uno nuevo** (idea del mantenedor: evita pasar texto libre
largo, como la bio, por parámetros de URL en un mail):

- `Directorio` suma tres columnas al final (`Activo`, `Estado`,
  `FechaRechazo` — mismo criterio de "nunca reordenar" que ya rige
  Eventos). Igual que `RecibeNovedades`, solo un `Activo=false`
  explícito oculta: las 7 filas de antes de esta columna (ya
  confirmadas a mano) se siguen mostrando sin backfill.
- `crearBorradorDirectorio_` (Code.gs, protegida con el mismo secreto
  que `subir_imagen`/`avisar_evento_publicado` porque la llama Python,
  no el form público) crea la fila con `Activo=false`,
  `Estado=borrador` — invisible en el sitio.
- El mail (todavía no se manda — falta ese paso y revisar el texto con
  el mantenedor, mismo proceso que ya se siguió con
  `pedir_referido_directorio`) llevaría un link con el `Id`, no los
  datos: `hayminga.org?directorio=1&id=XXXX`.
- `index.html`: ese link fuerza la vista Directorio, busca esa fila en
  el feed GViz que el sitio ya lee (público, sin backend nuevo para
  esto) y precarga el formulario existente con lo que ya armamos. Un
  botón nuevo "No, gracias" (oculto salvo en este modo) llama a
  `directorio_rechazar`.
- Al enviar, si se estaba editando un borrador, el form manda
  `directorio_confirmar` con el `Id` en vez de `directorio_alta` —
  `confirmarPersonaDirectorio_` (Code.gs) ACTUALIZA esa fila por Id en
  vez de appendear una nueva (mismo patrón de buscar-por-Id que ya
  usan `confirmarEvento_`/`descartarEvento_` para Eventos) y pone
  `Activo=true`, `Estado=confirmado`.
- `rechazarPersonaDirectorio_`: la fila nunca se borra (PATRONES.md) —
  queda `Activo=false`, `Estado=descartado`, con `FechaRechazo` (fecha
  de hoy) para no volver a ofrecérselo en una corrida futura. Pedido
  explícito del mantenedor: hay que poder distinguir "nunca
  respondió" de "dijo que no", no solo que quede invisible en los dos
  casos por igual.

**Conectado de punta a punta (11/2026):** `armar_perfiles_organizadores.py
--escribir` le pide a `crearBorradorDirectorio_` que cree la fila y mande
el mail — texto revisado y aprobado con el mantenedor en varias rondas
(mismo proceso que ya se siguió con los dos mails de referidos):
misión de hayminga primero (tomada tal cual de la sección "¿Qué es
hayminga?" de `index.html`, no inventada de nuevo), mención activa
("armamos tu perfil", no "pensamos que te podría interesar"), "gratis
hoy y siempre", asunto en tono de agradecimiento referenciando el
evento propio (más efectivo que un asunto genérico de marca en
cold-outreach, según varios estudios de la industria — Belkins,
Backlinko; no son fuentes académicas, pero coinciden en la dirección).

**Confirmar/rechazar con un clic, sin pasar por el formulario** — se
sumaron dos rutas a `doGet` (mismo mecanismo que ya usa "Quiero
contactar" vía `?token=`): `?confirmar_directorio=<id>` activa el
borrador tal cual está (exige `Estado=borrador`, para que un link
viejo no reviva algo ya rechazado), `?rechazar_directorio=<id>` hace lo
mismo que el botón "No, gracias" del formulario. "Quiero cambiar algo
antes" sigue siendo el único que abre el sitio, porque ahí sí hace
falta escribir algo.

**Primera corrida real (10/11, `--limite 2`), vía workflow temporal
autorizado por el mantenedor:** funcionó de punta a punta — 38
organizadores elegibles encontrados (con email cacheado, sin estar en
el Directorio, muchos más que los 93 de la vieja cola de DM), 2
borradores creados y 2 mails mandados de verdad.

**Hallazgo real, no solo una corrida de prueba limpia:** los dos
eventos citados en los mails (`Curso de Hongos Mágicos – Psilocybe
cubensis`, `Taller de Cultivo de Gírgolas`) son del cluster de "hongos"
que `PATRONES.md`/este mismo documento ya identificaron como ruido
temático conocido en otras partes del pipeline (hashtags
`cultivodehongos`/`fungi`/`girgolas`/`hongos`/`micelio`, excluidos a
propósito en `candidatos_hashtags.py`). `mensajes_organizadores.py`
no tiene ese mismo filtro — agrupa por cuenta cualquier evento
`confirmado`, sin chequear si el evento mismo es on-topic. Para una de
las dos cuentas (`@arteytierrabioconstruccion`) la bio real de
Instagram sí es de bioconstrucción, así que el evento citado parece
ser ruido puntual de esa cuenta, no una cuenta mal targeteada — pero
no hay evidencia todavía para la otra (`@ecoaldea_nakkal`, sin bio
pública). **Decisión del mantenedor: no filtrar por tema del evento
citado** — en Fase 1 cobertura gana a precisión (mismo criterio que
`ESTRATEGIA.md` ya aplica al resto del pipeline), prefiere manejar esa
ambigüedad puntual a cambio de más perfiles creados.

**Corrida completa (10/11, `--limite 50`, resto del pool):** los 36
organizadores restantes procesados sin errores — 36/36 borradores
creados y mails mandados. Sumado a los 2 de la corrida piloto: **38
borradores creados en total, 0 errores de Code.gs en ninguna de las
dos corridas.**

**Métrica antes/después de esta tanda (10/11):**

| | Antes | Después de las 2 corridas |
|---|---|---|
| Directorio confirmado (`Activo=true`, visible en el sitio) | 7 | 7 (sin cambio — nadie confirmó todavía) |
| Borradores pendientes (`Estado=borrador`) | 0 | 38 |
| Total de filas en `Directorio` | 7 | 45 |

La fila "confirmado" no se mueve con esta corrida — depende de que
cada organizador abra el mail y haga clic en alguno de los tres links.
Esa es la métrica que hay que volver a mirar en los próximos días, no
ahora: cuántos de los 38 confirman, cuántos rechazan, cuántos no
responden. Si en una semana el número de confirmados sigue en 7, el
canal no está funcionando — si sube, funciona.

## Directorio: automatizar el envío por corrida + ampliar el pool (11/2026)

A pedido del mantenedor, dos cambios sobre el piloto de arriba:

**Pool ampliado, pero no a cualquier costo:** `_organizadores_candidatos()`
(nueva, en `armar_perfiles_organizadores.py`) suma cuentas con un evento
`pendiente_confirmacion`, no solo `confirmado` — `descartado` sigue
sin contar, porque ahí ya se determinó activamente que no es un
evento real o es un duplicado, y eso sí sería peor que no invitar.
Separado a propósito de `mensajes_organizadores.analizar()` (sigue
solo `confirmado`): ese alimenta la cola vieja de DM
(`dm_organizador`), cuyo texto afirma "ya está publicado" — ahí tiene
que seguir siendo cierto. El nuevo campo `evento_confirmado` viaja
hasta `Code.gs` y `avisarBorradorDirectorio_` elige un asunto y una
primera línea distintos cuando el evento todavía se está revisando,
para no afirmar algo falso.

**Automatizado por corrida, con tope duro:** `correr_automatico()`
cuelga de `hiker_pipeline.py`, siempre con `--escribir` pero acotado a
`_MAX_POR_CORRIDA_AUTOMATICA = 5` — mismo criterio que
`_MAX_VALIDACIONES_ORGANIZADOR_POR_CORRIDA` en ese mismo archivo, y
la misma razón de fondo que ya aprendió este proyecto dos veces con
`curar_fuentes.py` (515 cuentas de golpe, después 2976 más): un
auto-send sin tope duro por corrida es peligroso por diseño,
no alcanza con un piso de calidad. Acá el riesgo es más alto que en
esos casos — es un mail real a una persona real, no solo escribir una
fila.

**Corrección (11/11):** arrancó colgado de `email_intake.py` (cada 3h,
mismo lugar que `contenido_instagram.generar()`) — pero a diferencia
de la cola de Instagram, invitar a alguien al Directorio no tiene
apuro de horas, y cada 3h multiplicaba el tope real a ~40/día en vez
de 5. Movido a `hiker_pipeline.py`, después del import diario: un tope
de 5 significa 5 de verdad, una vez por día, y se sube con datos
reales de cuántos confirman — no de entrada.

## Corrección: miles de archivos "evento.jpg" indistinguibles en Drive (27/11)

Reportado por el mantenedor al mirar su Drive. `subir_imagen_a_drive()`
(ver PATRONES.md, fix de imágenes que vencen) subía cada imagen con el
nombre literal `evento.{ext}`, siempre — Drive no dedup por nombre, así
que cada corrida diaria desde que existe esa función fue sumando
archivos nuevos, todos llamados igual. No es pérdida de datos ni un
link roto (cada archivo tiene un id de Drive único y su propio link
estable, que es lo único que usa el sitio) — es solo que la carpeta se
volvió inmanejable a simple vista.

**Fix:** `subir_imagen_a_drive()` suma un parámetro `nombre_base`
(default `"evento"`, para no romper compatibilidad) y los dos
llamadores (`hiker_pipeline.py`, `reparar_imagenes.py`) ahora pasan el
shortcode del post de Instagram — ya único por construcción, es la
misma clave que usa el dedup de `sheets.py`. Los archivos viejos no se
tocan (no hay forma de reconciliarlos retroactivamente con su evento
sin re-descargarlos todos); solo cambia el nombre de los que se suban
de acá en adelante.

**La pregunta del mantenedor destapó algo más real que el nombre:**
"¿no hay duplicados o algo así?" — sí. La imagen se sube apenas se
extrae el evento, **antes** de que `append_events()` decida si es un
repost/duplicado de algo ya guardado. Medido contra el Sheet real: de
320 eventos con imagen subida, **134 (42%) terminaron
`Estado=descartado`** — la imagen se subió igual y quedó huérfana en
Drive, nunca usada. No sale plata extra (la descarga/extracción con IA
ya se paga para saber si es duplicado, subir a Drive es gratis), es
solo espacio y desorden.

**Decisión (menos riesgo, no la causa de raíz):** en vez de reordenar
`hiker_pipeline.py` para chequear duplicado antes de subir (toca lógica
central, más chance de romper algo), se agregó
`limpiar_imagenes_descartadas.py` — uno-off que mueve a la papelera
(recuperable 30 días) las imágenes de filas ya `Estado=descartado`, vía
nueva acción `borrarImagenDrive_` en `Code.gs`. Dry-run por default. Se
puede volver a correr cada tanto en vez de resolver la causa de fondo.

**Corrida real (27/11), vía workflow temporal autorizado por el
mantenedor:** dry-run confirmó los 134 casos medidos en el Sheet;
`--escribir` movió **134/134 a la papelera, sin errores**.

## Corrección grave: el import diario llevaba 7 días sin correr (17/12)

Reportado por el mantenedor: "no funciona el proceso diario". El
workflow `import-eventos.yml` venía fallando todos los días desde el
11/12 (runs #203 a #209, 7 corridas seguidas) en el paso "Ejecutar
pruebas" — y como ese paso no tiene `if: always()`, el fallo saltea
por completo "Descubrimiento por hashtag (HikerAPI)": **cero eventos
nuevos importados durante una semana entera**, sin que nadie se
enterara porque además el aviso de Telegram de esos días chocó con un
`ConnectionResetError` propio (ver más abajo).

**Causa real: no era un bug del pipeline, era data rot en los tests.**
Varios tests fijaban `"fecha_inicio": "10/12/2026"` como fecha
"futura" esperando que `procesar_post()`/`extract_event_data()`
devolvieran un evento activo — pero ninguno de los dos aceptaba un
`today` inyectable (al revés que `validate_event_data()`, que sí lo
tiene desde antes). Apenas la fecha real cruzó el 10/12, el pipeline
hizo exactamente lo que tiene que hacer (descartar un evento ya
pasado) y los tests, que asumían que siempre iba a ser "el futuro",
empezaron a fallar — 11 tests en `CuentasEmailTests`, `ProcessorTests`
y `DescartesPreIaTests`.

**Fix de raíz, no un parche de fecha:** se agregó el mismo parámetro
`today: date | None = None` (default None = hoy real, cero cambio de
comportamiento en producción) a `extract_event_data()` y
`procesar_post()`, igual que ya tenía `validate_event_data()` — y los
11 tests ahora inyectan una fecha fija (`today=date(2026, 12, 10)` o
`date(2026, 9, 1)`, consistente con sus propios fixtures) en vez de
depender del reloj real. Esto no vuelve a pasar con estos tests
puntuales, pero el patrón (fecha "futura" a mano sin inyección) puede
repetirse en tests nuevos — si una corrida futura vuelve a fallar
justo en fechas, revisar primero si algún test nuevo cayó en la misma
trampa.

**Hallazgo aparte, menor pero real:** el paso "Avisar resultado por
Telegram" también falló esos mismos días con
`ConnectionResetError`/`requests.exceptions.ConnectionError` al llamar
a la API de Telegram — parece transitorio (sin wrapper de reintentos,
al revés que las llamadas a Sheets en `_con_reintentos()`), no
investigado a fondo todavía. Si se repite, agregarle el mismo patrón
de reintentos.

**El primer intento de arreglarlo en caliente volvió a fallar — dos
veces más, mismo patrón que ya pasó el 11/27 con `notificar_run.py`:**
al pushear el fix de arriba a `main`, "Ejecutar pruebas" siguió
rompiendo, ahora por `ModuleNotFoundError` — `tests/test_import_pipeline.py`
en `main` ya traía las clases de test de `limpiar_imagenes_descartadas.py`
(pusheadas el 27/11 junto con el resto del archivo de tests) pero el
módulo en sí nunca se había sincronizado, porque es intencionalmente
"solo rama" (corre vía workflow temporal, no desde ningún cron). Se
sincronizó. Al re-disparar, encontró un segundo gap: `hiker_pipeline.py`
en `main` ya llama a `armar_perfiles_organizadores.correr_automatico()`
(agregado el 27/11), pero ese módulo tampoco estaba en `main` — no
rompía el import (el `try/except` lo atrapaba), pero el piloto de
perfiles del Directorio fallaba en silencio todos los días desde
entonces. También sincronizado. Recién en el tercer intento (commit
`0d0a24c`) "Ejecutar pruebas" pasó limpio y el descubrimiento por
hashtag arrancó de verdad.

**Lección, van tres veces con el mismo error:** cherry-pickear archivos
sueltos a `main` en vez de mergear la rama completa es frágil — un
archivo de tests que depende de un módulo, o un módulo que depende de
otro, puede quedar en `main` sin su contraparte sin que nadie lo note
hasta la próxima corrida de CI. Antes de dar por cerrado cualquier push
a `main` de acá en más: correr
`git diff --stat origin/main origin/claude/serene-wozniak-vcphye -- import/ index.html`
y confirmar que lo que queda en el diff es solo lo esperado (`Code.gs`,
manual; `config.json`, autocuración de `main`) — no asumir que un push
puntual no dejó ninguna dependencia colgando.

## Corrección: los borradores del Directorio se mostraban igual en el sitio (11/11)

Reportado por el mantenedor al entrar a hayminga.org: los 38
borradores (`Activo=false`) aparecían en la grilla pública del
Directorio, sin filtrar. Mismo bug ya documentado para `Activo` de
Eventos (ver `todosLosEventos` en `index.html`, y PATRONES.md
"Booleans nativos rompen GViz"), reintroducido acá sin darse cuenta:
el filtro nuevo comparaba `String(p['Activo'] || '').toLowerCase() ===
'false'`, y cuando GViz devuelve `Activo` como booleano nativo (no
como texto) `false || ''` da `''`, no `false` — el filtro nunca
disparaba y todo quedaba visible. Eventos ya resuelve esto comparando
los dos casos posibles (`=== 'true' || === true`); el filtro de
Directorio ahora hace lo mismo (`=== 'false' || === false`).

## Corrección grave: el canal de hashtags quedó en cero por 410 Gone (18/12)

Reportado por el mantenedor: "sigo habiendo muy pocos eventos", incluso
después de recuperar la corrida diaria del incidente del 17/12. Revisando
las dos corridas exitosas post-fix (17/12 10:27 y 16:24hs), el canal de
`cuentas_seguidas` funcionaba normal (26 cuentas, decenas de posts), pero
el canal de hashtags dio **0 posts en los 65 hashtags configurados, en
ambas corridas, con reintento incluido** — log: `hashtags — recent: 0
post(s)`. El detalle muestra `410 Client Error: Gone` en
`v2/hashtag/medias/recent` para cada uno de los 65 hashtags, sin
excepción. No es la intermitencia ya documentada (ver Etapa 9.6: 404s
puntuales que se resuelven solos en el reintento) — 410 es distinto de
404: significa que el recurso existía y fue dado de baja, no que falló
una consulta puntual. Confirmado en dos corridas separadas, mismo
resultado en las dos.

El código ya tenía prevista esta contingencia: `fetch_hashtag_posts()`
(endpoint `v1/hashtag/medias/top`) se mantuvo sin borrar cuando se apagó
con el flag `USAR_TOP` el 15/08, justamente "como red de seguridad si el
endpoint v2 de /recent se cae o cambia". **Fix:** `USAR_TOP = True` en
`hiker_pipeline.py` — vuelve a traer posts por `/top` además de (en caso
de que vuelva a andar) `/recent`. Tests (222) corridos en verde antes de
pushear. Pendiente: correr en producción y confirmar que `/top` trae
volumen real — la medición de agosto (0 eventos aportados por /top en 3
corridas) fue con `/recent` funcionando normalmente en paralelo; ahora es
la única fuente de hashtags, así que ese dato ya no es representativo.

**Actualización (18/12, mismo día):** `/top` también da 410 Gone en los
65 hashtags — confirmado corriendo `USAR_TOP=True` en producción real (0
eventos, 76 llamadas HikerAPI de más gastadas para nada). No es un
problema de nuestro código ni de la cuenta de HikerAPI: **Instagram
cerró la feed de secciones de hashtag el 10/11/2026** y HikerAPI dio de
baja `/v1/hashtag/medias/*` y `/v2/hashtag/medias/*` (top, recent, clips
y sus variantes `chunk`) en consecuencia — responden 410
`EndpointDeprecated`, sin cargo, y el body del error señala a dónde ir
(`/g2/hashtag/medias`; no hay reemplazo para el orden "recent"). Fuente:
`hikerapi.com/changelog.md` versión 1.8.4 (13/11/2026) y el OpenAPI spec
(`api.hikerapi.com/openapi.json`, mismo versionado), leídos directo.
`USAR_TOP` se volvió a apagar — no tiene sentido pagar por una llamada
que siempre devuelve 410.

**Migración a `/g2/hashtag/medias` (18/12, mismo día):** antes de
escribir el parser se corrió un workflow de diagnóstico temporal contra
2 hashtags reales para confirmar el formato de respuesta (no hay
`HIKERAPI_KEY` en este sandbox). Confirmado con datos reales:
- Un post foto o carousel trae la imagen en
  `image_versions2.candidates[0].url`, igual que el `_item_v2_a_post`
  viejo.
- Un reel/clip (la mayoría de lo que trae este endpoint) **no** trae
  `candidates` ahí — solo el thumbnail del video en
  `image_versions2.additional_candidates.first_frame.url`. Sin este
  fallback, casi todo se hubiera descartado por "sin imagen" y el
  síntoma habría sido el mismo "0 eventos" que con /recent y /top.
- `user.username` sí viene, en minúsculas vía `.lower()` como siempre.
- Solo se pide la primera página (~8 posts) — no se pagina con
  `page_id`: paginar multiplicaría el costo por hashtag sin medir antes
  si la segunda página aporta eventos nuevos (mismo criterio que llevó a
  apagar `/top` en agosto). Revisar más adelante si hace falta.

Implementado: `fetch_hashtag_posts_g2()` + `_item_g2_a_post()`
reemplazan por completo a `fetch_hashtag_posts_recent`/
`fetch_hashtag_posts`/`_item_v2_a_post` (borrados, no hay escenario en
que vuelvan — Instagram cerró la feed para todo el mundo, no es algo
que HikerAPI pueda revertir). 6 tests nuevos cubren el parser
(`ItemG2APostTests`) con las formas reales confirmadas (foto, reel,
sin imagen, sin code). Workflow y script de diagnóstico borrados
después de usarlos (mismo patrón que otros diagnósticos temporales del
proyecto).

**Daño colateral real, encontrado por una segunda revisión externa
(Antigravity, con acceso de solo lectura al repo) — y confirmado contra
el repo antes de actuar:** durante los 38 días que el canal de hashtags
estuvo en cero (10/11-18/12), cada hashtag fallaba con 410, pero
`hiker_pipeline.py` igual registraba `fuentes_resultados[("hashtag",
h)] = False` en cada error — indistinguible de "se consultó bien y no
había nada". `curar_fuentes.py` interpretó eso como 65 hashtags sin
aportar nada durante semanas y podó `config.json` de 65 a 38 en 4
corridas reales (`fa2d83e`, `6317db5`, `6a50201`, `6236ccf`, 28/11-02/12
— verificado comparando el estado de `hashtags` en cada commit, no solo
el diff de líneas). Se perdieron hashtags genuinamente valiosos que no
tenían nada de malo: `bioconstruccionargentina`, `construccionnatural`,
`arquitecturanatural`, `casasdebarro`, `construirconbarro`, `woodframe`,
`biowoodframe`, `viviendasustentable`, entre otros — confirmado que
siguen ausentes del `config.json` actual (otras altas posteriores
repusieron el conteo a 65, pero con hashtags distintos, no estos).
Encima, cada 410 marcaba `fallo_recent/fallo=True` y el código reintentaba
los ~65 hashtags una segunda vez en la misma corrida, duplicando el
gasto de HikerAPI para nada cuando el problema era del endpoint, no de
cada hashtag. Y como `_errores_hikerapi` solo cuenta 401 (no 410), y
`notificar_run.py` nunca revisaba si el canal de hashtags volvía 0
posts, el aviso de Telegram salió "success" los 38 días — nada avisó
hasta que el mantenedor preguntó por qué seguía habiendo pocos eventos.

**Fix (circuit breaker):** si, incluso después del reintento, la mitad
o más de los hashtags de la corrida terminaron en error, se asume caída
del endpoint (no de cada hashtag) y esas entradas se excluyen de
`fuentes_resultados` antes de `actualizar_fuentes_stats` — no
contaminan el contador de `IntentosSinHit`. Se agrega también
`hashtags_totales`/`hashtags_fallidos` a `run_summary.json` y una
alerta en el mensaje de Telegram cuando eso pasa (mismo criterio que la
alerta ya existente para 401). Nota: esto no reemplaza el fix del
02/11 (un hashtag puntual que siempre tira error sigue entrando a
`fuentes_resultados` para poder darse de baja sola con el tiempo) — solo
corta el caso de que *todos* fallen a la vez.

**Hecho (18/12, con autorización explícita del mantenedor):** restaurados
en `config.json` (directo en `main` — la rama de desarrollo nunca sufrió
esta poda, tiene otra historia para este archivo desde antes del
incidente, así que no hacía falta tocarla) los 27 hashtags perdidos:
`arquitecturanatural`, `arquitecturasustentable`, `aulaabierta`,
`autoconstruccion`/`autoconstrucción`, `barro`, `bioconstruccionargentina`,
`bioconstrucción`/`bioconstrucciónargentina`, `biowoodframe`, `casanatural`,
`casasdebarro`, `construccionnatural`, `construccionsustentable`,
`construccióncontierra`, `construcciónentierra`, `construcciónnatural`,
`construcciónsustentable`, `construirconbarro`, `cursobioconstrucción`,
`ecoladrillos`, `naturalbuilding`, `permacultura`, `permaculturaargentina`,
`tallerbioconstrucción`, `viviendasustentable`, `woodframe` — vuelve a 65.
Verificado comparando el set completo de hashtags en el commit previo al
incidente (`fa2d83e~1`) contra el estado actual de `main`, no solo un
diff de líneas (que puede confundir con reordenamiento del JSON).
Falta correr `resetear_fuentes_stats.py --escribir` contra la Sheet real
para limpiar los `IntentosSinHit` inflados por 38 días de falsos
negativos — afecta a todos los hashtags en `config.json`, no solo a los
27 restaurados, porque el contador de todos quedó contaminado durante la
caída del endpoint (ver entrada siguiente para el resultado real).

**Fix adicional, mismo día:** `notificar_run.notificar()` no tenía
reintentos al mandar el aviso de Telegram — un `ConnectionResetError`
puntual (se vio en los logs de la caída del 11-17/12) dejaba al
mantenedor sin ningún aviso ese día, aunque el pipeline hubiera corrido
bien. Envuelto con el mismo `_con_reintentos()` que ya usa `sheets.py`
(3 intentos, 2s de espera).

**Limpieza de workflows de diagnóstico temporal (hallazgo de la misma
revisión externa):** `_test-actualizar-perfil.yml`,
`_test-corregir-duplicados.yml`, `_test-corregir-duplicados2.yml` en
`.github/workflows/` — confirmado que no se tocaban desde el 01/11
(scripts de migración puntual del Directorio, ya cumplieron su función)
y borrados.

## Pipeline v2: `PostsVistos`, batch triage fail-open, Drive post-validación y concurrencia thread-safe (18/12, rama `hayminga-v2`)

Construido sobre `main` actualizado (`bc64866`, ya con la migración real a `/g2/hashtag/medias`, circuit breaker, 27 hashtags restaurados, `FuentesStats` reseteado y retry de Telegram) — enfocado 100% en performance, costo y confiabilidad, sin cambios de política de fuentes ni de modelo:

- **Caché persistente `PostsVistos` (`sheets.py`, TTL 180 días):** persiste shortcodes evaluados y descartados (`no_evento`, `fecha_pasada`, `pais_extranjero`, `idioma_extranjero`, `virtual_sin_pais`) para dejar de reenviar los mismos posts a Gemini todos los días durante 180 días (crítico además con `/g2/hashtag/medias`, que rankea por relevancia).
- **Dedup intra-corrida multi-fuente:** cada shortcode se procesa una sola vez por corrida antes de tocar IA, manteniendo la atribución completa de todas las fuentes que lo encontraron en `FuentesStats`.
- **Batch text triage fail-open (`triar_captions_en_lote`, 15 captions/call):** usa el mismo `GEMINI_MODEL` de `processor.py` para descartar no-eventos obvios en lote. Captions cortos (< 6 palabras) saltean el triage directo a Vision para no perder recall; cualquier error de API o de parseo falla abierto (los 15 posts siguen a extracción individual sin pérdida silenciosa).
- **Validación determinista ANTES de Drive y Geocoding:** `subir_imagen_a_drive()` y `geocodificar_direccion()` (con caché en memoria por corrida) corren recién después de todos los filtros deterministas, eliminando las imágenes huérfanas en Drive.
- **Concurrencia thread-safe por construcción:** `requests.Session` con connection pooling + `genai.Client` compartido + `ThreadPoolExecutor` (8 workers en descubrimiento, 6 en extracción). Un `_lock` protege todos los contadores de módulo (`_llamadas_hikerapi`, `_errores_hikerapi`, `_descartes_pre_ia`, `_ultima_llamada_gemini`, `_claude_calls`, `geo_cache`), mientras que todo el estado de corrida (`existing_links`, `fuentes_resultados`, `posts_unicos`, `nuevos_vistos`, `ids_nuevos`) se muta exclusivamente en el hilo principal al reducir resultados puros de los workers.
- **Canal de etiquetas a `@hayminga` (`fetch_tagged_posts`, `/v1/user/tag/medias`):** 1 sola llamada por corrida (con `user_id` cacheado en `CuentasIds`), inmune a cambios del endpoint de hashtags y cumple el CTA de todos los mails ("etiquetá a `@hayminga`"). Los posts entran con `fuente="hikerapi_tag"` y no ensucian `FuentesStats`.
- **Resumen del embudo en Telegram (`notificar_run.py`):** agrega la línea `Embudo: X crudos → Y únicos → Z a IA` preservando intactas todas las alertas existentes.

Validado con **241/241 tests en verde** (228 de `main` + 13 nuevos en `tests/test_pipeline_v2.py`, incluyendo stress test de thread-safety bajo 8 workers y cobertura de `fetch_tagged_posts`, 100% mockeado). Mergeado a `main` (PR #88, `b081042`) tras revisión independiente del diff real + corrida de los 241 tests en un worktree aislado (no solo confiar en el reporte).

### Primera corrida real en producción (18/12, post-merge) y corrección de la cifra de impacto

Disparada manualmente apenas mergeado. Resultado real: **7 eventos nuevos** (7 confirmados directo, 0 pendientes), pipeline en **2m19s**, 94 llamadas a HikerAPI, embudo 733 crudos → 668 únicos → 324 a IA (triage de lote descartó 218 antes de Vision), 373 shortcodes nuevos en `PostsVistos`. Sin errores de concurrencia ni tracebacks.

La tabla de impacto del diseño original estimaba "60-100 min → 45-90s (50-100x)" — **esa cifra nunca se verificó contra datos reales y resultó ser incorrecta**: los últimos 4 runs del pipeline viejo (pre-v2, mismo workflow) tardaron entre **7 y 15 minutos** (confirmado con los timestamps reales de cada step en GitHub Actions, no con una estimación). La mejora real medida es de **~3-6x**, no 50-100x — sigue siendo una mejora real y considerable, pero hay que corregir la cifra que se venía repitiendo.

**Bug real encontrado en esa misma corrida:** el canal `@hayminga` recién mergeado (`fetch_tagged_posts`, `/v1/user/tag/medias`) devolvió **410 Gone** — el endpoint está deprecado, igual que pasó con los hashtags en noviembre. El `try/except` que lo rodea evitó que rompiera el resto de la corrida, pero el canal nació no-funcional. Diagnosticado con datos reales (mismo método que `/g2/hashtag/medias`): el reemplazo es `/v2/user/tag/medias`, que:
- No acepta el parámetro `amount` (se ignora, solo pagina con `page_id`).
- Devuelve el mismo shape de item que `/g2/hashtag/medias` (`caption` como dict, `taken_at` no `taken_at_ts`, `image_versions2.candidates` o `.additional_candidates.first_frame` para reels) — confirmado contra `@natgeo` y `@nasa` reales, no solo contra la documentación. Por eso ahora usa `_item_g2_a_post`, no `_item_a_post`.
- Devuelve **404 "Entries not found"** cuando la cuenta simplemente no tiene ningún post etiquetado todavía — caso normal para `@hayminga` (cuenta nueva), no un error. Se trata como 0 resultados, nunca se loguea como fallo.

Corregido y pusheado directo a `main` (242/242 tests). `claude/serene-wozniak-vcphye` sigue sin el pipeline v2 — el cron de `curar-fuentes.yml` y los merges de PRs solo tocan `main`, así que esa rama quedó con el código viejo de `hiker_pipeline.py`; no se sincronizó en este pase porque no fue pedido y es un cambio grande aparte.

## Tráfico automático sin intervención manual: Motor 1 (SEO programático) + Motor 2 (avisos a organizadores) (18/12)

Con la importación estabilizada en v2, el cuello de botella real pasó a ser visibilidad/tráfico sin depender de tareas manuales recurrentes. Se implementaron dos motores 100% automáticos en la rama `feat/seo-y-avisos-organizadores`:

- **Motor 1 — SEO programático diario (`import/src/generar_seo.py` + `index.html` + `import-eventos.yml`):**
  - `index.html` suma `meta description`, `canonical`, OpenGraph (`og:title`, `og:description`, `og:image`, `og:url`) y Twitter Card para mejorar indexación y tarjetas al compartir en WhatsApp/Instagram.
  - `generar_seo.py` corre al final de `import-eventos.yml` (con `continue-on-error: true` para nunca frenar el import ni Telegram) y genera sin tocar `index.html`: fichas estáticas `/evento/<id>/index.html` con OpenGraph propio (normalizando URLs de Google Drive a `thumbnail?id=...&sz=w1200`) y JSON-LD `schema.org/Event`; landings `/eventos/<provincia>/index.html` y `/eventos/virtual/index.html`; `sitemap.xml` y `robots.txt`.
  - Los eventos pasados de hasta 90 días se conservan con `noindex, follow` y banner redirigiendo a próximos eventos de esa provincia (evita 404 en links de mails viejos); los mayores a 90 días y landings vacías se limpian solos.
- **Motor 2 — Fix de bug silencioso + más cobertura en mails automáticos (`hiker_pipeline.py` + `Code.gs`):**
  - **Bug real corregido:** `_intentar_publicar_con_email()` salía temprano si `estado != "pendiente_confirmacion"`. Desde la introducción de `CONFIANZA_PUBLICABLE = {"alta", "media"}` (22/09), la gran mayoría de los eventos ya nacían `confirmado` y nunca disparaban el aviso al organizador (en la corrida del 18/12 fueron 7/7 confirmados directo sin aviso). Ahora avisa también a eventos `confirmado` + `activo=True` (respetando el tope duro de 10 por corrida y excluyendo `descartado`).
  - **Más cobertura de emails gratis (0 llamadas extra):** `resolver_user_id_pais_y_email()` cae a regex sobre `biography` si `public_email` viene vacío, y `_intentar_publicar_con_email()` cae a email en `contacto` / `caption` / `descripcion` sin ensuciar la caché de cuenta.
  - **Link directo al evento:** se asigna `evento["id"]` antes del aviso (el mismo `Id` que guarda `sheets.py` y publica `generar_seo.py`) y se manda `urlEvento` (`https://hayminga.org/evento/<id>/`) a Apps Script (`Code.gs`, backward-compatible con fallback a la home hasta desplegar la nueva versión en `script.google.com`) con invitación a compartir el link en historias/WhatsApp.

**Despliegue y primera corrida real (18/12, mismo día):**
- Validado con **253/253 tests en verde** (242 existentes + 11 nuevos en `import/tests/test_seo_y_avisos.py`), mergeado a `main` vía PR #89 (`56e8764`).
- `import/apps-script/Code.gs` actualizado y desplegado en producción en `script.google.com`.
- Se sumó el workflow manual `.github/workflows/generar-seo.yml` (`workflow_dispatch`, sin llamadas a HikerAPI ni Gemini; PR #90, `7deaeac`) para regenerar SEO a demanda sin costo.
- Primera corrida real (`generar-seo.yml`, run `50379113805`, 19s, commit `03eb5af`): **16 eventos vigentes**, **78 pasados recientes** (`noindex`), **6 landings** (`/eventos/buenos-aires/`, `chubut`, `cordoba`, `corrientes`, `misiones`, `virtual`) y **23 URLs** en `sitemap.xml`.
- `https://hayminga.org/sitemap.xml` y `https://hayminga.org/robots.txt` verificados en vivo (`200 OK`) y `sitemap.xml` enviado con éxito en **Google Search Console**.
- **Primera corrida automática de Motor 1 en producción (19/12, `11fe374`):** `import-eventos.yml` regeneró las páginas SEO solo, sumando una nueva landing (`/eventos/neuquen/`) y nuevo evento.

## Motor 3: carrusel semanal 100% automático en `@hayminga` (19/12)

Con `@hayminga` pasada a cuenta Empresa, vinculada a la Página de Facebook `HayMinga` y con token permanente de System User (`hayminga-bot`) cargado en GitHub Secrets (`IG_USER_ID` e `IG_ACCESS_TOKEN`), se cerró el tercer pilar de tráfico automático sin intervención manual:

- **`import/src/generar_carrusel_ig.py`:** toma hasta 8 próximos eventos confirmados y genera placas **JPEG 1080×1080** con `Pillow` (la API de Meta exige JPEG, rechaza PNG): portada semanal + 1 placa por evento con flyer embebido + cierre con CTA (`@hayminga`/`#hayminga`, WhatsApp/mail y Directorio). Guarda en `assets/ig-carrusel/actual/` reemplazando la semana anterior para no inflar el repo, más `manifest.json` con URLs HTTPS servidas gratis por GitHub Pages y los `@username` a etiquetar.
- **`import/src/publicar_carrusel_ig.py`:** publica el carrusel vía Meta Graph API v21+ etiquetando automáticamente a cada organizador (`user_tags`), con fallback sin tag si una cuenta puntual es privada o bloquea etiquetas (nunca aborta el carrusel). Incluye espera activa a que GitHub Pages sirva el `manifest.json` de esta semana (con `?v=<clave>` contra caché vieja) e idempotencia semanal (`carrusel_ig:YYYY-Www` en la hoja `Instagram`).
- **`.github/workflows/publicar-instagram.yml`:** corre todos los lunes ~10:17 AR + `workflow_dispatch` con opción `dry_run`.
- **Primera publicación real en `@hayminga` (19/12, run `50513597353`, `media_id=18124736296989715`):** 8 eventos, 10 placas, 0 errores en `user_tags`. Al revisar las placas reales se detectaron y corrigieron 4 mejoras de diseño/selección: portada tipo calendario con la grilla completa de eventos, saltear eventos sin flyer descargable, priorizar eventos por empezar (`fecha_inicio >= hoy`) sobre programas ya en curso, y deduplicar visualmente eventos repetidos por co-organizadores (preservando ambas menciones en el caption).

## Rediseño del informe diario de Telegram: producto + Instagram + GA4 (21/12)

El informe diario (`import/src/notificar_run.py`) tenía demasiado ruido operativo en días normales (`Avisos mandados: 0`, `Sección cuentas seguidas: ok`, `borradores`/`rechazados` del Directorio que no se usan) y le faltaban las métricas de tracción. Se rediseñó en formato corto orientado a producto:

- **Eventos unificados:** `📅 Eventos: +X hoy · Y vigentes` (y `· Z pendientes → hayminga.org/?pendientes` solo si `Z > 0`).
- **Directorio limpio:** solo cantidad de personas confirmadas.
- **Avisos a organizadores:** solo aparece si hoy salieron `> 0`.
- **Instagram (`@hayminga`, gratis vía Meta Graph API):** `followers_count` + delta respecto al último snapshot guardado en `MetricasDiarias` + `like_count`/`comments_count` del último post.
- **Web (GA4 Data API v1beta, opcional vía `GA4_PROPERTY_ID`):** usuarios activos de ayer y últimos 7 días usando la misma Service Account (sin librerías nuevas); se omite limpiamente mientras no esté configurado el secret.
- **Alertas críticas** (`FALLA`, `⚠️ 401`, `⚠️ hashtags`, `cuentas seguidas CAYÓ`) suben arriba del mensaje cuando ocurren, y la telemetría técnica queda compactada en 1 línea (`⚙️`).

## Tres automatizaciones adicionales (21/12)

1. **Post diario "Recién sumado" en `@hayminga` (`import/src/publicar_novedades_ig.py` + `import-eventos.yml`):** corre al final del import diario (`continue-on-error: true`) y publica **solo los días que entran eventos nuevos confirmados con flyer** descubiertos en los últimos 3 días (1 evento → foto simple; 2+ → carrusel con cierre CTA). Idempotente por evento (`novedad_ig:<id>` en hoja `Instagram`), con `user_tags` y fallback sin tag.
2. **Suscripción simple a la agenda semanal por mail (`index.html` + `Code.gs` + `notificar_run.py`):** formulario de 1 campo antes del footer que guarda en la nueva hoja `Suscriptores` (`Email`, `FechaAlta`, `Activo`, `TokenBaja`, deduplicado y con reactivación). `enviarResumenDirectorio_` en `Code.gs` suma los suscriptores activos al envío de los martes (deduplicados contra `Directorio`, respetando `MailApp.getRemainingDailyQuota()`) y agrega link de baja en 1 clic (`doGet?accion=desuscribir&token=...`). El informe diario muestra `📩 Suscriptores mail: N` cuando es `> 0`.
3. **Limpieza automática semanal de `?pendientes` vencidos (`enviar-resumen.yml`):** ejecuta `limpiar_pendientes_vencidos.py --escribir` cada martes antes del resumen semanal (`continue-on-error: true`) para que la cola de revisión no acumule eventos pasados.

## Festival DeBarro Pisado: una página de venta aparte (23-24/12)

Maximiliano, socio de hayminga, pidió ayuda para vender las entradas de
un festival de bioconstrucción. Se armó en `debarropisado/`, sin tocar el
sitio principal ni el importador. Lo que quedó aprendido:

- **La captura temprana ahorra vueltas.** Varios rediseños se rechazaron
  recién al verlos terminados. Funcionó mostrar una captura antes de
  pulir.
- **El flyer era la identidad que faltaba.** Los primeros diseños no lo
  usaban. El que gustó sale de ahí: título, colores y capas de tierra.
- **Vender un festival no es vender un curso.** El organizador leyó la
  página como una capacitación: abría con "aprender", y los talleres
  ocupaban tres pantallas de celular antes de nombrar la música. Se dio
  vuelta el orden y se recuperó la frase de su propio documento, que un
  rediseño había perdido.
- **Un precio por mes necesita un link de pago por mes.** Los links de
  Mercado Pago cobran un monto fijo. Mientras falten los de enero, cada
  botón dice cuánto cobra, para que nadie pague de más sin saberlo.

Los generadores de imágenes y las pruebas vivían en una carpeta temporal
y se perdían con la sesión. Ahora están en `debarropisado/herramientas/`,
y las reglas en `debarropisado/CLAUDE.md`.

## Métricas a monitorear

**Ahora (F1):**
- Eventos activos: meta 50+
- Pendientes por corrida: meta <10
- Tráfico: medir con GA4

**Transición a F2:**
- 10%+ de eventos nuevos de aporte directo
- Cantidad de pendientes estable

**Transición a F3:**
- 30%+ de eventos nuevos de aporte directo
- 70%+ validado por organizador sin manual
