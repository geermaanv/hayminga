"""
hiker_pipeline.py
Pipeline de descubrimiento nuevo, basado 100% en HikerAPI (sin Google
Images/SerpAPI/Serper y sin la capa defensiva que existía para compensar
sus problemas — ver ROADMAP.md, sección "Etapa 10").

Por cada hashtag: una llamada trae varios posts recientes, cada uno ya
con imagen completa, caption entero, fecha real de publicación y
ubicación (lat/lng si el que publicó la etiqueteó). Con eso:

1. Si el link ya está en el Sheet, se descarta antes de gastar una
   llamada a la IA.
2. Primer intento de extracción SOLO CON TEXTO (más rápido/liviano que
   mandar la imagen). Si falta algo clave (nombre, fecha o si no está
   claro si es evento), se reintenta con la imagen.
3. Se valida y se escribe al Sheet — `append_events` ya se encarga del
   dedup por nombre+fecha+provincia (agarra reposteos con link distinto
   del mismo evento).
4. Si algo del batch falla puntualmente, se loguea y se sigue: no hay
   cola de reintentos — "no pasa nada si falla un día".

Confianza alta → se publica solo. Media/baja → pendiente_confirmacion
(mismo mecanismo de revisión manual que ya existe).
"""

import os
import re
import time
import json
import base64
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
from pathlib import Path
from datetime import datetime, timezone, date

from google import genai
from google.genai import types
from google.genai import errors as genai_errors
import anthropic

from src.processor import (
    EVENT_SCHEMA, SYSTEM_PROMPT, GEMINI_MODEL, CLAUDE_MODEL,
    CONFIANZA_PUBLICABLE, validate_event_data, _pais_desde_texto, _pais_desde_telefono,
)
from src.geocodificar import geocodificar_direccion
from src.sheets import (
    append_events, generate_id, get_service, instagram_shortcode, actualizar_fuentes_stats,
    cargar_cuentas_ids, cargar_cuentas_pais, cargar_cuentas_email, guardar_cuentas_ids,
    cargar_emails_directorio, cargar_posts_vistos, guardar_posts_vistos,
    SPREADSHEET_ID, SHEET_NAME,
)
from src.generar_seo import url_evento

IMAGES_DIR = Path("images_hiker")

PROMPT_SOLO_TEXTO = (
    "Extraé los datos de este posteo de Instagram usando SOLO el texto "
    "de abajo (todavía no tenés la imagen del flyer)."
)
PROMPT_CON_IMAGEN = "Extraé los datos de este flyer de evento."


def _hiker_key() -> str:
    key = os.environ.get("HIKERAPI_KEY")
    if not key:
        raise RuntimeError("HIKERAPI_KEY no configurada")
    return key


# Lock único para estado compartido a nivel de módulo cuando corren workers
# en paralelo (_llamadas_hikerapi, _errores_hikerapi, _descartes_pre_ia,
# _ultima_llamada_gemini, _claude_calls, _gemini_client_cache, geo_cache).
# El estado de corrida (existing_links, fuentes_resultados, nuevos_vistos,
# ids_nuevos, etc.) NO se muta nunca desde workers: los workers devuelven
# resultados puros y solo el hilo principal los reduce al consumir futures.
_lock = threading.Lock()
_REAL_REQUESTS_GET = requests.get
_http_session: requests.Session | None = None


def _get_http_session() -> requests.Session:
    global _http_session
    with _lock:
        if _http_session is None:
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            _http_session = session
        return _http_session


_llamadas_hikerapi = [0]
_errores_hikerapi = [0]
_descartes_pre_ia: dict[str, int] = {}


def _contar_descarte_pre_ia(razon: str) -> None:
    with _lock:
        _descartes_pre_ia[razon] = _descartes_pre_ia.get(razon, 0) + 1


def _hiker_get(url: str, **kwargs):
    with _lock:
        _llamadas_hikerapi[0] += 1
    headers = {"x-access-key": _hiker_key()}
    if requests.get is _REAL_REQUESTS_GET:
        resp = _get_http_session().get(url, headers=headers, **kwargs)
    else:
        resp = requests.get(url, headers=headers, **kwargs)
    if resp.status_code == 401:
        with _lock:
            _errores_hikerapi[0] += 1
    return resp


def _item_a_post(item: dict) -> dict | None:
    code = item.get("code")
    image_url = item.get("thumbnail_url") or ""
    if not code or not image_url:
        return None
    location = item.get("location") or {}
    return {
        "link": f"https://www.instagram.com/p/{code}/",
        "image_url": image_url,
        "caption": item.get("caption_text") or "",
        "taken_at_ts": item.get("taken_at_ts"),
        "lat": location.get("lat"),
        "lng": location.get("lng"),
        "location_name": location.get("name") or "",
        "location_address": location.get("address") or "",
        "username": ((item.get("user") or {}).get("username") or "").lower(),
    }


