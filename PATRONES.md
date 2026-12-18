# Patrones y restricciones clave

Lecciones operacionales extraídas de ROADMAP.md y experiencia en producción.
Patrones que afectan decisiones de código y arquitectura.

## Data & Sheets

**Image links from Instagram expire** — always upload to Drive, never store direct URLs.
- Real incident: 22/37 eventos (59%) con imagen rota después de semanas.
- Fix: `subir_imagen_a_drive()` en `hiker_pipeline.py`, `subir_imagen` en `Code.gs`.
- Si upload a Drive falla, fallback a link de Instagram (mejor algo temporal que nada).

**Sheets API calls can fail transiently** — implement retries (3 attempts, 2s wait).
- Real incident: `SSLEOFError` intermitente en `cargar_cuentas_ids()`.
- No es un error de datos, es red — reintentar es lo correcto.

**Formula injection risk** — any cell starting with `+`, `=`, or `-` gets interpreted as formula.
- Sanitize on write (pre-format as text, or prefix with `'`).

**GViz parsing is fragile** — needs `&headers=1`, numeric format consistency.
- Latitud/Longitud: inconsistent format → GViz returns `null` → fallback a centroid.
- Caption con 100% texto: header detection fails → use `&headers=1`.

**Adding a column to an existing sheet needs the header backfilled explicitly.**
- `getOrCreateSheetWithHeaders_` (Apps Script) originally wrote headers *only when creating* the sheet. Adding `Tecnicas`/`AnioDesde` to the existing `Directorio` wrote data into H/I with no header → GViz can't name the column → frontend reads `undefined`, silently.
- Both the Python (`src/sheets.py`) and Apps Script versions now backfill missing headers. Keep them in sync.
- Failure mode is invisible: the form says "¡Listo!" and the data is lost.

**Delimiter choice: check the values first.**
- `Intereses` was comma-separated until a value contained a comma ("Organizar mingas, talleres o eventos") and got split into two chips. Now `;`.
- `Tecnicas` uses `;` between pairs and `/` between relations (`quincha:hago/enseno`). Plain text on purpose — legible from the Sheet and no escaping, unlike JSON. The form strips `;`/`:` from technique names on write.

**A read immediately after a `batchUpdate` can be stale.** Verify a write with a separate later read, not the one in the same breath — it caused a false "I deleted the wrong rows" scare.

## Filtering & Validation

**Date filters interact — both needed, not redundant.**
- "Post age" (180 days): removes old content that announced future events.
- "Event already happened" (fecha_fin/inicio < today): catches events announced recently but happened already.
- Real case: 252-day post announced future event. Missed one filter, caught the other.
- If either alone, events slip through.

