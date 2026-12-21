"""
publicar_novedades_ig.py
Publica automáticamente en @hayminga solo los días en que el pipeline diario
incorpora 1 o más eventos NUEVOS confirmados con flyer ("Recién sumado a
hayminga.org").

Características:
- Idempotente por evento (`novedad_ig:<id>` en la hoja `Instagram`): cada
  evento se publica como novedad una sola vez en la vida.
- Solo considera eventos descubiertos en los últimos `VENTANA_DESCUBRIMIENTO_DIAS`
  días (3 por default), evitando publicar el backlog histórico el primer día.
- Si hoy hay 0 novedades con flyer, no publica nada (cero spam en días vacíos).
- 1 novedad -> foto simple (1080x1080 JPEG) con `user_tags` (y fallback sin tag).
- 2+ novedades (hasta 8) -> carrusel (1 placa por evento + cierre CTA).
- Dos pasos para GitHub Actions: `--generar` (crea JPEGs en
  `assets/ig-novedades/actual/`) y `--publicar` (espera GitHub Pages y publica
  vía Meta Graph API).
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path

import requests

from src.contenido_instagram import INSTAGRAM_HEADERS, INSTAGRAM_SHEET_NAME
from src.generar_carrusel_ig import (
    MAX_EVENTOS_CARRUSEL,
    _HASHTAGS_CARRUSEL,
    _clave_dedup_carrusel,
    _descargar_flyer,
    _fecha_corta,
    render_placa_cierre,
    render_placa_evento,
)
from src.generar_seo import BASE_URL, _fila_a_evento, url_evento
from src.publicar_carrusel_ig import (
    GRAPH_API_BASE,
    _esperar_contenedor_listo,
    publicar_carrusel_en_meta,
)
from src.sheets import (
    COLUMNS,
    SHEET_NAME,
    SPREADSHEET_ID,
    _con_reintentos,
    get_or_create_sheet_with_headers,
    get_service,
    parse_fecha_flexible,
)

VENTANA_DESCUBRIMIENTO_DIAS = 3
IDX_FECHA_DESCUBRIMIENTO = COLUMNS.index("Fecha_Descubrimiento")


def clave_novedad(evento_id: str) -> str:
    return f"novedad_ig:{evento_id}"


def cargar_claves_instagram(service) -> set[str]:
    get_or_create_sheet_with_headers(service, INSTAGRAM_SHEET_NAME, INSTAGRAM_HEADERS)
    resp = _con_reintentos(
        lambda: service.spreadsheets()
        .values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{INSTAGRAM_SHEET_NAME}!A2:A")
        .execute()
    )
    return {row[0].strip() for row in resp.get("values", []) if row and row[0].strip()}


def cargar_eventos_recientes(service, hoy: date | None = None) -> list[dict]:
    """Lee Eventos y devuelve confirmados + activos + vigentes descubiertos en
    los últimos VENTANA_DESCUBRIMIENTO_DIAS días."""
    hoy = hoy or date.today()
    corte = hoy - timedelta(days=VENTANA_DESCUBRIMIENTO_DIAS)
    resp = _con_reintentos(
        lambda: service.spreadsheets()
        .values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!A2:Y")
        .execute()
    )
    recientes: list[dict] = []
    for row in resp.get("values", []):
        ev = _fila_a_evento(row)
        if not ev:
            continue
        f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))
        f_fin = parse_fecha_flexible(ev.get("fecha_fin"))
        f_ref = f_fin or f_ini
        if f_ref is not None and f_ref < hoy:
            continue
        raw_desc = row[IDX_FECHA_DESCUBRIMIENTO] if len(row) > IDX_FECHA_DESCUBRIMIENTO else ""
        f_desc = parse_fecha_flexible((raw_desc or "")[:10])
        if f_desc is None or f_desc < corte:
            continue
        ev["fecha_descubrimiento"] = f_desc.isoformat()
        recientes.append(ev)
    return recientes


def filtrar_novedades(
    eventos: list[dict],
    claves_existentes: set[str],
    hoy: date | None = None,
) -> list[dict]:
    """Filtra eventos no publicados aún como novedad y deduplica por nombre+fecha."""
    hoy = hoy or date.today()
    vistos: dict[tuple[str, str], dict] = {}
    resultado: list[dict] = []

    ordenados = sorted(
        eventos,
        key=lambda e: (
            parse_fecha_flexible(e.get("fecha_inicio")) or date.max,
            (e.get("nombre") or "").lower(),
        ),
    )
    for ev in ordenados:
        if clave_novedad(ev["id"]) in claves_existentes:
            continue
        clave = _clave_dedup_carrusel(ev)
        user = (ev.get("username") or "").lstrip("@").strip()
        if clave in vistos:
            ex = vistos[clave]
            extras = ex.setdefault("_usernames_extra", [])
            princ = (ex.get("username") or "").lstrip("@").strip()
            if user and user != princ and user not in extras:
                extras.append(user)
            continue
        copia = dict(ev)
        copia["_usernames_extra"] = []
        vistos[clave] = copia
        resultado.append(copia)
    return resultado


def armar_caption_novedad(eventos: list[dict]) -> str:
    if len(eventos) == 1:
        ev = eventos[0]
        donde = "Virtual" if ev.get("es_virtual") else (ev.get("provincia") or "Argentina")
        users = []
        u = (ev.get("username") or "").lstrip("@").strip()
        if u:
            users.append(u)
        for ux in ev.get("_usernames_extra") or []:
            if ux and ux not in users:
                users.append(ux)
        org_txt = " ".join(f"@{x}" for x in users)
        lineas = [
            f"Recién sumado a hayminga.org 🌿",
            "",
            f"📌 {ev['nombre']}",
            f"📅 {_fecha_corta(ev)} · {donde}",
        ]
        if org_txt:
            lineas.append(f"👤 Organiza: {org_txt}")
        lineas.extend([
            "",
            f"🔗 Ficha completa en {url_evento(ev['id'])} (o desde el link en bio).",
            "¿Organizás un taller o minga? Etiquetá a @hayminga o usá #hayminga, o mandanos el flyer por WhatsApp o mail desde hayminga.org.",
            "",
            _HASHTAGS_CARRUSEL,
        ])
        return "\n".join(lineas)

    lineas = [f"Recién sumados a hayminga.org ({len(eventos)} eventos nuevos) 🌿", ""]
    for ev in eventos:
        donde = "Virtual" if ev.get("es_virtual") else (ev.get("provincia") or "Argentina")
        users = []
        u = (ev.get("username") or "").lstrip("@").strip()
        if u:
            users.append(u)
        for ux in ev.get("_usernames_extra") or []:
            if ux and ux not in users:
                users.append(ux)
        mencion = " (" + " ".join(f"@{x}" for x in users) + ")" if users else ""
        lineas.append(f"• {_fecha_corta(ev)} · {donde} — {ev['nombre']}{mencion}")
    lineas.extend([
        "",
        "📍 Mapa, fechas y links en hayminga.org (link en bio).",
        "¿Organizás un taller o minga? Etiquetá a @hayminga o usá #hayminga, o mandanos el flyer por WhatsApp o mail desde la web.",
        "",
        _HASHTAGS_CARRUSEL,
    ])
    return "\n".join(lineas)


def generar_novedades(
    eventos: list[dict],
    claves_existentes: set[str],
    repo_root: Path,
    hoy: date | None = None,
    descargar_flyers: bool = True,
) -> dict:
    """Genera las placas JPEG de novedades del día en `assets/ig-novedades/actual/`."""
    hoy = hoy or date.today()
    candidatos = filtrar_novedades(eventos, claves_existentes, hoy=hoy)

    out_dir = repo_root / "assets" / "ig-novedades" / "actual"
    out_dir.mkdir(parents=True, exist_ok=True)
    for viejo in out_dir.glob("placa-*.jpg"):
        viejo.unlink()

    elegidos_con_flyer: list[tuple[dict, object]] = []
    for ev in candidatos:
        if len(elegidos_con_flyer) >= MAX_EVENTOS_CARRUSEL:
            break
        if descargar_flyers:
            flyer = _descargar_flyer(ev.get("imagen"))
            if flyer is None:
                continue
            elegidos_con_flyer.append((ev, flyer))
        else:
            elegidos_con_flyer.append((ev, None))

    elegidos = [ev for ev, _ in elegidos_con_flyer]
    if not elegidos:
        manifest = {
            "clave": f"novedades:{hoy.isoformat()}",
            "generado": hoy.isoformat(),
            "tipo": "vacio",
            "eventos_ids": [],
            "eventos_count": 0,
            "caption": "",
            "placas": [],
        }
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return manifest

    placas_meta: list[dict] = []

    def _guardar(img, num: int, username: str = "") -> None:
        nombre = f"placa-{num:02d}.jpg"
        img.save(out_dir / nombre, format="JPEG", quality=90, optimize=True)
        placas_meta.append({
            "archivo": nombre,
            "url": f"{BASE_URL}/assets/ig-novedades/actual/{nombre}",
            "username": username,
        })

    if len(elegidos) == 1:
        ev, flyer = elegidos_con_flyer[0]
        user = (ev.get("username") or "").lstrip("@").strip()
        _guardar(render_placa_evento(ev, 1, 1, flyer=flyer), 1, username=user)
        tipo = "foto"
    else:
        total = len(elegidos) + 1  # placas de eventos + cierre CTA
        for idx, (ev, flyer) in enumerate(elegidos_con_flyer, start=1):
            user = (ev.get("username") or "").lstrip("@").strip()
            _guardar(render_placa_evento(ev, idx, total, flyer=flyer), idx, username=user)
        _guardar(render_placa_cierre(), total)
        tipo = "carrusel"

    clave_lote = f"novedades:{hoy.isoformat()}-{'-'.join(e['id'][:4] for e in elegidos[:3])}"
    manifest = {
        "clave": clave_lote,
        "generado": hoy.isoformat(),
        "tipo": tipo,
        "eventos_ids": [e["id"] for e in elegidos],
        "eventos_count": len(elegidos),
        "caption": armar_caption_novedad(elegidos),
        "placas": placas_meta,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def esperar_despliegue_novedades(
    clave: str,
    placas: list[dict],
    timeout_s: int = 180,
    intervalo_s: int = 10,
) -> bool:
    manifest_url = f"{BASE_URL}/assets/ig-novedades/actual/manifest.json"
    deadline = time.time() + timeout_s
    while True:
        try:
            r = requests.get(manifest_url, params={"v": str(int(time.time()))}, timeout=15)
            if r.status_code == 200 and r.json().get("clave") == clave:
                if all(
                    requests.head(p["url"], params={"v": clave}, timeout=15, allow_redirects=True).status_code == 200
                    for p in placas
                ):
                    return True
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        time.sleep(intervalo_s)


def publicar_foto_en_meta(ig_user_id: str, access_token: str, manifest: dict) -> str:
    placa = manifest["placas"][0]
    version = manifest["clave"].replace(":", "-")
    endpoint = f"{GRAPH_API_BASE}/{ig_user_id}/media"
    payload = {
        "image_url": f"{placa['url']}?v={version}",
        "caption": manifest.get("caption") or "",
        "access_token": access_token,
    }
    username = (placa.get("username") or "").lstrip("@").strip()
    if username:
        payload["user_tags"] = json.dumps([{"username": username, "x": 0.5, "y": 0.85}])

    resp = requests.post(endpoint, data=payload, timeout=30)
    if resp.status_code >= 400 and username:
        print(f"[publicar_novedades_ig] aviso: no se pudo etiquetar @{username} ({resp.status_code}), reintentando sin tag")
        payload_sin_tag = {k: v for k, v in payload.items() if k != "user_tags"}
        resp = requests.post(endpoint, data=payload_sin_tag, timeout=30)
    resp.raise_for_status()
    creation_id = resp.json().get("id")
    if not creation_id:
        raise RuntimeError(f"Respuesta sin id al crear foto: {resp.text}")

    _esperar_contenedor_listo(str(creation_id), access_token)

    pub_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
        data={"creation_id": str(creation_id), "access_token": access_token},
        timeout=30,
    )
    pub_resp.raise_for_status()
    media_id = pub_resp.json().get("id")
    if not media_id:
        raise RuntimeError(f"Respuesta sin id al publicar foto: {pub_resp.text}")
    return str(media_id)


def _registrar_novedades(service, manifest: dict, media_id: str, hoy: date) -> None:
    get_or_create_sheet_with_headers(service, INSTAGRAM_SHEET_NAME, INSTAGRAM_HEADERS)
    filas = []
    for eid in manifest.get("eventos_ids") or []:
        filas.append([
            clave_novedad(eid),
            "publicado",
            "novedad_ig_auto",
            hoy.isoformat(),
            f"Novedad automática ({manifest.get('tipo', '')})",
            "",
            f"ig_media_id:{media_id}",
            manifest["placas"][0]["url"] if manifest.get("placas") else "",
            "",
            "",
            eid,
            hoy.isoformat(),
        ])
    if filas:
        _con_reintentos(
            lambda: service.spreadsheets()
            .values()
            .append(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{INSTAGRAM_SHEET_NAME}!A1",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": filas},
            )
            .execute()
        )


def ejecutar_publicacion(
    manifest_path: Path,
    publicar: bool = False,
    esperar_pages: bool = True,
    hoy: date | None = None,
) -> dict:
    hoy = hoy or date.today()
    if not manifest_path.exists():
        return {"status": "sin_manifest"}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("eventos_count", 0) == 0 or not manifest.get("placas"):
        print("[publicar_novedades_ig] sin novedades nuevas para publicar hoy")
        return {"status": "sin_novedades"}

    if not publicar:
        print(
            f"[publicar_novedades_ig] dry-run ({manifest['tipo']}): "
            f"{manifest['eventos_count']} evento(s), ids={manifest['eventos_ids']}"
        )
        return {"status": "dry_run", "tipo": manifest["tipo"], "eventos_count": manifest["eventos_count"]}

    ig_user_id = (os.environ.get("IG_USER_ID") or "").strip()
    ig_token = (os.environ.get("IG_ACCESS_TOKEN") or "").strip()
    if not ig_user_id or not ig_token:
        print("[publicar_novedades_ig] faltan IG_USER_ID o IG_ACCESS_TOKEN — salteando")
        return {"status": "sin_credenciales"}

    service = get_service()
    claves = cargar_claves_instagram(service)
    if all(clave_novedad(eid) in claves for eid in manifest.get("eventos_ids") or []):
        print("[publicar_novedades_ig] todas las novedades de este manifest ya fueron publicadas")
        return {"status": "ya_publicado"}

    if esperar_pages:
        if not esperar_despliegue_novedades(manifest["clave"], manifest["placas"]):
            raise TimeoutError(f"GitHub Pages no desplegó {manifest['clave']} a tiempo")

    if manifest["tipo"] == "foto":
        media_id = publicar_foto_en_meta(ig_user_id, ig_token, manifest)
    else:
        media_id = publicar_carrusel_en_meta(ig_user_id, ig_token, manifest)

    _registrar_novedades(service, manifest, media_id, hoy)
    print(f"[publicar_novedades_ig] ✓ publicado {manifest['tipo']} ({manifest['eventos_count']} evento/s, media_id={media_id})")
    return {"status": "publicado", "tipo": manifest["tipo"], "media_id": media_id}


def main():
    parser = argparse.ArgumentParser(description="Genera y publica novedades diarias en @hayminga")
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--generar", action="store_true", help="Genera placas JPEG y manifest de novedades")
    parser.add_argument("--publicar", action="store_true", help="Publica en Instagram el manifest generado")
    parser.add_argument("--sin-espera-pages", action="store_true")
    args = parser.parse_args()

    repo_root = Path(args.repo_root)
    if args.generar:
        service = get_service()
        claves = cargar_claves_instagram(service)
        recientes = cargar_eventos_recientes(service)
        manifest = generar_novedades(recientes, claves, repo_root)
        print(
            f"[publicar_novedades_ig] generado ({manifest['tipo']}): "
            f"{manifest['eventos_count']} novedad(es), {len(manifest['placas'])} placa(s)"
        )
    else:
        ejecutar_publicacion(
            repo_root / "assets" / "ig-novedades" / "actual" / "manifest.json",
            publicar=args.publicar,
            esperar_pages=not args.sin_espera_pages,
        )


if __name__ == "__main__":
    main()
