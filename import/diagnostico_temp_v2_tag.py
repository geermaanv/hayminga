import json
import os
import requests

key = os.environ["HIKERAPI_KEY"]
headers = {"x-access-key": key}


def probar(username):
    print(f"=== {username} ===")
    resp = requests.get(
        "https://api.hikerapi.com/v1/user/by/username",
        params={"username": username},
        headers=headers,
        timeout=20,
    )
    print(f"by/username status={resp.status_code}")
    if resp.status_code != 200:
        print(resp.text[:300])
        return
    user_id = resp.json().get("pk")
    print(f"user_id={user_id}")

    resp = requests.get(
        "https://api.hikerapi.com/v2/user/tag/medias",
        params={"user_id": user_id},
        headers=headers,
        timeout=30,
    )
    print(f"tag/medias status={resp.status_code}")
    if resp.status_code != 200:
        print(resp.text[:500])
        return

    data = resp.json()
    print(f"top-level keys: {list(data.keys())}")
    items = (data.get("response") or {}).get("items") or []
    print(f"n items: {len(items)}, next_page_id: {data.get('next_page_id')}")
    if items:
        item = items[0]
        print(f"item keys: {sorted(item.keys())}")
        print(f"code={item.get('code')}")
        print(f"media_type={item.get('media_type')}")
        print(f"has caption dict: {isinstance(item.get('caption'), dict)}")
        print(f"has caption_text str: {'caption_text' in item}")
        print(f"has taken_at: {'taken_at' in item}, has taken_at_ts: {'taken_at_ts' in item}")
        print(f"has image_versions2: {'image_versions2' in item}")
        print(f"has thumbnail_url: {'thumbnail_url' in item}")
        if item.get("image_versions2"):
            iv2 = item["image_versions2"]
            print(f"image_versions2 keys: {sorted(iv2.keys())}")
            print(f"has candidates: {'candidates' in iv2}")
        if item.get("user"):
            print(f"user.username={item['user'].get('username')}")
        print("RAW ITEM (truncated 2000):")
        print(json.dumps(item, default=str)[:2000])


for u in ["natgeo", "nasa", "hayminga"]:
    try:
        probar(u)
    except Exception as e:
        print(f"error con {u}: {e}")
    print()
