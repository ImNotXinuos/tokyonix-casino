#!/usr/bin/env python3
"""Download transparent Standoff 2 skin renders from the Standoff 2 Fandom wiki."""
from __future__ import annotations
import json, re, sys, time, urllib.parse, urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "scripts" / "fandom_case_items.json"
OUT = ROOT / "static" / "next-engine" / "skins"
API = "https://standoff-2.fandom.com/api.php"
HEADERS = {"User-Agent": "TOKYONIX-PROJECT-SkinAssetImporter/1.0", "Accept": "application/json,image/*"}

def request_json(params):
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=35) as response:
        return json.loads(response.read().decode("utf-8"))

def normalize(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).strip()

def find_file(item):
    queries = [
        f'"{item["game_model"]}" "{item["skin_name"]}"',
        f'{item["game_model"]} {item["skin_name"]}',
        item["skin_name"],
    ]
    candidates = {}
    wanted = normalize(item["game_model"] + " " + item["skin_name"])
    for query in queries:
        payload = request_json({"action":"query","list":"search","srnamespace":6,
                                "srsearch":query,"srlimit":15,"format":"json"})
        for result in payload.get("query", {}).get("search", []):
            title = result.get("title", "")
            if not title.lower().startswith("file:"):
                continue
            actual = normalize(title.removeprefix("File:"))
            score = SequenceMatcher(None, wanted, actual).ratio()
            tokens = set(wanted.split())
            if tokens:
                score += 0.35 * len(tokens & set(actual.split())) / len(tokens)
            candidates[title.casefold()] = (score, title)
        time.sleep(0.18)
    ranked = sorted(candidates.values(), reverse=True)
    if not ranked or ranked[0][0] < 0.42:
        raise RuntimeError(f'No Fandom File page found for {item["game_model"]} "{item["skin_name"]}"')
    title = ranked[0][1]
    payload = request_json({"action":"query","titles":title,"prop":"imageinfo",
                            "iiprop":"url|mime|size","iiurlwidth":1200,"format":"json"})
    page = next(iter(payload.get("query", {}).get("pages", {}).values()), {})
    info = (page.get("imageinfo") or [{}])[0]
    url = info.get("thumburl") or info.get("url")
    if not url or not info.get("mime", "").startswith("image/"):
        raise RuntimeError(f"Fandom file has no usable image URL: {title}")
    return title, url, info.get("descriptionurl", "")

def download(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=45) as response:
        return response.read()

def background_to_alpha(image):
    image = ImageOps.exif_transpose(image).convert("RGBA")
    alpha = image.getchannel("A")
    if alpha.getextrema()[0] < 250:
        return image
    rgb = image.convert("RGB")
    w, h = rgb.size
    points = [(2,2),(w-3,2),(2,h-3),(w-3,h-3)]
    corners = [rgb.getpixel(point) for point in points]
    bg = tuple(int(median([p[channel] for p in corners])) for channel in range(3))
    spread = max(max(abs(p[c]-bg[c]) for c in range(3)) for p in corners)
    if spread > 42:
        raise RuntimeError("opaque source has non-uniform edge; refusing unsafe background removal")
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, bg)).convert("L")
    candidate = diff.point(lambda value: 255 if value <= 34 else 0)
    for point in points:
        if candidate.getpixel(point) == 255:
            ImageDraw.floodfill(candidate, point, 128, thresh=0)
    alpha_mask = candidate.point(lambda value: 0 if value == 128 else 255)
    alpha_mask = alpha_mask.filter(ImageFilter.GaussianBlur(0.65))
    bbox = alpha_mask.getbbox()
    if not bbox:
        raise RuntimeError("background removal erased complete image")
    kept = sum(1 for value in alpha_mask.getdata() if value > 32)
    if kept < w*h*0.035 or kept > w*h*0.96:
        raise RuntimeError("background removal result failed silhouette sanity check")
    image.putalpha(alpha_mask)
    return image

def prepare_image(raw, target):
    from io import BytesIO
    image = Image.open(BytesIO(raw))
    image.load()
    image = background_to_alpha(image)
    bbox = image.getchannel("A").getbbox()
    if not bbox:
        raise RuntimeError("empty transparent image")
    image = image.crop(bbox)
    canvas = Image.new("RGBA", (512,512), (0,0,0,0))
    image.thumbnail((460,460), Image.Resampling.LANCZOS)
    canvas.alpha_composite(image, ((512-image.width)//2,(512-image.height)//2))
    target.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(target, "PNG", optimize=True)

def main():
    source = json.loads(INPUT.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    results, failures = [], []
    for index, item in enumerate(source["items"], 1):
        target = OUT / (item["id"] + ".png")
        try:
            file_title, image_url, file_page = find_file(item)
            prepare_image(download(image_url), target)
            results.append({**item,"file":str(target.relative_to(ROOT)).replace("\\","/"),
                "image_url":"/static/next-engine/skins/"+target.name,
                "fandom_file":file_title,"fandom_file_page":file_page,
                "fandom_image_url":image_url,
                "source_page":"https://standoff-2.fandom.com/wiki/"+urllib.parse.quote(item["wiki_page"]),
                "attribution":"Standoff 2 Wiki (Fandom community contributors)",
                "license":source["license"]})
            print(f'[{index}/{len(source["items"])}] OK {item["game_model"]} {item["skin_name"]} -> {file_title}')
        except Exception as exc:
            failures.append(f'{item["game_model"]} "{item["skin_name"]}": {exc}')
            print(f'[{index}/{len(source["items"])}] FAIL {failures[-1]}', file=sys.stderr)
    if failures:
        raise SystemExit("Fandom skin import incomplete; refusing partial case pools:\n- " + "\n- ".join(failures))
    manifest = {"source":source["source"],"license_note":source["license"],
                "items":results,"cases":source["cases"],"total":len(results)}
    (OUT/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    (OUT/"ATTRIBUTION.md").write_text(
        "# Skin image attribution\n\n"
        "Images are sourced from the Standoff 2 Wiki on Fandom. Each image's exact File page, "
        "source collection page, and image URL are recorded in manifest.json. Fandom pages "
        "display community-content licensing (CC BY-SA); check each individual File page for "
        "specific attribution or a different license before redistributing.\n",encoding="utf-8")
    print(f"Imported {len(results)} transparent Fandom skin renders.")

if __name__ == "__main__":
    main()
