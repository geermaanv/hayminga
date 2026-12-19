"""
publicar_carrusel_ig.py
Publica el carrusel semanal generado por `generar_carrusel_ig.py` en @hayminga
usando la API oficial de Instagram (Meta Graph API).

Características de seguridad y confiabilidad:
- Idempotente por semana (`carrusel_ig:YYYY-Www` en la hoja `Instagram`): nunca
  publica dos veces en la misma semana aunque se re-dispare el workflow.
- Verifica en vivo que GitHub Pages ya haya desplegado el `manifest.json` de
  esta semana y agrega `?v=<semana>` a cada `image_url` para evitar que Meta
  descargue placas cacheadas de la semana anterior.
- Etiqueta automáticamente a cada organizador (`user_tags`) en su placa, con
  fallback automático sin `user_tags` si esa cuenta bloquea etiquetas o es
  privada (nunca aborta el carrusel completo por una cuenta puntual).
- Dry-run por default; pasar `--publicar` para publicar en Instagram.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import date
from pathlib import Path

import requests

from src.contenido_instagram import INSTAGRAM_HEADERS, INSTAGRAM_SHEET_NAME
from src.generar_seo import BASE_URL
from src.sheets import (
    SPREADSHEET_ID,
    _con_reintentos,
    get_or_create_sheet_with_headers,
    get_service,
)

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
MIN_PLACAS_CARRUSEL = 2  # Instagram exige entre 2 y 10 ítems para un carrusel


def _ya_publicado(service, clave: str) -> bool:
    get_or_create_sheet_with_headers(service, INSTAGRAM_SHEET_NAME, INSTAGRAM_HEADERS)
    resp = _con_reintentos(
        lambda: service.spreadsheets()
        .values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{INSTAGRAM_SHEET_NAME}!A2:A")
        .execute()
    )
    claves = {row[0].strip() for row in resp.get("values", []) if row and row[0].strip()}
    return clave in claves


def _registrar_publicacion(service, manifest: dict, media_id: str, hoy: date) -> None:
    get_or_create_sheet_with_headers(service, INSTAGRAM_SHEET_NAME, INSTAGRAM_HEADERS)
    menciones = " ".join(
        f"@{p['username']}" for p in manifest.get("placas", []) if p.get("username")
    )
    fila = [
        manifest["clave"],
        "publicado",
        "carrusel_ig_auto",
        hoy.isoformat(),
        f"Carrusel automático ({manifest.get('eventos_count', 0)} eventos)",
        menciones,
        f"ig_media_id:{media_id}",
        manifest["placas"][0]["url"] if manifest.get("placas") else "",
        manifest.get("caption", ""),
        "",
        "",
        hoy.isoformat(),
    ]
    _con_reintentos(
        lambda: service.spreadsheets()
        .values()
        .append(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{INSTAGRAM_SHEET_NAME}!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": [fila]},
        )
        .execute()
    )


def esperar_despliegue_pages(
    clave: str,
    placas: list[dict],
    timeout_s: int = 180,
    intervalo_s: int = 10,
) -> bool:
    """Espera hasta que GitHub Pages sirva el manifest de esta semana y las
    placas JPEG respondan 200 OK (evita publicar imágenes cacheadas viejas)."""
    manifest_url = f"{BASE_URL}/assets/ig-carrusel/actual/manifest.json"
    deadline = time.time() + timeout_s
    while True:
        try:
            r = requests.get(manifest_url, params={"v": str(int(time.time()))}, timeout=15)
            if r.status_code == 200 and r.json().get("clave") == clave:
                todas_ok = True
                for p in placas:
                    hr = requests.head(p["url"], params={"v": clave}, timeout=15, allow_redirects=True)
                    if hr.status_code != 200:
                        todas_ok = False
                        break
                if todas_ok:
                    return True
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        time.sleep(intervalo_s)


def _crear_item_carrusel(
    ig_user_id: str,
    access_token: str,
    image_url: str,
    username: str = "",
) -> str:
    endpoint = f"{GRAPH_API_BASE}/{ig_user_id}/media"
    payload = {
        "image_url": image_url,
        "is_carousel_item": "true",
        "access_token": access_token,
    }
    if username:
        payload["user_tags"] = json.dumps([{"username": username, "x": 0.5, "y": 0.85}])

    resp = requests.post(endpoint, data=payload, timeout=30)
    if resp.status_code >= 400 and username:
        # Si la cuenta es privada o restringe etiquetas, reintentar sin tag
        # para que una sola cuenta nunca aborte el carrusel entero.
        print(f"[publicar_carrusel_ig] aviso: no se pudo etiquetar @{username} ({resp.status_code}), reintentando sin tag")
        payload_sin_tag = {k: v for k, v in payload.items() if k != "user_tags"}
        resp = requests.post(endpoint, data=payload_sin_tag, timeout=30)

    resp.raise_for_status()
    creation_id = resp.json().get("id")
    if not creation_id:
        raise RuntimeError(f"Respuesta sin id al crear ítem de carrusel: {resp.text}")
    return str(creation_id)


def _esperar_contenedor_listo(
    creation_id: str,
    access_token: str,
    timeout_s: int = 90,
    intervalo_s: int = 5,
) -> None:
    url = f"{GRAPH_API_BASE}/{creation_id}"
    deadline = time.time() + timeout_s
    while True:
        resp = requests.get(
            url,
            params={"fields": "status_code", "access_token": access_token},
            timeout=20,
        )
        resp.raise_for_status()
        status = (resp.json().get("status_code") or "").upper()
        if status in ("FINISHED", "PUBLISHED", ""):
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Contenedor {creation_id} falló con estado {status}")
        if time.time() >= deadline:
            raise TimeoutError(f"Timeout esperando contenedor {creation_id} (último estado: {status})")
        time.sleep(intervalo_s)


def publicar_carrusel_en_meta(
    ig_user_id: str,
    access_token: str,
    manifest: dict,
) -> str:
    """Ejecuta el flujo oficial de 3 pasos de Instagram Graph API para publicar
    un carrusel y devuelve el media_id publicado."""
    placas = manifest.get("placas") or []
    if len(placas) < MIN_PLACAS_CARRUSEL:
        raise ValueError(f"Se necesitan al menos {MIN_PLACAS_CARRUSEL} placas para un carrusel")

    version = manifest.get("clave", "actual").replace(":", "-")
    children_ids: list[str] = []
    for p in placas:
        url_con_version = f"{p['url']}?v={version}"
        cid = _crear_item_carrusel(
            ig_user_id,
            access_token,
            url_con_version,
            username=(p.get("username") or "").lstrip("@").strip(),
        )
        children_ids.append(cid)

    for cid in children_ids:
        _esperar_contenedor_listo(cid, access_token)

    parent_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media",
        data={
            "media_type": "CAROUSEL",
            "children": ",".join(children_ids),
            "caption": manifest.get("caption") or "",
            "access_token": access_token,
        },
        timeout=30,
    )
    parent_resp.raise_for_status()
    parent_id = parent_resp.json().get("id")
    if not parent_id:
        raise RuntimeError(f"Respuesta sin id al crear carrusel: {parent_resp.text}")

    _esperar_contenedor_listo(str(parent_id), access_token)

    pub_resp = requests.post(
        f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
        data={
            "creation_id": str(parent_id),
            "access_token": access_token,
        },
        timeout=30,
    )
    pub_resp.raise_for_status()
    media_id = pub_resp.json().get("id")
    if not media_id:
        raise RuntimeError(f"Respuesta sin id al publicar carrusel: {pub_resp.text}")
    return str(media_id)


def ejecutar(
    manifest_path: Path,
    publicar: bool = False,
    forzar: bool = False,
    esperar_pages: bool = True,
    hoy: date | None = None,
) -> dict:
    hoy = hoy or date.today()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    placas = manifest.get("placas") or []
    clave = manifest.get("clave") or ""

    if len(placas) < MIN_PLACAS_CARRUSEL:
        print(f"[publicar_carrusel_ig] {clave}: sin suficientes eventos/placas ({len(placas)}), no se publica")
        return {"status": "sin_eventos", "clave": clave}

    if not publicar:
        tags = [p["username"] for p in placas if p.get("username")]
        print(f"[publicar_carrusel_ig] dry-run {clave}: {len(placas)} placas, tags={tags}")
        return {"status": "dry_run", "clave": clave, "placas": len(placas), "tags": tags}

    ig_user_id = (os.environ.get("IG_USER_ID") or "").strip()
    ig_token = (os.environ.get("IG_ACCESS_TOKEN") or "").strip()
    if not ig_user_id or not ig_token:
        print("[publicar_carrusel_ig] faltan IG_USER_ID o IG_ACCESS_TOKEN — salteando publicación")
        return {"status": "sin_credenciales", "clave": clave}

    service = get_service()
    if not forzar and _ya_publicado(service, clave):
        print(f"[publicar_carrusel_ig] {clave}: ya publicado esta semana, salteando")
        return {"status": "ya_publicado", "clave": clave}

    if esperar_pages:
        print(f"[publicar_carrusel_ig] esperando despliegue de placas en GitHub Pages ({clave})...")
        if not esperar_despliegue_pages(clave, placas):
            raise TimeoutError(f"GitHub Pages no desplegó {clave} a tiempo")

    media_id = publicar_carrusel_en_meta(ig_user_id, ig_token, manifest)
    _registrar_publicacion(service, manifest, media_id, hoy)
    print(f"[publicar_carrusel_ig] ✓ publicado {clave} (media_id={media_id})")
    return {"status": "publicado", "clave": clave, "media_id": media_id}


def main():
    parser = argparse.ArgumentParser(description="Publica el carrusel semanal en @hayminga vía Meta Graph API")
    parser.add_argument(
        "--manifest",
        default=str(Path(__file__).resolve().parents[2] / "assets" / "ig-carrusel" / "actual" / "manifest.json"),
        help="Ruta al manifest.json generado por generar_carrusel_ig.py",
    )
    parser.add_argument("--publicar", action="store_true", help="Publica realmente en Instagram (sin esto es dry-run)")
    parser.add_argument("--forzar", action="store_true", help="Ignora el chequeo de idempotencia semanal")
    parser.add_argument("--sin-espera-pages", action="store_true", help="No esperar verificación HTTP en GitHub Pages")
    args = parser.parse_args()
    ejecutar(
        Path(args.manifest),
        publicar=args.publicar,
        forzar=args.forzar,
        esperar_pages=not args.sin_espera_pages,
    )


if __name__ == "__main__":
    main()
