"""
sheets.py
Escribe los eventos en Google Sheets con el schema exacto de hayminga.org.
Columnas: Activo, Nombre, Dirección, Periodo, Fecha_Inicio, Fecha_Fin,
          Es_Virtual, Provincia, Descripción, Organizador, Link_Promocion,
          Tipo_Evento, img, procesado, Id, Contacto, Estado, Pais,
          Confianza, Fuente, Fecha_Descubrimiento
"""

import os
import json
import time
import uuid
import re
import unicodedata
from datetime import date, datetime
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

SCOPES          = ["https://www.googleapis.com/auth/spreadsheets"]
SPREADSHEET_ID  = os.environ["GOOGLE_SPREADSHEET_ID"]
SHEET_NAME      = "Eventos"

# Estadísticas de fuentes de descubrimiento (hashtags/cuentas de
# hiker_pipeline.py) — las lee y actualiza el curador semanal
# (curar_fuentes.py) para dar de baja solas las que dejaron de servir.
FUENTES_STATS_SHEET_NAME = "FuentesStats"
FUENTES_STATS_HEADERS = ["Tipo", "Nombre", "IntentosSinHit", "UltimoHit"]

# Qué cuentas ya se consultaron por "sugeridas" (v2/user/suggested/profiles)
# — evita repetir la misma consulta en cada corrida del curador.
CUENTAS_CONSULTADAS_SHEET_NAME = "CuentasConsultadas"
CUENTAS_CONSULTADAS_HEADERS = ["Username", "FechaConsulta"]

# Cache de user_id de Instagram por username — evita gastar una llamada
# extra a /v1/user/by/username en cada corrida para cuentas que ya
# resolvimos antes (HikerAPI es pago por request). PaisTelefono se agregó
# después (16/08/2026): la misma respuesta que resuelve el user_id trae
# public_phone_country_code — señal de país gratis (no agrega llamadas),
# cacheada acá para no perderla en corridas donde la cuenta ya está en
# caché y no se vuelve a resolver.
CUENTAS_IDS_SHEET_NAME = "CuentasIds"
CUENTAS_IDS_HEADERS = ["Username", "UserId", "PaisTelefono", "EmailPublico"]

# Hoja del Directorio, escrita solo por Code.gs (ver CLAUDE.md) — acá se
# lee de solo lectura, columna Email (F), para no invitar de nuevo a
# alguien que ya se dio de alta cuando se le avisa que su evento se
# publicó (avisar_evento_publicado en hiker_pipeline.py, ver ROADMAP.md
# 14/09).
DIRECTORIO_SHEET_NAME = "Directorio"
DIRECTORIO_EMAIL_RANGE = "F2:F"

# Caché persistente de shortcodes de Instagram ya analizados y descartados
# (no_evento, fecha_pasada, pais_extranjero, idioma_extranjero, virtual_sin_pais).
# Sin esto, cada corrida diaria vuelve a mandar a Gemini los mismos ~300-800
# posts que no terminaron en Eventos durante 180 días — sobre todo en
# cuentas_seguidas y en /g2/hashtag/medias (ordenado por relevancia).
POSTS_VISTOS_SHEET_NAME = "PostsVistos"
POSTS_VISTOS_HEADERS = ["Shortcode", "FechaVisto", "Razon"]
POSTS_VISTOS_TTL_DIAS = 180

# Nuevas columnas (Id, Contacto, Estado) van al final a propósito: así las
# columnas existentes no cambian de letra ni rompen consumidores que todavía
# esperan esas posiciones.
COLUMNS = [
    "Activo", "Nombre", "Dirección", "Periodo", "Fecha_Inicio", "Fecha_Fin",
    "Es_Virtual", "Provincia", "Descripción", "Organizador",
    "Link_Promocion", "Tipo_Evento", "img", "procesado",
    "Id", "Contacto", "Estado", "Pais",
    "Confianza", "Fuente", "Fecha_Descubrimiento",
    "Latitud", "Longitud", "Hashtags_Post",
    # Username de la cuenta de Instagram que originó el post. Ya venía en la
    # respuesta de HikerAPI y se usaba solo en memoria para el filtro de
    # cuentas_excluidas; guardarlo no cuesta ninguna llamada extra. Sirve
    # para contactar al organizador (invitarlo al Directorio, pedirle que
    # cargue sus eventos) y es la señal que le faltaba a find_probable_duplicate
    # para detectar reposts del mismo evento por la misma cuenta.
    "Username",
    # Mecanismo de reporte público (01/11, ver ROADMAP.md): "publicar y que
    # reporten" en vez de revisión previa. Las escribe solo Code.gs
    # (reportar_evento, sin secreto) — Python nunca las lee ni las escribe,
    # solo necesita que ensure_header() las conozca para no marcar AVISO de
    # header desincronizado cuando ya existen en la hoja real.
    "Reportes_Cantidad", "Reportes_Tokens", "Reportes_Motivos",
]


