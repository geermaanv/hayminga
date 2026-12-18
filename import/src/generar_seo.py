"""
generar_seo.py
Genera páginas HTML estáticas indexables (SEO programático) + OpenGraph +
JSON-LD schema.org/Event + sitemap.xml + robots.txt a partir de los eventos
confirmados y activos en Google Sheets.

Corre automáticamente al final del workflow diario (`import-eventos.yml`) sin
modificar `index.html`, evitando conflictos con ediciones manuales del sitio.

Salida en la raíz del repo (servida por GitHub Pages):
- `/evento/<id>/index.html`   — ficha individual por evento (activos + pasados
                                recientes hasta 90 días con `noindex` para no
                                devolver 404 en links enviados por mail).
- `/eventos/<slug>/index.html` — landings por provincia y `/eventos/virtual/`.
- `/sitemap.xml`              — home + landings + eventos activos.
- `/robots.txt`               — apunta al sitemap.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from src.sheets import (
    COLUMNS,
    SHEET_NAME,
    SPREADSHEET_ID,
    _con_reintentos,
    get_service,
    parse_fecha_flexible,
)

BASE_URL = "https://hayminga.org"
DEFAULT_OG_IMAGE = f"{BASE_URL}/assets/favicon-512.png"
DIAS_RETENCION_PASADOS = 90

_DRIVE_ID_RE = re.compile(
    r"drive\.google\.com/(?:file/d/|uc\?(?:[^#]*&)?id=|thumbnail\?(?:[^#]*&)?id=)([a-zA-Z0-9_-]+)"
)
_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def slugificar(texto: str) -> str:
    """Convierte un nombre de provincia/categoría a slug URL limpio."""
    norm = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    sin_acentos = "".join(c for c in norm if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", sin_acentos).strip("-")
    return slug


def normalizar_imagen_seo(url: str | None) -> str:
    """Devuelve una URL de imagen apta para OpenGraph/<img>.
    Los links de Google Drive (`uc?export=view&id=...`) suelen fallar en
    scrapers de WhatsApp/IG por redirects; `thumbnail?id=...&sz=w1200` sirve
    la imagen directo."""
    u = (url or "").strip()
    if not u or not u.startswith(("http://", "https://")):
        return DEFAULT_OG_IMAGE
    m = _DRIVE_ID_RE.search(u)
    if m:
        return f"https://drive.google.com/thumbnail?id={m.group(1)}&sz=w1200"
    return u


def url_evento(evento_id: str) -> str:
    """URL canónica de la ficha estática de un evento."""
    eid = (evento_id or "").strip()
    if not eid or not _SAFE_ID_RE.match(eid):
        return f"{BASE_URL}/"
    return f"{BASE_URL}/evento/{eid}/"


def _formatear_fecha_legible(inicio_iso: str, fin_iso: str, periodo: str) -> str:
    if periodo:
        return periodo
    f_ini = parse_fecha_flexible(inicio_iso)
    f_fin = parse_fecha_flexible(fin_iso)
    if f_ini and f_fin and f_fin != f_ini:
        return f"{f_ini.strftime('%d/%m/%Y')} al {f_fin.strftime('%d/%m/%Y')}"
    if f_ini:
        return f_ini.strftime("%d/%m/%Y")
    return "Fecha a confirmar"


def _fila_a_evento(row: list[str]) -> dict | None:
    padded = (list(row) + [""] * len(COLUMNS))[: len(COLUMNS)]
    activo = (padded[0] or "").strip().lower() == "true"
    estado = (padded[16] or "").strip().lower()
    if not activo or estado != "confirmado":
        return None
    eid = (padded[14] or "").strip()
    nombre = (padded[1] or "").strip()
    if not eid or not nombre or not _SAFE_ID_RE.match(eid):
        return None
    return {
        "id": eid,
        "nombre": nombre,
        "direccion": (padded[2] or "").strip(),
        "periodo": (padded[3] or "").strip(),
        "fecha_inicio": (padded[4] or "").strip(),
        "fecha_fin": (padded[5] or "").strip(),
        "es_virtual": (padded[6] or "").strip().lower() == "true",
        "provincia": (padded[7] or "").strip(),
        "descripcion": (padded[8] or "").strip(),
        "organizador": (padded[9] or "").strip(),
        "link_promocion": (padded[10] or "").strip(),
        "tipo_evento": (padded[11] or "").strip(),
        "imagen": (padded[12] or "").strip(),
        "contacto": (padded[15] or "").strip(),
        "pais": (padded[17] or "").strip() or "Argentina",
        "username": (padded[24] or "").strip().lstrip("@").lower(),
    }


def cargar_eventos_publicos(service) -> list[dict]:
    """Lee la hoja Eventos y devuelve todos los eventos confirmados + activos."""
    resp = _con_reintentos(
        lambda: service.spreadsheets()
        .values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!A2:Y")
        .execute()
    )
    eventos = []
    for row in resp.get("values", []):
        ev = _fila_a_evento(row)
        if ev:
            eventos.append(ev)
    return eventos


def clasificar_eventos(
    eventos: list[dict], hoy: date | None = None
) -> tuple[list[dict], list[dict]]:
    """Separa eventos en (vigentes, pasados_recientes).
    Descarta eventos vencidos hace más de DIAS_RETENCION_PASADOS días."""
    hoy = hoy or date.today()
    corte_pasados = hoy - timedelta(days=DIAS_RETENCION_PASADOS)
    vigentes: list[dict] = []
    pasados_recientes: list[dict] = []

    for ev in eventos:
        f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))
        f_fin = parse_fecha_flexible(ev.get("fecha_fin"))
        f_ref = f_fin or f_ini
        if f_ref is None or f_ref >= hoy:
            vigentes.append(ev)
        elif f_ref >= corte_pasados:
            pasados_recientes.append(ev)

    vigentes.sort(key=lambda e: (parse_fecha_flexible(e.get("fecha_inicio")) or date.max, e["nombre"].lower()))
    return vigentes, pasados_recientes


def _json_ld_evento(ev: dict, img_url: str, canonical: str) -> str:
    es_virtual = bool(ev.get("es_virtual"))
    data: dict = {
        "@context": "https://schema.org",
        "@type": "Event",
        "name": ev["nombre"],
        "url": canonical,
        "image": [img_url],
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": (
            "https://schema.org/OnlineEventAttendanceMode"
            if es_virtual
            else "https://schema.org/OfflineEventAttendanceMode"
        ),
    }
    f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))
    f_fin = parse_fecha_flexible(ev.get("fecha_fin"))
    if f_ini:
        data["startDate"] = f_ini.isoformat()
    if f_fin:
        data["endDate"] = f_fin.isoformat()
    if ev.get("descripcion"):
        data["description"] = ev["descripcion"][:500]
    if es_virtual:
        data["location"] = {
            "@type": "VirtualLocation",
            "url": ev.get("link_promocion") or canonical,
        }
    else:
        address: dict = {
            "@type": "PostalAddress",
            "addressCountry": "AR",
        }
        if ev.get("provincia"):
            address["addressRegion"] = ev["provincia"]
        if ev.get("direccion"):
            address["streetAddress"] = ev["direccion"]
        data["location"] = {
            "@type": "Place",
            "name": ev.get("direccion") or ev.get("provincia") or "Argentina",
            "address": address,
        }
    if ev.get("organizador"):
        org: dict = {"@type": "Organization", "name": ev["organizador"]}
        if ev.get("username"):
            org["sameAs"] = f"https://www.instagram.com/{ev['username']}/"
        data["organizer"] = org
    # Escapar `</` evita romper el tag <script> si la descripción trae HTML.
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


_ESTILOS_BASE = """
:root{--tierra:#8B4513;--tierra-claro:#C4763A;--tierra-oscuro:#5C2D0A;--paja:#F5EDD6;--paja-oscuro:#E8D5A8;--verde:#3D6B3F;--texto:#2A1A0A;--texto-suave:#6B4E2A;--fondo:#FAF6EE;--blanco:#FFFFFF;}
*{box-sizing:border-box;margin:0;padding:0;}
body{font-family:'DM Sans',system-ui,-apple-system,sans-serif;background:var(--fondo);color:var(--texto);line-height:1.55;}
header{background:var(--blanco);border-bottom:2px solid var(--tierra-claro);padding:0.85rem 1.25rem;display:flex;align-items:center;justify-content:space-between;gap:1rem;}
.logo{font-family:'Syne',system-ui,sans-serif;font-weight:700;font-size:1.2rem;color:var(--tierra-claro);text-decoration:none;}
.logo span{color:var(--tierra);}
.nav-cta{font-size:0.85rem;font-weight:600;color:var(--tierra-oscuro);text-decoration:none;border:1.5px solid var(--paja-oscuro);padding:0.35rem 0.85rem;border-radius:999px;}
.nav-cta:hover{border-color:var(--tierra);color:var(--tierra);}
main{max-width:860px;margin:0 auto;padding:1.75rem 1.25rem 3rem;}
.breadcrumb{font-size:0.82rem;color:var(--texto-suave);margin-bottom:1rem;}
.breadcrumb a{color:var(--tierra);text-decoration:none;}
.aviso-pasado{background:var(--paja);border:1.5px solid var(--paja-oscuro);border-radius:10px;padding:0.9rem 1.1rem;margin-bottom:1.25rem;font-size:0.92rem;color:var(--tierra-oscuro);}
.aviso-pasado a{color:var(--tierra);font-weight:600;}
.card{background:var(--blanco);border:1px solid var(--paja-oscuro);border-radius:14px;overflow:hidden;box-shadow:0 4px 16px rgba(139,69,19,0.08);}
.hero-img{width:100%;max-height:460px;object-fit:cover;display:block;background:var(--paja);}
.card-body{padding:1.5rem;}
.badges{display:flex;flex-wrap:wrap;gap:0.45rem;margin-bottom:0.8rem;}
.badge{font-size:0.78rem;font-weight:600;padding:0.25rem 0.7rem;border-radius:999px;background:var(--paja);color:var(--tierra-oscuro);}
.badge-verde{background:rgba(61,107,63,0.12);color:var(--verde);}
h1{font-family:'Fraunces',Georgia,serif;font-size:clamp(1.45rem,3vw,2rem);line-height:1.2;color:var(--tierra-oscuro);margin-bottom:0.9rem;}
.meta{display:grid;gap:0.45rem;margin-bottom:1.15rem;font-size:0.95rem;color:var(--texto-suave);}
.meta strong{color:var(--texto);}
.desc{white-space:pre-line;margin-bottom:1.35rem;font-size:0.98rem;}
.acciones{display:flex;flex-wrap:wrap;gap:0.65rem;}
.btn{display:inline-block;padding:0.65rem 1.15rem;border-radius:10px;font-weight:600;font-size:0.92rem;text-decoration:none;}
.btn-primario{background:var(--tierra);color:var(--blanco);}
.btn-primario:hover{background:var(--tierra-oscuro);}
.btn-secundario{background:var(--paja);color:var(--tierra-oscuro);border:1px solid var(--paja-oscuro);}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:1rem;margin-top:1.25rem;}
.item{background:var(--blanco);border:1px solid var(--paja-oscuro);border-radius:12px;overflow:hidden;display:flex;flex-direction:column;text-decoration:none;color:inherit;}
.item:hover{border-color:var(--tierra-claro);}
.item img{width:100%;height:170px;object-fit:cover;background:var(--paja);}
.item-body{padding:0.95rem;display:flex;flex-direction:column;gap:0.35rem;flex:1;}
.item-title{font-family:'Fraunces',Georgia,serif;font-size:1.05rem;color:var(--tierra-oscuro);line-height:1.25;}
.item-meta{font-size:0.84rem;color:var(--texto-suave);}
.provincias{display:flex;flex-wrap:wrap;gap:0.45rem;margin-top:1.75rem;}
.provincias a{font-size:0.82rem;padding:0.3rem 0.7rem;border-radius:999px;background:var(--blanco);border:1px solid var(--paja-oscuro);color:var(--tierra-oscuro);text-decoration:none;}
.provincias a:hover{border-color:var(--tierra);}
footer{max-width:860px;margin:0 auto;padding:1.25rem;border-top:1px solid var(--paja-oscuro);font-size:0.84rem;color:var(--texto-suave);display:flex;flex-wrap:wrap;justify-content:space-between;gap:0.75rem;}
footer a{color:var(--tierra);}
"""


def _render_pagina_evento(ev: dict, es_pasado: bool) -> str:
    canonical = url_evento(ev["id"])
    img_url = normalizar_imagen_seo(ev.get("imagen"))
    fecha_txt = _formatear_fecha_legible(
        ev.get("fecha_inicio", ""), ev.get("fecha_fin", ""), ev.get("periodo", "")
    )
    ubicacion = "Modalidad virtual" if ev.get("es_virtual") else (
        ", ".join(p for p in [ev.get("direccion"), ev.get("provincia")] if p) or "Argentina"
    )
    lugar_titulo = "Virtual" if ev.get("es_virtual") else (ev.get("provincia") or "Argentina")
    title = f"{ev['nombre']} — {lugar_titulo} | Hayminga"
    desc_raw = (ev.get("descripcion") or "").strip()
    desc_meta = (
        f"{ev['nombre']} ({fecha_txt}, {ubicacion}). "
        + (desc_raw[:150] if desc_raw else "Evento de bioconstrucción en Argentina en hayminga.org.")
    ).strip()
    robots = "noindex, follow" if es_pasado else "index, follow"

    slug_dest = "virtual" if ev.get("es_virtual") else slugificar(ev.get("provincia") or "")
    link_prov = f"{BASE_URL}/eventos/{slug_dest}/" if slug_dest else f"{BASE_URL}/"
    label_prov = "eventos virtuales" if ev.get("es_virtual") else (
        f"eventos en {ev['provincia']}" if ev.get("provincia") else "próximos eventos"
    )

    banner_pasado = ""
    if es_pasado:
        banner_pasado = (
            f'<div class="aviso-pasado">Este evento ya finalizó. '
            f'<a href="{html.escape(link_prov)}">Ver {html.escape(label_prov)}</a> '
            f'o explorá la agenda completa en <a href="{BASE_URL}/">hayminga.org</a>.</div>'
        )

    json_ld_block = ""
    if not es_pasado:
        json_ld_block = (
            f'<script type="application/ld+json">{_json_ld_evento(ev, img_url, canonical)}</script>'
        )

    badges = []
    if ev.get("tipo_evento"):
        badges.append(f'<span class="badge">{html.escape(ev["tipo_evento"])}</span>')
    if ev.get("es_virtual"):
        badges.append('<span class="badge badge-verde">Virtual</span>')
    elif ev.get("provincia"):
        badges.append(f'<span class="badge">{html.escape(ev["provincia"])}</span>')

    meta_items = [f"<div><strong>Fecha:</strong> {html.escape(fecha_txt)}</div>"]
    meta_items.append(f"<div><strong>Lugar:</strong> {html.escape(ubicacion)}</div>")
    if ev.get("organizador"):
        org_txt = html.escape(ev["organizador"])
        if ev.get("username"):
            org_txt += f' (<a href="https://www.instagram.com/{html.escape(ev["username"])}/" rel="noopener noreferrer" target="_blank">@{html.escape(ev["username"])}</a>)'
        meta_items.append(f"<div><strong>Organiza:</strong> {org_txt}</div>")
    if ev.get("contacto"):
        meta_items.append(f"<div><strong>Contacto:</strong> {html.escape(ev['contacto'])}</div>")

    botones = []
    if ev.get("link_promocion") and ev["link_promocion"].startswith(("http://", "https://")):
        botones.append(
            f'<a class="btn btn-primario" href="{html.escape(ev["link_promocion"])}" '
            f'target="_blank" rel="noopener noreferrer">Ver publicación original</a>'
        )
    botones.append(
        f'<a class="btn btn-secundario" href="{BASE_URL}/">Ver toda la agenda en hayminga.org</a>'
    )

    desc_html = f'<div class="desc">{html.escape(desc_raw)}</div>' if desc_raw else ""

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(desc_meta)}">
<meta name="robots" content="{robots}">
<link rel="canonical" href="{html.escape(canonical)}">
<meta property="og:site_name" content="Hayminga">
<meta property="og:type" content="website">
<meta property="og:locale" content="es_AR">
<meta property="og:url" content="{html.escape(canonical)}">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(desc_meta)}">
<meta property="og:image" content="{html.escape(img_url)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{html.escape(title)}">
<meta name="twitter:description" content="{html.escape(desc_meta)}">
<meta name="twitter:image" content="{html.escape(img_url)}">
<link rel="icon" type="image/png" sizes="32x32" href="{BASE_URL}/assets/favicon-32.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500&family=DM+Sans:wght@400;600&family=Syne:wght@700&display=swap" rel="stylesheet">
<style>{_ESTILOS_BASE}</style>
{json_ld_block}
</head>
<body>
<header>
  <a class="logo" href="{BASE_URL}/">hay<span>minga</span></a>
  <a class="nav-cta" href="{BASE_URL}/?directorio=1">Directorio</a>
</header>
<main>
  <div class="breadcrumb"><a href="{BASE_URL}/">Hayminga</a> · <a href="{html.escape(link_prov)}">{html.escape(lugar_titulo)}</a></div>
  {banner_pasado}
  <article class="card">
    <img class="hero-img" src="{html.escape(img_url)}" alt="{html.escape(ev['nombre'])}" loading="eager">
    <div class="card-body">
      <div class="badges">{"".join(badges)}</div>
      <h1>{html.escape(ev['nombre'])}</h1>
      <div class="meta">{"".join(meta_items)}</div>
      {desc_html}
      <div class="acciones">{"".join(botones)}</div>
    </div>
  </article>
</main>
<footer>
  <span>¿Organizás un taller o minga? Etiquetá <strong>@hayminga</strong> o usá <strong>#hayminga</strong> en Instagram, o <a href="{BASE_URL}/">cargalo gratis</a>.</span>
  <span><a href="{BASE_URL}/?directorio=1">Sumate al Directorio</a></span>
</footer>
</body>
</html>
"""