def fetch_hashtag_posts_g2(hashtag: str) -> list[dict]:
    """Reemplaza a los viejos fetch_hashtag_posts_recent/fetch_hashtag_posts
    (v1/top y v2/recent) — ambos quedaron en 410 Gone de forma permanente
    cuando Instagram cerró la feed de secciones de hashtag el 10/11/2026
    (confirmado por HikerAPI, no es intermitencia: ver ROADMAP.md,
    18/12). /g2/hashtag/medias es el reemplazo que da HikerAPI: rankea
    por relevancia en vez de separar top/recent. Se pide solo la primera
    página (~8 posts) — no se pagina con page_id: paginar multiplicaría
    el costo por hashtag sin medir antes si la segunda página realmente
    aporta eventos nuevos (mismo criterio que llevó a apagar /top en
    agosto). Revisar si hace falta más adelante."""
    resp = _hiker_get(
        "https://api.hikerapi.com/g2/hashtag/medias",
        params={"name": hashtag},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    items = ((data.get("response") or {}).get("items")) or []
    return [p for item in items if (p := _item_g2_a_post(item))]


def _item_g2_a_post(item: dict) -> dict | None:
    """Como _item_v2_a_post, pero para /g2/hashtag/medias. Confirmado
    con datos reales (18/12/2026, ver ROADMAP.md): un post foto o
    carousel trae su imagen en image_versions2.candidates, igual que
    antes; un reel/clip no trae 'candidates' ahí, solo el thumbnail del
    video en image_versions2.additional_candidates.first_frame — sin
    este fallback, todo reel/clip (la mayoría de lo que trae este
    endpoint) se descartaría por falta de imagen."""
    code = item.get("code")
    image_versions2 = item.get("image_versions2") or {}
    candidatos = image_versions2.get("candidates") or []
    if candidatos:
        image_url = candidatos[0].get("url") or ""
    else:
        primer_frame = (image_versions2.get("additional_candidates") or {}).get("first_frame") or {}
        image_url = primer_frame.get("url") or ""
    if not code or not image_url:
        return None
    location = item.get("location") or {}
    return {
        "link": f"https://www.instagram.com/p/{code}/",
        "image_url": image_url,
        "caption": (item.get("caption") or {}).get("text") or "",
        "taken_at_ts": item.get("taken_at"),
        "lat": location.get("lat"),
        "lng": location.get("lng"),
        "location_name": location.get("name") or "",
        "location_address": location.get("address") or "",
        "username": ((item.get("user") or {}).get("username") or "").lower(),
    }


def resolver_user_id(username: str) -> int | None:
    resp = _hiker_get(
        "https://api.hikerapi.com/v1/user/by/username",
        params={"username": username},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("pk")


_EMAIL_TEXTO_RE = re.compile(r"\b([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_DOMINIOS_EMAIL_IGNORADOS = {"hayminga.org", "ejemplo.com", "example.com", "test.com"}
_EXTENSIONES_ARCHIVO_IGNORADAS = (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif")


def _extraer_email_de_texto(texto: str) -> str:
    """Extrae el primer email válido encontrado en texto libre (bio, caption o
    contacto), ignorando placeholders y nombres de archivos con @."""
    if not texto:
        return ""
    for m in _EMAIL_TEXTO_RE.finditer(texto):
        cand = m.group(1).strip()
        low = cand.lower()
        dominio = low.split("@", 1)[1]
        if dominio in _DOMINIOS_EMAIL_IGNORADOS:
            continue
        if any(low.endswith(ext) for ext in _EXTENSIONES_ARCHIVO_IGNORADAS):
            continue
        return cand
    return ""


def resolver_user_id_pais_y_email(username: str) -> tuple[int | None, str, str]:
    """Igual que resolver_user_id, pero además saca dos señales que ya
    trae la misma respuesta: public_phone_country_code (país) y
    public_email (con fallback a email escrito en la biography del perfil).
    No agrega ninguna llamada — es un solo request, antes se tiraba el resto
    del perfil después de sacar el pk. Confirmado con datos reales
    (16/08/2026 para país; 12/09/2026 para email): NO depende de ser cuenta
    "Business" — cobertura parcial, pero gratis."""
    resp = _hiker_get(
        "https://api.hikerapi.com/v1/user/by/username",
        params={"username": username},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    codigo = (data.get("public_phone_country_code") or "").strip()
    pais = _pais_desde_telefono("+" + codigo) if codigo else ""
    email = (data.get("public_email") or "").strip()
    if not email:
        email = _extraer_email_de_texto(data.get("biography") or "")
    return data.get("pk"), pais, email


def fetch_user_posts(username: str, amount: int = 12, user_id: int | None = None) -> list[dict]:
    """A diferencia de hashtag/medias/top (más comentado/likeado
    HISTÓRICAMENTE), esto trae el timeline real y cronológico de una
    cuenta puntual — para cuentas ya conocidas de organizadores
    argentinos, es mucho más confiable que pescar en hashtags globales.

    `user_id` opcional: pasarlo (cacheado) evita una llamada extra a
    HikerAPI para resolverlo — es pago por request."""
    if user_id is None:
        user_id = resolver_user_id(username)
    if not user_id:
        return []
    resp = _hiker_get(
        "https://api.hikerapi.com/v1/user/medias",
        params={"user_id": user_id, "amount": amount},
        timeout=30,
    )
    resp.raise_for_status()
    items = resp.json()
    items = items if isinstance(items, list) else items.get("items", [])
    return [p for item in items if (p := _item_a_post(item))]


def fetch_tagged_posts(username: str = "hayminga", user_id: int | None = None) -> list[dict]:
    """Trae posts públicos donde etiquetaron a `@hayminga` (/v2/user/tag/medias).
    1 sola llamada por corrida (con `user_id` cacheado en CuentasIds), inmune a
    cambios del endpoint de hashtags y cumple el CTA de todos los mails
    ("etiquetá a @hayminga para que lo levantemos automático").

    Corrección (18/12/2026, ver ROADMAP.md): la primera versión apuntaba a
    /v1/user/tag/medias, que resultó estar deprecado (410 Gone en la primera
    corrida real en producción). Confirmado con datos reales contra /v2: (1)
    no acepta `amount` (parámetro ignorado por la API, solo pagina con
    page_id); (2) el shape del item es el mismo que /g2/hashtag/medias
    (caption como dict, taken_at no taken_at_ts, image_versions2.candidates
    o .additional_candidates.first_frame para reels) — por eso usa
    _item_g2_a_post, no _item_a_post; (3) la API devuelve 404
    "Entries not found" cuando la cuenta simplemente no tiene ningún post
    etiquetado todavía (caso normal para @hayminga, que es nueva) — no es un
    error, se trata como 0 resultados."""
    if user_id is None:
        user_id = resolver_user_id(username)
    if not user_id:
        return []
    resp = _hiker_get(
        "https://api.hikerapi.com/v2/user/tag/medias",
        params={"user_id": user_id},
        timeout=30,
    )
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    data = resp.json()
    items = ((data.get("response") or {}).get("items")) or []
    return [p for item in items if (p := _item_g2_a_post(item))]
    return [p for item in items if (p := _item_a_post(item))]


def _download_image(url: str, dest: Path) -> bool:
    resp = requests.get(url, timeout=20)
    if resp.status_code != 200 or len(resp.content) < 1000:
        return False
    dest.write_bytes(resp.content)
    return True


def _detectar_media_type(image_bytes: bytes) -> str:
    """El nombre de archivo siempre es .jpg (ver _download_image), pero el
    contenido real puede ser otra cosa — Instagram sirve thumbnails en
    webp bastante seguido. Claude rechaza la llamada si el media_type no
    coincide con los bytes reales, así que hay que mirar los magic bytes."""
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def subir_imagen_a_drive(image_bytes: bytes, media_type: str, nombre_base: str = "evento") -> str | None:
    """El link de imagen que devuelve HikerAPI/Instagram es firmado y
    temporal — vence (confirmado en producción: 22 de 37 eventos activos
    con la imagen rota). Se sube a Drive vía Apps Script (mismo mecanismo
    que ya usa el formulario de mail/web) para tener un link propio y
    estable. Si falla, se sigue con el link de Instagram como estaba
    antes — mejor una imagen que vence tarde que ningún evento.

    `nombre_base` (11/2026, reportado por el mantenedor): antes todos los
    archivos se llamaban literalmente "evento.jpg" — Drive no dedup por
    nombre, así que meses de corridas dejaron miles de archivos
    indistinguibles en la carpeta. Cada archivo sigue teniendo un id único
    (el link no cambia), esto es solo para que se puedan reconocer a
    simple vista — se usa el shortcode del post de Instagram, ya único por
    construcción (ver dedup por shortcode en sheets.py)."""
    apps_script_url = os.environ.get("APPS_SCRIPT_URL")
    secreto = os.environ.get("APPS_SCRIPT_SHARED_SECRET")
    if not apps_script_url or not secreto:
        return None
    ext = "png" if media_type == "image/png" else ("webp" if media_type == "image/webp" else "jpg")
    try:
        resp = requests.post(
            apps_script_url,
            headers={"Content-Type": "text/plain"},  # evita preflight de CORS, igual que el frontend
            data=json.dumps({
                "accion": "subir_imagen",
                "secreto": secreto,
                "imagen_base64": base64.b64encode(image_bytes).decode("ascii"),
                "imagen_mime": media_type,
                "imagen_nombre": f"{nombre_base}.{ext}",
            }),
            timeout=30,
        )
        data = resp.json()
        return data.get("url") if data.get("success") else None
    except Exception as e:
        print(f"[hiker_pipeline] error subiendo imagen a Drive — {e}")
        return None


def avisar_evento_publicado(
    evento: dict, email: str, ya_en_directorio: bool = False, ya_taggeado: bool = False,
) -> bool:
    """Avisa por mail al organizador que su evento ya se publicó (no pide
    confirmación por click — tener el email público ya es señal suficiente
    de confianza, ver ROADMAP.md 09/2026). El mail es condicional en vez de
    siempre igual: si el email ya está en el Directorio no lo invita de
    nuevo, y si el post ya taggeaba a @hayminga le agradece en vez de
    pedírselo (ver ROADMAP.md 14/09). Si algo está mal, el organizador
    responde el mail y se corrige a mano — no hay link de edición todavía,
    se prueba así primero. Devuelve True si el mail salió (Apps Script
    confirmó el envío); si falla, el evento ya quedó publicado igual, solo
    no se avisó — no se pierde nada."""
    apps_script_url = os.environ.get("APPS_SCRIPT_URL")
    secreto = os.environ.get("APPS_SCRIPT_SHARED_SECRET")
    if not apps_script_url or not secreto:
        return False
    try:
        resp = requests.post(
            apps_script_url,
            headers={"Content-Type": "text/plain"},
            data=json.dumps({
                "accion": "avisar_evento_publicado",
                "secreto": secreto,
                "email": email,
                "nombre": evento.get("nombre") or "",
                "urlEvento": url_evento(evento.get("id") or ""),
                "yaEnDirectorio": ya_en_directorio,
                "yaTaggeado": ya_taggeado,
            }),
            timeout=30,
        )
        data = resp.json()
        return bool(data.get("success"))
    except Exception as e:
        print(f"[hiker_pipeline] {evento.get('link')}: error avisando al organizador — {e}")
        return False


def _intentar_publicar_con_email(
    evento: dict,
    email_cacheado: dict,
    emails_directorio: set,
    ids_nuevos: dict,
    pais_nuevos: dict,
    email_nuevos: dict,
    validaciones_enviadas: list,
    avisos_organizador_detalle: list,
    resolver_si_falta: bool = False,
) -> None:
    """Si la cuenta que originó el evento tiene un email público conocido,
    lo publica directo (sin pasar por pendiente_confirmacion) y manda el
    aviso — para CUALQUIER evento, no solo los de cuentas_seguidas (ver
    ROADMAP.md, 16/09). `resolver_si_falta=True` hace la llamada paga a
    HikerAPI cuando el email no está cacheado — se usa para hashtags,
    donde a diferencia de cuentas_seguidas no hay una resolución de cuenta
    gratis de antemano; el costo es bajo porque solo se paga por EVENTO
    real (ya filtrado, extraído y confirmado como evento), no por cada uno
    de los ~800 posts crudos que trae un hashtag.

    No hay deduplicación por cuenta: si a la misma cuenta le tocó ya un
    aviso antes (esta corrida u otra), este evento igual manda el suyo —
    cada evento nuevo es su propio aviso, a propósito."""
    estado = evento.get("estado")
    if estado not in ("pendiente_confirmacion", "confirmado"):
        return
    if estado == "confirmado" and not evento.get("activo"):
        return

    username = evento.get("username") or ""
    email = email_cacheado.get(username, "") if username else ""
    if not email and username and resolver_si_falta:
        try:
            user_id, pais_resuelto, email_resuelto = resolver_user_id_pais_y_email(username)
        except Exception as e:
            print(f"[hiker_pipeline] @{username}: error resolviendo email — {e}")
            user_id, pais_resuelto, email_resuelto = None, "", ""
        if user_id:
            ids_nuevos[username] = user_id
        if pais_resuelto:
            pais_nuevos[username] = pais_resuelto
        if email_resuelto:
            email_nuevos[username] = email_resuelto
            email_cacheado[username] = email_resuelto
            email = email_resuelto

    # Fallback gratuito: si el perfil no expone email público ni en bio,
    # buscar un email explícito en el contacto extraído o en el caption del post.
    if not email:
        email = (
            _extraer_email_de_texto(evento.get("contacto") or "")
            or _extraer_email_de_texto(evento.get("_caption") or "")
            or _extraer_email_de_texto(evento.get("descripcion") or "")
        )

    if not email:
        return

    if estado == "pendiente_confirmacion":
        evento["estado"] = "confirmado"
        evento["activo"] = True
    if validaciones_enviadas[0] >= _MAX_VALIDACIONES_ORGANIZADOR_POR_CORRIDA:
        return
    if not evento.get("id"):
        evento["id"] = generate_id()
    ya_en_directorio = email.strip().lower() in emails_directorio
    ya_taggeado = bool(evento.get("ya_taggeado_hayminga"))
    if avisar_evento_publicado(evento, email, ya_en_directorio, ya_taggeado):
        validaciones_enviadas[0] += 1
        avisos_organizador_detalle.append({"email": email, "nombre": evento.get("nombre") or ""})


def _fecha_publicacion(post: dict) -> str:
    if not post.get("taken_at_ts"):
        return ""
    return datetime.fromtimestamp(post["taken_at_ts"], tz=timezone.utc).date().isoformat()


def _prompt_texto(post: dict) -> str:
    fecha_pub = _fecha_publicacion(post)
    partes = [PROMPT_SOLO_TEXTO]
    if fecha_pub:
        partes.append(f"Fecha de publicación: {fecha_pub}")
    partes.append(f"Caption:\n{post['caption']}")
    return "\n\n".join(partes)


def _prompt_imagen(post: dict) -> str:
    fecha_pub = _fecha_publicacion(post)
    partes = [PROMPT_CON_IMAGEN]
    if fecha_pub:
        partes.append(f"Fecha de publicación: {fecha_pub}")
    if post.get("caption"):
        partes.append(f"Caption:\n{post['caption']}")
    return "\n\n".join(partes)


_GEMINI_MIN_INTERVAL = float(os.environ.get("GEMINI_MIN_INTERVAL_SECONDS", "4.5"))
_ultima_llamada_gemini = 0.0
_gemini_client_cache: tuple[str, object] | None = None

_TRIAGE_BATCH_SIZE = int(os.environ.get("TRIAGE_BATCH_SIZE", "15"))
_DISCOVERY_WORKERS = int(os.environ.get("HIKER_DISCOVERY_WORKERS", "8"))
_EXTRACTION_WORKERS = int(os.environ.get("GEMINI_EXTRACTION_WORKERS", "6"))
_CHUNK_ESCRITURA_EVENTOS = 10
_CUENTA_ETIQUETAS = "hayminga"

_TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "resultados": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "shortcode": {"type": "string"},
                    "es_evento": {"type": "boolean"},
                },
                "required": ["shortcode", "es_evento"],
            },
        }
    },
    "required": ["resultados"],
}

