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
    # Keep trailing item qualifiers, e.g. sticker finish "Major 2024 Shine".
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

    print("Reading KnifeDrop public case index…")
    case_links, upgrade_items = parse_page(urljoin(BASE, "upgrade"), args.delay)
    home_links, home_items = parse_page(BASE, args.delay)
    case_links |= home_links
    pages = sorted(case_links)
    if not pages:
        raise RuntimeError("No public /cases/ pages were discovered; refusing to publish an empty catalogue.")
    if len(pages) > args.max_pages:
        print(f"Found {len(pages)} case pages; processing first {args.max_pages}.")
        pages = pages[:args.max_pages]

    by_url: dict[str, dict[str, object]] = {}
    seen_pages = 2
    for index, page_url in enumerate(pages, 1):
        try:
            discovered, items = parse_page(page_url, args.delay)
            seen_pages += 1
        except Exception as exc:
            print(f"WARNING: skipped {page_url}: {exc}", file=sys.stderr)
            continue
        for item in items:
            key = item["source_image_url"]
            entry = by_url.setdefault(key, {**item, "source_pages": []})
            source_pages = entry["source_pages"]
            if page_url not in source_pages:
                source_pages.append(page_url)
        if index % 20 == 0:
            print(f"Processed {index}/{len(pages)} case pages; unique images: {len(by_url)}")

    for item in upgrade_items + home_items:
        key = item["source_image_url"]
        entry = by_url.setdefault(key, {**item, "source_pages": []})
        if item["source_page"] not in entry["source_pages"]:
            entry["source_pages"].append(item["source_page"])

    if not by_url:
        raise RuntimeError("No item images were parsed. The source page layout may have changed; nothing was written.")

    PUBLIC.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, object]] = []
    failures: list[str] = []
    for index, item in enumerate(sorted(by_url.values(), key=lambda row: (str(row["item_type"]), str(row["display_name"]).casefold())), 1):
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
            "name": item["display_name"],
            "model": item["model"],
            "skin_name": item["skin_name"],
            "item_type": item_type,
            "image_url": relative,
            "source_image_url": source_url,
            "source_pages": sorted(set(item["source_pages"])),
            "enabled": False,
            "case_id": "",
        })
        if index % 100 == 0:
            print(f"Downloaded {index}/{len(by_url)} item images…")

    if not records:
        raise RuntimeError("All image downloads failed; existing catalogue was left untouched.")
    manifest = {
        "schema_version": 1,
        "source": "KnifeDrop public case pages and upgrade listing",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pages_scanned": seen_pages,
        "items_count": len(records),
        "items": records,
    }
    temp = MANIFEST.with_suffix(".json.tmp")
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(MANIFEST)
    counts: dict[str, int] = defaultdict(int)
    for record in records:
        counts[str(record["item_type"])] += 1
    print(json.dumps({"items": len(records), "by_type": dict(counts), "download_failures": len(failures), "manifest": str(MANIFEST.relative_to(ROOT))}, ensure_ascii=False, indent=2))
    if failures:
        print("Download failures (first 20):", file=sys.stderr)
        for failure in failures[:20]:
            print(" - " + failure, file=sys.stderr)
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(main())
, value, re.I)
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

    print("Reading KnifeDrop public case index…")
    case_links, upgrade_items = parse_page(urljoin(BASE, "upgrade"), args.delay)
    home_links, home_items = parse_page(BASE, args.delay)
    case_links |= home_links
    pages = sorted(case_links)
    if not pages:
        raise RuntimeError("No public /cases/ pages were discovered; refusing to publish an empty catalogue.")
    if len(pages) > args.max_pages:
        print(f"Found {len(pages)} case pages; processing first {args.max_pages}.")
        pages = pages[:args.max_pages]

    by_url: dict[str, dict[str, object]] = {}
    seen_pages = 2
    for index, page_url in enumerate(pages, 1):
        try:
            discovered, items = parse_page(page_url, args.delay)
            seen_pages += 1
        except Exception as exc:
            print(f"WARNING: skipped {page_url}: {exc}", file=sys.stderr)
            continue
        for item in items:
            key = item["source_image_url"]
            entry = by_url.setdefault(key, {**item, "source_pages": []})
            source_pages = entry["source_pages"]
            if page_url not in source_pages:
                source_pages.append(page_url)
        if index % 20 == 0:
            print(f"Processed {index}/{len(pages)} case pages; unique images: {len(by_url)}")

    for item in upgrade_items + home_items:
        key = item["source_image_url"]
        entry = by_url.setdefault(key, {**item, "source_pages": []})
        if item["source_page"] not in entry["source_pages"]:
            entry["source_pages"].append(item["source_page"])

    if not by_url:
        raise RuntimeError("No item images were parsed. The source page layout may have changed; nothing was written.")

    PUBLIC.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, object]] = []
    failures: list[str] = []
    for index, item in enumerate(sorted(by_url.values(), key=lambda row: (str(row["item_type"]), str(row["display_name"]).casefold())), 1):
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
            "name": item["display_name"],
            "model": item["model"],
            "skin_name": item["skin_name"],
            "item_type": item_type,
            "image_url": relative,
            "source_image_url": source_url,
            "source_pages": sorted(set(item["source_pages"])),
            "enabled": False,
            "case_id": "",
        })
        if index % 100 == 0:
            print(f"Downloaded {index}/{len(by_url)} item images…")

    if not records:
        raise RuntimeError("All image downloads failed; existing catalogue was left untouched.")
    manifest = {
        "schema_version": 1,
        "source": "KnifeDrop public case pages and upgrade listing",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pages_scanned": seen_pages,
        "items_count": len(records),
        "items": records,
    }
    temp = MANIFEST.with_suffix(".json.tmp")
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(MANIFEST)
    counts: dict[str, int] = defaultdict(int)
    for record in records:
        counts[str(record["item_type"])] += 1
    print(json.dumps({"items": len(records), "by_type": dict(counts), "download_failures": len(failures), "manifest": str(MANIFEST.relative_to(ROOT))}, ensure_ascii=False, indent=2))
    if failures:
        print("Download failures (first 20):", file=sys.stderr)
        for failure in failures[:20]:
            print(" - " + failure, file=sys.stderr)
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(main())
