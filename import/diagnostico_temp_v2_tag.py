import json
import os
import requests

key = os.environ["HIKERAPI_KEY"]
headers = {"x-access-key": key}

resp = requests.get(
    "https://api.hikerapi.com/v1/user/by/username",
    params={"username": "hayminga"},
    headers=headers,
    timeout=20,
)
resp.raise_for_status()
user_id = resp.json().get("pk")
print(f"user_id={user_id}")

resp = requests.get(
    "https://api.hikerapi.com/v2/user/tag/medias",
    params={"user_id": user_id},
    headers=headers,
    timeout=30,
)
print(f"status={resp.status_code}")
print("BODY (truncated 1500):")
print(resp.text[:1500])

if resp.status_code == 200:
    data = resp.json()
    print(f"top-level type: {type(data)}")
    if isinstance(data, dict):
        print(f"top-level keys: {list(data.keys())}")
        items = data.get("items") or (data.get("response") or {}).get("items")
    else:
        items = data
    print(f"n items: {len(items) if items else 0}")
    if items:
        item = items[0]
        print(f"item keys: {sorted(item.keys())}")
        print(f"code={item.get('code')}")
        print(f"has thumbnail_url: {'thumbnail_url' in item}")
        print(f"has caption_text: {'caption_text' in item}")
        print(f"caption type: {type(item.get('caption'))}")
        print(f"has taken_at_ts: {'taken_at_ts' in item}")
        print(f"has taken_at: {'taken_at' in item}")
        print(f"has image_versions2: {'image_versions2' in item}")
        print(f"has user: {'user' in item}")
        if item.get("user"):
            print(f"user.username={item['user'].get('username')}")
        print(f"has location: {'location' in item}")
        print("RAW ITEM (truncated 1500):")
        print(json.dumps(item, default=str)[:1500])

# Probar con otra cuenta bien conocida y activa (para descartar que sea
# un problema puntual de la cuenta @hayminga)
resp2 = requests.get(
    "https://api.hikerapi.com/v1/user/by/username",
    params={"username": "bioconstruccionargentina"},
    headers=headers,
    timeout=20,
)
print(f"--- segunda cuenta ---")
print(f"status (by/username)={resp2.status_code}")
if resp2.status_code == 200:
    uid2 = resp2.json().get("pk")
    print(f"user_id2={uid2}")
    resp3 = requests.get(
        "https://api.hikerapi.com/v2/user/tag/medias",
        params={"user_id": uid2},
        headers=headers,
        timeout=30,
    )
    print(f"status2={resp3.status_code}")
    print(resp3.text[:800])