_TRIAGE_SYSTEM_PROMPT = (
    "Sos un clasificador rápido de posts de Instagram para hayminga.org "
    "(portal argentino de eventos de bioconstrucción: talleres, cursos, mingas, "
    "charlas, residencias, festivales).\n"
    "Recibís una lista numerada de posts con su shortcode y caption.\n"
    "Para CADA shortcode, marcá es_evento=true si el post anuncia, invita o "
    "podría estar anunciando un evento FUTURO de bioconstrucción/permacultura/"
    "construcción natural, o si es ambiguo y podría tener datos en la imagen.\n"
    "Marcá es_evento=false SOLO si es claramente NO un evento futuro (ej. foto "
    "de obra terminada sin invitación, reflexión, meme, venta de producto, "
    "agradecimiento/resumen de algo que ya pasó sin anunciar próximo evento).\n"
    "Ante la duda, marcá es_evento=true."
)


def _get_gemini_client():
    """Reutiliza un único genai.Client (con timeout=30_000ms) por API key."""
    global _gemini_client_cache
    api_key = os.environ["GEMINI_API_KEY"]
    with _lock:
        if _gemini_client_cache and _gemini_client_cache[0] == api_key:
            return _gemini_client_cache[1]
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=30_000))
        _gemini_client_cache = (api_key, client)
        return client