def _render_pagina_provincia(
    slug: str, titulo_grupo: str, eventos: list[dict], otros_grupos: list[tuple[str, str]]
) -> str:
    canonical = f"{BASE_URL}/eventos/{slug}/"
    if slug == "virtual":
        h1 = "Talleres y eventos virtuales de bioconstrucción en Argentina"
        title = "Eventos virtuales de bioconstrucción en Argentina | Hayminga"
    else:
        h1 = f"Talleres y eventos de bioconstrucción en {titulo_grupo}"
        title = f"Bioconstrucción en {titulo_grupo}: talleres y eventos | Hayminga"

    n = len(eventos)
    desc_meta = (
        f"Agenda actualizada con {n} próximo(s) taller(es), curso(s) y encuentro(s) "
        f"de bioconstrucción {'en modalidad virtual' if slug == 'virtual' else 'en ' + titulo_grupo}."
    )

    items_ld = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": h1,
        "url": canonical,
        "numberOfItems": n,
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i + 1,
                "url": url_evento(ev["id"]),
                "name": ev["nombre"],
            }
            for i, ev in enumerate(eventos)
        ],
    }
    json_ld = json.dumps(items_ld, ensure_ascii=False).replace("</", "<\\/")

    cards = []
    for ev in eventos:
        img = normalizar_imagen_seo(ev.get("imagen"))
        fecha_txt = _formatear_fecha_legible(
            ev.get("fecha_inicio", ""), ev.get("fecha_fin", ""), ev.get("periodo", "")
        )
        sub = ev.get("direccion") or ev.get("organizador") or titulo_grupo
        cards.append(
            f'<a class="item" href="{html.escape(url_evento(ev["id"]))}">'
            f'<img src="{html.escape(img)}" alt="{html.escape(ev["nombre"])}" loading="lazy">'
            f'<div class="item-body">'
            f'<div class="item-title">{html.escape(ev["nombre"])}</div>'
            f'<div class="item-meta">{html.escape(fecha_txt)}</div>'
            f'<div class="item-meta">{html.escape(sub)}</div>'
            f'</div></a>'
        )

    enlaces_otros = "".join(
        f'<a href="{BASE_URL}/eventos/{html.escape(s)}/">{html.escape(lbl)}</a>'
        for s, lbl in otros_grupos
        if s != slug
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(desc_meta)}">
<meta name="robots" content="index, follow">
<link rel="canonical" href="{html.escape(canonical)}">
<meta property="og:site_name" content="Hayminga">
<meta property="og:type" content="website">
<meta property="og:locale" content="es_AR">
<meta property="og:url" content="{html.escape(canonical)}">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(desc_meta)}">
<meta property="og:image" content="{DEFAULT_OG_IMAGE}">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{html.escape(title)}">
<meta name="twitter:description" content="{html.escape(desc_meta)}">
<meta name="twitter:image" content="{DEFAULT_OG_IMAGE}">
<link rel="icon" type="image/png" sizes="32x32" href="{BASE_URL}/assets/favicon-32.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500&family=DM+Sans:wght@400;600&family=Syne:wght@700&display=swap" rel="stylesheet">
<style>{_ESTILOS_BASE}</style>
<script type="application/ld+json">{json_ld}</script>
</head>
<body>
<header>
  <a class="logo" href="{BASE_URL}/">hay<span>minga</span></a>
  <a class="nav-cta" href="{BASE_URL}/">Ver mapa y filtros</a>
