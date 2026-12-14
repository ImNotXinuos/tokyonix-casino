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
_COLLECTION_IMAGES = {}
_COLLECTION_CATALOG = {}
_REMBG_SESSION = None

def request_json(params):
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=35) as response:
        return json.loads(response.read().decode("utf-8"))

def normalize(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).strip()


RARITIES = {
    "rare": "Rare", "epic": "Epic",
    "legendary": "Legendary", "arcane": "Arcane", "nameless": "Nameless",
    "mythical": "Nameless", "mythic": "Nameless", "arcade": "Arcane",
}
WEAPON_MODELS = {
    "g22", "tec9", "tec 9", "f s", "five seven", "mp5", "ump45", "p350",
    "famas", "m40", "fn fal", "fnfal", "fabm", "berettas", "akr", "akr12",
    "akr 12", "m4", "m4a1", "m16", "m60", "m110", "p90", "desert eagle",
    "usp", "mac10", "mac 10", "spas", "val", "awm", "mp7", "mp9", "mp4",
    "mp7", "mp9", "m4a1", "m4a1 s", "m4a1s", "m16", "m249", "aug",
    "tavor", "sm1014", "sm 1014", "fn fal", "akimbo uzi", "uzi",
    "tec-9", "tec 9", "m40", "m60", "m110", "p90", "g22", "p350",
    "mac 10", "mac10", "fabm", "f/s", "f s", "famas", "mp5", "mp7",
    "ump45", "usp", "val", "spas", "awm", "desert eagle", "berettas",
}
KNIFE_MODELS = {
    "kunai", "karambit", "m9 bayonet", "butterfly", "flip knife",
    "scorpion", "tanto", "dual daggers", "jkommando", "j kommando",
    "fang", "kukri", "stiletto", "sting", "mantis", "sawed off", "jkommando",
}

def _clean_wiki_line(line):
    line = re.sub(r"<!--.*?-->", " ", line)
    line = re.sub(r"<ref[^>]*>.*?</ref>", " ", line, flags=re.I)
    line = re.sub(r"<[^>]+>", " ", line)
    line = re.sub(r"\{\{[^{}]*\}\}", " ", line)
    line = re.sub(r"\[\[([^|\]]+\|)?([^\]]+)\]\]", r"\2", line)
    line = re.sub(r"'''?", "", line)
    return line.strip(" *#;|!{}[] \t")