def _esperar_turno_gemini():
    global _ultima_llamada_gemini
    with _lock:
        ahora = time.monotonic()
        espera = _GEMINI_MIN_INTERVAL - (ahora - _ultima_llamada_gemini)
        if espera > 0:
            _ultima_llamada_gemini = ahora + espera
        else:
            _ultima_llamada_gemini = ahora
            espera = 0.0
    if espera > 0:
        time.sleep(espera)


_MAX_CLAUDE_CALLS = int(os.environ.get("MAX_CLAUDE_CALLS_PER_RUN", "15"))
_claude_calls = 0


class _ClaudeLimitExceeded(Exception):
    pass


def _llamar_claude_con_limite(fn, *args):
    global _claude_calls
    with _lock:
        if _claude_calls >= _MAX_CLAUDE_CALLS:
            raise _ClaudeLimitExceeded()
        _claude_calls += 1
    return fn(*args)


def _call_gemini_text(prompt_text: str) -> str:
    _esperar_turno_gemini()
    client = _get_gemini_client()
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[prompt_text],
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=EVENT_SCHEMA,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            max_output_tokens=2048,
        ),
    )
    return (response.text or "").strip()


def _call_gemini_image(image_bytes: bytes, media_type: str, prompt_text: str) -> str:
    _esperar_turno_gemini()
    client = _get_gemini_client()
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[types.Part.from_bytes(data=image_bytes, mime_type=media_type), prompt_text],
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=EVENT_SCHEMA,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            max_output_tokens=2048,
        ),
    )
    return (response.text or "").strip()


def _call_gemini_triage_batch(lote: list[tuple[str, str]]) -> dict[str, bool]:
    """Evalúa un lote de (shortcode, caption) en una sola llamada a Gemini.
    Devuelve {shortcode: es_evento}. Lanza excepción si falla la API o el JSON."""
    _esperar_turno_gemini()
    client = _get_gemini_client()
    lineas = []
    for sc, caption in lote:
        recortado = (caption or "").strip().replace("\n", " ")[:600]
        lineas.append(f"- shortcode={sc} | caption={recortado}")
    prompt = "Clasificá estos posts:\n" + "\n".join(lineas)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=[prompt],
        config=types.GenerateContentConfig(
            system_instruction=_TRIAGE_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=_TRIAGE_SCHEMA,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            max_output_tokens=1024,
        ),
    )
    parsed = _parse_json((response.text or "").strip())
    if not parsed or not isinstance(parsed.get("resultados"), list):
        raise ValueError("Respuesta de triage batch inválida")
    return {
        str(r["shortcode"]): bool(r.get("es_evento", True))
        for r in parsed["resultados"]
        if isinstance(r, dict) and r.get("shortcode")
    }


def triar_captions_en_lote(
    posts: list[dict], batch_size: int = _TRIAGE_BATCH_SIZE,
) -> tuple[list[dict], list[str]]:
    """Filtra no-eventos obvios mandando captions de a `batch_size` por call.
    - Captions cortos (<6 palabras, donde la info está en el flyer) pasan
      directo sin descartarse (misma política de recall de PATRONES.md).
    - Fail-open: si un lote falla o no parsea, los 15 posts siguen a Vision
      individual (nunca se pierde un evento por un error de parseo del lote).
    Devuelve (posts_sobrevivientes, shortcodes_descartados)."""
    cortos: list[dict] = []
    largos: list[tuple[str, dict]] = []
    for post in posts:
        caption = post.get("caption") or ""
        palabras = re.findall(r"[a-záéíóúñ]+", caption.lower())
        sc = instagram_shortcode(post["link"])
        if len(palabras) < 6 or not sc:
            cortos.append(post)
        else:
            largos.append((sc, post))

    sobrevivientes = list(cortos)
    descartados: list[str] = []
    for i in range(0, len(largos), max(1, batch_size)):
        chunk = largos[i:i + max(1, batch_size)]
        lote_input = [(sc, p.get("caption") or "") for sc, p in chunk]
        try:
            res = _call_gemini_triage_batch(lote_input)
        except Exception as e:
            print(f"[hiker_pipeline] triage batch falló (fail-open, siguen {len(chunk)} posts) — {e}")
            sobrevivientes.extend(p for _, p in chunk)
            continue
        for sc, post in chunk:
            if res.get(sc, True):
                sobrevivientes.append(post)
            else:
                descartados.append(sc)
    return sobrevivientes, descartados


def _call_claude_text(prompt_text: str) -> str:
    api_key = os.environ["ANTHROPIC_API_KEY"]
    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt_text}],
    )
    raw = response.content[0].text.strip()
    return raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()


def _call_claude_image(image_bytes: bytes, media_type: str, prompt_text: str) -> str:
    api_key = os.environ["ANTHROPIC_API_KEY"]
    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": media_type,
                    "data": base64.standard_b64encode(image_bytes).decode("utf-8"),
                }},
                {"type": "text", "text": prompt_text},
            ],
        }],
    )
    raw = response.content[0].text.strip()
    return raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()


def _parse_json(raw: str) -> dict | None:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for start, char in enumerate(raw):
            if char != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(raw[start:])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
        return None


def extraer_evento(
    post: dict, image_url: str | None, usar_imagen_directo: bool = False,
) -> dict | None:
    """Extrae datos del post.
    - Si `usar_imagen_directo=True` (candidato que ya pasó el triage batch o
      caption corto), evita la doble llamada y va directo a una sola llamada
      Vision (imagen + caption juntos).
    - Caso contrario (compatibilidad con llamadas unitarias), hace pasada de
      texto primero para descartar no-eventos antes de bajar la imagen."""
    data = None
    if not usar_imagen_directo:
        try:
            raw = _call_gemini_text(_prompt_texto(post))
        except genai_errors.ClientError:
            try:
                raw = _llamar_claude_con_limite(_call_claude_text, _prompt_texto(post))
            except _ClaudeLimitExceeded:
                return None
        data = _parse_json(raw)

        if data is not None and not data.get("es_evento", True):
            print(f"[METRICA] DESCARTADO_SOLO_TEXTO: {post['link']}")
            return data

        tiene_datos_basicos = (
            data and
            data.get("nombre") and
            (data.get("fecha_inicio_iso") or data.get("es_virtual"))
        )
        if tiene_datos_basicos:
            print(f"[METRICA] RESUELTO_SOLO_TEXTO: {post['link']} — {data.get('nombre')}")

    if image_url:
        print(f"[METRICA] INTENTA_CON_IMAGEN: {post['link']}")
        IMAGES_DIR.mkdir(exist_ok=True)
        image_filename = post["link"].rstrip("/").rsplit("/", 1)[-1] + ".jpg"
        image_path = IMAGES_DIR / image_filename
        if _download_image(image_url, image_path):
            image_bytes = image_path.read_bytes()
            media_type = _detectar_media_type(image_bytes)
            try:
                raw = _call_gemini_image(image_bytes, media_type, _prompt_imagen(post))
            except genai_errors.ClientError:
                try:
                    raw = _llamar_claude_con_limite(_call_claude_image, image_bytes, media_type, _prompt_imagen(post))
                except _ClaudeLimitExceeded:
                    return data
            data2 = _parse_json(raw)
            if data2 is not None:
                nombre_antes = data.get("nombre") if data else None
                nombre_despues = data2.get("nombre")
                if nombre_despues and nombre_despues != nombre_antes:
                    print(f"[METRICA] IMAGEN_MEJORÓ: {post['link']} — {nombre_antes} → {nombre_despues}")
                data = data2
        elif usar_imagen_directo:
            try:
                raw = _call_gemini_text(_prompt_texto(post))
                data = _parse_json(raw)
            except Exception:
                return None

    return data