def parse_fecha_flexible(valor: str | None) -> date | None:
    """Parsea una fecha en DD/MM/YYYY o YYYY-MM-DD; None si no matchea
    ninguno de los dos formatos. Formatos usados en distintos puntos del
    pipeline (extracción de IA, filas del Sheet)."""
    if not valor:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(valor.strip(), fmt).date()
        except ValueError:
            continue
    return None


def generate_id() -> str:
    return uuid.uuid4().hex[:10]


def get_service():
    creds_json = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]
    creds_dict = json.loads(creds_json)
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    return build("sheets", "v4", credentials=creds)


def _con_reintentos(fn, intentos: int = 3, espera: float = 2.0):
    """Reintenta una llamada a la API de Sheets ante fallos transitorios de
    red — confirmado en producción: un SSLEOFError intermitente pegaba
    justo al arrancar la sección de cuentas seguidas, tirando esa parte
    del run a la basura (2 de las últimas 3 corridas)."""
    ultimo_error = None
    for intento in range(intentos):
        try:
            return fn()
        except Exception as e:
            ultimo_error = e
            if intento < intentos - 1:
                time.sleep(espera)
    raise ultimo_error


def ensure_header(service):
    result = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!1:1")
        .execute()
    )
    current = result.get("values", [[]])
    current = current[0] if current else []

    if not current:
        service.spreadsheets().values().update(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{SHEET_NAME}!A1",
            valueInputOption="RAW",
            body={"values": [COLUMNS]},
        ).execute()
        print("[sheets] Header creado")
    elif current != COLUMNS[: len(current)]:
        # el header existente no coincide con el prefijo esperado — no lo
        # tocamos para no romper una hoja con columnas reordenadas a mano
        print(f"[sheets] AVISO: header de la hoja no coincide con COLUMNS: {current}")
    elif len(current) < len(COLUMNS):
        # header viejo (de antes de agregar columnas nuevas al final):
        # completar las que faltan sin tocar las existentes
        faltantes = COLUMNS[len(current):]
        service.spreadsheets().values().update(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{SHEET_NAME}!{_col_letter(len(current) + 1)}1",
            valueInputOption="RAW",
            body={"values": [faltantes]},
        ).execute()
        print(f"[sheets] Header actualizado, columnas agregadas: {faltantes}")


def _sheet_existe(service, sheet_name: str) -> bool:
    meta = _con_reintentos(lambda: service.spreadsheets().get(spreadsheetId=SPREADSHEET_ID).execute())
    return any(s["properties"]["title"] == sheet_name for s in meta["sheets"])


def get_or_create_sheet_with_headers(service, sheet_name: str, headers: list[str]):
    if not _sheet_existe(service, sheet_name):
        service.spreadsheets().batchUpdate(
            spreadsheetId=SPREADSHEET_ID,
            body={"requests": [{"addSheet": {"properties": {"title": sheet_name}}}]},
        ).execute()
        service.spreadsheets().values().update(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{sheet_name}!A1",
            valueInputOption="RAW",
            body={"values": [headers]},
        ).execute()
        print(f"[sheets] Hoja '{sheet_name}' creada")


def cargar_fuentes_stats(service) -> dict[tuple, dict]:
    """Devuelve {(tipo, nombre): {"fila": N, "intentos_sin_hit": int}}."""
    get_or_create_sheet_with_headers(service, FUENTES_STATS_SHEET_NAME, FUENTES_STATS_HEADERS)
    result = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{FUENTES_STATS_SHEET_NAME}!A2:D")
        .execute()
    )
    stats = {}
    for i, row in enumerate(result.get("values", []), start=2):
        row = (row + [""] * 4)[:4]
        tipo, nombre = row[0], row[1]
        try:
            intentos = int(row[2] or 0)
        except ValueError:
            intentos = 0
        stats[(tipo, nombre)] = {"fila": i, "intentos_sin_hit": intentos}
    return stats