def parse_collection_items(page_title, case_id):
    payload = request_json({"action":"parse","page":page_title,"prop":"wikitext","format":"json"})
    parsed = payload.get("parse") or {}
    wikitext = parsed.get("wikitext") or ""
    if isinstance(wikitext, dict):
        wikitext = wikitext.get("*", "")
    if not wikitext:
        print(f"[COLLECTION] No wikitext for {page_title}", file=sys.stderr, flush=True)
        return []

    category = None
    rarity = None
    found = []
    item_pattern = re.compile(r'([A-Za-z0-9][A-Za-z0-9 &/().+_-]{0,38}?)\s+["“]([^"”]+)["”](?:\s+([A-Za-z0-9 -]+))?')
    for raw in wikitext.splitlines():
        heading = re.match(r"^(={2,5})\s*(.*?)\s*\1\s*$", raw.strip())
        if heading:
            label = normalize(heading.group(2))
            if label in RARITIES:
                rarity = RARITIES[label]
                continue
            if label in {"common", "uncommon"}:
                rarity = None
                continue
            if any(word in label for word in ("sticker",)):
                category = "sticker"
                rarity = None
                continue
            if "charm" in label or "chibi" in label:
                category = "charm"
                rarity = None
                continue
            if "knife" in label or "kunai" in label or "karambit" in label or "tanto" in label:
                category = "knife_skin"
                rarity = "Arcane"
                continue
            if "skin" in label or label in {"content", "battle pass content", "collection content"}:
                category = "weapon_skin"
                rarity = None
                continue
            if any(word in label for word in ("glove", "graffiti", "shield", "frame", "agent", "grenade")):
                category = None
                rarity = None
                continue
            continue

        if not category or not rarity:
            continue
        line = _clean_wiki_line(raw)
        if not line or line.startswith(("|", "!", "{", "}", "==")):
            continue
        match = item_pattern.search(line)
        if not match:
            continue
        model = re.sub(r"\s+", " ", match.group(1)).strip()
        skin = re.sub(r"\s+", " ", match.group(2) + (" " + (match.group(3) or "").strip() if match.group(3) else "")).strip()
        model_key = normalize(model)
        if category == "weapon_skin":
            if model_key not in WEAPON_MODELS:
                continue
            if model_key == "fnfal":
                model = "FN FAL"
            elif model_key == "tec9":
                model = "TEC-9"
            elif model_key == "akr":
                model = "AKR"
            elif model_key == "akr 12":
                model = "AKR12"
            elif model_key == "f s":
                model = "F/S"
            elif model_key == "mac10":
                model = "MAC10"
        elif category == "knife_skin":
            if model_key not in KNIFE_MODELS:
                continue
            if model_key == "j kommando":
                model = "jKommando"
        elif category == "charm":
            if model_key not in {"charm", "chibi"}:
                continue
            model = "Charm"
        elif category == "sticker":
            if model_key != "sticker":
                continue
            model = "Sticker"

        found.append({
            "id": "", "case_id": case_id, "collection": page_title.replace("_", " "),
            "game_model": model, "skin_name": skin, "type": category,
            "rarity": rarity, "drop_weight": 100, "wiki_page": page_title,
            "wiki_search": f"{model} {skin}",
        })
    return found

