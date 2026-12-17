"""
processor.py
Envía cada flyer a Gemini Vision (gratis) y extrae los datos del evento
con el schema exacto del Google Sheet de hayminga.org. Si Gemini falla o
se queda sin cuota, reintenta esa misma imagen con Claude como fallback.
"""

import os
import json
import base64
import re
import unicodedata
from pathlib import Path
from datetime import date
from google import genai
from google.genai import types
from google.genai import errors as genai_errors
import anthropic

from src.state import save_hash, save_link, image_hash
from src.scraper import fetch_caption
from src import sheets

# Niveles de confianza con los que se publica directo, sin pasar por
# pendiente_confirmacion — usado tanto acá (mail intake) como en
# hiker_pipeline.py (HikerAPI), un solo criterio para todo el pipeline de
# Python. "baja" siempre va a revisión. Ver ROADMAP.md, 22/09: antes había
# dos criterios distintos (este archivo respetaba REVISION_MANUAL, que
# nunca se chequeaba en hiker_pipeline.py) sin razón para que difirieran —
# el proceso de importación no puede depender de que alguien lo revise a
# mano, por volumen.
CONFIANZA_PUBLICABLE = {"alta", "media"}

GEMINI_MODEL = "gemini-3.5-flash-lite"

CLAUDE_MODEL  = "claude-haiku-4-5-20251001"

# Sentinel: ninguno de los proveedores disponibles pudo procesar la imagen
# (red, cuota, respuesta no-JSON). No se marca el hash como visto, para que
# se reintente en una corrida futura en vez de perderse para siempre.
RETRY = object()

# Estado del batch actual: una vez que un proveedor reporta cuota agotada,
# se deja de intentarlo para el resto de las imágenes de esta corrida.
_batch_state = {
    "gemini_exhausted": False,
    "claude_exhausted": False,
    "claude_calls": 0,
    "last_failure_reason": "",
}

HOY = date.today().isoformat()

PROVINCIAS_ARGENTINA = {
    "buenos aires": "Buenos Aires",
    "caba": "CABA",
    "ciudad autonoma de buenos aires": "CABA",
    "catamarca": "Catamarca",
    "chaco": "Chaco",
    "chubut": "Chubut",
    "cordoba": "Córdoba",
    "corrientes": "Corrientes",
    "entre rios": "Entre Ríos",
    "formosa": "Formosa",
    "jujuy": "Jujuy",
    "la pampa": "La Pampa",
    "la rioja": "La Rioja",
    "mendoza": "Mendoza",
    "misiones": "Misiones",
    "neuquen": "Neuquén",
    "rio negro": "Río Negro",
    "salta": "Salta",
    "san juan": "San Juan",
    "san luis": "San Luis",
    "santa cruz": "Santa Cruz",
    "santa fe": "Santa Fe",
    "santiago del estero": "Santiago del Estero",
    "tierra del fuego": "Tierra del Fuego",
    "tucuman": "Tucumán",
}

EVENT_SCHEMA = {
    "type": "object",
    "properties": {
        "es_evento": {"type": "boolean"},
        "nombre": {"type": "string", "nullable": True},
        "tipo_evento": {
            "type": "string",
            "nullable": True,
            "enum": ["Curso", "Taller", "Minga", "Charla", "Evento", "Residencia", "Festival"],
        },
        "fecha_inicio": {"type": "string", "nullable": True},
        "fecha_fin": {"type": "string", "nullable": True},
        "anio_confirmado": {"type": "boolean"},
        "es_virtual": {"type": "boolean"},
        "provincia": {"type": "string", "nullable": True},
        "pais": {"type": "string", "nullable": True},
        "descripcion": {"type": "string", "nullable": True},
        "organizador": {"type": "string", "nullable": True},
        "direccion": {"type": "string", "nullable": True},
        "contacto": {"type": "string", "nullable": True},
        "idioma": {"type": "string", "nullable": True, "enum": ["es", "en", "otro"]},
        "confianza": {"type": "string", "enum": ["alta", "media", "baja"]},
    },
    "required": ["es_evento", "anio_confirmado"],
}

