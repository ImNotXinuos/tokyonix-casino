#!/usr/bin/env python3
"""Build a self-contained, locally hosted item-image catalogue from public KnifeDrop case pages.

This is an offline-at-runtime importer: the running TOKYONIX app never requests KnifeDrop.
Only public item artwork referenced by item cards is downloaded. Source URLs are retained
in the manifest for provenance. No case drop pools or database rows are changed here.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend-next" / "public" / "skins"
MANIFEST = PUBLIC / "catalog.json"
BASE = "https://knifedrop.win/"
ALLOWED_IMAGE_HOST = "assets.knifedrop.win"
USER_AGENT = "TOKYONIX-Catalog-Archiver/1.0 (public item artwork cache)"
KNIFE_MODELS = {
    "butterfly", "m9 bayonet", "karambit", "kunai", "jkommando", "sting",
    "tanto", "stiletto", "stilet", "fang", "mimicry", "scorpion", "flip knife",
    "dual daggers", "daggers", "m9", "kukri", "machete", "tactical knife",
    "bayonet", "mantis", "j-kommando", "jkommando",
}
IMAGE_EXTENSIONS = {".webp", ".png", ".jpg", ".jpeg", ".avif"}
UPGRADE_ACTION_ID = "40fcd4e5f8ce4cd75ac4424195a84bb35020b8cea4"
RARITY_METADATA = {
    1: ("Common", "#8a8c99", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(177,181,206,.2) 49.12%, rgba(202,208,246,.2) 97.22%)"),
    2: ("Uncommon", "#2fa8dc", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(42,147,192,.2) 50.52%, rgba(0,179,255,.2))"),
    3: ("Rare", "#6f86ff", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(86,107,215,.2) 49.12%, rgba(52,85,255,.2) 97.22%)"),
    4: ("Epic", "#9466f0", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(105,64,186,.2) 45.94%, rgba(135,75,255,.2))"),
    5: ("Legendary", "#d86cf0", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(192,57,219,.2) 52.37%, rgba(213,0,255,.2))"),
    6: ("Arcane", "#ef3f6b", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(212,50,93,.2) 53.65%, rgba(255,0,66,.2))"),
    7: ("Nameless", "#f0b21c", "linear-gradient(180deg, rgba(77,80,92,.2), rgba(191,147,31,.2) 54.17%, rgba(255,185,0,.2))"),
}


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: set[str] = set()
        self.images: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {key.lower(): (value or "") for key, value in attrs}
        if tag.lower() == "a":
            href = data.get("href", "").strip()
            if href:
                self.links.add(href)
        if tag.lower() == "img":
            src = (data.get("src") or data.get("data-src") or data.get("data-original") or "").strip()
            alt = html.unescape(data.get("alt", "")).strip()
            if src:
                self.images.append({"src": src, "alt": alt})


def fetch(url: str, timeout: int = 25) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,image/avif,image/webp,image/png,*/*"})
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last_error}")


def parse_item_label(alt: str) -> tuple[str, str, str] | None:
    """Return (display name, model, skin name); ignore decorative images."""
    value = re.sub(r"\s+", " ", html.unescape(alt)).strip()
    # Keep trailing item qualifiers, e.g. Sticker "FORZE" Major 2024 Shine.
    match = re.match(r'^(.+?)\s+["“](.+?)["”](?:\s+(.+))?$', value, re.I)
    if not match:
        return None
    model = match.group(1).strip()
    skin = " ".join(part for part in (match.group(2).strip(), (match.group(3) or "").strip()) if part)
    if not model or not skin:
        return None
    return value, model, skin

def classify(model: str) -> str:
    key = re.sub(r"\s+", " ", model.casefold()).strip()
    if key in {"sticker", "stickers"}:
        return "sticker"
    if key in {"charm", "charms"}:
        return "charm"
    if key in {"glove", "gloves"}:
        return "glove_skin"
    if key in KNIFE_MODELS or any(token in key for token in ("bayonet", "dagger", "karambit", "kukri", "kunai", "jkommando", "stilet", "butterfly", "scorpion", "mantis", "tanto", "fang")):
        return "knife_skin"
    return "weapon_skin"


def safe_slug(value: str) -> str:
    value = value.casefold().replace("’", "").replace("'", "")
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return (value or "item")[:70]


def image_extension(url: str) -> str:
    ext = Path(urlsplit(url).path).suffix.lower()
    return ext if ext in IMAGE_EXTENSIONS else ".webp"


def parse_page(url: str, delay: float) -> tuple[set[str], list[dict[str, str]]]:
    raw = fetch(url).decode("utf-8", errors="replace")
    parser = PageParser()
    parser.feed(raw)
    links: set[str] = set()
    for href in parser.links:
        absolute = urljoin(url, href)
        parsed = urlsplit(absolute)
        if parsed.scheme == "https" and parsed.netloc == "knifedrop.win" and parsed.path.startswith("/cases/"):
            links.add(absolute.split("#", 1)[0].split("?", 1)[0])
    images: list[dict[str, str]] = []
    for image in parser.images:
        absolute = urljoin(url, image["src"])
        parsed = urlsplit(absolute)
        if parsed.scheme != "https" or parsed.netloc != ALLOWED_IMAGE_HOST:
            continue
        if "/assets/items/" not in parsed.path:
            continue
        if Path(parsed.path).suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        item = parse_item_label(image["alt"])
        if not item:
            continue
        display, model, skin = item
        images.append({
            "source_image_url": absolute,
            "display_name": display,
            "model": model,
            "skin_name": skin,
            "item_type": classify(model),
            "source_page": url,
        })
    time.sleep(delay)
    return links, images


def fetch_upgrader_metadata() -> tuple[dict[str, dict[str, object]], dict[str, list[dict[str, object]]]]:
    """Read the same paginated public catalogue used by KnifeDrop's upgrader UI."""
    by_image: dict[str, dict[str, object]] = {}
    by_name: dict[str, list[dict[str, object]]] = defaultdict(list)
    total = 0
    for page in range(100):
        body = json.dumps([{"q": "", "sort": "expensive", "min": None, "max": None, "page": page}]).encode("utf-8")
        request = Request("https://knifedrop.win/upgrade", data=body, headers={
            "User-Agent": USER_AGENT,
            "Origin": "https://knifedrop.win",
            "Referer": "https://knifedrop.win/upgrade",
            "Next-Action": UPGRADE_ACTION_ID,
            "Accept": "text/x-component",
            "Content-Type": "text/plain;charset=UTF-8",
        })
        try:
            with urlopen(request, timeout=30) as response:
                response_text = response.read().decode("utf-8", errors="replace")
        except (HTTPError, URLError, TimeoutError) as exc:
            raise RuntimeError(f"KnifeDrop upgrader metadata request failed on page {page}: {exc}") from exc
        payload_line = next((line[2:] for line in response_text.splitlines() if line.startswith("1:")), "")
        if not payload_line:
            raise RuntimeError(f"KnifeDrop upgrader returned no data on page {page}")
        try:
            payload = json.loads(payload_line)
        except ValueError as exc:
            raise RuntimeError(f"KnifeDrop upgrader returned invalid data on page {page}") from exc
        if not payload.get("ok"):
            raise RuntimeError(f"KnifeDrop upgrader rejected metadata page {page}")
        data = payload.get("data") or {}
        page_items = data.get("items") or []
        if not isinstance(page_items, list):
            raise RuntimeError(f"KnifeDrop upgrader returned an invalid item list on page {page}")
        for item in page_items:
            if not isinstance(item, dict):
                continue
            image_path = urlsplit(urljoin("https://assets.knifedrop.win", str(item.get("image", "")))).path
            if image_path:
                by_image[image_path] = item
            name_key = re.sub(r"\\s+", " ", str(item.get("name", "")).casefold()).strip()
            if name_key:
                by_name[name_key].append(item)
            total += 1
        if not data.get("hasMore", False):
            break
        time.sleep(0.15)
    if total == 0:
        raise RuntimeError("KnifeDrop returned an empty upgrader catalogue")
    return by_image, by_name