**Language detection before image download** — text-only regex more reliable than LLM.
- `_parece_extranjero()` on caption (renamed 22/09, now also catches Portuguese, not just English): fast, free, no hallucinations.
- LLM `idioma` field: unreliable when flyer is ambiguous. Used to be extracted but never actually checked anywhere (`CLAUDE.md` claimed it was — it wasn't, until 22/09). Now it's a real post-extraction drop (`idioma != "es"`) as defense-in-depth for what the caption-only regex missed — the LLM also sees the image, so it can catch foreign text the caption never mentioned.
- Trust regex first (cheap, runs before any AI call); LLM check is the backstop, not the primary signal.

**Blocklist, not allowlist, when there's no human review after.** `_parece_extranjero()` blocks known-foreign languages instead of requiring proof of Spanish (or worse, proof of *Argentine* Spanish) to pass. With short captions (<6 words — common when all the real info is in the flyer image) there isn't enough text to prove anything positive, but that's not evidence the post is foreign either. A filter that drops silently and permanently (no `?pendientes` safety net downstream) must treat "not enough signal" as "let it through," never as "guilty." Same reasoning applies to the pre-AI age filter and the country check below — a false negative (extra AI call on a foreign post) is cheap; a false positive (losing a real Argentine event) is unrecoverable.

**Pre-AI filters = cost control** — every cheap filter before IA call saves money.
- Dedup (shortcode), blacklist, age, language → run before download + extraction.
- Real: 33 hashtags + 140 accounts = ~4,200 posts; 80-90% filtered free.

**Geocoding: when unsure, return nothing.** No coordinates is an honest answer — the frontend falls back to the province centroid. A pin in the wrong place is worse, because it looks precise.
- Reject results outside Argentina's bounding box, in a different province than the one stated, or whose `addresstype` is `state`/`country`. That last one bit for real: "El Hoyo, Comarca Andina, Chubut" resolved to the middle of Chubut, 400 km from the town — the province centroid dressed up as an address.
- Flyers name the venue first ("Ecoescuela Tay Pichín, San Marcos Sierras, Córdoba") and Nominatim doesn't know venues, so the full query returns nothing. Retry with progressively shorter fragments, and try single fragments too — some middle fragments are regional nicknames ("Comarca Andina") that poison every query containing them. Town centre beats province centroid.

**Country detection priority order:**
1. Text/caption (free, `_pais_desde_texto()`)
2. Phone prefix (free, `_pais_desde_telefono()`)
3. Flyer/image (LLM, expensive)
4. Account profile (`pais_cuenta`, weakest — only if nothing else worked)

Never let account profile override explicit country signals in caption or flyer.

**A drop condition gated on "value is set" silently misses "value was never determined."** `pais != "Argentina"` only fires once `pais` actually has a value — a virtual event where no signal ever resolved a country (empty, not wrong) skipped that check entirely and sat in `pendiente_confirmacion` forever, never activating and never getting flagged as the reason why. Fixed 22/09 by adding an explicit `es_virtual and not pais` drop. When adding a "reject the wrong value" filter, separately consider whether "no value at all" needs its own rule — it's a different case, not a subset.

**An enum field with no criteria in the prompt is decoration, not a signal.** `confianza` (alta/media/baja) sat in `EVENT_SCHEMA` for months with nothing in `SYSTEM_PROMPT` telling the model what distinguishes the levels — it filled the field on vibes, inconsistently between runs. Fixed 22/09 by defining each level in terms of which concrete fields (name/date/location) are explicit vs. inferred vs. ambiguous. Any enum an LLM has to self-assess needs its criteria spelled out where the model can read them, not just documented in code comments it never sees.

## Operations & Reliability

**Incremental saves, never batch at end** — timeout kills whole batch otherwise.
- Real incident: 45min run lost entirely when GitHub killed process at timeout.
- `append_events()` called after each hashtag/account source, not once at the end.
- `FuentesStats`/`CuentasIds` saved at end (lower severity if lost).

**genai.Client hangs indefinitely without timeout** — must set `timeout=30_000`.
- Real incident: 44min silent hang; logs never arrived (PYTHONUNBUFFERED issue).
- Timeout required even on free tier, especially with network hiccups.

**Transient network errors need graceful fallback** — wrap high-risk sections.
- `SSLEOFError`, 504/503 from Gemini, HikerAPI timeouts are all transient.
- Try/except + retry on transient errors; log and skip on persistent ones.
- Don't let one failed source (cuentas_seguidas) kill the whole run (happened with hashtags already done).

**Gemini rate limits differ by tier.**
- Free tier: 15 calls/minute (default `GEMINI_MIN_INTERVAL_SECONDS=4.5`).
- Production (billing enabled): 0.5s interval, much higher ceiling.
- Configurable by env var — no code changes needed.

**Any auto-write/auto-send loop needs a hard per-run cap, not just a quality
floor** — a floor alone doesn't bound blast radius.
- Real incident: `curar_fuentes.py`'s `MIN_SUGERENCIAS_PARA_AGREGAR=2` floor
  let a single run add 515 accounts (137→652), then 2976 more the next run
  (09/2026) before anyone noticed — see ROADMAP.md.
- Same reasoning applied to the organizer-validation emails
  (`_MAX_VALIDACIONES_ORGANIZADOR_POR_CORRIDA=10`): even a "correct" trigger
  condition can fire on many rows at once on a given day.
- Excess candidates are deferred to the next run / the normal manual
  queue, never dropped — the cap changes timing, not outcome.

## Architecture Constraints

**Frontend ↔ Importer coupled via column order in Sheets** — always append, never reorder.
- Column positions are load-bearing for both frontend (GViz JSON) and importer (`sheets.py`).
- Existing positions: hard to move. New columns: always at the end.

**Apps Script mirrors must be manually deployed** — changes in repo don't auto-sync.
- `import/apps-script/Code.gs` is a mirror.
- Changes only take effect after copying into script.google.com and deploying (Implementar → Gestionar implementaciones → Nueva versión).

**`CONFIANZA_PUBLICABLE` gates auto-publish for the whole Python pipeline** (replaced `REVISION_MANUAL`, 22/09 — see ROADMAP.md).
- `import/src/processor.py`: `CONFIANZA_PUBLICABLE = {"alta", "media"}`, checked identically in `hiker_pipeline.py` and `processor.py`'s own `extract_event_data()`.
- `confianza` in that set + `activo=True` (name/date/location resolved) → publishes directly (`Estado=confirmado`).
- `confianza="baja"` → always `Estado=pendiente_confirmacion`, waits for manual review at `hayminga.org/?pendientes`.
- `import/apps-script/Code.gs` still has its own, separate `REVISION_MANUAL` — that one only gates the web form (`+ Nuevo Evento`), which has no `confianza` score since a person fills it in directly. Don't conflate the two; they're unrelated flags in unrelated files despite the similar-sounding old name.

**Dedup signals must widen the review net, never the discard net.** Three layers now (shortcode, exact key, fuzzy) and none of them ever deletes: an ambiguous match is inserted anyway as `pendiente_confirmacion` with a note pointing at the other Id.
- The fourth signal (same Instagram account + near-identical name, ignoring date and province) closes the gap left open in Etapa 9.8 — the account was the missing evidence and simply wasn't persisted.
- The danger it introduces is specific to this market: courses are routinely taught in modules or repeated several times a year. "Taller de Wood Frame" and "Taller de Wood Frame Módulo II" share every meaningful token of the shorter name, so the similarity ratio is 1.0 and they look identical. Hence `_MARCAS_DE_EDICION`: if what distinguishes the two names is an edition marker, it is not a duplicate.
- Tune this kind of rule with a **dry run against real rows** before turning it on. The threshold turned out to be almost irrelevant (9 pairs at 0.99, 10 at 0.6) — the false positive worth fixing only showed up by reading the actual pairs.

**The site does not rank people.** It shows what each person says about themselves and lets the searcher filter.
- This came up three times in one session, disguised each time: a `matrícula` field, a per-technique "nivel de experiencia", and an `ofrece`/`en camino` badge computed on the card. All three felt reasonable when proposed; all three sorted people into classes.
- Self-declared levels also mis-calibrate here: in a minga culture, declaring yourself "avanzado" is socially awkward, so the people who know most under-report.
- What replaced them: behavioural, checkable claims (*la enseño*, *la hago para otros*, *en obra propia*, *la estudio*) that carry the same information without a verdict.
- Rule of thumb: **filtering is an action of the person searching; labelling is a judgement about the other.** If a distinction is needed, put it in a filter above the grid, not as a stamp on the card.

**Evento `Activo` computed deterministically, never from LLM.**
- Requires: name + fecha_inicio + anio_confirmado + valid range + fecha >= today + pais == "Argentina".
- LLM output unreliable (especially on ambiguous flyers); validation is the source of truth.

**Bot-generated SEO files live outside `index.html`.**
- `generar_seo.py` owns `evento/<id>/`, `eventos/<provincia>/`, `sitemap.xml`, and `robots.txt`; `index.html` is edited manually only — prevents merge conflicts with daily bot commits.
- Normalize Google Drive image URLs (`uc?export=view&id=...` / `file/d/...`) to `https://drive.google.com/thumbnail?id=...&sz=w1200` for OpenGraph and `<img>` tags so WhatsApp/IG/Google render the flyer without redirect failures.
- Keep past events up to 90 days with `noindex, follow` (banner pointing to upcoming events) instead of deleting immediately, so direct links sent in organizer emails don't 404.

## Every message to users must include CTA.

Telegram digest, Directorio email, form confirmations, WhatsApp copy: all must remind users how to contribute.
- Share by WhatsApp, send by mail, or tag `#hayminga` on Instagram.
- Standing product rule.
