"""
TEMP - diagnóstico puntual, no forma parte del pipeline.
Llama a /g2/hashtag/medias para un par de hashtags y vuelca el JSON
crudo (recortado) para confirmar el campo de imagen real antes de
migrar fetch_hashtag_posts_recent/fetch_hashtag_posts. Borrar después
de usar.
"""
import json
import os
import requests

HASHTAGS = ["bioconstruccion", "quincha"]


def _key() -> str:
    key = os.environ.get("HIKERAPI_KEY")
    if not key:
        raise RuntimeError("HIKERAPI_KEY no configurada")
    return key


def main() -> None:
    for hashtag in HASHTAGS:
        print(f"\n===== #{hashtag} =====")
        resp = requests.get(
            "https://api.hikerapi.com/g2/hashtag/medias",
            params={"name": hashtag},
            headers={"x-access-key": _key()},
            timeout=30,
        )
        print(f"status: {resp.status_code}")
        if resp.status_code != 200:
            print(resp.text[:2000])
            continue
        data = resp.json()
        items = ((data.get("response") or {}).get("items")) or []
        print(f"next_page_id: {data.get('next_page_id')}")
        print(f"more_available: {(data.get('response') or {}).get('more_available')}")
        print(f"{len(items)} item(s) en la primera página")
        for i, item in enumerate(items):
            print(f"\n--- item {i}: media_type={item.get('media_type')} "
                  f"product_type={item.get('product_type')} code={item.get('code')} ---")
            # Campos clave para el parser nuevo, sin volcar el item entero
            # (puede traer arrays largos de video_versions/candidates).
            resumen = {
                k: item.get(k)
                for k in (
                    "code", "media_type", "product_type", "taken_at",
                    "carousel_media_count",
                )
                if k in item
            }
            print("resumen:", json.dumps(resumen, ensure_ascii=False))
            user = item.get("user") or {}
            print(f"  user.username: {user.get('username')!r} user.pk: {user.get('pk')!r} "
                  f"'username' in user: {'username' in user}")
            for campo in ("image_versions2", "thumbnail_url", "display_url"):
                if campo in item:
                    valor = item[campo]
                    print(f"  {campo} presente: {json.dumps(valor, ensure_ascii=False)[:500]}")
            if "carousel_media" in item:
                primero = (item.get("carousel_media") or [{}])[0]
                print(f"  carousel_media[0] keys: {list(primero.keys())}")
                for campo in ("image_versions2", "thumbnail_url", "display_url"):
                    if campo in primero:
                        print(f"    carousel_media[0].{campo}: "
                              f"{json.dumps(primero[campo], ensure_ascii=False)[:500]}")
            loc = item.get("location")
            if loc:
                print(f"  location: {json.dumps(loc, ensure_ascii=False)[:300]}")
            caption = (item.get("caption") or {}).get("text") if isinstance(item.get("caption"), dict) else None
            if caption:
                print(f"  caption.text (primeros 150): {caption[:150]!r}")


if __name__ == "__main__":
    main()