SYSTEM_PROMPT = f"""Sos un extractor de datos de eventos de bioconstrucción para hayminga.org.
Analizás imágenes de flyers y extraés la información del evento.
La estructura de salida está definida por el schema de la API.

Fecha de hoy: {HOY}

Extraé únicamente información visible en la imagen o presente en el caption.
El caption puede ser un texto narrativo largo (ej. un mail contando el evento
en tono conversacional, no un flyer con campos separados) — leelo completo:
la fecha, el teléfono/contacto o el lugar pueden estar en cualquier parte del
párrafo, no solo al principio o en una línea destacada.
Usá DD/MM/YYYY para las fechas. Si no conocés un dato opcional, devolvé null.
Marcá anio_confirmado=true si el año aparece escrito en la imagen/caption o
si se proporcionó una fecha de referencia (publicación o recepción del
contenido). Si el evento muestra día y mes sin año, usá el año de esa fecha
de referencia. Nunca uses automáticamente el año actual. Sin año visible ni
fecha de referencia, devolvé fechas null y anio_confirmado=false.
Si no es un flyer de un evento de bioconstrucción, marcá es_evento como false.
Si el texto es un agradecimiento o resumen de algo que YA pasó (ej. "gracias
a quienes vinieron", "quedó hermoso el taller del sábado") y no menciona
ningún evento futuro, marcá es_evento como false — no importa que hable de
bioconstrucción, no hay nada que promocionar todavía.
Pero si ese mismo texto TAMBIÉN anuncia un próximo evento concreto, aunque
sea breve (ej. "gracias a quienes vinieron! ya estamos organizando el
próximo para el 14 de noviembre"), marcá es_evento como true y extraé los
datos de ESE evento futuro — no descartes el post entero solo porque
empieza agradeciendo algo pasado.
Marcá idioma con el idioma principal del texto del flyer/caption ("es",
"en" u "otro").
Marcá confianza según qué tan explícitos están los datos, no por impresión
general:
- "alta": nombre, fecha (con año escrito, no inferido) y ubicación
  (dirección concreta, o "virtual" sin ambigüedad) están LOS TRES escritos
  en la imagen o el caption, sin que hayas tenido que inferir nada.
- "media": es un evento real y se entiende bien, pero falta o es
  impreciso algo secundario (dirección exacta, contacto), o el año no
  estaba escrito y lo dedujiste de la fecha de referencia.
- "baja": algo crítico es dudoso o ambiguo — el nombre es vago, la fecha
  no es clara, o no estás seguro de que sea realmente un evento de
  bioconstrucción y no algo tangencial.
No determines si está activo: el sistema lo calcula después usando fecha y país.
"""

PROMPT_TEXT = "Extraé los datos de este flyer de evento."


def read_image(path: Path) -> tuple[bytes, str]:
    data = path.read_bytes()
    magic_types = (
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"GIF87a", "image/gif"),
        (b"GIF89a", "image/gif"),
        (b"RIFF", "image/webp"),
    )
    for magic, media_type in magic_types:
        if data.startswith(magic):
            return data, media_type

    suffix = path.suffix.lower().lstrip(".")
    media_map = {
        "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "png": "image/png", "gif": "image/gif", "webp": "image/webp",
    }
    media_type = media_map.get(suffix, "image/jpeg")
    return data, media_type


def parse_fecha(fecha_str: str | None) -> tuple[str, str]:
    """Retorna (fecha_iso, periodo) desde DD/MM/YYYY o YYYY-MM-DD."""
    dt = sheets.parse_fecha_flexible(fecha_str)
    if not dt:
        return "", ""
    return dt.strftime("%Y-%m-%d"), dt.strftime("%Y-%m")


