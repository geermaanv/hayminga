"""Aviso diario por Telegram al terminar la corrida de import-eventos.

Corre con `if: always()` en el workflow: combina un resumen corto de producto
(eventos, Directorio, @hayminga, GA4) con alertas operativas claras cuando
algo falla (timeout, 401 de HikerAPI, caída de hashtags o cuentas seguidas).

No es un mensaje a usuarios finales, es operativo para el mantenedor, así
que no lleva el recordatorio de cómo sumar eventos.
"""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import requests
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.service_account import Credentials

from .sheets import (
    COLUMNS,
    DIRECTORIO_SHEET_NAME,
    SHEET_NAME,
    SPREADSHEET_ID,
    _con_reintentos,
    get_or_create_sheet_with_headers,
    get_service,
    parse_fecha_flexible,
)

RESUMEN_PATH = Path("run_summary.json")
_DIRECTORIO_COL_ESTADO = 13  # N: Id..FechaRechazo, ver DIRECTORIO_HEADERS en Code.gs

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
METRICAS_SHEET_NAME = "MetricasDiarias"
METRICAS_HEADERS = ["Fecha", "SeguidoresIG"]
SUSCRIPTORES_SHEET_NAME = "Suscriptores"


def _formatear_duracion(segundos: float) -> str:
    minutos, seg = divmod(round(segundos), 60)
    return f"{minutos}m {seg}s" if minutos else f"{seg}s"


def contar_pendientes() -> int:
    """Tamaño total de la cola de revisión (?pendientes), no solo lo que
    entró en esta corrida — para saber si hay que ir a revisar."""
    service = get_service()
    values = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!A2:U")
        .execute()
    ).get("values", [])
    pendientes = 0
    for row in values:
        row = (row + [""] * len(COLUMNS))[:len(COLUMNS)]
        if (row[16] or "").strip().lower() == "pendiente_confirmacion":
            pendientes += 1
    return pendientes


def contar_vigentes(hoy: date | None = None) -> int:
    """Cantidad de eventos confirmados + activos cuya fecha aún no pasó."""
    hoy = hoy or date.today()
    service = get_service()
    values = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!A2:U")
        .execute()
    ).get("values", [])
    vigentes = 0
    for row in values:
        row = (row + [""] * len(COLUMNS))[:len(COLUMNS)]
        if (row[0] or "").strip().lower() != "true":
            continue
        if (row[16] or "").strip().lower() != "confirmado":
            continue
        f_ini = parse_fecha_flexible(row[4])
        f_fin = parse_fecha_flexible(row[5])
        f_ref = f_fin or f_ini
        if f_ref is None or f_ref >= hoy:
            vigentes += 1
    return vigentes


def contar_directorio() -> dict:
    """Snapshot total de la hoja Directorio. Legacy (fila sin Estado, de antes
    de la columna) cuenta como confirmado."""
    service = get_service()
    values = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{DIRECTORIO_SHEET_NAME}!A2:O")
        .execute()
    ).get("values", [])
    borradores = rechazados = 0
    for row in values:
        estado = (row[_DIRECTORIO_COL_ESTADO] if len(row) > _DIRECTORIO_COL_ESTADO else "").strip().lower()
        if estado == "borrador":
            borradores += 1
        elif estado == "descartado":
            rechazados += 1
    total = len(values)
    return {"total": total, "borradores": borradores, "rechazados": rechazados,
            "confirmados": total - borradores - rechazados}


def contar_suscriptores() -> int:
    """Cantidad de suscriptores activos en la hoja Suscriptores (0 si la hoja
    todavía no existe o falla)."""
    try:
        service = get_service()
        values = (
            service.spreadsheets().values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"{SUSCRIPTORES_SHEET_NAME}!A2:C")
            .execute()
        ).get("values", [])
        return sum(
            1 for r in values
            if r and (r[0] or "").strip() and (len(r) < 3 or (r[2] or "").strip().lower() != "false")
        )
    except Exception:
        return 0


def _actualizar_historico_seguidores_ig(seguidores: int, hoy: date) -> int | None:
    """Lee el último registro anterior a hoy en `MetricasDiarias`, guarda el de
    hoy (idempotente) y devuelve el delta de seguidores o None si es el primer día."""
    try:
        service = get_service()
        get_or_create_sheet_with_headers(service, METRICAS_SHEET_NAME, METRICAS_HEADERS)
        resp = _con_reintentos(
            lambda: service.spreadsheets().values()
            .get(spreadsheetId=SPREADSHEET_ID, range=f"{METRICAS_SHEET_NAME}!A2:B")
            .execute()
        )
        rows = resp.get("values", [])
        hoy_iso = hoy.isoformat()
        ya_registrado_hoy = False
        ultimo_anterior: int | None = None
        for r in rows:
            if len(r) < 2:
                continue
            f_str = (r[0] or "").strip()
            try:
                val = int(r[1])
            except (TypeError, ValueError):
                continue
            if f_str == hoy_iso:
                ya_registrado_hoy = True
            elif f_str < hoy_iso:
                ultimo_anterior = val

        if not ya_registrado_hoy:
            _con_reintentos(
                lambda: service.spreadsheets().values()
                .append(
                    spreadsheetId=SPREADSHEET_ID,
                    range=f"{METRICAS_SHEET_NAME}!A1",
                    valueInputOption="RAW",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [[hoy_iso, str(seguidores)]]},
                )
                .execute()
            )
        return (seguidores - ultimo_anterior) if ultimo_anterior is not None else None
    except Exception:
        return None