def expand_collection_catalog(source):
    # Fandom collections are shared source catalogs only. Every case receives
    # the same proportional mix of all available rarity tiers.
    items = list(source.get("items", []))
    seen = {(normalize(x["game_model"]), normalize(x["skin_name"])) for x in items}
    for group in source.get("collection_sources", []):
        for page_title in group.get("pages", []):
            try:
                extracted = parse_collection_items(page_title, "pool")
                added = 0
                for item in extracted:
                    key = (normalize(item["game_model"]), normalize(item["skin_name"]))
                    if key in seen:
                        continue
                    seen.add(key)
                    item["id"] = "pool-" + normalize(item["game_model"] + " " + item["skin_name"]).replace(" ", "-")[:100].strip("-")
                    items.append(item)
                    added += 1
                print(f"[COLLECTION SOURCE] {page_title}: {added} new supported drops", flush=True)
            except Exception as exc:
                print(f"[COLLECTION SOURCE] SKIP {page_title}: {exc}", file=sys.stderr, flush=True)

    # Normalize English and Russian source labels into canonical rarity tiers.
    rarity_order = ["Rare", "Epic", "Legendary", "Arcane", "Nameless"]
    rarity_aliases = {
        "rare":"Rare", "редкий":"Rare", "редкая":"Rare", "редкое":"Rare",
        "epic":"Epic", "эпический":"Epic", "эпическая":"Epic", "эпическое":"Epic",
        "legendary":"Legendary", "легендарный":"Legendary", "легендарная":"Legendary", "легендарное":"Legendary",
        "arcane":"Arcane", "тайный":"Arcane", "тайная":"Arcane", "тайное":"Arcane",
        "nameless":"Nameless", "mythical":"Nameless", "mythic":"Nameless",
        "мифический":"Nameless", "мифическая":"Nameless", "мифическое":"Nameless",
        "безымянный":"Nameless", "безымянная":"Nameless", "безымянное":"Nameless",
    }
    grouped = {}
    for item in items:
        rarity = rarity_aliases.get(normalize(item.get("rarity", "Rare")))
        if rarity not in rarity_order:
            continue
        item["rarity"] = rarity
        collection = str(item.get("collection") or item.get("wiki_page") or "Unknown")
        grouped.setdefault(rarity, {}).setdefault(collection, []).append(item)

    assigned = []
    for rarity in rarity_order:
        collections = grouped.get(rarity, {})
        queues = [collections[key] for key in sorted(collections)]
        sequence = []
        while any(queues):
            next_queues = []
            for queue in queues:
                if queue:
                    sequence.append(queue.pop(0))
                if queue:
                    next_queues.append(queue)
            queues = next_queues
        # Rotate the starting case by rarity so collection order cannot favor
        # one case. Within each tier, case counts differ by at most one.
        case_ids = list(source["cases"])
        rarity_offset = rarity_order.index(rarity) % len(case_ids)
        for index, item in enumerate(sequence):
            case_id = case_ids[(index + rarity_offset) % len(case_ids)]
            item["case_id"] = case_id
            slug = normalize(item["game_model"] + " " + item["skin_name"]).replace(" ", "-")
            item["id"] = f"{case_id}-{slug}"[:110].strip("-")
            assigned.append(item)

    _COLLECTION_CATALOG.clear()
    for item in assigned:
        _COLLECTION_CATALOG.setdefault(item["wiki_page"].replace("_", " "), []).append(item)

    counts = {case_id: sum(1 for item in assigned if item["case_id"] == case_id) for case_id in source["cases"]}
    rarity_counts = {
        case_id: {rarity: sum(1 for item in assigned if item["case_id"] == case_id and item["rarity"] == rarity)
                  for rarity in rarity_order}
        for case_id in source["cases"]
    }
    for rarity in rarity_order:
        tier_counts = [rarity_counts[case_id][rarity] for case_id in source["cases"]]
        if sum(tier_counts) >= len(source["cases"]) and max(tier_counts) - min(tier_counts) > 1:
            raise SystemExit(f"Unbalanced {rarity} distribution across cases: {tier_counts}")
    minimums = source.get("minimum_case_items", {})
    for case_id in source["cases"]:
        minimum = int(minimums.get(case_id, 25))
        if counts.get(case_id, 0) < minimum:
            raise SystemExit(f"Mixed catalog produced only {counts.get(case_id, 0)} drops for {case_id}; minimum is {minimum}. Refusing an incomplete case pool.")
    if len(assigned) <= 100:
        raise SystemExit(f"Only {len(assigned)} verified catalog entries found; refusing to publish a small catalog.")

    source["items"] = assigned
    print("[BALANCED CASE COUNTS] " + ", ".join(f"{key}={counts[key]}" for key in source["cases"]), flush=True)
    for case_id in source["cases"]:
        print("[RARITY DISTRIBUTION] " + case_id + ": " + ", ".join(f"{rarity}={rarity_counts[case_id][rarity]}" for rarity in rarity_order), flush=True)
    print("[SOURCE COLLECTIONS] " + str(sum(len(group.get("pages", [])) for group in source.get("collection_sources", []))), flush=True)
    return source