def _build_prompt_text(caption: str, fecha_referencia: str = "") -> str:
    if not caption:
        return PROMPT_TEXT
    partes = [
        PROMPT_TEXT,
        "\n\nCaption real del post (texto de Instagram, puede tener "
        f"fecha/lugar/contacto que no está en la imagen):\n{caption}",
    ]
    if fecha_referencia:
        partes.append(f"\n\nFecha de referencia (publicación/recepción de este contenido): {fecha_referencia}")
    return "".join(partes)


def _call_gemini(image_bytes: bytes, media_type: str, prompt_text: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY no configurada")
    # Sin timeout, genai.Client puede colgarse en silencio (incidente real:
    # 44min sin logs, ver PATRONES.md) — 30s alcanza incluso en tier gratis.
    client_gemini = genai.Client(
        api_key=api_key, http_options=types.HttpOptions(timeout=30_000)
    )
    response = client_gemini.models.generate_content(
        model=GEMINI_MODEL,
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=media_type),
            prompt_text,
        ],
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=EVENT_SCHEMA,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            max_output_tokens=2048,
        ),
    )
    candidates = response.candidates or []
    finish_reason = getattr(candidates[0], "finish_reason", None) if candidates else None
    finish_reason = getattr(finish_reason, "value", finish_reason)
    if str(finish_reason).upper().endswith("MAX_TOKENS"):
        _batch_state["last_failure_reason"] = "json_truncado"
        print("[processor] Gemini alcanzó MAX_TOKENS; el candidato se reintentará")
    return (response.text or "").strip()


def _call_claude(image_bytes: bytes, media_type: str, prompt_text: str) -> str:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY no configurada — sin fallback disponible")
    client_claude = anthropic.Anthropic(api_key=api_key)
    response = client_claude.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": base64.standard_b64encode(image_bytes).decode("utf-8"),
                    },
                },
                {"type": "text", "text": prompt_text},
            ],
        }],
    )
    raw = response.content[0].text.strip()
    return raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()


def _is_quota_error(e: Exception) -> bool:
    if isinstance(e, genai_errors.ClientError) and getattr(e, "code", None) == 429:
        return True
    if isinstance(e, anthropic.APIStatusError) and "credit balance is too low" in str(e).lower():
        return True
    return False


def _get_raw_json(image_path: Path, image_bytes: bytes, media_type: str, prompt_text: str) -> str | None:
    """Intenta Gemini primero, cae a Claude si falla. Retorna None si ambos
    proveedores fallan (o no hay ninguno disponible)."""
    if not _batch_state["gemini_exhausted"]:
        try:
            return _call_gemini(image_bytes, media_type, prompt_text)
        except Exception as e:
            if _is_quota_error(e):
                _batch_state["gemini_exhausted"] = True
                print(f"[processor] Gemini sin cuota — resto del batch usa Claude")
            else:
                print(f"[processor] Gemini falló en {image_path.name}: {e}")

    if _batch_state["claude_exhausted"]:
        return None
    max_claude_calls = max(0, int(os.getenv("MAX_CLAUDE_CALLS_PER_RUN", "1")))
    if _batch_state["claude_calls"] >= max_claude_calls:
        _batch_state["claude_exhausted"] = True
        print(
            f"[processor] Límite de Claude alcanzado "
            f"({max_claude_calls} llamada(s) por corrida)"
        )
        return None
    try:
        _batch_state["claude_calls"] += 1
        return _call_claude(image_bytes, media_type, prompt_text)
    except Exception as e:
        if _is_quota_error(e):
            _batch_state["claude_exhausted"] = True
            print(f"[processor] Claude también sin crédito")
        else:
            print(f"[processor] Claude (fallback) falló en {image_path.name}: {e}")
        return None


def _necesita_caption(data: dict) -> bool:
    """Solo vale la pena gastar una llamada de SerpAPI en el caption real
    si el evento ya es real pero la extracción quedó floja: confianza
    media/baja, o falta fecha/dirección que el caption suele traer."""
    if data.get("confianza") in ("media", "baja"):
        return True
    return not data.get("fecha_inicio") or not data.get("direccion")