def obtener_metricas_instagram(hoy: date | None = None) -> dict | None:
    """Consulta seguidores de @hayminga y likes/comentarios del último post vía
    Meta Graph API (gratis). Devuelve None si faltan credenciales o falla."""
    ig_user_id = (os.environ.get("IG_USER_ID") or "").strip()
    ig_token = (os.environ.get("IG_ACCESS_TOKEN") or "").strip()
    if not ig_user_id or not ig_token:
        return None

    hoy = hoy or date.today()
    try:
        r_prof = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}",
            params={"fields": "followers_count", "access_token": ig_token},
            timeout=15,
        )
        r_prof.raise_for_status()
        seguidores = r_prof.json().get("followers_count")
        if seguidores is None:
            return None
        seguidores = int(seguidores)

        likes = comentarios = None
        r_media = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}/media",
            params={"fields": "like_count,comments_count", "limit": 1, "access_token": ig_token},
            timeout=15,
        )
        if r_media.status_code == 200:
            items = r_media.json().get("data") or []
            if items:
                likes = int(items[0].get("like_count") or 0)
                comentarios = int(items[0].get("comments_count") or 0)

        delta = _actualizar_historico_seguidores_ig(seguidores, hoy)
        return {
            "seguidores": seguidores,
            "delta": delta,
            "likes_ultimo": likes,
            "comentarios_ultimo": comentarios,
        }
    except Exception:
        return None