def valid_image(data: bytes) -> bool:
    return (
        data.startswith(b"RIFF") and data[8:12] == b"WEBP"
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"\xff\xd8\xff")
        or (len(data) > 12 and b"ftypavif" in data[:32])
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-pages", type=int, default=300)
    parser.add_argument("--delay", type=float, default=0.35)
    args = parser.parse_args()
    if args.max_pages < 1 or args.delay < 0.2:
        parser.error("--max-pages must be positive and --delay must be at least 0.2 seconds")

    upgrade_url = urljoin(BASE, "upgrade")
    print(f"Refreshing the archived catalogue from {upgrade_url}…")
    _, upgrade_items = parse_page(upgrade_url, args.delay)

    by_key: dict[str, dict[str, object]] = {}
    if MANIFEST.is_file():
        try:
            previous = json.loads(MANIFEST.read_text(encoding="utf-8"))
            for record in previous.get("items", []):
                source_url = str(record.get("source_image_url", ""))
                key = str(record.get("external_key", ""))
                if not key and source_url:
                    key = "knifedrop:" + hashlib.sha256(source_url.encode("utf-8")).hexdigest()[:10]
                if key:
                    by_key[key] = dict(record)
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError(f"Existing catalogue could not be read; refusing to replace it: {exc}") from exc

    for item in upgrade_items:
        source_url = item["source_image_url"]
        digest = hashlib.sha256(source_url.encode("utf-8")).hexdigest()[:10]
        key = "knifedrop:" + digest
        existing = by_key.get(key)
        if existing:
            existing.update({
                "name": item["display_name"],
                "model": item["model"],
                "skin_name": item["skin_name"],
                "item_type": item["item_type"],
                "source_image_url": source_url,
            })
            pages = set(existing.get("source_pages", []))
            pages.add(upgrade_url)
            existing["source_pages"] = sorted(pages)
        else:
            by_key[key] = {
                "external_key": key,
                "name": item["display_name"],
                "model": item["model"],
                "skin_name": item["skin_name"],
                "item_type": item["item_type"],
                "image_url": "",
                "source_image_url": source_url,
                "source_pages": [upgrade_url],
                "enabled": False,
                "case_id": "",
            }

    if not by_key:
        raise RuntimeError("No items were found. Existing catalogue was left untouched.")

    print("Refreshing exact per-item prices and seven rarity tiers from the KnifeDrop upgrader…")
    upgrader_by_image, upgrader_by_name = fetch_upgrader_metadata()
    missing_metadata: list[str] = []
    for item in by_key.values():
        source_url = str(item.get("source_image_url", ""))
        source_path = urlsplit(source_url).path
        source_item = upgrader_by_image.get(source_path)
        if source_item is None:
            name_key = re.sub(r"\\s+", " ", str(item.get("name", "")).casefold()).strip()
            candidates = upgrader_by_name.get(name_key, [])
            source_item = candidates[0] if len(candidates) == 1 else None
        if source_item is not None:
            rarity_id = int(source_item.get("rarity", 0) or 0)
            if rarity_id not in RARITY_METADATA:
                missing_metadata.append(str(item.get("name", source_path)))
                continue
            rarity, color, background = RARITY_METADATA[rarity_id]
            price = int(source_item.get("price", 0) or 0)
            if price <= 0:
                missing_metadata.append(str(item.get("name", source_path)))
                continue
            item.update({
                "rarity_id": rarity_id,
                "rarity": rarity,
                "rarity_color": color,
                "rarity_background": background,
                "source_price_gold": price,
                "source_price_method": "upgrade_exact",
            })
        if (
            int(item.get("rarity_id", 0) or 0) not in RARITY_METADATA
            or not str(item.get("rarity_color", "")).startswith("#")
            or not str(item.get("rarity_background", "")).startswith("linear-gradient(")
            or int(item.get("source_price_gold", 0) or 0) <= 0
        ):
            missing_metadata.append(str(item.get("name", source_path)))
    if missing_metadata:
        raise RuntimeError(
            f"{len(missing_metadata)} catalogue items lack verified rarity/price metadata; "
            "existing manifest was left untouched"
        )

    PUBLIC.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, object]] = []
    failures: list[str] = []
    ordered = sorted(by_key.values(), key=lambda row: (str(row["item_type"]), str(row["name"]).casefold()))
    for index, item in enumerate(ordered, 1):
        source_url = str(item["source_image_url"])
        digest = hashlib.sha256(source_url.encode("utf-8")).hexdigest()[:10]
        item_type = str(item["item_type"])
        filename = f'{safe_slug(str(item["model"]))}-{safe_slug(str(item["skin_name"]))}-{digest}{image_extension(source_url)}'
        target_dir = PUBLIC / item_type
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / filename
        if not target.exists():
            try:
                payload = fetch(source_url)
                if not valid_image(payload):
                    raise ValueError("response is not a recognized image")
                target.write_bytes(payload)
            except Exception as exc:
                failures.append(f"{source_url}: {exc}")
                continue
        relative = "/" + target.relative_to(ROOT / "frontend-next" / "public").as_posix()
        records.append({
            "external_key": "knifedrop:" + digest,
            "name": str(item["name"]),
            "model": str(item["model"]),
            "skin_name": str(item["skin_name"]),
            "item_type": item_type,
            "image_url": relative,
            "source_image_url": source_url,
            "source_pages": sorted(set(item.get("source_pages", []))),
            "rarity_id": int(item["rarity_id"]),
            "rarity": str(item["rarity"]),
            "rarity_color": str(item["rarity_color"]),
            "rarity_background": str(item["rarity_background"]),
            "source_price_gold": int(item["source_price_gold"]),
            "source_price_method": str(item.get("source_price_method", "case_page_median")),
            "enabled": False,
            "case_id": "",
        })
        if index % 100 == 0:
            print(f"Verified {index}/{len(ordered)} archived item images…")

    if failures:
        print("Image download failures (first 20):", file=sys.stderr)
        for failure in failures[:20]:
            print(" - " + failure, file=sys.stderr)
        raise RuntimeError(f"{len(failures)} images could not be archived; existing manifest was left untouched.")
    if len(records) != len(ordered):
        raise RuntimeError("The archived manifest would be incomplete; existing manifest was left untouched.")

    previous_pages = 0
    if MANIFEST.is_file():
        try:
            previous_pages = int(json.loads(MANIFEST.read_text(encoding="utf-8")).get("pages_scanned", 0))
        except (OSError, ValueError, TypeError):
            previous_pages = 0
    manifest = {
        "schema_version": 1,
        "source": "KnifeDrop archived public case catalogue with upgrader-page refresh",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pages_scanned": max(previous_pages, 1),
        "refresh_pages_scanned": 1,
        "items_count": len(records),
        "items": records,
    }
    temp = MANIFEST.with_suffix(".json.tmp")
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(MANIFEST)
    counts: dict[str, int] = defaultdict(int)
    for record in records:
        counts[str(record["item_type"])] += 1
    print(json.dumps({"items": len(records), "by_type": dict(counts), "download_failures": 0,
                      "manifest": str(MANIFEST.relative_to(ROOT))}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
