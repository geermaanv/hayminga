"""
limpiar_imagenes_descartadas.py
Uno-off: mueve a la papelera de Drive (recuperable 30 días, no borrado
permanente) las imágenes subidas para eventos que terminaron
Estado=descartado — ver ROADMAP.md, 11/2026.

La imagen se sube a Drive apenas se extrae el evento (hiker_pipeline.py),
antes de saber si es un repost/duplicado de algo ya guardado. Medido en
producción (27/11): 134 de 320 imágenes subidas (42%) terminan en un
evento descartado, nunca usadas en el sitio. Esto no ataca la causa
(reordenar el pipeline para chequear duplicado antes de subir es más
riesgoso) — solo limpia lo ya acumulado, y se puede volver a correr
cada tanto.

Dry-run por default: solo cuenta y lista. --escribir manda cada imagen
a la papelera vía Code.gs (acción borrar_imagen_drive, mismo secreto
que subir_imagen) y limpia la celda `img` de esa fila para no dejar un
link apuntando a un archivo ya borrado.
"""
import argparse
import json
import os
import re

import requests

from src.sheets import COLUMNS, SHEET_NAME, SPREADSHEET_ID, get_service

_PATRON_FILE_ID = re.compile(r"[?&]id=([a-zA-Z0-9_-]+)")

_COL_NOMBRE = COLUMNS.index("Nombre")
_COL_IMG = COLUMNS.index("img")
_COL_ID = COLUMNS.index("Id")
_COL_ESTADO = COLUMNS.index("Estado")


def _file_id_de(img_url: str) -> str | None:
    m = _PATRON_FILE_ID.search(img_url or "")
    return m.group(1) if m else None


def candidatos(service=None) -> list[dict]:
    """Filas Estado=descartado con imagen ya subida a Drive. `fila` incluye
    el offset de header (fila 2 = primera fila de datos) para poder
    limpiar la celda `img` después."""
    service = service or get_service()
    values = (
        service.spreadsheets().values()
        .get(spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!A2:Y")
        .execute()
    ).get("values", [])

    salida = []
    for i, row in enumerate(values):
        row = (row + [""] * len(COLUMNS))[:len(COLUMNS)]
        if (row[_COL_ESTADO] or "").strip().lower() != "descartado":
            continue
        img = row[_COL_IMG] or ""
        if "drive.google.com" not in img:
            continue
        file_id = _file_id_de(img)
        if not file_id:
            continue
        salida.append({
            "fila": i + 2,
            "id_evento": row[_COL_ID],
            "nombre": row[_COL_NOMBRE],
            "file_id": file_id,
        })
    return salida


def _borrar_imagen_drive(file_id: str) -> bool:
    apps_script_url = os.environ["APPS_SCRIPT_URL"]
    secreto = os.environ["APPS_SCRIPT_SHARED_SECRET"]
    resp = requests.post(
        apps_script_url,
        headers={"Content-Type": "text/plain"},
        data=json.dumps({"accion": "borrar_imagen_drive", "secreto": secreto, "file_id": file_id}),
        timeout=30,
    )
    data = resp.json()
    return bool(data.get("success") and data.get("ok"))


def limpiar(escribir: bool = False, limite: int = 0):
    service = get_service()
    filas = candidatos(service)
    print(f"[limpiar_imagenes_descartadas] {len(filas)} imagen(es) de eventos descartados en Drive")
    if not filas:
        return

    a_procesar = filas[:limite] if limite else filas
    if limite and len(filas) > limite:
        print(f"[limpiar_imagenes_descartadas] procesando solo las primeras {limite} (--limite)")

    if not escribir:
        for f in a_procesar:
            print(f"  · fila {f['fila']} ({f['nombre']}) — file_id {f['file_id']}")
        print("[limpiar_imagenes_descartadas] dry-run — correr con --escribir para borrar de verdad.")
        return

    borradas = 0
    for f in a_procesar:
        if _borrar_imagen_drive(f["file_id"]):
            service.spreadsheets().values().update(
                spreadsheetId=SPREADSHEET_ID, range=f"{SHEET_NAME}!M{f['fila']}",
                valueInputOption="RAW", body={"values": [[""]]},
            ).execute()
            borradas += 1
        else:
            print(f"  · fila {f['fila']} ({f['nombre']}) — NO se pudo borrar (file_id {f['file_id']})")
    print(f"[limpiar_imagenes_descartadas] {borradas}/{len(a_procesar)} imagen(es) movidas a la papelera")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--escribir", action="store_true", help="Borra de verdad (default: dry-run, solo lista).")
    parser.add_argument("--limite", type=int, default=0, help="Tope de imágenes a procesar (0 = todas).")
    args = parser.parse_args()
    limpiar(escribir=args.escribir, limite=args.limite)


if __name__ == "__main__":
    main()