def _parse_json_evento(raw: str, image_path: Path):
    """None si no parsea, dict si sí. No confundir con el None de
    'confirmado que no es evento' — ese se maneja en el caller."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        # Claude a veces envuelve un JSON válido con una explicación o agrega
        # texto después del objeto. Recuperar el primer objeto completo evita
        # desperdiciar la extracción sin aceptar JSON truncado.
        decoder = json.JSONDecoder()
        for start, char in enumerate(raw):
            if char != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(raw[start:])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                print(
                    f"[processor] JSON recuperado de respuesta con texto extra "
                    f"en {image_path.name}"
                )
                return parsed

        if not _batch_state["last_failure_reason"]:
            _batch_state["last_failure_reason"] = "json_invalido"
        print(f"[processor] Error JSON en {image_path.name}: {e} | raw: '{raw[:200]}'")
        return None


def _normalizar_texto(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").strip().lower())
    return "".join(char for char in text if not unicodedata.combining(char))


def _normalizar_provincia(value: str | None) -> str:
    return PROVINCIAS_ARGENTINA.get(_normalizar_texto(value), "")


def _es_argentina(value: str | None) -> bool:
    return _normalizar_texto(value) in {"argentina", "ar"}


# Heurística de reemplazo para cuando el modelo deja `pais` vacío en vez de
# marcarlo explícitamente — mismo problema que ya se resolvió para idioma
# con _parece_extranjero(): la IA no es confiable marcando país si el flyer no
# lo dice explícito, y un `pais` vacío no activa el filtro de
# hiker_pipeline.py que descarta lo no-argentino (ese filtro solo dispara
# si `pais` está seteado Y es distinto de Argentina). El síntoma real: un
# evento de México con `pais` vacío pasó el filtro y quedó en
# `?pendientes` para rechazo manual (caso real, ver ESTADO.md).
#
# Lista angosta a propósito: países completos (bajo riesgo de falso
# positivo — nadie escribe "México" en la dirección de un evento
# argentino) y solo ciudades muy inequívocas (nunca nombres genéricos
# tipo "Santiago" solo, que también es apellido/nombre de barrio en
# Argentina). El costo de un falso positivo (descartar un evento real de
# Argentina) es peor que el de un falso negativo (uno extranjero más
# quedando en pendientes) — por eso se prefiere quedarse corto.
_PAISES_NO_ARGENTINA = {
    "mexico": "México", "colombia": "Colombia", "peru": "Perú",
    "chile": "Chile", "espana": "España", "uruguay": "Uruguay",
    "paraguay": "Paraguay", "ecuador": "Ecuador", "venezuela": "Venezuela",
    "bolivia": "Bolivia", "guatemala": "Guatemala", "costa rica": "Costa Rica",
    "panama": "Panamá",
}

# Deliberadamente SIN ciudades de un solo nombre (Madrid, Barcelona,
# Montevideo, Bogotá...): son justo los nombres que las cuadras argentinas
# usan para calles (convención real de nomenclatura urbana — hay "Barcelona"
# y "Montevideo" como calles en CABA). Un match de una sola palabra ahí
# generaría falsos positivos reales, no hipotéticos. Solo quedan frases de
# varias palabras o siglas que no tienen otro significado plausible en una
# dirección argentina.
_CIUDADES_NO_ARGENTINA = {
    "cdmx": "México", "ciudad de mexico": "México",
    "santiago de chile": "Chile",
}


def _pais_desde_texto(*textos: str | None) -> str:
    """Busca señales de país/ciudad no-argentina en texto ya extraído
    (dirección, organizador). Solo se usa cuando la normalización de
    provincia ya falló — si `provincia` matcheó una provincia argentina,
    esta función ni se llama, así que no hay forma de que le gane a una
    ubicación argentina real ya confirmada.

    Ojo con `dirección`: Perú, Chile, México, Venezuela, Bolivia son calles
    reales del microcentro porteño (San Telmo/Monserrat) — un evento real
    en "Perú 1234" no puede tratarse igual que un evento en "Oaxaca, Perú".
    Por eso, si la palabra matcheada está seguida de un número (patrón
    típico de dirección "Calle 1234"), se descarta el match: es más
    probable que sea el nombre de una calle que el de un país."""
    texto = _normalizar_texto(" ".join(t for t in textos if t))
    if not texto:
        return ""

    def _es_direccion_con_numero(palabra: str) -> bool:
        return bool(re.search(rf"\b{re.escape(palabra)}\b\s*\d", texto))

    for pais, nombre in _PAISES_NO_ARGENTINA.items():
        if re.search(rf"\b{re.escape(pais)}\b", texto) and not _es_direccion_con_numero(pais):
            return nombre
    for ciudad, nombre in _CIUDADES_NO_ARGENTINA.items():
        if ciudad in texto:
            return nombre
    return ""


# Prefijo telefónico internacional en `contacto` — señal más limpia que
# _pais_desde_texto: un "+52" o "0052" no colisiona con nombres de calle
# como sí lo hacen Perú/Chile/México en `dirección`. Solo se activa si el
# número trae el prefijo internacional explícito ("+"/"00") — un número
# local sin eso ("11 4444-5555") no dice nada del país y no se adivina.
_PREFIJOS_TELEFONO_NO_ARGENTINA = {
    "52": "México", "57": "Colombia", "51": "Perú", "56": "Chile",
    "34": "España", "598": "Uruguay", "595": "Paraguay", "593": "Ecuador",
    "58": "Venezuela", "591": "Bolivia", "502": "Guatemala",
    "506": "Costa Rica", "507": "Panamá",
}
_PREFIJO_TELEFONO_ARGENTINA = "54"
_RE_PREFIJO_TELEFONO = re.compile(r"(?:\+|00)(\d{1,3})")


def _pais_desde_telefono(value: str | None) -> str:
    """Busca un prefijo internacional en el teléfono/contacto extraído del
    flyer. +54 (o +549..., el "9" del formato móvil argentino) se trata
    como Argentina, no como señal de nada."""
    if not value:
        return ""
    match = _RE_PREFIJO_TELEFONO.search(value)
    if not match:
        return ""
    codigo = match.group(1)
    if codigo.startswith(_PREFIJO_TELEFONO_ARGENTINA):
        return ""
    # El código real puede ser más corto que los 3 dígitos capturados
    # (ambigüedad de longitud de prefijo internacional) — probar de 3 a 1.
    for largo in (3, 2, 1):
        candidato = codigo[:largo]
        if candidato in _PREFIJOS_TELEFONO_NO_ARGENTINA:
            return _PREFIJOS_TELEFONO_NO_ARGENTINA[candidato]
    return ""


SOURCE_STOPWORDS = {
    "taller", "curso", "evento", "encuentro", "jornada", "minga",
    "bioconstruccion", "construccion", "natural", "naturales",
    "arquitectura", "bioarquitectura", "argentina", "presencial",
    "virtual", "para", "sobre", "desde", "hasta", "como", "esta",
    "este", "estos", "estas", "con", "del", "los", "las", "una",
    "por", "que",
}
MONTH_NAMES = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril", 5: "mayo",
    6: "junio", 7: "julio", 8: "agosto", 9: "septiembre",
    10: "octubre", 11: "noviembre", 12: "diciembre",
}


def _source_tokens(value: str | None) -> set[str]:
    text = _normalizar_texto(value)
    return {
        token for token in re.findall(r"[a-z0-9]+", text)
        if len(token) >= 4 and token not in SOURCE_STOPWORDS
    }


def _source_contains_date(context: str, iso_date: str | None) -> bool:
    if not iso_date:
        return False
    try:
        parsed = date.fromisoformat(str(iso_date)[:10])
    except ValueError:
        return False
    normalized = _normalizar_texto(context)
    day = str(parsed.day)
    month = MONTH_NAMES[parsed.month]
    numeric_patterns = {
        f"{parsed.day}/{parsed.month}", f"{parsed.day:02d}/{parsed.month:02d}",
        f"{parsed.day}-{parsed.month}", f"{parsed.day:02d}-{parsed.month:02d}",
    }
    return bool(
        re.search(rf"\b{re.escape(day)}\s+(?:de\s+)?{month}\b", normalized)
        or any(pattern in normalized for pattern in numeric_patterns)
    )


def source_matches_event(event: dict, indexed_context: str) -> bool:
    """Verificación conservadora entre lo leído del flyer y el post.

    Los términos genéricos no cuentan como evidencia. Para publicar se exige
    un nombre suficientemente coincidente y una segunda señal (fecha, lugar
    u organizador), o un nombre casi idéntico con tres términos específicos.
    """
    if not indexed_context:
        return False
    context_tokens = _source_tokens(indexed_context)
    name_tokens = _source_tokens(event.get("nombre"))
    shared_name = name_tokens & context_tokens
    name_ratio = len(shared_name) / len(name_tokens) if name_tokens else 0

    place_tokens = _source_tokens(
        " ".join(filter(None, (event.get("direccion"), event.get("provincia"))))
    )
    organizer_tokens = _source_tokens(event.get("organizador"))
    date_match = _source_contains_date(
        indexed_context,
        event.get("fecha_inicio_iso") or event.get("fecha_inicio"),
    )
    corroboration = bool(
        date_match
        or place_tokens & context_tokens
        or organizer_tokens & context_tokens
    )
    return bool(
        (len(shared_name) >= 2 and name_ratio >= 0.5 and corroboration)
        or (len(shared_name) >= 3 and name_ratio >= 0.75)
    )


def validate_event_data(data: dict, today: date | None = None) -> dict:
    """Normaliza campos extraídos y calcula `activo` sin delegarlo al modelo."""
    result = dict(data)
    today = today or date.today()

    fecha_inicio_iso, periodo = parse_fecha(result.get("fecha_inicio"))
    fecha_fin_iso, _ = parse_fecha(result.get("fecha_fin"))

    # Evento virtual sin fecha concreta (inscripción continua, "empezá
    # cuando quieras", etc.): en vez de quedar sin fecha_inicio (lo que
    # lo deja afuera para siempre), se ancla a la fecha de esta corrida —
    # decisión explícita del usuario, sabiendo que no es la fecha real
    # del curso, es solo para que tenga algo ordenable y no se pierda.
    if result.get("es_virtual") and not fecha_inicio_iso:
        fecha_inicio_iso = today.isoformat()
        periodo = today.strftime("%Y-%m")
        # No es un año inferido (adivinado) — es una fecha elegida a
        # propósito, así que no debe bloquear `activo` como sí bloquea
        # una fecha que el modelo dedujo sin estar seguro.
        result["anio_confirmado"] = True

    result["fecha_inicio_iso"] = fecha_inicio_iso
    result["fecha_fin_iso"] = fecha_fin_iso
    result["periodo"] = periodo

    provincia = _normalizar_provincia(result.get("provincia"))
    if provincia:
        result["provincia"] = provincia
        if not result.get("pais"):
            result["pais"] = "Argentina"
    else:
        result["provincia"] = ""

    if _es_argentina(result.get("pais")):
        result["pais"] = "Argentina"

    # Provincia no matcheó Argentina y el modelo no dijo país: última
    # chance antes de dejarlo en pendientes para siempre. No pisa un país
    # ya seteado (aunque sea "Argentina" recién puesto arriba).
    if not provincia and not result.get("pais"):
        pais_detectado = _pais_desde_texto(
            result.get("direccion"), result.get("organizador"),
        ) or _pais_desde_telefono(result.get("contacto"))
        if pais_detectado:
            result["pais"] = pais_detectado

    fecha_inicio = date.fromisoformat(fecha_inicio_iso) if periodo else None
    fecha_fin = None
    if fecha_fin_iso:
        try:
            fecha_fin = date.fromisoformat(fecha_fin_iso)
        except ValueError:
            fecha_fin_iso = ""
            result["fecha_fin_iso"] = ""

    rango_valido = not (fecha_inicio and fecha_fin and fecha_fin < fecha_inicio)
    fecha_relevante = fecha_fin or fecha_inicio
    ubicacion_valida = result.get("pais") == "Argentina"
    # Todo lo demás (nombre, fecha, rango, no vencido) resuelto — lo único
    # que falta es el país. Separado de `activo` para que el llamador
    # pueda publicar igual cuando la confianza es alta/media (31/10/2026,
    # ver ROADMAP.md: "publicar y que reporten" en vez de frenar todo lo
    # que le falta un dato secundario) sin tener que recalcular estas
    # mismas condiciones. Nunca se usa para pasar por alto un país YA
    # resuelto como no-Argentina — eso lo sigue filtrando procesar_post()
    # aparte, antes de llegar acá.
    result["activo_salvo_pais"] = bool(
        result.get("nombre")
        and fecha_inicio
        and result.get("anio_confirmado") is not False
        and rango_valido
        and fecha_relevante >= today
    )
    result["activo"] = bool(result["activo_salvo_pais"] and ubicacion_valida)
    if not rango_valido:
        result["fecha_fin_iso"] = ""

    confianza = str(result.get("confianza") or "baja").lower()
    result["confianza"] = confianza if confianza in {"alta", "media", "baja"} else "baja"
    return result


def extract_event_data(image_path: Path, metadata: dict, today: date | None = None):
    """Retorna dict (evento extraído), None (confirmado que no es un flyer
    de evento) o RETRY (ambos proveedores fallaron, reintentar más tarde).

    Dos pasadas como mucho: la primera sin caption (gratis, no gasta
    SerpAPI); la segunda con el caption real del post, pero SOLO si la
    primera dio un evento real con datos flojos — así no se gasta una
    llamada de SerpAPI en cada imagen que termina siendo basura.

    `today` (11/2026, ver ROADMAP.md): pasa derecho a validate_event_data,
    mismo motivo que ahí — sin esto, un test con una fecha "futura" a mano
    se vuelve pasada sola con el correr de los días reales. Default None
    (hoy real) no cambia nada en producción."""
    _batch_state["last_failure_reason"] = ""
    image_bytes, media_type = read_image(image_path)

    supplied_caption = str(metadata.get("caption") or "").strip()
    fecha_referencia = str(metadata.get("discovered_at") or "").strip()
    initial_prompt = _build_prompt_text(supplied_caption, fecha_referencia)
    raw = _get_raw_json(image_path, image_bytes, media_type, initial_prompt)
    if raw is None:
        return RETRY
    data = _parse_json_evento(raw, image_path)
    if data is None:
        return RETRY

    if not data.get("es_evento", True):
        print(f"[processor] {image_path.name}: no es evento, saltando")
        return None

    link = metadata.get("link", "")
    indexed_context = ""
    necesita_fecha_publicacion = data.get("anio_confirmado") is False
    if link and (necesita_fecha_publicacion or (
        not supplied_caption and _necesita_caption(data)
    )):
        indexed_context = fetch_caption(link)
        if indexed_context:
            combined_context = "\n".join(
                part for part in (supplied_caption, indexed_context) if part
            )
            prompt_text = _build_prompt_text(combined_context, fecha_referencia)
            raw2 = _get_raw_json(image_path, image_bytes, media_type, prompt_text)
            data2 = _parse_json_evento(raw2, image_path) if raw2 else None
            if data2 and data2.get("es_evento", True):
                data = data2  # el reintento con caption reemplaza al primero

    # Enriquecer con metadata de URLs
    data["imagen_url"]       = metadata.get("thumbnail", "")
    data["link_promocional"] = metadata.get("link", "")
    data["fuente"]            = metadata.get("source", "google_images")
    data["fecha_descubrimiento"] = metadata.get("discovered_at", date.today().isoformat())
    data = validate_event_data(data, today=today)

    # Un evento automático futuro sólo se publica si la ficha indexada del
    # post coincide con la información visual. Ante cualquier duda se conserva
    # para revisión, sin exponer un link posiblemente ajeno.
    if data.get("activo") and data.get("fuente") == "google_images":
        if link and not indexed_context:
            indexed_context = fetch_caption(link)
        verified = bool(link and source_matches_event(data, indexed_context))
        data["fuente_verificada"] = verified
        if not verified:
            data["activo"] = False
            data["estado"] = "pendiente_confirmacion"
            data["link_promocional"] = ""
            data["motivo_revision"] = "imagen_y_link_sin_coincidencia_suficiente"
            print(
                f"[processor] {image_path.name}: fuente no verificada; "
                "queda en revisión"
            )

    confianza = str(data.get("confianza") or "baja").lower()
    if data.get("activo") and confianza not in CONFIANZA_PUBLICABLE:
        data["activo"] = False
        data["estado"] = "pendiente_confirmacion"
    elif (
        not data.get("activo") and data.get("activo_salvo_pais")
        and confianza in CONFIANZA_PUBLICABLE
    ):
        # "Publicar y que reporten" (31/10/2026, ver ROADMAP.md): con todo
        # lo demás resuelto y confianza buena, no vale la pena frenarlo
        # solo porque no se pudo determinar el país — se publica y queda
        # el botón de "reportar" (ej. "no es de Argentina") como red de
        # seguridad, en vez de esperar revisión manual que capaz no llega.
        data["activo"] = True
        data["estado"] = "confirmado"

    activo = data.get("activo", False)
    print(
        f"[processor] {image_path.name}: '{data.get('nombre','?')}' "
        f"— {'✓ activo' if activo else '✗ inactivo'} "
        f"— confianza {data.get('confianza','?')}"
    )
    return data


def process_batch(items: list[tuple[Path, dict]], candidate_store=None) -> list[dict]:
    results = []
    for path, metadata in items:
        attempts = int(metadata.get("_candidate_attempts", 0)) + 1
        if candidate_store:
            candidate_store.update(metadata, status="procesando", attempts=attempts)
        try:
            outcome = extract_event_data(path, metadata)
        except Exception as error:
            if candidate_store:
                candidate_store.update(
                    metadata,
                    status="reintentar",
                    attempts=attempts,
                    reason="error_inesperado",
                    last_error=str(error)[:500],
                )
            raise

        if outcome is RETRY:
            if candidate_store:
                candidate_store.update(
                    metadata,
                    status="reintentar",
                    attempts=attempts,
                    reason=_batch_state["last_failure_reason"] or "proveedores_no_disponibles",
                )
            if _batch_state["gemini_exhausted"] and _batch_state["claude_exhausted"]:
                print("[processor] Ambos proveedores sin cuota — se corta el batch acá")
                break
            continue  # hash no se marca visto: se reintenta en una corrida futura

        h = metadata.get("hash") or image_hash(path.read_bytes())
        save_hash(h)
        save_link(metadata.get("link", ""))
        if outcome is None:
            if candidate_store:
                candidate_store.update(
                    metadata,
                    status="descartado",
                    attempts=attempts,
                    reason="no_es_evento",
                )
            continue

        outcome["_candidate_id"] = metadata.get("_candidate_id", "")
        outcome["_candidate_row"] = metadata.get("_candidate_row")
        outcome["_candidate_attempts"] = attempts
        if candidate_store:
            candidate_store.update(
                metadata,
                status="extraido",
                attempts=attempts,
                event=outcome,
            )
        results.append(outcome)
    return results


if __name__ == "__main__":
    import sys
    paths = [(Path(p), {}) for p in sys.argv[1:]] if len(sys.argv) > 1 \
        else [(p, {}) for p in Path("images").glob("*.jpg")]
    events = process_batch(paths)
    print(f"\n{len(events)} evento(s) extraído(s):")
    for e in events:
        print(json.dumps(e, ensure_ascii=False, indent=2))