</header>
<main>
  <div class="breadcrumb"><a href="{BASE_URL}/">Hayminga</a> · {html.escape(titulo_grupo)}</div>
  <h1>{html.escape(h1)}</h1>
  <p style="color:var(--texto-suave);margin-bottom:0.5rem;">{n} próximo(s) evento(s) confirmado(s).</p>
  <div class="grid">{"".join(cards)}</div>
  <div class="provincias">{enlaces_otros}</div>
</main>
<footer>
  <span>¿Organizás un taller o minga? Etiquetá <strong>@hayminga</strong> o usá <strong>#hayminga</strong> en Instagram, o <a href="{BASE_URL}/">cargalo gratis</a>.</span>
  <span><a href="{BASE_URL}/?directorio=1">Sumate al Directorio</a></span>
</footer>
</body>
</html>
"""


def _generar_sitemap(urls: list[str], hoy_iso: str) -> str:
    entradas = "\n".join(
        f"  <url><loc>{html.escape(u)}</loc><lastmod>{hoy_iso}</lastmod></url>"
        for u in urls
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entradas}\n"
        "</urlset>\n"
    )


def _limpiar_subdirectorios_obsoletos(base_dir: Path, conservar: set[str]) -> int:
    borrados = 0
    if not base_dir.exists():
        return 0
    for child in base_dir.iterdir():
        if child.is_dir() and child.name not in conservar:
            shutil.rmtree(child)
            borrados += 1
    return borrados


def generar_sitio_seo(
    eventos: list[dict], repo_root: Path, hoy: date | None = None
) -> dict:
    """Genera `/evento/<id>/`, `/eventos/<provincia>/`, `sitemap.xml` y `robots.txt`."""
    hoy = hoy or date.today()
    hoy_iso = hoy.isoformat()
    vigentes, pasados_recientes = clasificar_eventos(eventos, hoy=hoy)

    evento_dir = repo_root / "evento"
    eventos_dir = repo_root / "eventos"
    evento_dir.mkdir(parents=True, exist_ok=True)
    eventos_dir.mkdir(parents=True, exist_ok=True)

    ids_conservados: set[str] = set()
    for ev in vigentes:
        dest = evento_dir / ev["id"]
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "index.html").write_text(_render_pagina_evento(ev, es_pasado=False), encoding="utf-8")
        ids_conservados.add(ev["id"])

    for ev in pasados_recientes:
        dest = evento_dir / ev["id"]
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "index.html").write_text(_render_pagina_evento(ev, es_pasado=True), encoding="utf-8")
        ids_conservados.add(ev["id"])

    _limpiar_subdirectorios_obsoletos(evento_dir, ids_conservados)

    grupos: dict[str, tuple[str, list[dict]]] = {}
    for ev in vigentes:
        if ev.get("es_virtual"):
            slug, label = "virtual", "Virtual"
        else:
            prov = (ev.get("provincia") or "").strip()
            slug = slugificar(prov)
            if not slug:
                continue
            label = prov
        if slug not in grupos:
            grupos[slug] = (label, [])
        grupos[slug][1].append(ev)

    otros_grupos = sorted(
        [(s, lbl) for s, (lbl, _) in grupos.items()],
        key=lambda x: (x[0] == "virtual", x[1].lower()),
    )
    slugs_conservados: set[str] = set()
    for slug, (label, lista) in grupos.items():
        dest = eventos_dir / slug
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "index.html").write_text(
            _render_pagina_provincia(slug, label, lista, otros_grupos),
            encoding="utf-8",
        )
        slugs_conservados.add(slug)

    _limpiar_subdirectorios_obsoletos(eventos_dir, slugs_conservados)

    urls_sitemap = [f"{BASE_URL}/"]
    urls_sitemap.extend(f"{BASE_URL}/eventos/{s}/" for s, _ in otros_grupos)
    urls_sitemap.extend(url_evento(ev["id"]) for ev in vigentes)

    (repo_root / "sitemap.xml").write_text(
        _generar_sitemap(urls_sitemap, hoy_iso), encoding="utf-8"
    )
    (repo_root / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {BASE_URL}/sitemap.xml\n",
        encoding="utf-8",
    )

    return {
        "vigentes": len(vigentes),
        "pasados_recientes": len(pasados_recientes),
        "provincias": len(grupos),
        "urls_sitemap": len(urls_sitemap),
    }


def main():
    parser = argparse.ArgumentParser(description="Genera páginas estáticas SEO para hayminga.org")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="Raíz del repositorio (donde vive index.html)",
    )
    args = parser.parse_args()
    service = get_service()
    eventos = cargar_eventos_publicos(service)
    res = generar_sitio_seo(eventos, Path(args.repo_root))
    print(
        f"[generar_seo] {res['vigentes']} evento(s) vigente(s), "
        f"{res['pasados_recientes']} pasado(s) reciente(s), "
        f"{res['provincias']} landing(s) de provincia/virtual, "
        f"{res['urls_sitemap']} URL(s) en sitemap.xml"
    )


if __name__ == "__main__":
    main()
