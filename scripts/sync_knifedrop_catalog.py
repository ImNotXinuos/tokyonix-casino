#!/usr/bin/env python3
"""Mirror the public KnifeDrop case catalogue metadata and transparent item cutouts.

The app stores only compact metadata and HTTPS CDN URLs. Image bytes stay on the
KnifeDrop CDN, so catalogue sync does not add load to the TOKYONIX API or repo.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://knifedrop.win"
OUT = Path("data/knifedrop_catalog.json")
HEADERS = {"User-Agent": "TOKYONIX-Catalog-Sync/1.0 (+https://github.com/ImNotXinuos/tokyonix-casino)"}
TIMEOUT = 12
KNIFE_MODELS = {
    "bayonet", "m9 bayonet", "karambit", "butterfly", "kunai", "tanto",
    "scorpion", "jkommando", "jkommando", "flip", "kukri", "stiletto",
    "dual daggers", "daggers", "fang", "machete", "tactical knife",
    "kukri", "jkommando", "jkommando",
}
RARITY_FACTORS = {
    "Rare": 1000, "Epic": 500, "Legendary": 200, "Arcane": 50, "Nameless": 5,
}
PERCENT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
PRICE_RE = re.compile(r"(\d[\d\s\u00a0]*)\s*(?:GOLD|G)\b", re.I)


def get(url: str) -> BeautifulSoup:
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def slug_id(url: str) -> str:
    slug = urlparse(url).path.rstrip("/").split("/")[-1].lower()
    slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_")
    return "kd_" + slug[:48]


def parse_item_alt(alt: str):
    value = re.sub(r"\s+", " ", (alt or "").strip())
    value = re.sub(r"\s+(?:StatTrack|ST)\s*$", "", value, flags=re.I)
    match = re.match(r"""^(.+?)\s+["'“](.+?)["'”]""", value)
    if match:
        model, skin = match.group(1).strip(), match.group(2).strip()
    else:
        bits = value.split(" ", 1)
        if len(bits) != 2:
            return None
        model, skin = bits[0].strip(), bits[1].strip()
    if not model or not skin:
        return None
    return model, skin


def classify(model: str) -> str:
    key = model.casefold().strip()
    if any(token in key for token in ("sticker", "наклей")):
        return "sticker"
    if any(token in key for token in ("charm", "keychain", "брел")):
        return "charm"
    if any(token in key for token in ("glove", "перчат")):
        return "glove_skin"
    if key in KNIFE_MODELS or any(token in key for token in ("bayonet", "karambit", "dagger", "kukri", "knife")):
        return "knife_skin"
    return "weapon_skin"


def rarity_for(chance: float) -> str:
    if chance >= 5:
        return "Rare"
    if chance >= 2:
        return "Epic"
    if chance >= 0.5:
        return "Legendary"
    return "Arcane"


def nearby_text(img) -> str:
    node = img
    best = ""
    for _ in range(6):
        if node is None:
            break
        text = re.sub(r"\s+", " ", node.get_text(" ", strip=True))
        if text and (not best or len(text) < len(best)):
            best = text
        if "%" in text:
            return text
        node = node.parent
    return best


def extract_price(soup: BeautifulSoup) -> int:
    text = soup.get_text(" ", strip=True)
    h1 = soup.find("h1")
    if h1:
        parent = h1.parent
        near = parent.get_text(" ", strip=True) if parent else ""
        match = PRICE_RE.search(near)
        if match:
            return int(re.sub(r"\D", "", match.group(1)) or "0")
        start = text.find(h1.get_text(" ", strip=True))
        if start >= 0:
            tail = text[start + len(h1.get_text(" ", strip=True)):start + 180]
            match = PRICE_RE.search(tail) or re.search(r"(\d[\d\s\u00a0]*)", tail)
            if match:
                return int(re.sub(r"\D", "", match.group(1)) or "0")
    match = PRICE_RE.search(text[:500])
    return int(re.sub(r"\D", "", match.group(1)) or "0") if match else 0


def extract_case(page_url: str, link_title: str) -> dict | None:
    soup = get(page_url)
    heading = soup.find("h1")
    case_name = heading.get_text(" ", strip=True) if heading else link_title
    case_id = slug_id(page_url)
    case_price = extract_price(soup)

    items_by_url = {}
    inside_heading = next((tag for tag in soup.find_all(["h2", "h3", "h4"])
                           if tag.get_text(" ", strip=True).casefold().startswith("что внутри")), None)
    inside_root = inside_heading
    while inside_root is not None and len(inside_root.find_all("img")) < 5:
        inside_root = inside_root.parent
    source_images = inside_root.find_all("img") if inside_root is not None else soup.find_all("img")
    for img in source_images:
        alt = img.get("alt", "").strip()
        parsed = parse_item_alt(alt)
        src = img.get("src") or img.get("data-src") or img.get("data-lazy-src")
        if not parsed or not src:
            continue
        image_url = urljoin(page_url, src)
        if not image_url.startswith("https://"):
            continue
        model, skin = parsed
        if case_name.casefold() in alt.casefold():
            continue
        context = nearby_text(img)
        chance_match = PERCENT_RE.search(context)
        chance = float(chance_match.group(1).replace(",", ".")) if chance_match else 0.0
        item_type = classify(model)
        record = {
            "name": f"{model} · {skin}",
            "game_model": model,
            "skin_name": skin,
            "item_type": item_type,
            "rarity": rarity_for(chance) if item_type != "knife_skin" else "Arcane",
            "image_url": image_url,
            "source_chance": chance,
        }
        old = items_by_url.get(image_url)
        if old is None or (not old["source_chance"] and chance):
            items_by_url[image_url] = record

    items = list(items_by_url.values())
    if not items:
        print(f"WARNING: no item cutouts parsed from {page_url}", file=sys.stderr)
        return None
    if not any(x["item_type"] != "knife_skin" for x in items):
        print(f"WARNING: no non-knife items in {page_url}; skipping unsupported all-knife case", file=sys.stderr)
        return None

    # A knife pool remains below 2% in TOKYONIX. Individual knife weights retain
    # their relative source rarity; ordinary items retain relative source odds.
    knife_items = [x for x in items if x["item_type"] == "knife_skin"]
    normal_items = [x for x in items if x["item_type"] != "knife_skin"]
    knife_weight = 100 if knife_items else 0  # 1.00%, never 2% or higher

    rarity_totals = defaultdict(float)
    for item in normal_items:
        rarity_totals[item["rarity"]] += max(item["source_chance"], 0.01)
    remaining = 10000 - knife_weight
    total_normal = sum(rarity_totals.values())
    odds = {}
    if total_normal:
        assigned = 0
        ordered = [r for r in RARITY_FACTORS if rarity_totals.get(r, 0)]
        for rarity in ordered[:-1]:
            value = max(1, round(remaining * rarity_totals[rarity] / total_normal))
            odds[rarity] = value
            assigned += value
        if ordered:
            odds[ordered[-1]] = max(1, remaining - assigned)
    for item in items:
        item["drop_weight"] = max(1, round(max(item["source_chance"], 0.01) * 1000))
        item.pop("source_chance", None)

    hero = None
    for img in soup.find_all("img"):
        if (img.get("alt") or "").strip().casefold() == case_name.casefold():
            src = img.get("src") or img.get("data-src") or img.get("data-lazy-src")
            if src:
                hero = urljoin(page_url, src)
                break

    return {
        "id": case_id,
        "name": case_name,
        "art_key": case_id,
        "image_url": hero or "",
        "price": case_price,
        "enabled": case_price > 0,
        "knife_weight": knife_weight,
        "odds": odds,
        "source_url": page_url,
        "items": items,
    }


def main():
    home = get(BASE)
    links = {}
    for a in home.select('a[href^="/cases/"]'):
        href = urljoin(BASE, a.get("href", ""))
        title = a.get_text(" ", strip=True)
        if href.startswith(BASE + "/cases/"):
            links[href] = title or href.rsplit("/", 1)[-1]

    if not links:
        raise SystemExit("KnifeDrop case list was empty; refusing to write an empty catalogue.")

    cases = []
    failures = []
    # A small bounded pool keeps the sync quick without hammering the source.
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(extract_case, url, title): url for url, title in links.items()}
        for future in as_completed(futures):
            url = futures[future]
            try:
                case = future.result()
                if case:
                    cases.append(case)
                else:
                    failures.append(url)
            except Exception as exc:
                failures.append(f"{url}: {exc}")
                print(f"ERROR {url}: {exc}", file=sys.stderr)

    item_count = sum(len(c["items"]) for c in cases)
    if not cases or item_count < 20:
        raise SystemExit(f"Only {len(cases)} cases / {item_count} items parsed; refusing partial catalogue.")
    # Do not silently publish an incomplete catalogue after a transient block.
    if failures and len(failures) > max(2, int(len(links) * 0.10)):
        raise SystemExit(f"{len(failures)} of {len(links)} case pages failed; refusing partial catalogue.")

    payload = {
        "source": BASE,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "case_count": len(cases),
        "item_count": item_count,
        "cases": cases,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(cases)} cases and {item_count} unique 2D item images to {OUT}")


if __name__ == "__main__":
    main()