def actualizar_fuentes_stats(service, resultados: dict[tuple, bool]):
    """resultados: {(tipo, nombre): hubo_hit_en_esta_corrida}. Suma 1 al
    contador si no hubo hit, lo resetea a 0 si sí hubo — así 50 intentos
    seguidos sin producir nada es la señal de "esta fuente ya no sirve"."""
    if not resultados:
        return
    stats = cargar_fuentes_stats(service)
    hoy = date.today().isoformat()
    updates = []
    nuevas = []
    for (tipo, nombre), hubo_hit in resultados.items():
        actual = stats.get((tipo, nombre))
        if actual is None:
            nuevas.append([tipo, nombre, "0" if hubo_hit else "1", hoy if hubo_hit else ""])
            continue
        nuevo_valor = 0 if hubo_hit else actual["intentos_sin_hit"] + 1
        if hubo_hit:
            updates.append({
                "range": f"{FUENTES_STATS_SHEET_NAME}!C{actual['fila']}:D{actual['fila']}",
                "values": [[str(nuevo_valor), hoy]],
            })
        else:
            # no tocar UltimoHit (columna D) si no hubo hit — se mantiene el histórico
            updates.append({
                "range": f"{FUENTES_STATS_SHEET_NAME}!C{actual['fila']}",
                "values": [[str(nuevo_valor)]],
            })

    if updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=SPREADSHEET_ID,
            body={"valueInputOption": "RAW", "data": updates},
        ).execute()

    if nuevas:
        service.spreadsheets().values().append(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{FUENTES_STATS_SHEET_NAME}!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": nuevas},
        ).execute()


def cargar_cuentas_consultadas(service) -> dict[str, str]:
    """Devuelve {username: fecha_ultima_consulta_iso}."""
    get_or_create_sheet_with_headers(service, CUENTAS_CONSULTADAS_SHEET_NAME, CUENTAS_CONSULTADAS_HEADERS)
    result = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{CUENTAS_CONSULTADAS_SHEET_NAME}!A2:B")
        .execute()
    )
    return {row[0]: row[1] for row in result.get("values", []) if row}


def marcar_cuentas_consultadas(service, usernames: list[str]):
    if not usernames:
        return
    hoy = date.today().isoformat()
    existentes = cargar_cuentas_consultadas(service)
    nuevas = [u for u in usernames if u not in existentes]
    repetidas = [u for u in usernames if u in existentes]

    if nuevas:
        service.spreadsheets().values().append(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{CUENTAS_CONSULTADAS_SHEET_NAME}!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": [[u, hoy] for u in nuevas]},
        ).execute()

    if repetidas:
        result = (
            service.spreadsheets().values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"{CUENTAS_CONSULTADAS_SHEET_NAME}!A2:B")
            .execute()
        )
        filas = {row[0]: i for i, row in enumerate(result.get("values", []), start=2) if row}
        updates = [
            {"range": f"{CUENTAS_CONSULTADAS_SHEET_NAME}!B{filas[u]}", "values": [[hoy]]}
            for u in repetidas if u in filas
        ]
        if updates:
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=SPREADSHEET_ID,
                body={"valueInputOption": "RAW", "data": updates},
            ).execute()


def cargar_cuentas_ids(service) -> dict[str, int]:
    get_or_create_sheet_with_headers(service, CUENTAS_IDS_SHEET_NAME, CUENTAS_IDS_HEADERS)
    result = _con_reintentos(lambda: (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{CUENTAS_IDS_SHEET_NAME}!A2:B")
        .execute()
    ))
    out = {}
    for row in result.get("values", []):
        if len(row) >= 2 and row[1]:
            try:
                out[row[0]] = int(row[1])
            except ValueError:
                continue
    return out


def cargar_cuentas_pais(service) -> dict[str, str]:
    """País detectado por `public_phone_country_code` del perfil, cacheado
    junto al user_id para no perderlo en corridas donde la cuenta ya está
    resuelta y no se vuelve a consultar. Cobertura parcial (no todas las
    cuentas tienen el teléfono público cargado) — solo trae las que sí."""
    get_or_create_sheet_with_headers(service, CUENTAS_IDS_SHEET_NAME, CUENTAS_IDS_HEADERS)
    result = _con_reintentos(lambda: (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{CUENTAS_IDS_SHEET_NAME}!A2:C")
        .execute()
    ))
    out = {}
    for row in result.get("values", []):
        row = (row + [""] * 3)[:3]
        if row[0] and row[2]:
            out[row[0]] = row[2]
    return out


def cargar_cuentas_email(service) -> dict[str, str]:
    """Email público (`public_email`) del perfil de Instagram, cacheado
    junto al user_id — mismo criterio que cargar_cuentas_pais: cobertura
    parcial (no toda cuenta lo tiene cargado en Instagram), solo trae las
    que sí. Usado para pedirle validación del evento al organizador por
    mail en vez de esperar revisión manual (ver ROADMAP.md, 09/2026)."""
    get_or_create_sheet_with_headers(service, CUENTAS_IDS_SHEET_NAME, CUENTAS_IDS_HEADERS)
    result = _con_reintentos(lambda: (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{CUENTAS_IDS_SHEET_NAME}!A2:D")
        .execute()
    ))
    out = {}
    for row in result.get("values", []):
        row = (row + [""] * 4)[:4]
        if row[0] and row[3]:
            out[row[0]] = row[3]
    return out