# hashtag/medias/top trae los posteos con más likes/comentarios
# HISTÓRICAMENTE, no los recientes — mezcla contenido evergreen viejo con
# eventos nuevos reales. Casi ningún evento se anuncia con tanta
# anticipación, así que un posteo publicado hace más de esto casi seguro
# ya pasó: ni vale la pena gastar una llamada a la IA en extraerlo.
# Bajado de 270 a 180 (caso real: post de 252 días/36 semanas con curso
# online sin fecha explícita — sobrevivió los dos filtros de fecha
# porque no había fecha_inicio para comparar Y estaba bajo los 270 días).
_MAX_ANTIGUEDAD_POST_DIAS = 180

# Umbral para marcar en el log una cuenta seguida como posiblemente
# inactiva (no da de baja sola, ver el loop de cuentas_seguidas en run()).
_MAX_INACTIVIDAD_CUENTA_DIAS = 180

# Tope de mails de validación a organizadores por corrida — mismo espíritu
# que MAX_ALTAS_POR_CORRIDA en curar_fuentes.py: si un día aparecen muchos
# eventos nuevos con email a la vez, mejor mandar de a poco (que además
# se ve más genuino que una tanda grande de golpe) que saturar de una. Lo
# que no entra en el tope queda como pendiente_confirmacion de siempre —
# no se pierde, se difiere.
_MAX_VALIDACIONES_ORGANIZADOR_POR_CORRIDA = 10

# La IA no es confiable marcando idioma/país cuando el flyer no lo dice
# explícito (confirmado con casos reales: "4-day cob course", "Bamboo
# Anatomy Workshop" quedaron con Pais e idioma vacíos y pasaron el
# filtro). Un chequeo de palabras comunes sobre el caption real, antes
# de gastar la llamada a la IA, es más confiable y además ahorra costo.
_PALABRAS_ES = {
    "de", "la", "el", "en", "y", "que", "para", "con", "un", "una", "los",
    "las", "del", "se", "por", "curso", "taller", "evento", "vení",
    "inscripción", "inscripciones", "cupos", "más", "info", "gratis",
}
_PALABRAS_EN = {
    "the", "and", "for", "with", "workshop", "course", "learn", "book",
    "now", "our", "your", "we", "you", "this", "join", "register", "class",
}
# Palabras elegidas por ser distintivas del portugués (con tilde/ortografía
# que no existe en español) para no confundir con el español por vocabulario
# romance compartido ("de", "para", "com"/"con") — mismo criterio que ya se
# usaba para inglés.
_PALABRAS_PT = {
    "você", "não", "então", "também", "aqui", "vagas", "informações",
    "inscrição", "inscrições", "confira", "está", "nós", "participar",
    "oficina", "saiba",
}


def _parece_extranjero(texto: str) -> bool:
    """Descarta solo si claramente NO es español (inglés o portugués). Con
    poco texto para juzgar (menos de 6 palabras — común cuando toda la
    info real está en la imagen del flyer, no en el caption) deja pasar a
    propósito: acá no hay revisión humana después si se descarta mal, así
    que el costo de gastar la IA de más en un caso ambiguo es mucho menor
    que el de perder un evento real de Argentina para siempre."""
    palabras = re.findall(r"[a-záéíóúñãõçâêô']+", (texto or "").lower())
    if len(palabras) < 6:
        return False
    es = sum(1 for p in palabras if p in _PALABRAS_ES)
    en = sum(1 for p in palabras if p in _PALABRAS_EN)
    pt = sum(1 for p in palabras if p in _PALABRAS_PT)
    return (en >= 3 and en > es) or (pt >= 3 and pt > es)


def _detectar_pais_temprana(post: dict) -> str:
    """Detecta país desde datos disponibles SIN IA ni descarga de imagen.
    Solo busca en caption + location_address. pais_cuenta es un fallback
    muy débil que se aplica al final (en procesar_post, después de validate_event_data).
    Retorna país detectado o string vacío."""
    pais = _pais_desde_texto(
        post.get("caption", ""),
        post.get("location_address", ""),
    )
    return pais


def _registrar_descarte(descarte_razon: list | None, razon: str) -> None:
    if descarte_razon is not None:
        descarte_razon.append(razon)


