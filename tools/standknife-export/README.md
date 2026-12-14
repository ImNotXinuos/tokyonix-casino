# StandKnife model and skin import

This folder contains two routes for extracting original StandKnife Unity assets:

- **Direct repository extraction (used for this TOKYONIX integration):** the committed OBJ files were parsed from Unity serialized Mesh assets without opening Unity Editor. `import_textures.py` resolves original Unity material texture GUIDs through the source project's `.meta` files and downloads the referenced PNGs. GitHub Actions validates the imported texture package.
- **Unity Editor exporter (optional fallback):** `StandKnifeAssetExporter.cs` reads the original `Assets/Resources/PlayerController.prefab` and its serialized `PlayerController._weapons` data. It can export configured renderer meshes, hierarchy paths/transforms, ordered skin slots, material names/paths, and supported PBR texture maps when a later asset needs exact prefab renderer mapping.

## Current browser package

The extracted static meshes and original texture files live under:

`frontend-next/public/assets/standknife/`

The browser viewer uses Three.js + OBJLoader and the original material manifest. The currently wired model/skin combinations are:

- Kunai — Bone, Reaper, Poison, Radiation, Neon, Luxury, Hentai, default (8)
- Tanto — Flow, Malachite, Abe, Angel, Cyber, Dojo, Mafia, Pearl Abyss, Restless, Transistor, Year of the Tiger (11)
- Karambit — Ancient, Blue Carbon, Claw, Gold, Ice Dragon, Neon Ice, Radiation, Scratch, Universe (9)
- M9 Bayonet — Ancient, Blue Blood, Galaxy, Graffiti, Dragon Glass, Poison, Rings, Scratch, Snow Ice, Universe (10)
- Scorpion — Camouflage, Green, Neon, Scratch, Sky, Cold Flame, Holiday Frost, default (8)
- Butterfly — default, Blue Shadow, Bubblegum, Christmas Blood, Dragon Glass, Gold, Hologram, Malachite, New1, Red, Starfall, Cold Flame, Kumo (13)
- Jagdkommando — default only (1). Other named variants are deliberately not mapped because their material names are absent from the exported material manifest.

Total: 60 exact model/material combinations. FlipKnife is deliberately excluded: its original texture files exist, but a complete original root mesh has not been exported. No similar model or isolated blade is substituted for it.

The viewer defers WebGL context creation and model/texture downloads until a preview approaches the viewport, then releases its renderer and geometry when it leaves the viewport. This reduces simultaneous GPU contexts on long mobile lists.

Other catalog knife items retain their existing artwork until their exact original model + skin pairing is available. The integration does not guess a material based on a similar name.

## Scope and verification

Only static weapon models and skins are included. Inspect/attack animations, hands, gameplay code, Photon networking, and unrelated StandKnife content are intentionally excluded.

CI syntax checks and the frontend production build passed for the current PR commit. Visual inspection on target mobile devices is still required before production rollout. In particular, the assembled Butterfly proportions and part alignment must be compared against the original source prefab; passing CI does not establish visual correctness.

## Source

Original source project: https://github.com/vlone4/standknife-source

The OBJ export preserves source mesh positions, normals, UVs, and triangle indices. Materials and textures are resolved from the Unity project files.
