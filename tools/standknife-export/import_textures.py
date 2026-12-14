#!/usr/bin/env python3
"""Download original StandKnife knife materials and their referenced texture maps.

The Unity mesh geometry is already exported as OBJ files in this repository.
This script resolves Unity material texture GUIDs through the source project's
.meta files, downloads the exact referenced PNGs, and writes a browser manifest.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/vlone4/standknife-source/main/"
TREE = "https://api.github.com/repos/vlone4/standknife-source/git/trees/main?recursive=1"
ROOT = Path("frontend-next/public/assets/standknife")
TEXTURES = ROOT / "textures"
MATERIALS = ROOT / "materials.json"
FAMILIES = re.compile(
    r"(karambit|butterfly|flipknife|bayonet|m9bayonet|kunai|scorpion|tanto|"
    r"combatdirk|gut|jagdkomando|jagdkommando|knife)",
    re.IGNORECASE,
)
MAP_NAMES = {"_MainTex", "_BumpMap", "_MetallicGlossMap", "_OcclusionMap", "_EmissionMap"}


def read_url(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "TOKYONIX-StandKnife-Asset-Importer"})
    with urllib.request.urlopen(req, timeout=45) as response:
        return response.read()


def raw_url(path: str) -> str:
    return SOURCE + urllib.parse.quote(path, safe="/")


def fetch_text(path: str) -> str:
    return read_url(raw_url(path)).decode("utf-8", errors="replace")


def parallel_map(items, fn, workers=20):
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def main() -> None:
    tree = json.loads(read_url(TREE))
    paths = [entry["path"] for entry in tree.get("tree", [])]
    material_paths = [
        p for p in paths
        if p.startswith("Assets/Material/") and p.endswith(".mat") and FAMILIES.search(Path(p).name)
    ]
    texture_meta_paths = [
        p for p in paths
        if p.startswith("Assets/Texture2D/") and p.lower().endswith(".png.meta")
    ]
    if not material_paths:
        raise RuntimeError("No matching weapon materials found in StandKnife source tree")

    material_texts = dict(zip(material_paths, parallel_map(material_paths, fetch_text)))
    texture_meta_texts = dict(zip(texture_meta_paths, parallel_map(texture_meta_paths, fetch_text)))

    guid_to_texture = {}
    for meta_path, content in texture_meta_texts.items():
        match = re.search(r"^guid:\s*([0-9a-f]{32})\s*$", content, re.MULTILINE)
        if match:
            guid_to_texture[match.group(1)] = meta_path[:-5]

    manifest = {
        "source": "https://github.com/vlone4/standknife-source",
        "sourceNote": "Original Unity material properties and texture files; no generated replacement textures.",
        "materials": {},
        "families": {},
    }
    needed_textures = set()

    for path, content in material_texts.items():
        name_match = re.search(r"^  m_Name:\s*(.+)$", content, re.MULTILINE)
        name = name_match.group(1).strip() if name_match else Path(path).stem
        maps = {}
        for match in re.finditer(
            r"-\s*(_[A-Za-z0-9]+):\s*\n\s*m_Texture:\s*\{fileID:\s*\d+,\s*guid:\s*([0-9a-f]{32})",
            content,
        ):
            map_name, guid = match.groups()
            if map_name not in MAP_NAMES or guid == "0" * 32:
                continue
            texture_path = guid_to_texture.get(guid)
            if texture_path:
                filename = Path(texture_path).name
                maps[map_name] = f"/assets/standknife/textures/{filename}"
                needed_textures.add(texture_path)

        metallic = re.search(r"-\s*_Metallic:\s*([0-9.eE+-]+)", content)
        smoothness = re.search(r"-\s*_Glossiness:\s*([0-9.eE+-]+)", content)
        color = re.search(
            r"-\s*_Color:\s*\{r:\s*([0-9.eE+-]+),\s*g:\s*([0-9.eE+-]+),\s*b:\s*([0-9.eE+-]+),\s*a:\s*([0-9.eE+-]+)\}",
            content,
        )
        record = {
            "sourceMaterial": path,
            "maps": maps,
            "metallic": float(metallic.group(1)) if metallic else None,
            "smoothness": float(smoothness.group(1)) if smoothness else None,
            "color": [float(x) for x in color.groups()] if color else [1, 1, 1, 1],
        }
        manifest["materials"][name] = record
        family = re.split(r"[_\s]", name, maxsplit=1)[0]
        manifest["families"].setdefault(family, []).append(name)

    TEXTURES.mkdir(parents=True, exist_ok=True)
    def download_texture(path: str):
        target = TEXTURES / Path(path).name
        target.write_bytes(read_url(raw_url(path)))
        return target.name

    downloaded = parallel_map(sorted(needed_textures), download_texture, workers=12)
    MATERIALS.parent.mkdir(parents=True, exist_ok=True)
    MATERIALS.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "materials": len(manifest["materials"]),
        "textureFiles": len(downloaded),
        "families": sorted(manifest["families"]),
        "manifest": str(MATERIALS),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