def obtener_metricas_ga4() -> dict | None:
    """Consulta usuarios activos (ayer y últimos 7 días) en GA4 usando la misma
    Service Account de Google (sin librerías extra). Devuelve None si falta
    `GA4_PROPERTY_ID` o si la API no está habilitada todavía."""
    prop_id = (os.environ.get("GA4_PROPERTY_ID") or "").strip()
    creds_json = (os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if not prop_id or not creds_json:
        return None

    try:
        creds = Credentials.from_service_account_info(
            json.loads(creds_json),
            scopes=["https://www.googleapis.com/auth/analytics.readonly"],
        )
        creds.refresh(GoogleAuthRequest())

        url = f"https://analyticsdata.googleapis.com/v1beta/properties/{prop_id}:runReport"
        headers = {"Authorization": f"Bearer {creds.token}"}
        resp = requests.post(
            url,
            headers=headers,
            json={
                "dateRanges": [
                    {"startDate": "yesterday", "endDate": "yesterday", "name": "ayer"},
                    {"startDate": "7daysAgo", "endDate": "yesterday", "name": "7d"},
                ],
                "metrics": [{"name": "activeUsers"}],
            },
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        # Con múltiples dateRanges sin dimensiones explícitas, GA4 agrega la
        # dimensión `dateRange` con los nombres "ayer" y "7d".
        ayer = siete = 0
        for row in data.get("rows") or []:
            rango = (row.get("dimensionValues") or [{}])[0].get("value", "")
            val = int((row.get("metricValues") or [{}])[0].get("value") or 0)
            if rango == "ayer":
                ayer = val
            elif rango == "7d":
                siete = val
        return {"usuarios_ayer": ayer, "usuarios_7d": siete}
    except Exception:
        return None


def armar_mensaje(estado_job: str) -> str:
    resumen = {}
    if RESUMEN_PATH.exists():
        try:
            resumen = json.loads(RESUMEN_PATH.read_text())
        except Exception:
            resumen = {}

    ok = estado_job == "success"
    duracion_txt = (
        f" · {_formatear_duracion(resumen['duracion_segundos'])}"
        if resumen and "duracion_segundos" in resumen
        else ""
    )
    if ok:
        header = f"🌿 hayminga.org — Resumen diario (OK{duracion_txt})"
    else:
        header = f"🚨 hayminga.org — Corrida FALLÓ ({estado_job}{duracion_txt})"

    lineas = [header]
    alertas: list[str] = []

    if resumen:
        llamadas = resumen.get("llamadas_hikerapi", 0)
        errores = resumen.get("errores_hikerapi", 0)
        if llamadas and errores / llamadas >= 0.5:
            alertas.append(
                f"⚠️ {errores}/{llamadas} llamadas a HikerAPI fallaron con 401 "
                f"Unauthorized — revisar HIKERAPI_KEY, no es un día sin eventos"
            )
        hashtags_totales = resumen.get("hashtags_totales", 0)
        hashtags_fallidos = resumen.get("hashtags_fallidos", 0)
        if hashtags_totales and hashtags_fallidos >= hashtags_totales / 2:
            alertas.append(
                f"⚠️ {hashtags_fallidos}/{hashtags_totales} hashtags fallaron al "
                f"consultar HikerAPI (incluso tras reintentar) — probable caída del "
                f"endpoint de hashtags, no un día sin eventos"
            )
        error_cuentas = resumen.get("error_cuentas_seguidas") or ""
        if error_cuentas:
            alertas.append(f"⚠️ Sección cuentas seguidas CAYÓ: {error_cuentas[:120]}")
    else:
        alertas.append("⚠️ El pipeline no llegó a terminar (sin resumen) — revisar Actions.")

    if alertas:
        lineas.append("")
        lineas.extend(alertas)

    lineas.append("")

    # 1. Eventos (unificados: nuevos hoy + vigentes + pendientes solo si > 0)
    insertados = resumen.get("eventos_insertados", 0) if resumen else 0
    partes_ev = [f"+{insertados} hoy"] if resumen else []
    try:
        vigentes = contar_vigentes()
        partes_ev.append(f"{vigentes} vigentes")
    except Exception:
        pass
    pendientes_error = ""
    try:
        pendientes = contar_pendientes()
        if pendientes > 0:
            partes_ev.append(f"{pendientes} pendientes → https://hayminga.org/?pendientes")
    except Exception as e:
        pendientes_error = f"No se pudo contar la cola de pendientes: {e}"

    if partes_ev:
        lineas.append("📅 Eventos: " + " · ".join(partes_ev))
    if pendientes_error:
        lineas.append(pendientes_error)

    # 2. Directorio (solo confirmados, sin borradores/rechazados)
    try:
        d = contar_directorio()
        lineas.append(f"👥 Directorio: {d['confirmados']} personas")
    except Exception as e:
        lineas.append(f"No se pudo contar el Directorio: {e}")

    suscriptores = contar_suscriptores()
    if suscriptores > 0:
        lineas.append(f"📩 Suscriptores mail: {suscriptores}")

    # 3. Instagram @hayminga (seguidores + delta + último post)
    ig = obtener_metricas_instagram()
    if ig:
        delta_txt = ""
        if ig.get("delta") is not None:
            d_val = ig["delta"]
            signo = "+" if d_val >= 0 else ""
            delta_txt = f" ({signo}{d_val})"
        ig_linea = f"📸 @hayminga: {ig['seguidores']} seguidores{delta_txt}"
        if ig.get("likes_ultimo") is not None:
            ig_linea += f" · último post: {ig['likes_ultimo']} ❤️ {ig.get('comentarios_ultimo', 0)} 💬"
        lineas.append(ig_linea)

    # 4. Web GA4 (si GA4_PROPERTY_ID está configurado)
    ga = obtener_metricas_ga4()
    if ga:
        lineas.append(f"📊 Web (GA4): {ga['usuarios_ayer']} usuarios ayer · {ga['usuarios_7d']} (7d)")

    # 5. Avisos a organizadores (solo si > 0; en 0 se oculta)
    detalle_avisos = (resumen or {}).get("avisos_organizador_detalle") or []
    enviadas_hoy = (resumen or {}).get("validaciones_organizador_enviadas", len(detalle_avisos))
    if enviadas_hoy > 0:
        lineas.append(f"✉️ Avisos a organizadores: {enviadas_hoy}")
        for aviso in detalle_avisos:
            lineas.append(f"  · {aviso.get('email', '')} — {aviso.get('nombre', '')}")

    # 6. Línea técnica compacta
    if resumen:
        tech: list[str] = []
        if "llamadas_hikerapi" in resumen:
            tech.append(f"{resumen['llamadas_hikerapi']} HikerAPI")
        if "posts_crudos" in resumen:
            descartados_triage = resumen.get("descartados_triage_batch", 0)
            sufijo_triage = f" (triage -{descartados_triage})" if descartados_triage else ""
            tech.append(
                f"{resumen['posts_crudos']}→{resumen.get('posts_unicos', 0)}→"
                f"{resumen.get('posts_nuevos_ia', 0)} IA{sufijo_triage}"
            )
        if tech:
            lineas.append("")
            lineas.append("⚙️ " + " · ".join(tech))

    return "\n".join(lineas)


def notificar():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    mensaje = armar_mensaje(os.environ.get("ESTADO_JOB", "desconocido"))
    print(mensaje)

    def _enviar():
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            # Sin parse_mode a propósito: el Markdown de Telegram rompe con
            # nombres de evento que traen guiones bajos o asteriscos.
            json={"chat_id": chat_id, "text": mensaje, "disable_web_page_preview": True},
            timeout=30,
        )
        resp.raise_for_status()

    _con_reintentos(_enviar)


if __name__ == "__main__":
    notificar()