def procesar_post(
    post: dict,
    existing_links: set,
    cuentas_excluidas: set = frozenset(),
    pais_cuenta: str = "",
    today: date | None = None,
    usar_imagen_directo: bool = False,
    geo_cache: dict | None = None,
    descarte_razon: list | None = None,
    saltar_pre_filtros: bool = False,
) -> dict | None:
    today = today or date.today()

    if not saltar_pre_filtros:
        if post.get("username") and post["username"] in cuentas_excluidas:
            _contar_descarte_pre_ia("cuenta_excluida")
            return None

        shortcode = instagram_shortcode(post["link"])
        if shortcode and shortcode in existing_links:
            _contar_descarte_pre_ia("duplicado")
            return None
        if post["link"] in existing_links:
            _contar_descarte_pre_ia("duplicado")
            return None

        if post.get("taken_at_ts"):
            antiguedad = datetime.now(timezone.utc) - datetime.fromtimestamp(post["taken_at_ts"], tz=timezone.utc)
            if antiguedad.days > _MAX_ANTIGUEDAD_POST_DIAS:
                _contar_descarte_pre_ia("post_antiguo")
                return None

        if _parece_extranjero(post.get("caption")):
            _contar_descarte_pre_ia("idioma_extranjero")
            _registrar_descarte(descarte_razon, "idioma_extranjero")
            return None

        pais_detectado = _detectar_pais_temprana(post)
        if pais_detectado and pais_detectado != "Argentina":
            _contar_descarte_pre_ia("pais_no_argentina_temprano")
            _registrar_descarte(descarte_razon, "pais_extranjero")
            return None

    if usar_imagen_directo:
        data = extraer_evento(post, post["image_url"], usar_imagen_directo=True)
    else:
        data = extraer_evento(post, post["image_url"])
    if not data or not data.get("es_evento", True):
        if data is not None and not data.get("es_evento", True):
            _registrar_descarte(descarte_razon, "no_evento")
        return None

    data["link_promocional"] = post["link"]
    data["username"] = post.get("username") or ""
    data["fuente"] = post.get("fuente") or "hikerapi_hashtag"
    data["fecha_descubrimiento"] = datetime.now(timezone.utc).isoformat()
    data["hashtags_post"] = " ".join(sorted(set(re.findall(r"#\w+", post.get("caption") or ""))))
    data["ya_taggeado_hayminga"] = bool(re.search(r"(?i)[#@]hayminga\b", post.get("caption") or ""))
    data["_caption"] = post.get("caption") or ""
    data = validate_event_data(data, today=today)

    if not data.get("pais") and pais_cuenta:
        data["pais"] = pais_cuenta

    # Todos los filtros deterministas corren ANTES de geocodificar y ANTES de
    # subir la imagen a Drive (v2): evita imágenes huérfanas en Drive y ahorra
    # latencia de Apps Script + Nominatim en posts que se descartan.
    fecha_relevante = data.get("fecha_fin_iso") or data.get("fecha_inicio_iso")
    if fecha_relevante and fecha_relevante < today.isoformat():
        _registrar_descarte(descarte_razon, "fecha_pasada")
        return None

    if data.get("pais") and data["pais"] != "Argentina":
        _registrar_descarte(descarte_razon, "pais_extranjero")
        return None

    if data.get("es_virtual") and not data.get("pais"):
        _registrar_descarte(descarte_razon, "virtual_sin_pais")
        return None

    if data.get("idioma") and data["idioma"] != "es":
        _registrar_descarte(descarte_razon, "idioma_extranjero")
        return None

    # Recién acá (post sobrevivió toda validación): subir imagen estable a Drive
    data["imagen_url"] = post["image_url"]
    shortcode_img = post["link"].rstrip("/").rsplit("/", 1)[-1]
    image_filename = shortcode_img + ".jpg"
    image_path = IMAGES_DIR / image_filename
    if image_path.exists():
        image_bytes_subida = image_path.read_bytes()
        drive_url = subir_imagen_a_drive(
            image_bytes_subida, _detectar_media_type(image_bytes_subida), nombre_base=shortcode_img,
        )
        if drive_url:
            data["imagen_url"] = drive_url

    # Ubicación real etiquetada por quien publicó > geocoding de texto (con caché)
    if post.get("lat") and post.get("lng"):
        data["latitud"] = post["lat"]
        data["longitud"] = post["lng"]
        if not data.get("direccion") and post.get("location_address"):
            data["direccion"] = post["location_address"]
    elif data.get("direccion"):
        cache_key = (
            (data.get("direccion") or "").strip().lower(),
            (data.get("provincia") or "").strip().lower(),
        )
        punto = None
        en_cache = False
        if geo_cache is not None:
            with _lock:
                en_cache = cache_key in geo_cache
                if en_cache:
                    punto = geo_cache[cache_key]
        if not en_cache:
            punto = geocodificar_direccion(data.get("direccion"), data.get("provincia"))
            if geo_cache is not None:
                with _lock:
                    geo_cache[cache_key] = punto
        if punto:
            data["latitud"], data["longitud"] = punto

    confianza = str(data.get("confianza") or "baja").lower()
    if data.get("activo") and confianza not in CONFIANZA_PUBLICABLE:
        data["activo"] = False
        data["estado"] = "pendiente_confirmacion"
        razon_pendiente = ["confianza_baja"]
        if not data.get("nombre"):
            razon_pendiente.append("sin_nombre")
        if not (data.get("fecha_inicio_iso") or data.get("es_virtual")):
            razon_pendiente.append("sin_fecha")
        if not data.get("provincia") and not data.get("latitud"):
            razon_pendiente.append("sin_ubicacion")
        razon = ",".join(razon_pendiente) or "otra_razon"
        print(f"[PENDIENTE] {data.get('nombre', 'SIN_NOMBRE')} — {razon} — {post['link']}")
    elif (
        not data.get("activo") and data.get("activo_salvo_pais")
        and confianza in CONFIANZA_PUBLICABLE
    ):
        data["activo"] = True
        data["estado"] = "confirmado"

    return data