def cargar_emails_directorio(service) -> set[str]:
    """Emails ya inscriptos en el Directorio (hoja de solo lectura acá,
    escrita por Code.gs — ver CLAUDE.md). Se usa para no invitar de nuevo a
    alguien que ya se dio de alta cuando se le avisa que su evento se
    publicó (ver ROADMAP.md, 14/09). Si la hoja todavía no existe o falla
    la lectura, no bloquea el resto de la corrida: se asume que no hay
    nadie inscripto."""
    try:
        result = _con_reintentos(lambda: (
            service.spreadsheets().values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"{DIRECTORIO_SHEET_NAME}!{DIRECTORIO_EMAIL_RANGE}")
            .execute()
        ))
    except Exception:
        return set()
    return {row[0].strip().lower() for row in result.get("values", []) if row and row[0].strip()}


def cargar_posts_vistos(
    service, ttl_dias: int = POSTS_VISTOS_TTL_DIAS, today: date | None = None,
) -> set[str]:
    """Shortcodes ya evaluados en corridas previas (no-eventos y descartes).
    Ignora entradas vencidas (> ttl_dias) para que el conjunto activo se
    mantenga acotado. Si la lectura falla, devuelve set() para no frenar la
    corrida."""
    hoy = today or date.today()
    try:
        get_or_create_sheet_with_headers(service, POSTS_VISTOS_SHEET_NAME, POSTS_VISTOS_HEADERS)
        result = _con_reintentos(lambda: (
            service.spreadsheets().values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"{POSTS_VISTOS_SHEET_NAME}!A2:B")
            .execute()
        ))
    except Exception:
        return set()
    vistos: set[str] = set()
    for row in result.get("values", []):
        if not row or not row[0].strip():
            continue
        shortcode = row[0].strip()
        fecha_str = row[1].strip() if len(row) > 1 else ""
        fecha_visto = parse_fecha_flexible(fecha_str) if fecha_str else None
        if fecha_visto and (hoy - fecha_visto).days > ttl_dias:
            continue
        vistos.add(shortcode)
    return vistos


def guardar_posts_vistos(
    service,
    nuevos: dict[str, str],
    ttl_dias: int = POSTS_VISTOS_TTL_DIAS,
    today: date | None = None,
) -> int:
    """Persiste nuevos shortcodes vistos (shortcode -> razon) en `PostsVistos`.
    Si hay filas vencidas (> ttl_dias), purga y reescribe la hoja completa;
    si no, hace un único append rápido con los shortcodes aún no registrados.
    Devuelve la cantidad de shortcodes nuevos agregados."""
    if not nuevos:
        return 0
    hoy = today or date.today()
    hoy_iso = hoy.isoformat()
    get_or_create_sheet_with_headers(service, POSTS_VISTOS_SHEET_NAME, POSTS_VISTOS_HEADERS)
    result = _con_reintentos(lambda: (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{POSTS_VISTOS_SHEET_NAME}!A2:C")
        .execute()
    ))
    filas_existentes = result.get("values", [])
    vigentes = []
    ya_presentes: set[str] = set()
    hubo_vencidas = False
    for row in filas_existentes:
        if not row or not row[0].strip():
            continue
        sc = row[0].strip()
        fecha_str = row[1].strip() if len(row) > 1 else ""
        razon = row[2].strip() if len(row) > 2 else ""
        fecha_visto = parse_fecha_flexible(fecha_str) if fecha_str else None
        if fecha_visto and (hoy - fecha_visto).days > ttl_dias:
            hubo_vencidas = True
            continue
        if sc not in ya_presentes:
            vigentes.append([sc, fecha_str or hoy_iso, razon])
            ya_presentes.add(sc)

    filas_nuevas = [
        [sc, hoy_iso, razon]
        for sc, razon in nuevos.items()
        if sc and sc not in ya_presentes
    ]
    if not filas_nuevas and not hubo_vencidas:
        return 0

    if hubo_vencidas:
        todas = [POSTS_VISTOS_HEADERS] + vigentes + filas_nuevas
        _con_reintentos(lambda: (
            service.spreadsheets().values()
            .clear(spreadsheetId=SPREADSHEET_ID, range=f"{POSTS_VISTOS_SHEET_NAME}!A:C")
            .execute()
        ))
        _con_reintentos(lambda: (
            service.spreadsheets().values()
            .update(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{POSTS_VISTOS_SHEET_NAME}!A1",
                valueInputOption="RAW",
                body={"values": todas},
            ).execute()
        ))
    elif filas_nuevas:
        _con_reintentos(lambda: (
            service.spreadsheets().values()
            .append(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{POSTS_VISTOS_SHEET_NAME}!A1",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": filas_nuevas},
            ).execute()
        ))
    return len(filas_nuevas)


