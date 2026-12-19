"""
generar_carrusel_ig.py
Genera las placas JPEG (1080x1080) y el caption para el carrusel semanal de
@hayminga a partir de los eventos confirmados y activos en Google Sheets.

Las imágenes se guardan en `assets/ig-carrusel/actual/` (reemplazando las de la
semana anterior para no inflar el repo) y quedan servidas por HTTPS desde
GitHub Pages (`https://hayminga.org/assets/ig-carrusel/actual/placa-XX.jpg`),
requisito de la Instagram Graph API (que además exige formato JPEG).

También escribe `manifest.json` en la misma carpeta con las URLs públicas, los
`@username` a etiquetar en cada placa (`user_tags`) y el caption completo listo
para `publicar_carrusel_ig.py`.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import textwrap
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

from src.generar_seo import BASE_URL, cargar_eventos_publicos, normalizar_imagen_seo
from src.sheets import get_service, parse_fecha_flexible

ANCHO = 1080
ALTO = 1080
MAX_EVENTOS_CARRUSEL = 8  # + portada + cierre = máx 10 placas (límite clásico IG)
VENTANA_DIAS_DEFAULT = 21

_COLOR_FONDO = (250, 246, 238)       # #FAF6EE
_COLOR_PAJA = (245, 237, 214)        # #F5EDD6
_COLOR_BORDE = (232, 213, 168)       # #E8D5A8
_COLOR_TIERRA = (139, 69, 19)        # #8B4513
_COLOR_TIERRA_CLARO = (196, 118, 58) # #C4763A
_COLOR_TIERRA_OSCURO = (92, 45, 10)  # #5C2D0A
_COLOR_VERDE = (61, 107, 63)         # #3D6B3F
_COLOR_TEXTO = (42, 26, 10)          # #2A1A0A
_COLOR_TEXTO_SUAVE = (107, 78, 42)   # #6B4E2A
_COLOR_BLANCO = (255, 255, 255)

_MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
_MESES_CORTO = (
    "ENE", "FEB", "MAR", "ABR", "MAY", "JUN",
    "JUL", "AGO", "SEP", "OCT", "NOV", "DIC",
)

_HASHTAGS_CARRUSEL = (
    "#hayminga #bioconstruccion #construccionnatural #arquitecturasustentable "
    "#permacultura #construccionentierra #argentina"
)

_CANDIDATOS_FUENTE_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
)
_CANDIDATOS_FUENTE_REG = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
)


def _cargar_fuente(tamano: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidatos = _CANDIDATOS_FUENTE_BOLD if bold else _CANDIDATOS_FUENTE_REG
    for ruta in candidatos:
        if Path(ruta).exists():
            try:
                return ImageFont.truetype(ruta, tamano)
            except OSError:
                continue
    return ImageFont.load_default()


def clave_semana(hoy: date) -> str:
    anio, semana, _ = hoy.isocalendar()
    return f"carrusel_ig:{anio}-W{semana:02d}"


def _fecha_corta(ev: dict) -> str:
    f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))
    f_fin = parse_fecha_flexible(ev.get("fecha_fin"))
    if f_ini and f_fin and f_fin != f_ini:
        if f_ini.month == f_fin.month:
            return f"{f_ini.day} al {f_fin.day} de {_MESES[f_ini.month - 1]}"
        return f"{f_ini.day} de {_MESES[f_ini.month - 1]} al {f_fin.day} de {_MESES[f_fin.month - 1]}"
    if f_ini:
        return f"{f_ini.day} de {_MESES[f_ini.month - 1]}"
    return ev.get("periodo") or "Próximamente"


def _clave_dedup_carrusel(ev: dict) -> tuple[str, str]:
    norm = unicodedata.normalize("NFKD", (ev.get("nombre") or "").strip().lower())
    sin_acentos = "".join(c for c in norm if not unicodedata.combining(c))
    nombre_limpio = re.sub(r"[^a-z0-9]+", " ", sin_acentos).strip()
    f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))
    fecha_key = f_ini.isoformat() if f_ini else (ev.get("fecha_inicio") or "").strip()
    return nombre_limpio, fecha_key


def seleccionar_eventos_carrusel(
    eventos: list[dict],
    hoy: date | None = None,
    ventana_dias: int = VENTANA_DIAS_DEFAULT,
    max_eventos: int | None = MAX_EVENTOS_CARRUSEL,
) -> list[dict]:
    """Ordena y deduplica eventos candidatos para el carrusel:
    1. Prioriza eventos por empezar (`fecha_inicio >= hoy`) antes que programas
       largos ya en curso (`fecha_inicio < hoy <= fecha_fin`).
    2. Deduplica por (nombre normalizado, fecha_inicio) para no repetir placas
       cuando dos cuentas promocionan el mismo taller; preserva los `@username`
       adicionales en `_usernames_extra` para mencionarlos en el caption."""
    hoy = hoy or date.today()
    limite = hoy + timedelta(days=ventana_dias)

    por_empezar: list[tuple[date, dict]] = []
    en_curso: list[tuple[date, dict]] = []
    for ev in eventos:
        f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))
        f_fin = parse_fecha_flexible(ev.get("fecha_fin"))
        f_ref = f_fin or f_ini
        if f_ref is None or f_ref < hoy:
            continue
        if f_ini is not None and f_ini >= hoy:
            por_empezar.append((f_ini, ev))
        else:
            en_curso.append((f_ref, ev))

    por_empezar.sort(key=lambda pair: (pair[0], (pair[1].get("nombre") or "").lower()))
    en_curso.sort(key=lambda pair: (pair[0], (pair[1].get("nombre") or "").lower()))

    en_ventana = [ev for f, ev in por_empezar if f <= limite]
    resto_futuros = [ev for f, ev in por_empezar if f > limite]
    ordenados = en_ventana + resto_futuros + [ev for _, ev in en_curso]

    # Dedup visual dentro del carrusel, acumulando menciones de co-organizadores
    dedup: list[dict] = []
    por_clave: dict[tuple[str, str], dict] = {}
    for ev in ordenados:
        clave = _clave_dedup_carrusel(ev)
        user = (ev.get("username") or "").lstrip("@").strip()
        if clave in por_clave:
            existente = por_clave[clave]
            extras = existente.setdefault("_usernames_extra", [])
            principal = (existente.get("username") or "").lstrip("@").strip()
            if user and user != principal and user not in extras:
                extras.append(user)
            continue
        copia = dict(ev)
        copia["_usernames_extra"] = []
        por_clave[clave] = copia
        dedup.append(copia)

    if max_eventos is None:
        return dedup
    return dedup[:max_eventos]


def _descargar_flyer(url: str | None) -> Image.Image | None:
    u = normalizar_imagen_seo(url)
    if not u or u.endswith("favicon-512.png"):
        return None
    try:
        resp = requests.get(u, timeout=15)
        resp.raise_for_status()
        img = Image.open(io.BytesIO(resp.content))
        return img.convert("RGB")
    except Exception:
        return None


def _dibujar_pill(draw: ImageDraw.ImageDraw, x: int, y: int, texto: str, bg: tuple, fg: tuple, font) -> int:
    bbox = draw.textbbox((0, 0), texto, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = 24, 12
    draw.rounded_rectangle(
        [x, y, x + tw + pad_x * 2, y + th + pad_y * 2],
        radius=26,
        fill=bg,
    )
    draw.text((x + pad_x, y + pad_y - 2), texto, fill=fg, font=font)
    return x + tw + pad_x * 2


def _dibujar_texto_envuelto(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    texto: str,
    font,
    color: tuple,
    max_chars: int,
    max_lineas: int,
    interlineado: int,
) -> int:
    lineas = textwrap.wrap(texto.strip(), width=max_chars)
    if len(lineas) > max_lineas:
        lineas = lineas[:max_lineas]
        lineas[-1] = lineas[-1].rstrip(" .,:;") + "…"
    cy = y
    for linea in lineas:
        draw.text((x, cy), linea, fill=color, font=font)
        cy += interlineado
    return cy


def _truncar_linea(texto: str, max_chars: int) -> str:
    t = " ".join((texto or "").split())
    if len(t) <= max_chars:
        return t
    return t[: max_chars - 1].rstrip(" .,:;-") + "…"


def render_placa_portada(eventos: list[dict], hoy: date) -> Image.Image:
    """Portada tipo calendario/agenda: lista todos los eventos del carrusel
    con bloque de fecha a la izquierda + título y provincia a la derecha."""
    img = Image.new("RGB", (ANCHO, ALTO), _COLOR_FONDO)
    draw = ImageDraw.Draw(img)

    # Franja superior de marca
    draw.rectangle([0, 0, ANCHO, 18], fill=_COLOR_TIERRA_CLARO)

    f_logo = _cargar_fuente(34, bold=True)
    f_h1 = _cargar_fuente(46, bold=True)
    f_badge = _cargar_fuente(22, bold=True)
    f_dia = _cargar_fuente(30, bold=True)
    f_mes = _cargar_fuente(18, bold=True)
    f_item = _cargar_fuente(26, bold=True)
    f_sub = _cargar_fuente(21, bold=False)
    f_pie = _cargar_fuente(26, bold=True)

    # Header compacto
    draw.text((64, 46), "hayminga.org", fill=_COLOR_TIERRA, font=f_logo)
    _dibujar_pill(
        draw,
        660,
        42,
        f"AGENDA · {hoy.day:02d} {_MESES_CORTO[hoy.month - 1]}",
        _COLOR_PAJA,
        _COLOR_TIERRA_OSCURO,
        f_badge,
    )
    draw.text((64, 102), "Próximos eventos de bioconstrucción", fill=_COLOR_TIERRA_OSCURO, font=f_h1)
    draw.line([(64, 170), (ANCHO - 64, 170)], fill=_COLOR_BORDE, width=3)

    # Grilla tipo calendario (hasta 8 filas entre y=188 y y=956)
    n = max(1, min(len(eventos), MAX_EVENTOS_CARRUSEL))
    area_inicio = 186
    area_fin = 956
    alto_fila = min(98, (area_fin - area_inicio) // n)

    for i, ev in enumerate(eventos[:MAX_EVENTOS_CARRUSEL]):
        y = area_inicio + i * alto_fila
        f_ini = parse_fecha_flexible(ev.get("fecha_inicio"))

        # Bloque fecha estilo calendario
        box_w, box_h = 104, min(74, alto_fila - 14)
        box_y = y + (alto_fila - box_h) // 2
        draw.rounded_rectangle(
            [64, box_y, 64 + box_w, box_y + box_h],
            radius=14,
            fill=_COLOR_PAJA,
            outline=_COLOR_BORDE,
            width=2,
        )
        draw.rounded_rectangle(
            [64, box_y, 64 + box_w, box_y + 24],
            radius=10,
            fill=_COLOR_TIERRA,
        )
        draw.rectangle([64, box_y + 14, 64 + box_w, box_y + 24], fill=_COLOR_TIERRA)

        if f_ini and f_ini >= hoy:
            mes_txt = _MESES_CORTO[f_ini.month - 1]
            dia_txt = f"{f_ini.day:02d}"
        else:
            mes_txt = "EN"
            dia_txt = "CURSO"

        mb = draw.textbbox((0, 0), mes_txt, font=f_mes)
        draw.text((64 + (box_w - (mb[2] - mb[0])) // 2, box_y + 2), mes_txt, fill=_COLOR_BLANCO, font=f_mes)
        f_num = f_dia if len(dia_txt) <= 2 else f_mes
        db = draw.textbbox((0, 0), dia_txt, font=f_num)
        draw.text((64 + (box_w - (db[2] - db[0])) // 2, box_y + 28), dia_txt, fill=_COLOR_TIERRA_OSCURO, font=f_num)

        # Título + destino
        tx = 188
        titulo = _truncar_linea(ev.get("nombre") or "Evento de bioconstrucción", 44)
        donde = "Virtual" if ev.get("es_virtual") else (ev.get("provincia") or "Argentina")
        user = (ev.get("username") or "").lstrip("@").strip()
        sub_txt = f"{donde} · @{user}" if user else donde
        sub_color = _COLOR_VERDE if ev.get("es_virtual") else _COLOR_TEXTO_SUAVE

        draw.text((tx, box_y + 6), titulo, fill=_COLOR_TEXTO, font=f_item)
        draw.text((tx, box_y + 40), _truncar_linea(sub_txt, 54), fill=sub_color, font=f_sub)

        if i < n - 1:
            draw.line([(188, y + alto_fila - 2), (ANCHO - 64, y + alto_fila - 2)], fill=_COLOR_BORDE, width=1)

    draw.line([(64, 972), (ANCHO - 64, 972)], fill=_COLOR_BORDE, width=3)
    draw.text((64, 996), "Deslizá para ver cada flyer y detalle →", fill=_COLOR_TIERRA, font=f_pie)
    return img


def render_placa_evento(ev: dict, indice: int, total: int, flyer: Image.Image | None = None) -> Image.Image:
    img = Image.new("RGB", (ANCHO, ALTO), _COLOR_FONDO)
    draw = ImageDraw.Draw(img)

    alto_hero = 510
    if flyer is not None:
        hero = ImageOps.fit(flyer, (ANCHO, alto_hero), method=Image.Resampling.LANCZOS)
        img.paste(hero, (0, 0))
    else:
        draw.rectangle([0, 0, ANCHO, alto_hero], fill=_COLOR_PAJA)
        f_marca = _cargar_fuente(54, bold=True)
        draw.text((80, 210), "hayminga.org", fill=_COLOR_TIERRA_CLARO, font=f_marca)

    draw.rectangle([0, alto_hero, ANCHO, alto_hero + 8], fill=_COLOR_TIERRA_CLARO)

    f_badge = _cargar_fuente(26, bold=True)
    f_titulo = _cargar_fuente(48, bold=True)
    f_meta = _cargar_fuente(30, bold=False)
    f_pie = _cargar_fuente(24, bold=False)

    y_badges = alto_hero + 36
    x_fin = _dibujar_pill(draw, 72, y_badges, _fecha_corta(ev), _COLOR_TIERRA, _COLOR_BLANCO, f_badge)
    donde = "Virtual" if ev.get("es_virtual") else (ev.get("provincia") or "Argentina")
    _dibujar_pill(
        draw,
        x_fin + 16,
        y_badges,
        donde,
        _COLOR_VERDE if ev.get("es_virtual") else _COLOR_PAJA,
        _COLOR_BLANCO if ev.get("es_virtual") else _COLOR_TIERRA_OSCURO,
        f_badge,
    )

    cy = _dibujar_texto_envuelto(
        draw, 72, y_badges + 78, ev.get("nombre") or "Evento de bioconstrucción",
        f_titulo, _COLOR_TIERRA_OSCURO, max_chars=30, max_lineas=3, interlineado=58,
    )

    if ev.get("direccion") and not ev.get("es_virtual"):
        cy = _dibujar_texto_envuelto(
            draw, 72, cy + 16, ev["direccion"], f_meta, _COLOR_TEXTO_SUAVE, 48, 1, 38
        )

    org = ev.get("organizador") or ""
    user = (ev.get("username") or "").lstrip("@").strip()
    if org or user:
        org_line = f"Organiza: {org}" + (f" (@{user})" if user else "") if org else f"Organiza: @{user}"
        _dibujar_texto_envuelto(draw, 72, cy + 12, org_line, f_meta, _COLOR_TEXTO, 48, 1, 38)

    draw.line([(72, 978), (ANCHO - 72, 978)], fill=_COLOR_BORDE, width=2)
    pie_url = f"hayminga.org/evento/{ev['id']}" if ev.get("id") else "hayminga.org"
    draw.text((72, 998), pie_url, fill=_COLOR_TIERRA, font=f_pie)
    num_txt = f"{indice}/{total}"
    bbox = draw.textbbox((0, 0), num_txt, font=f_pie)
    draw.text((ANCHO - 72 - (bbox[2] - bbox[0]), 998), num_txt, fill=_COLOR_TEXTO_SUAVE, font=f_pie)
    return img


def render_placa_cierre() -> Image.Image:
    img = Image.new("RGB", (ANCHO, ALTO), _COLOR_TIERRA_OSCURO)
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, ANCHO, 22], fill=_COLOR_TIERRA_CLARO)

    f_logo = _cargar_fuente(42, bold=True)
    f_h1 = _cargar_fuente(66, bold=True)
    f_body = _cargar_fuente(34, bold=False)
    f_cta = _cargar_fuente(32, bold=True)

    draw.text((80, 95), "hayminga.org", fill=_COLOR_PAJA, font=f_logo)
    draw.text(
        (80, 210),
        "¿Organizás un taller,\ncurso o minga?",
        fill=_COLOR_BLANCO,
        font=f_h1,
        spacing=16,
    )
    draw.text(
        (80, 440),
        "Etiquetá a @hayminga o usá #hayminga\nen tu publicación y lo sumamos gratis\na la agenda nacional.",
        fill=_COLOR_PAJA,
        font=f_body,
        spacing=14,
    )
    draw.text(
        (80, 650),
        "También podés enviarlo por WhatsApp o mail\ndesde hayminga.org (link en la bio).",
        fill=_COLOR_BORDE,
        font=f_body,
        spacing=12,
    )

    _dibujar_pill(
        draw, 80, 840, "Agenda completa y Directorio en hayminga.org",
        _COLOR_TIERRA_CLARO, _COLOR_BLANCO, f_cta,
    )
    return img


def armar_caption(eventos: list[dict], hoy: date) -> str:
    lineas = [
        f"Agenda de bioconstrucción en Argentina ({hoy.day} de {_MESES[hoy.month - 1]}) 🌿",
        "",
    ]
    for ev in eventos:
        donde = "Virtual" if ev.get("es_virtual") else (ev.get("provincia") or "Argentina")
        users = []
        user = (ev.get("username") or "").lstrip("@").strip()
        if user:
            users.append(user)
        for u_extra in ev.get("_usernames_extra") or []:
            if u_extra and u_extra not in users:
                users.append(u_extra)
        mencion = " (" + " ".join(f"@{u}" for u in users) + ")" if users else ""
        lineas.append(f"• {_fecha_corta(ev)} · {donde} — {ev['nombre']}{mencion}")

    lineas.extend([
        "",
        "📍 Mapa, fechas y links en hayminga.org (link en bio).",
        "¿Organizás un taller o minga? Etiquetá a @hayminga o usá #hayminga cuando lo publiques, o mandanos el flyer por WhatsApp o mail desde la web.",
        "",
        _HASHTAGS_CARRUSEL,
    ])
    return "\n".join(lineas)


def generar_carrusel(
    eventos: list[dict],
    repo_root: Path,
    hoy: date | None = None,
    descargar_flyers: bool = True,
) -> dict:
    """Genera las placas JPEG en `assets/ig-carrusel/actual/` y escribe `manifest.json`.
    Cuando `descargar_flyers=True` (producción), saltea eventos sin flyer
    descargable para no publicar placas vacías en Instagram."""
    hoy = hoy or date.today()
    candidatos = seleccionar_eventos_carrusel(eventos, hoy=hoy, max_eventos=None)
    out_dir = repo_root / "assets" / "ig-carrusel" / "actual"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Limpiar placas viejas para mantener el repo liviano
    for viejo in out_dir.glob("placa-*.jpg"):
        viejo.unlink()

    elegidos_con_flyer: list[tuple[dict, Image.Image | None]] = []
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
            "clave": clave_semana(hoy),
            "generado": hoy.isoformat(),
            "caption": "",
            "placas": [],
            "eventos_count": 0,
        }
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return manifest

    total_placas = len(elegidos) + 2  # portada calendario + eventos + cierre
    placas_meta: list[dict] = []

    def _guardar(img: Image.Image, num: int, username: str = "") -> None:
        nombre = f"placa-{num:02d}.jpg"
        img.save(out_dir / nombre, format="JPEG", quality=90, optimize=True)
        placas_meta.append({
            "archivo": nombre,
            "url": f"{BASE_URL}/assets/ig-carrusel/actual/{nombre}",
            "username": username,
        })

    _guardar(render_placa_portada(elegidos, hoy), 1)
    for idx, (ev, flyer) in enumerate(elegidos_con_flyer, start=2):
        user = (ev.get("username") or "").lstrip("@").strip()
        _guardar(render_placa_evento(ev, idx, total_placas, flyer=flyer), idx, username=user)
    _guardar(render_placa_cierre(), total_placas)

    manifest = {
        "clave": clave_semana(hoy),
        "generado": hoy.isoformat(),
        "caption": armar_caption(elegidos, hoy),
        "placas": placas_meta,
        "eventos_count": len(elegidos),
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Genera placas JPEG y manifest del carrusel semanal de @hayminga")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="Raíz del repositorio",
    )
    args = parser.parse_args()
    service = get_service()
    eventos = cargar_eventos_publicos(service)
    manifest = generar_carrusel(eventos, Path(args.repo_root))
    print(
        f"[generar_carrusel_ig] {manifest['clave']}: "
        f"{manifest['eventos_count']} evento(s), {len(manifest['placas'])} placa(s) JPEG generada(s)"
    )


if __name__ == "__main__":
    main()