def run() -> int:
    _inicio = time.time()
    with _lock:
        _llamadas_hikerapi[0] = 0
        _errores_hikerapi[0] = 0
        _descartes_pre_ia.clear()

    config = json.loads(Path("config.json").read_text())
    hashtags = config.get("hashtags") or []
    if not hashtags:
        print("[hiker_pipeline] Sin hashtags configurados en config.json")
        return 0
    cuentas_excluidas = {c.lstrip("@").lower() for c in config.get("cuentas_excluidas") or []}

    service = get_service()
    existing = service.spreadsheets().values().get(
        spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!K2:K",
    ).execute().get("values", [])
    existing_links = {row[0] for row in existing if row}
    existing_links |= {instagram_shortcode(row[0]) for row in existing if row and instagram_shortcode(row[0])}

    posts_vistos = cargar_posts_vistos(service)
    print(
        f"[hiker_pipeline] {len(existing_links)} link(s) ya en el Sheet, "
        f"{len(posts_vistos)} shortcode(s) en PostsVistos"
    )

    ids_nuevos: dict[str, int] = {}
    pais_nuevos: dict[str, str] = {}
    email_nuevos: dict[str, str] = {}
    validaciones_enviadas = [0]
    avisos_organizador_detalle: list[dict] = []
    try:
        ids_cacheados = cargar_cuentas_ids(service)
        pais_cacheado = cargar_cuentas_pais(service)
        email_cacheado = cargar_cuentas_email(service)
        emails_directorio = cargar_emails_directorio(service)
    except Exception as e:
        print(f"[hiker_pipeline] error leyendo caches de cuentas/Directorio — {e}")
        ids_cacheados, pais_cacheado, email_cacheado, emails_directorio = {}, {}, {}, set()

    # Estado de corrida — mutado EXCLUSIVAMENTE en el hilo principal al reducir
    # los resultados puros de los workers (cero race conditions por construcción).
    fuentes_resultados: dict[tuple[str, str], bool] = {}
    posts_hashtags_totales = 0
    posts_etiquetas_hayminga = 0
    posts_crudos = 0
    posts_unicos: dict[str, dict] = {}
    fuentes_por_shortcode: dict[str, list[tuple[str, str]]] = {}
    pais_por_shortcode: dict[str, str] = {}
    resolver_email_por_shortcode: dict[str, bool] = {}

    def _registrar_post_en_hilo_principal(
        post: dict,
        fuente_key: tuple[str, str] | None,
        pais_cuenta: str,
        resolver_email: bool,
        fuente_label: str = "hikerapi_hashtag",
    ) -> None:
        nonlocal posts_crudos
        sc = instagram_shortcode(post.get("link")) or post.get("link") or ""
        if not sc:
            return
        posts_crudos += 1
        if sc not in posts_unicos:
            post_copia = dict(post)
            post_copia["fuente"] = fuente_label
            posts_unicos[sc] = post_copia
            fuentes_por_shortcode[sc] = []
            pais_por_shortcode[sc] = pais_cuenta
            resolver_email_por_shortcode[sc] = resolver_email
        else:
            if pais_cuenta and not pais_por_shortcode[sc]:
                pais_por_shortcode[sc] = pais_cuenta
            if not resolver_email:
                resolver_email_por_shortcode[sc] = False
        if fuente_key and fuente_key not in fuentes_por_shortcode[sc]:
            fuentes_por_shortcode[sc].append(fuente_key)

    # ------------------------------------------------------------------
    # ETAPA 1 — Descubrimiento paralelo (workers puros, reducción en main)
    # ------------------------------------------------------------------
    # 1a. Etiquetas a @hayminga (/v1/user/tag/medias, 1 llamada/corrida)
    cuenta_etiquetas = (config.get("cuenta_etiquetas") or _CUENTA_ETIQUETAS).lstrip("@").lower()
    if cuenta_etiquetas:
        try:
            etiquetas_uid = ids_cacheados.get(cuenta_etiquetas)
            if etiquetas_uid is None:
                etiquetas_uid = resolver_user_id(cuenta_etiquetas)
                if etiquetas_uid:
                    ids_nuevos[cuenta_etiquetas] = etiquetas_uid
                    ids_cacheados[cuenta_etiquetas] = etiquetas_uid
            tagged_posts = fetch_tagged_posts(cuenta_etiquetas, user_id=etiquetas_uid) if etiquetas_uid else []
            posts_etiquetas_hayminga = len(tagged_posts)
            print(f"[hiker_pipeline] @{cuenta_etiquetas} (etiquetas): {posts_etiquetas_hayminga} post(s)")
            for p in tagged_posts:
                _registrar_post_en_hilo_principal(
                    p, None, "", resolver_email=True, fuente_label="hikerapi_tag",
                )
        except Exception as e:
            print(f"[hiker_pipeline] @{cuenta_etiquetas} (etiquetas): error consultando HikerAPI — {e}")
    def _worker_hashtag(hashtag: str) -> tuple[str, list[dict] | None, str]:
        try:
            return hashtag, fetch_hashtag_posts_g2(hashtag), ""
        except Exception as e:
            return hashtag, None, str(e)

    def _correr_lote_hashtags(lista: list[str]) -> list[str]:
        nonlocal posts_hashtags_totales
        fallidos: list[str] = []
        workers = min(_DISCOVERY_WORKERS, max(1, len(lista)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_worker_hashtag, h) for h in lista]
            for fut in as_completed(futs):
                hashtag, posts, err = fut.result()
                fuentes_resultados[("hashtag", hashtag)] = False
                if err:
                    print(f"[hiker_pipeline] #{hashtag}: error consultando HikerAPI — {err}")
                    fallidos.append(hashtag)
                    continue
                posts = posts or []
                posts_hashtags_totales += len(posts)
                if posts:
                    print(f"[hiker_pipeline] #{hashtag}: {len(posts)} post(s)")
                    for p in posts:
                        _registrar_post_en_hilo_principal(
                            p, ("hashtag", hashtag), "", resolver_email=True,
                        )
        return fallidos

    hashtags_con_error = _correr_lote_hashtags(hashtags)
    hashtags_fallidos_final: set[str] = set()
    if hashtags_con_error:
        print(f"[hiker_pipeline] reintentando {len(hashtags_con_error)} hashtag(s) con error: {', '.join(hashtags_con_error)}")
        for h in _correr_lote_hashtags(hashtags_con_error):
            print(f"[hiker_pipeline] #{h}: falló también en el reintento")
            hashtags_fallidos_final.add(h)

    # Circuit breaker (preserva contrato exacto de origin/main)
    if hashtags and len(hashtags_fallidos_final) >= len(hashtags) / 2:
        print(f"[hiker_pipeline] {len(hashtags_fallidos_final)}/{len(hashtags)} hashtags "
              f"fallaron incluso tras reintentar — probable caída del endpoint, no se "
              f"actualiza FuentesStats para esos hashtags esta corrida")
        for hashtag in hashtags_fallidos_final:
            fuentes_resultados.pop(("hashtag", hashtag), None)

    cuentas_seguidas = [c.lstrip("@").lower() for c in config.get("cuentas_seguidas") or []]
    error_cuentas = ""

    def _worker_cuenta(
        username: str, cached_uid: int | None, cached_pais: str,
    ) -> tuple[str, list[dict] | None, int | None, str, str, str]:
        try:
            user_id = cached_uid
            pais_resuelto = ""
            email_resuelto = ""
            if user_id is None:
                user_id, pais_resuelto, email_resuelto = resolver_user_id_pais_y_email(username)
            posts = fetch_user_posts(username, user_id=user_id)
            return username, posts, user_id, pais_resuelto or cached_pais, email_resuelto, ""
        except Exception as e:
            return username, None, None, cached_pais, "", str(e)

    try:
        if cuentas_seguidas:
            workers = min(_DISCOVERY_WORKERS, max(1, len(cuentas_seguidas)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [
                    pool.submit(
                        _worker_cuenta, u, ids_cacheados.get(u), pais_cacheado.get(u, ""),
                    )
                    for u in cuentas_seguidas
                ]
                for fut in as_completed(futs):
                    username, posts, uid, pais_cta, email_res, err = fut.result()
                    fuentes_resultados[("cuenta", username)] = False
                    if err:
                        print(f"[hiker_pipeline] @{username}: error consultando HikerAPI — {err}")
                        continue
                    if uid and username not in ids_cacheados:
                        ids_nuevos[username] = uid
                        ids_cacheados[username] = uid
                    if pais_cta and username not in pais_cacheado:
                        pais_nuevos[username] = pais_cta
                        pais_cacheado[username] = pais_cta
                    if email_res:
                        email_nuevos[username] = email_res
                        email_cacheado[username] = email_res
                    posts = posts or []
                    print(f"[hiker_pipeline] @{username}: {len(posts)} post(s)")

                    ultimo_post_ts = max((p["taken_at_ts"] for p in posts if p.get("taken_at_ts")), default=None)
                    if ultimo_post_ts:
                        antiguedad = datetime.now(timezone.utc) - datetime.fromtimestamp(ultimo_post_ts, tz=timezone.utc)
                        if antiguedad.days > _MAX_INACTIVIDAD_CUENTA_DIAS:
                            print(f"[hiker_pipeline] @{username}: sin posts hace {antiguedad.days} días, "
                                  f"revisar si sigue activa")
                    elif posts == []:
                        print(f"[hiker_pipeline] @{username}: 0 posts encontrados, revisar si la cuenta existe/es pública")

                    for p in posts:
                        _registrar_post_en_hilo_principal(
                            p, ("cuenta", username), pais_cta, resolver_email=False,
                        )
    except Exception as e:
        print(f"[hiker_pipeline] error en la sección de cuentas seguidas — {e}")
        error_cuentas = str(e)

    # ------------------------------------------------------------------
    # ETAPA 2 — Dedup global + PostsVistos + Filtros gratis pre-IA
    # ------------------------------------------------------------------
    nuevos_vistos: dict[str, str] = {}
    candidatos_pre_ia: list[dict] = []
    ahora_utc = datetime.now(timezone.utc)

    for sc, post in posts_unicos.items():
        if post.get("username") and post["username"] in cuentas_excluidas:
            _contar_descarte_pre_ia("cuenta_excluida")
            continue
        if sc in existing_links or post["link"] in existing_links:
            _contar_descarte_pre_ia("duplicado")
            continue
        if sc in posts_vistos:
            _contar_descarte_pre_ia("ya_visto")
            continue
        if post.get("taken_at_ts"):
            antiguedad = ahora_utc - datetime.fromtimestamp(post["taken_at_ts"], tz=timezone.utc)
            if antiguedad.days > _MAX_ANTIGUEDAD_POST_DIAS:
                _contar_descarte_pre_ia("post_antiguo")
                continue
        if _parece_extranjero(post.get("caption")):
            _contar_descarte_pre_ia("idioma_extranjero")
            nuevos_vistos[sc] = "idioma_extranjero"
            continue
        pais_detectado = _detectar_pais_temprana(post)
        if pais_detectado and pais_detectado != "Argentina":
            _contar_descarte_pre_ia("pais_no_argentina_temprano")
            nuevos_vistos[sc] = "pais_extranjero"
            continue
        candidatos_pre_ia.append(post)

    print(
        f"[hiker_pipeline] Embudo: {posts_crudos} crudo(s) → "
        f"{len(posts_unicos)} único(s) → {len(candidatos_pre_ia)} nuevo(s) para IA"
    )

    # ------------------------------------------------------------------
    # ETAPA 3a — Triage por texto en BATCH (fail-open, 15 captions / call)
    # ------------------------------------------------------------------
    posts_sobrevivientes, descartados_triage = triar_captions_en_lote(
        candidatos_pre_ia, batch_size=_TRIAGE_BATCH_SIZE,
    )
    for sc in descartados_triage:
        nuevos_vistos[sc] = "no_evento"
    if descartados_triage:
        print(
            f"[hiker_pipeline] Triage batch descartó {len(descartados_triage)} no-evento(s) "
            f"→ quedan {len(posts_sobrevivientes)} para extracción Vision"
        )

    # ------------------------------------------------------------------
    # ETAPA 3b + 4 — Extracción Vision paralela + Validación + Drive + Sheet
    # ------------------------------------------------------------------
    eventos_totales_insertados = 0
    eventos_pendientes_insertados = 0
    geo_cache: dict[tuple[str, str], tuple[float, float] | None] = {}
    buffer_eventos: list[dict] = []

    def _flush_buffer(forzar: bool = False) -> None:
        nonlocal eventos_totales_insertados, eventos_pendientes_insertados
        if not buffer_eventos:
            return
        if not forzar and len(buffer_eventos) < _CHUNK_ESCRITURA_EVENTOS:
            return
        lote = list(buffer_eventos)
        buffer_eventos.clear()
        try:
            n = append_events(lote)
            eventos_totales_insertados += n
            eventos_pendientes_insertados += sum(
                1 for e in lote if e.get("estado") == "pendiente_confirmacion"
            )
        except Exception as e:
            print(f"[hiker_pipeline] error guardando lote en el Sheet — {e}")

    # Snapshot inmutable de existing_links para los workers (nunca se muta desde workers)
    existing_links_ro = frozenset(existing_links)

    def _worker_procesar(post: dict, pais_cta: str) -> tuple[str, dict | None, list[str]]:
        sc = instagram_shortcode(post["link"]) or post["link"]
        razones: list[str] = []
        evento = procesar_post(
            post,
            existing_links_ro,
            cuentas_excluidas,
            pais_cuenta=pais_cta,
            usar_imagen_directo=True,
            geo_cache=geo_cache,
            descarte_razon=razones,
            saltar_pre_filtros=True,
        )
        return sc, evento, razones

    if posts_sobrevivientes:
        workers = min(_EXTRACTION_WORKERS, max(1, len(posts_sobrevivientes)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [
                pool.submit(
                    _worker_procesar, p, pais_por_shortcode.get(instagram_shortcode(p["link"]) or p["link"], ""),
                )
                for p in posts_sobrevivientes
            ]
            for fut in as_completed(futs):
                try:
                    sc, evento, razones = fut.result()
                except Exception as e:
                    print(f"[hiker_pipeline] error procesando candidato — {e}")
                    continue
                if evento:
                    _intentar_publicar_con_email(
                        evento, email_cacheado, emails_directorio,
                        ids_nuevos, pais_nuevos, email_nuevos,
                        validaciones_enviadas, avisos_organizador_detalle,
                        resolver_si_falta=resolver_email_por_shortcode.get(sc, True),
                    )
                    existing_links.add(evento["link_promocional"])
                    existing_links.add(sc)
                    for fuente_key in fuentes_por_shortcode.get(sc, []):
                        fuentes_resultados[fuente_key] = True
                    buffer_eventos.append(evento)
                    _flush_buffer(forzar=False)
                elif razones:
                    nuevos_vistos[sc] = razones[0]

    _flush_buffer(forzar=True)

    # ------------------------------------------------------------------
    # ETAPA 5 — Persistencia de estado + resumen
    # ------------------------------------------------------------------
    inserted = eventos_totales_insertados
    duracion = round(time.time() - _inicio, 1)
    print(f"[hiker_pipeline] {inserted} evento(s) nuevo(s) escrito(s) en total en {duracion}s")
    print(f"[hiker_pipeline] {_llamadas_hikerapi[0]} llamada(s) a HikerAPI en esta corrida")
    total_descartes_pre_ia = sum(_descartes_pre_ia.values())
    desglose = ", ".join(f"{razon}: {n}" for razon, n in sorted(_descartes_pre_ia.items(), key=lambda kv: -kv[1]))
    print(f"[hiker_pipeline] {total_descartes_pre_ia} post(s) descartado(s) antes de la IA — {desglose or 'ninguno'}")
    print(f"[hiker_pipeline] hashtags (/g2/hashtag/medias): {posts_hashtags_totales} post(s)")

    try:
        Path("run_summary.json").write_text(json.dumps({
            "eventos_insertados": inserted,
            "eventos_pendientes_insertados": eventos_pendientes_insertados,
            "error_cuentas_seguidas": error_cuentas,
            "posts_hashtags_totales": posts_hashtags_totales,
            "posts_etiquetas_hayminga": posts_etiquetas_hayminga,
            "hashtags_totales": len(hashtags),
            "hashtags_fallidos": len(hashtags_fallidos_final),
            "posts_crudos": posts_crudos,
            "posts_unicos": len(posts_unicos),
            "posts_nuevos_ia": len(candidatos_pre_ia),
            "descartados_triage_batch": len(descartados_triage),
            "nuevos_posts_vistos": len(nuevos_vistos),
            "llamadas_hikerapi": _llamadas_hikerapi[0],
            "errores_hikerapi": _errores_hikerapi[0],
            "descartes_pre_ia": dict(_descartes_pre_ia),
            "validaciones_organizador_enviadas": validaciones_enviadas[0],
            "avisos_organizador_detalle": avisos_organizador_detalle,
            "duracion_segundos": duracion,
        }))
    except Exception as e:
        print(f"[hiker_pipeline] error escribiendo run_summary.json — {e}")

    try:
        guardados_vistos = guardar_posts_vistos(service, nuevos_vistos)
        if guardados_vistos:
            print(f"[hiker_pipeline] {guardados_vistos} shortcode(s) guardados en PostsVistos")
    except Exception as e:
        print(f"[hiker_pipeline] error guardando PostsVistos — {e}")

    try:
        actualizar_fuentes_stats(service, fuentes_resultados)
    except Exception as e:
        print(f"[hiker_pipeline] error actualizando FuentesStats — {e}")

    try:
        guardar_cuentas_ids(service, ids_nuevos, pais_nuevos, email_nuevos)
    except Exception as e:
        print(f"[hiker_pipeline] error guardando CuentasIds — {e}")

    return inserted


if __name__ == "__main__":
    run()

    # Borradores de perfil del Directorio (ver ROADMAP.md, 11/2026): acá y
    # no en email_intake.py (que corre cada 3h) — a diferencia de la cola
    # de Instagram, no hay apuro de horas en invitar a alguien al
    # Directorio, y correrlo una sola vez por día después del import
    # mantiene el tope real en _MAX_POR_CORRIDA_AUTOMATICA (5) por día, no
    # multiplicado por ~8 corridas. En try propio: un fallo acá no debe
    # marcar roto el import, que es lo importante de este job.
    try:
        from src.armar_perfiles_organizadores import correr_automatico
        correr_automatico()
    except Exception as e:
        print(f"[hiker_pipeline] error armando perfiles del Directorio — {e}")