def guardar_cuentas_ids(
    service,
    nuevos: dict[str, int],
    pais_por_cuenta: dict[str, str] | None = None,
    email_por_cuenta: dict[str, str] | None = None,
):
    if not nuevos:
        return
    pais_por_cuenta = pais_por_cuenta or {}
    email_por_cuenta = email_por_cuenta or {}
    service.spreadsheets().values().append(
        spreadsheetId=SPREADSHEET_ID,
        range=f"{CUENTAS_IDS_SHEET_NAME}!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [
            [u, str(pk), pais_por_cuenta.get(u, ""), email_por_cuenta.get(u, "")]
            for u, pk in nuevos.items()
        ]},
    ).execute()


def actualizar_cuentas_ids(
    service,
    pais_por_cuenta: dict[str, str] | None = None,
    email_por_cuenta: dict[str, str] | None = None,
):
    """A diferencia de guardar_cuentas_ids (que solo agrega filas nuevas),
    esto actualiza País/Email en filas YA existentes — hace falta porque
    resolver_user_id_pais_y_email() solo corre para cuentas sin user_id
    cacheado, así que una cuenta resuelta antes de que estos campos
    existieran nunca los completa sola. Ver backfill_cuentas_email.py
    (ROADMAP.md, 14/09)."""
    pais_por_cuenta = pais_por_cuenta or {}
    email_por_cuenta = email_por_cuenta or {}
    usernames = set(pais_por_cuenta) | set(email_por_cuenta)
    if not usernames:
        return
    result = _con_reintentos(lambda: (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{CUENTAS_IDS_SHEET_NAME}!A2:A")
        .execute()
    ))
    filas = {row[0]: i for i, row in enumerate(result.get("values", []), start=2) if row}
    updates = []
    for u in usernames:
        fila = filas.get(u)
        if not fila:
            continue
        if u in pais_por_cuenta:
            updates.append({"range": f"{CUENTAS_IDS_SHEET_NAME}!C{fila}", "values": [[pais_por_cuenta[u]]]})
        if u in email_por_cuenta:
            updates.append({"range": f"{CUENTAS_IDS_SHEET_NAME}!D{fila}", "values": [[email_por_cuenta[u]]]})
    if updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=SPREADSHEET_ID,
            body={"valueInputOption": "RAW", "data": updates},
        ).execute()