def find_file(item):
    wanted_skin = normalize(item["skin_name"])
    skin_tokens = set(wanted_skin.split())
    model_tokens = set(normalize(item["game_model"]).split())
    collection_title = item["wiki_page"].replace("_", " ")
    banned = {"logo", "icon", "banner", "background", "wallpaper", "poster", "collection", "skins", "skin", "preview", "render"}
    category_words = {
        "weapon_skin": {"charm", "sticker", "graffiti", "chibi", "gloves", "knife", "kunai", "tanto", "karambit", "dagger", "daggers"},
        "knife_skin": {"charm", "sticker", "graffiti", "chibi", "gloves", "rifle", "pistol", "shotgun", "smg"},
        "charm": {"sticker", "graffiti", "knife", "kunai", "tanto", "karambit", "dagger", "daggers", "gloves"},
        "sticker": {"charm", "graffiti", "knife", "kunai", "tanto", "karambit", "dagger", "daggers", "gloves"},
    }
    model_aliases = {
        "f s": {"five seven", "f s"},
        "tec 9": {"tec 9", "tec9"},
        "akr12": {"akr12", "akr 12"},
        "kunai": {"kunai", "jkommando", "j kommando"},
        "fn fal": {"fn fal", "fnfal"},
        "mac10": {"mac10", "mac 10"},
        "m4a1": {"m4a1", "m4 a1"},
        "berettas": {"berettas", "dual berettas"},
    }

    siblings = [
        candidate for candidate in _COLLECTION_CATALOG.get(collection_title, [])
        if normalize(candidate.get("skin_name", "")) == wanted_skin
    ]

    def score_title(title):
        actual = normalize(title.removeprefix("File:"))
        actual = re.sub(r"\b(png|jpg|jpeg|webp|gif)\b", " ", actual)
        tokens = set(actual.split())
        if tokens & banned or not skin_tokens or tokens & category_words.get(item["type"], set()):
            return -1
        # The complete finish name must match; partial names are never accepted.
        if not skin_tokens.issubset(tokens):
            return -1

        model_bonus = 0
        if item["type"] in {"weapon_skin", "knife_skin"}:
            aliases = model_aliases.get(normalize(item["game_model"]), {normalize(item["game_model"])})
            model_match = any(set(alias.split()).issubset(tokens) for alias in aliases if alias)
            if model_match:
                model_bonus = 2
            elif len(siblings) != 1:
                # A model-less filename is safe only when this finish is unique
                # on the exact collection page; otherwise it could be another weapon.
                return -1
        else:
            # Charm/sticker files often omit their category in the filename.
            # Accept a category-less title only when the exact finish is unique
            # across all supported items on this collection page.
            has_category = item["type"] in tokens
            if not has_category and len(siblings) != 1:
                return -1

        category_bonus = 0.8 if item["type"] in {"charm", "sticker"} and item["type"] in tokens else 0
        return 4 + model_bonus + category_bonus + SequenceMatcher(None, wanted_skin, actual).ratio()

    candidates = {}
    if collection_title not in _COLLECTION_IMAGES:
        payload = request_json({"action":"query","titles":collection_title,"prop":"images",
                                "imlimit":500,"format":"json"})
        page = next(iter(payload.get("query", {}).get("pages", {}).values()), {})
        _COLLECTION_IMAGES[collection_title] = [image.get("title","") for image in page.get("images", [])]
    for title in _COLLECTION_IMAGES[collection_title]:
        if title.lower().startswith("file:"):
            score = score_title(title)
            if score >= 0:
                candidates[title.casefold()] = (score, title)

    # Fallback to the File namespace only when the exact collection page has no
    # matching render. The same strict finish/category checks still apply.
    for query in (() if candidates else (item["wiki_search"], item["skin_name"])):
        payload = request_json({"action":"query","list":"search","srnamespace":6,
                                "srsearch":query,"srlimit":30,"format":"json"})
        for result in payload.get("query", {}).get("search", []):
            title = result.get("title", "")
            if title.lower().startswith("file:"):
                score = score_title(title)
                if score >= 0:
                    candidates[title.casefold()] = (score, title)
        time.sleep(0.15)

    ranked = sorted(candidates.values(), reverse=True)
    if not ranked:
        raise RuntimeError(f'No unambiguous matching Fandom render found for {item["game_model"]} "{item["skin_name"]}"')
    title = ranked[0][1]
    payload = request_json({"action":"query","titles":title,"prop":"imageinfo",
                            "iiprop":"url|mime|size","iiurlwidth":1200,"format":"json"})
    page = next(iter(payload.get("query", {}).get("pages", {}).values()), {})
    info = (page.get("imageinfo") or [{}])[0]
    url = info.get("thumburl") or info.get("url")
    if not url or info.get("mime") not in {"image/png","image/jpeg","image/webp","image/gif"}:
        raise RuntimeError(f"Fandom file is not a supported raster image: {title}")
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

    # Fast, conservative edge flood-fill for flat studio backgrounds.
    if spread <= 42:
        diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, bg)).convert("L")
        candidate = diff.point(lambda value: 255 if value <= 34 else 0)
        for point in points:
            if candidate.getpixel(point) == 255:
                ImageDraw.floodfill(candidate, point, 128, thresh=0)
        alpha_mask = candidate.point(lambda value: 0 if value == 128 else 255)
        alpha_mask = alpha_mask.filter(ImageFilter.GaussianBlur(0.65))
        bbox = alpha_mask.getbbox()
        kept = sum(1 for value in alpha_mask.getdata() if value > 32)
        if bbox and w*h*0.035 <= kept <= w*h*0.96:
            image.putalpha(alpha_mask)
            return image

    # Fandom also hosts renders on textured or gradient backdrops. Use a real
    # foreground segmentation model for those; never ship an opaque backdrop.
    try:
        from rembg import remove, new_session
        global _REMBG_SESSION
        if _REMBG_SESSION is None:
            _REMBG_SESSION = new_session("u2net")
        cutout = remove(image.convert("RGB"), session=_REMBG_SESSION).convert("RGBA")
        cutout_alpha = cutout.getchannel("A")
        bbox = cutout_alpha.getbbox()
        if not bbox:
            raise RuntimeError("AI background removal returned an empty silhouette")
        kept = sum(1 for value in cutout_alpha.getdata() if value > 32)
        if kept < w*h*0.025 or kept > w*h*0.97:
            raise RuntimeError("AI background removal failed silhouette sanity check")
        return cutout
    except Exception as exc:
        raise RuntimeError(f"background removal could not produce a safe transparent cutout: {exc}") from exc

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
    source = expand_collection_catalog(json.loads(INPUT.read_text(encoding="utf-8")))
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
            print(f'[{index}/{len(source["items"])}] OK {item["game_model"]} {item["skin_name"]} -> {file_title}', flush=True)
        except Exception as exc:
            failures.append(f'{item["game_model"]} "{item["skin_name"]}": {exc}')
            print(f'[{index}/{len(source["items"])}] FAIL {failures[-1]}', file=sys.stderr, flush=True)
    result_counts = {case_id: sum(1 for item in results if item["case_id"] == case_id) for case_id in source["cases"]}
    minimums = source.get("minimum_case_items", {})
    for case_id in source["cases"]:
        minimum = int(minimums.get(case_id, 25))
        if result_counts.get(case_id, 0) < minimum:
            raise SystemExit(f"Verified Fandom images for {case_id}: {result_counts.get(case_id, 0)}; minimum is {minimum}. Refusing incomplete case pool.")
    if len(results) <= 100:
        raise SystemExit(f"Only {len(results)} verified Fandom images imported; refusing to publish a small catalog.")
    manifest = {"source":source["source"],"license_note":source["license"],
                "items":results,"cases":source["cases"],"total":len(results),
                "case_counts":result_counts,"skipped_items":len(failures)}
    (OUT/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    (OUT/"ATTRIBUTION.md").write_text(
        "# Skin image attribution\n\n"
        "Images are sourced from the Standoff 2 Wiki on Fandom. Each image's exact File page, "
        "source collection page, and image URL are recorded in manifest.json. Fandom pages "
        "display community-content licensing (CC BY-SA); check each individual File page for "
        "specific attribution or a different license before redistributing.\n",encoding="utf-8")
    print(f"Imported {len(results)} transparent Fandom skin renders; skipped {len(failures)} ambiguous or unavailable items.")
    print("[VERIFIED COUNTS] " + ", ".join(f"{key}={result_counts[key]}" for key in source["cases"]))

if __name__ == "__main__":
    main()
