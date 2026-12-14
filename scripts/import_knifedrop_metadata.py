#!/usr/bin/env python3
"""Import exact KnifeDrop rarity IDs and per-item GOLD prices into the local catalogue."""
from __future__ import annotations
import json, re, statistics, time
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "frontend-next/public/skins/catalog.json"
BASE = "https://knifedrop.win"
RARITIES = {
    1: ("Common", "#8a8c99", "rgba(177,181,206,.2) 49.12%, rgba(202,208,246,.2) 97.22%"),
    2: ("Uncommon", "#2fa8dc", "rgba(42,147,192,.2) 50.52%, rgba(0,179,255,.2)"),
    3: ("Rare", "#6f86ff", "rgba(86,107,215,.2) 49.12%, rgba(52,85,255,.2) 97.22%"),
    4: ("Epic", "#9466f0", "rgba(105,64,186,.2) 45.94%, rgba(135,75,255,.2)"),
    5: ("Legendary", "#d86cf0", "rgba(192,57,219,.2) 52.37%, rgba(213,0,255,.2)"),
    6: ("Arcane", "#ef3f6b", "rgba(212,50,93,.2) 53.65%, rgba(255,0,66,.2)"),
    7: ("Nameless", "#f0b21c", "rgba(191,147,31,.2) 54.17%, rgba(255,185,0,.2)"),
}
ITEM_RE = re.compile(r'"name":"(.*?)","image":"(/assets/items/.*?)","rarity":(\d+),"price":(\d+),"chance":([0-9.]+)')

def fetch(url: str) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "knifedrop.win":
        raise ValueError(f"Refusing non-KnifeDrop URL: {url}")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; TOKYONIX catalogue metadata import)"})
    last_error = None
    for attempt in range(4):
        try:
            with urlopen(request, timeout=35) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as exc:
            last_error = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last_error}")

def next_flight_text(raw_html: str) -> str:
    chunks, marker, pos = [], 'self.__next_f.push([1,"', 0
    while True:
        start = raw_html.find(marker, pos)
        if start < 0:
            break
        quote_start = start + len("self.__next_f.push([1,")
        end, escaped = quote_start + 1, False
        while end < len(raw_html):
            char = raw_html[end]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                break
            end += 1
        if end >= len(raw_html):
            break
        try:
            chunks.append(json.loads(raw_html[quote_start:end + 1]))
        except (ValueError, TypeError):
            pass
        pos = end + 1
    return "".join(chunks)

def parse_case_page(url: str) -> list[dict]:
    payload = next_flight_text(fetch(url).decode("utf-8", errors="replace"))
    records = []
    for match in ITEM_RE.finditer(payload):
        name_raw, image_path, rarity_raw, price_raw, _chance = match.groups()
        try:
            name = json.loads('"' + name_raw + '"')
        except ValueError:
            name = name_raw.replace(r'\"', '"')
        rarity_id, price = int(rarity_raw), int(price_raw)
        if rarity_id in RARITIES and price > 0:
            records.append({"name": name, "image_path": image_path, "rarity_id": rarity_id, "price": price})
    if len(records) < 30:
        raise RuntimeError(f"Could not extract a complete item list from {url}: found {len(records)}")
    return records

def main() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    items = manifest.get("items")
    if not isinstance(items, list) or not items:
        raise RuntimeError("Catalogue has no item list")
    pages = sorted({page for item in items for page in item.get("source_pages", [])
                    if isinstance(page, str) and page.startswith(BASE + "/cases/")})
    if not pages:
        raise RuntimeError("No archived KnifeDrop case source pages were found")
    observations = defaultdict(list)
    for index, page in enumerate(pages, 1):
        for record in parse_case_page(page):
            observations[record["image_path"]].append(record)
        print(f"Read {index}/{len(pages)} KnifeDrop case pages", flush=True)
        time.sleep(0.25)

    missing, conflicts, enriched = [], [], 0
    for item in items:
        image_path = urlsplit(str(item.get("source_image_url", ""))).path
        records = observations.get(image_path, [])
        if not records:
            missing.append(str(item.get("name", image_path)))
            continue
        rarity_ids = {row["rarity_id"] for row in records}
        if len(rarity_ids) != 1:
            conflicts.append((item.get("name"), sorted(rarity_ids)))
            continue
        rarity_id = next(iter(rarity_ids))
        rarity_name, color, gradient_stops = RARITIES[rarity_id]
        prices = [row["price"] for row in records]
        frequencies = Counter(prices)
        max_frequency = max(frequencies.values())
        candidates = sorted(price for price, count in frequencies.items() if count == max_frequency)
        median_price = statistics.median(prices)
        source_price = min(candidates, key=lambda value: (abs(value - median_price), value))
        item.update({
            "rarity_id": rarity_id,
            "rarity": rarity_name,
            "rarity_color": color,
            "rarity_background": f"linear-gradient(180deg, rgba(77,80,92,.2), {gradient_stops})",
            "price_gold": int(source_price),
            "price_source": "KnifeDrop case item metadata",
            "price_observations": len(prices),
        })
        enriched += 1

    if missing or conflicts or enriched != len(items):
        raise RuntimeError(f"Refusing partial import: enriched={enriched}/{len(items)}, missing={len(missing)}, "
                           f"rarity_conflicts={len(conflicts)}; missing_examples={missing[:10]}, "
                           f"conflict_examples={conflicts[:10]}")
    manifest["rarity_price_source"] = "KnifeDrop public case item payloads"
    manifest["rarity_price_imported_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    manifest["rarity_levels"] = {
        str(key): {"name": value[0], "color": value[1],
                   "background": f"linear-gradient(180deg, rgba(77,80,92,.2), {value[2]})"}
        for key, value in RARITIES.items()
    }
    temp = MANIFEST.with_suffix(".json.tmp")
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(MANIFEST)
    print(json.dumps({
        "items_enriched": enriched, "pages": len(pages),
        "rarity_counts": dict(Counter(item["rarity"] for item in items)),
        "price_min": min(item["price_gold"] for item in items),
        "price_max": max(item["price_gold"] for item in items),
        "price_zero": sum(1 for item in items if not item.get("price_gold")),
    }, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