def _col_letter(n: int) -> str:
    """1 -> A, 27 -> AA, etc."""
    letters = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _normalize_key_part(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").strip().lower())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def event_dedupe_key(event: dict) -> str:
    nombre = _normalize_key_part(event.get("nombre"))
    fecha = _normalize_key_part(event.get("fecha_inicio_iso") or event.get("fecha_inicio"))
    provincia = _normalize_key_part(event.get("provincia"))
    return "|".join((nombre, fecha, provincia))


_IG_SHORTCODE_RE = re.compile(r"instagram\.com/(?:p|reel|reels)/([A-Za-z0-9_-]+)")


def instagram_shortcode(link: str) -> str:
    """El mismo posteo de Instagram se puede linkear como /p/, /reel/ o
    /reels/ según quién lo comparta — comparar solo el código evita
    duplicados como el mismo evento cargado a mano y descubierto por el
    pipeline con URLs distintas mismo posteo."""
    match = _IG_SHORTCODE_RE.search(link or "")
    return match.group(1) if match else ""


def load_processed_events(service) -> list[dict]:
    """Trae nombre/fecha/provincia, link e Id de cada fila existente —
    se usa para detectar tanto duplicados exactos (mismo posteo) como
    ambiguos (misma clave nombre+fecha+provincia, contenido distinto)."""
    try:
        result = (
            service.spreadsheets().values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!A2:Y")
            .execute()
        )
        values = result.get("values", [])
        out = []
        for row in values:
            row = (row + [""] * len(COLUMNS))[:len(COLUMNS)]
            out.append({
                "key": event_dedupe_key({
                    "nombre": row[1], "fecha_inicio_iso": row[4], "provincia": row[7],
                }),
                "shortcode": instagram_shortcode(row[10]),
                "id": row[14],
                "nombre": row[1],
                "provincia": row[7],
                "fecha_inicio_iso": row[4],
                "username": (row[24] or "").strip().lower(),
            })
        return out
    except Exception:
        return []


# Palabras genéricas del rubro que no sirven como evidencia de que dos
# eventos son "el mismo" (duplicado de _source_tokens/SOURCE_STOPWORDS en
# processor.py — no se importa de ahí para no crear un import circular,
# processor.py ya importa de acá). "Taller de Bioconstrucción Natural" y
# "Taller de Bioconstrucción con Adobe" comparten 2 de estas palabras sin
# ser el mismo evento — con esta lista afuera, no alcanzan el piso mínimo.
_STOPWORDS_NOMBRE = {
    "taller", "curso", "evento", "encuentro", "jornada", "minga",
    "bioconstruccion", "construccion", "natural", "naturales",
    "arquitectura", "bioarquitectura", "argentina", "presencial",
    "virtual", "para", "sobre", "desde", "hasta", "como", "esta",
    "este", "estos", "estas", "con", "del", "los", "las", "una",
}

_VENTANA_DIAS_REPOST = 10  # ± días para considerar "misma fecha" entre dos posteos
_MIN_TOKENS_COMPARTIDOS = 2
_RATIO_MINIMO_NOMBRE = 0.6

# Umbral para descartar el repost nuevo directo en vez de solo flaguearlo y
# publicarlo/mandarlo a revisión (01/11/2026, ver ROADMAP.md: el caso real
# que motivó esto fueron 3 filas separadas del mismo evento — "publicar y
# que reporten" los publicaba todas a la vez). Deliberadamente más alto que
# _RATIO_MINIMO_NOMBRE: acá el costo de un falso positivo es más alto
# (se pierde un evento real sin que quede en revisión), así que hace falta
# más certeza que para simplemente flaguear.
_RATIO_CERTEZA_DESCARTE = 0.92

# Para la señal por cuenta de origen se exige un parecido de nombre MÁS alto
# que para la señal por provincia+fecha, porque se sueltan dos restricciones
# a la vez. Con el umbral flojo, una cuenta que dicta "Taller de
# Bioconstrucción" todos los meses se marcaría a sí misma en cada corrida.
_RATIO_MINIMO_NOMBRE_MISMA_CUENTA = 0.99

# Palabras que marcan que dos nombres parecidos son ediciones/partes
# distintas y no el mismo evento: "Taller de Wood Frame" y "Taller de Wood
# Frame Módulo II" comparten todos los tokens del más corto (ratio 1.0) y
# sin embargo son dos cosas. Caso real detectado corriendo la detección en
# seco sobre los eventos ya cargados.
_MARCAS_DE_EDICION = {
    "modulo", "modulos", "parte", "etapa", "edicion", "nivel", "avanzado",
    "inicial", "segunda", "tercera", "cuarta", "primera", "continuacion",
}


def _son_ediciones_distintas(tokens_a: set[str], tokens_b: set[str]) -> bool:
    """True si lo que distingue a un nombre del otro es una marca de edición."""
    return bool((tokens_a ^ tokens_b) & _MARCAS_DE_EDICION)


def _tokens_nombre(value: str | None) -> set[str]:
    texto = _normalize_key_part(value)
    return {t for t in texto.split() if len(t) >= 4 and t not in _STOPWORDS_NOMBRE}


def _fechas_cercanas(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    try:
        fecha_a = date.fromisoformat(str(a)[:10])
        fecha_b = date.fromisoformat(str(b)[:10])
    except ValueError:
        return False
    return abs((fecha_a - fecha_b).days) <= _VENTANA_DIAS_REPOST


def find_probable_duplicate(event: dict, existentes: list[dict]) -> tuple[dict, bool] | None:
    """El mismo evento real, promocionado en dos posteos de Instagram
    distintos con texto/fecha ligeramente distinto (mismo patrón que el
    caso DeBarro de la Etapa 9.5, que sí se resolvió porque era literalmente
    el mismo posteo con otro nombre — esto es el gap #2 que quedó abierto:
    dos posteos DISTINTOS del mismo evento real). `event_dedupe_key` exige
    coincidencia exacta de nombre normalizado y no lo agarra si el texto
    varía.

    Dos señales:

    1. Nombre parecido + misma provincia + fecha cercana. No depende del
       username, así que sigue cubriendo los eventos que entran por mail o
       formulario (ahí no hay cuenta de origen).
    2. Misma cuenta de Instagram + nombre prácticamente idéntico, sin
       importar fecha ni provincia. Es el caso que la señal 1 no ve: el
       mismo organizador promocionando lo mismo con la fecha extraída
       distinta. Acá el umbral de nombre es más exigente a propósito (ver
       _RATIO_MINIMO_NOMBRE_MISMA_CUENTA): al soltar fecha y provincia, un
       criterio flojo marcaría como duplicado cada edición de un curso que
       se dicta varias veces al año, que en este rubro es lo habitual.

    Devuelve (evento_existente, es_certero) o None. `es_certero` (ver
    _RATIO_CERTEZA_DESCARTE, 01/11/2026, ROADMAP.md) distingue un match
    tan fuerte que append_events() lo descarta directo, de uno más flojo
    que solo flaguea y deja seguir el flujo normal (publicar o revisión
    según confianza) — la señal por cuenta ya exige un ratio tan alto
    (_RATIO_MINIMO_NOMBRE_MISMA_CUENTA) para matchear que, si matcheó,
    siempre cuenta como certero."""
    tokens_evento = _tokens_nombre(event.get("nombre"))
    if not tokens_evento:
        return None
    provincia_evento = _normalize_key_part(event.get("provincia"))
    fecha_evento = event.get("fecha_inicio_iso") or event.get("fecha_inicio")
    usuario_evento = (event.get("username") or "").strip().lower()

    for existente in existentes:
        tokens_existente = _tokens_nombre(existente.get("nombre"))
        if not tokens_existente:
            continue
        compartidos = tokens_evento & tokens_existente
        ratio = len(compartidos) / min(len(tokens_evento), len(tokens_existente))
        if len(compartidos) < _MIN_TOKENS_COMPARTIDOS:
            continue

        misma_cuenta = (
            usuario_evento
            and usuario_evento == (existente.get("username") or "").strip().lower()
        )
        if (misma_cuenta and ratio >= _RATIO_MINIMO_NOMBRE_MISMA_CUENTA
                and not _son_ediciones_distintas(tokens_evento, tokens_existente)):
            return existente, True

        if (provincia_evento and fecha_evento
                and _normalize_key_part(existente.get("provincia")) == provincia_evento
                and _fechas_cercanas(fecha_evento, existente.get("fecha_inicio_iso"))
                and ratio >= _RATIO_MINIMO_NOMBRE):
            return existente, ratio >= _RATIO_CERTEZA_DESCARTE
    return None


def event_to_row(event: dict) -> list:
    nombre = (event.get("nombre") or "").strip()
    return [
        "true" if event.get("activo") else "false",
        nombre,
        event.get("direccion") or "",
        event.get("periodo") or "",
        event.get("fecha_inicio_iso") or "",
        event.get("fecha_fin_iso") or "",
        "true" if event.get("es_virtual") else "false",
        event.get("provincia") or "",
        event.get("descripcion") or "",
        event.get("organizador") or "",
        event.get("link_promocional") or "",
        event.get("tipo_evento") or "",
        event.get("imagen_url") or "",
        nombre.lower(),  # procesado — clave de deduplicación
        event.get("id") or generate_id(),
        event.get("contacto") or "",
        event.get("estado") or ("confirmado" if event.get("activo") else "pendiente_confirmacion"),
        event.get("pais") or "",
        event.get("confianza") or "",
        event.get("fuente") or "",
        event.get("fecha_descubrimiento") or "",
        event.get("latitud") or "",
        event.get("longitud") or "",
        event.get("hashtags_post") or "",
        (event.get("username") or "").lstrip("@").lower(),
    ]


def append_events(events: list[dict], return_inserted_keys: bool = False):
    if not events:
        return set() if return_inserted_keys else 0

    service = get_service()
    ensure_header(service)
    existentes = load_processed_events(service)
    processed = {e["key"] for e in existentes}
    shortcodes = {e["shortcode"]: e for e in existentes if e["shortcode"]}
    print(f"[sheets] {len(processed)} evento(s) ya registrados")

    rows = []
    inserted_keys = set()
    for event in events:
        nombre = (event.get("nombre") or "").strip()
        if not nombre:
            continue

        shortcode = instagram_shortcode(event.get("link_promocional"))
        if shortcode and shortcode in shortcodes:
            print(f"[sheets] Duplicado (mismo posteo de Instagram), saltando: '{nombre}'")
            continue

        # "Publicar y que reporten" (31/10/2026, ver ROADMAP.md): con
        # confianza alta/media se publica igual que si no fuera un
        # posible duplicado — el botón de "reportar" (ej. "es un evento
        # duplicado") es la red de seguridad, no la revisión manual.
        # Confianza baja sí sigue yendo a revisión (ídem el resto del
        # pipeline), por eso el chequeo de confianza acá — no se puede
        # importar CONFIANZA_PUBLICABLE de processor.py sin import
        # circular (processor.py ya importa este módulo).
        confianza_publicable = str(event.get("confianza") or "baja").lower() in {"alta", "media"}

        key = event_dedupe_key(event)
        if key in processed:
            # Clave exacta (mismo nombre normalizado + fecha + provincia,
            # distinto posteo de origen): la señal más fuerte posible sin
            # ser literalmente el mismo post, así que se descarta directo
            # en vez de publicar o mandar a revisión (01/11/2026, ver
            # ROADMAP.md) — independiente de la confianza extraída, porque
            # acá lo que importa es la certeza del duplicado, no la
            # confianza de la extracción.
            existente = next((e for e in existentes if e["key"] == key), None)
            print(f"[sheets] Posible duplicado ambiguo (misma clave, link distinto), se descarta: '{nombre}'")
            nota = (
                f"❌ Descartado automáticamente: mismo nombre/fecha/provincia que el "
                f"evento existente '{existente['nombre'] if existente else '?'}' "
                f"(id {existente['id'] if existente else '?'}), distinto posteo de origen. "
                "Revisar si corresponde fusionar datos.\n\n"
            )
            event["descripcion"] = nota + (event.get("descripcion") or "")
            event["activo"] = False
            event["estado"] = "descartado"
        else:
            # No matcheó la clave exacta, pero puede ser el mismo evento
            # real en un posteo distinto con texto ligeramente diferente
            # (gap #2 de ESTADO.md — ver find_probable_duplicate).
            probable = find_probable_duplicate(event, existentes)
            if probable:
                existente_probable, es_certero = probable
                if es_certero:
                    print(f"[sheets] Posible duplicado (nombre parecido, misma provincia, "
                          f"fecha cercana), se descarta: '{nombre}'")
                    nota = (
                        f"❌ Descartado automáticamente: muy probable repost del evento "
                        f"existente '{existente_probable.get('nombre') or '?'}' "
                        f"(id {existente_probable.get('id') or '?'}) — nombre casi idéntico, "
                        "misma provincia, fecha cercana. Revisar si corresponde fusionar datos.\n\n"
                    )
                    event["descripcion"] = nota + (event.get("descripcion") or "")
                    event["activo"] = False
                    event["estado"] = "descartado"
                else:
                    print(f"[sheets] Posible duplicado (nombre parecido, misma provincia, "
                          f"fecha cercana), {'se publica igual' if confianza_publicable else 'pasa a revisión'}: '{nombre}'")
                    nota = (
                        f"⚠️ Podría ser un repost del evento existente "
                        f"'{existente_probable.get('nombre') or '?'}' (id {existente_probable.get('id') or '?'}) — "
                        "nombre parecido, misma provincia, fecha cercana, pero posteo de origen "
                        "distinto y no coincide exacto. Revisar y fusionar si corresponde.\n\n"
                    )
                    event["descripcion"] = nota + (event.get("descripcion") or "")
                    if not confianza_publicable:
                        event["activo"] = False
                        event["estado"] = "pendiente_confirmacion"

        event.setdefault("id", generate_id())
        rows.append(event_to_row(event))
        processed.add(key)
        if shortcode:
            shortcodes[shortcode] = {"nombre": nombre, "id": event["id"]}
        inserted_keys.add(key)
        # Para que dos reposts del mismo evento descubiertos en la MISMA
        # corrida también se agarren entre sí (no solo contra lo que ya
        # estaba en el Sheet de corridas anteriores).
        existentes.append({
            "key": key, "shortcode": shortcode, "id": event["id"], "nombre": nombre,
            "provincia": event.get("provincia") or "",
            "fecha_inicio_iso": event.get("fecha_inicio_iso") or event.get("fecha_inicio") or "",
            "username": (event.get("username") or "").strip().lower(),
        })

    if not rows:
        print("[sheets] Sin filas nuevas para insertar")
        return set() if return_inserted_keys else 0

    service.spreadsheets().values().append(
        spreadsheetId=SPREADSHEET_ID,
        range=f"{SHEET_NAME}!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": rows},
    ).execute()

    print(f"[sheets] ✓ {len(rows)} fila(s) insertada(s)")
    return inserted_keys if return_inserted_keys else len(rows)


if __name__ == "__main__":
    import sys, json as _json
    data = _json.loads(sys.stdin.read())
    n = append_events(data)
    print(f"Insertados: {n}")
