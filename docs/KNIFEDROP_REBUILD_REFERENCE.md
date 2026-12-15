# KnifeDrop visual rebuild reference

Research snapshot: 2026-12-15
Reference origin: https://knifedrop.win/
Target branch: rebuild/knifedrop-full-site

This document records observable public-page structure and assets for the full TOKYONIX redesign. It is not a copy of KnifeDrop's private source code. Preserve TOKYONIX authentication, GOLD economy, item ownership, odds, admin controls, games, chat and account logic.

## Global shell observed
- Header navigation: Cases, Upgrade, Login.
- Footer: 18+ notice, section links, legal documents, support, copyright.
- Site content is presented as full-width pages rather than a narrow centered app panel.
- Do not implement Contracts in TOKYONIX.
- TOKYONIX-specific account entry, GOLD balance, inventory, market, profile and admin destinations remain part of the rebuilt shell.

## Cases catalogue (/)
- Page title: "Кейсы StandKnife".
- Search field.
- Category rail beginning with "Все категории".
- Price range controls (from/to).
- "Хватает баланса" filter.
- Cases are grouped under themed category headings with a category artwork image.
- Categories observed: GTA, Стихии, Мемы, Орбитальная станция, Сокровищница, Ночной город, Кузница, Для бомжа, Всё или ничего.
- The catalogue is a dense card grid with artwork, case title and price.
- The observed catalogue names/prices are available in the source snapshot at https://knifedrop.win/ (retrieved 2026-12-15).

## Case detail (/cases/gta-san-andreas)
Observed structure:
1. Case title and price.
2. Large case-opening / reel presentation with item artwork.
3. Quantity selector: 1, 2, 3, 4, 5, 10.
4. Account/open action and a "Быстрое открытие" option.
5. Contents section titled "Что внутри 35".
6. Item cards show drop chance, item image, item model/name and GOLD-like price.
7. Contents are ordered by value in the captured page; displayed odds are per-item percentages.
8. The captured case contains 35 entries.

Captured examples from this page:
- M9 Bayonet / Dragon Glass — 269,699; 2.24%
- Desert Eagle / Morgan — 128,000; 13.16%
- M4A1 / ST Impact — 105,171; 9.24%
- M9 Bayonet / Kumo — 75,178; 4.82%
- USP / 2 Years — 67,124; 4.11%
- Gloves / White Camo — 55,141; 1.83%

TOKYONIX keeps its own server-authoritative drop results and item pool. The visual presentation can follow the observed hierarchy, but odds and rewards must come from TOKYONIX APIs.

## Upgrade (/upgrade)
Observed structure:
- Page heading "Апгрейд".
- "Как играть?" instructional section.
- Main arena includes a stake/source selection and target selection.
- Bet amount input and GOLD balance display.
- Multiplier quick picks: x2, x3, x5, x10, x25.
- "Мои предметы" panel.
- "Желаемый предмет" catalogue with price range and search.
- Target cards show item type, skin name and price.
- Captured first-page examples include M9 Bayonet / Blue Blood (451,262), USP / 2 Years Red (439,467), Charm / Ochpochmak (372,442), Karambit / Gold (367,271), AWM / Sport V2 (347,967).
- TOKYONIX uses its own upgrade API, odds and result validation; do not copy any server behavior from the reference.

## Public image assets observed
- GOLD icon: https://assets.knifedrop.win/img/gold.webp
- Upgrade default item artwork: https://assets.knifedrop.win/img/upgrade/default-skin.webp
- Upgrade circular arena plate: https://assets.knifedrop.win/img/upgrade/v2/display-circle.webp
- GTA category artwork: https://assets.knifedrop.win/uploads/artwork/7ffcb88fa0187c5999af2c10a4d6dd3c80e8dbf59eca509dfa8f8f15a5108a30.webp
- Upgrade decorative dots (provided in prior project research): https://assets.knifedrop.win/img/upgrade/dots.svg

## Implementation constraints
- Rebuild all TOKYONIX pages in one coordinated release; do not publish partial screen redesigns.
- Do not add a CSS override layer on top of the old design. Replace obsolete page markup/styles as the corresponding new structure is introduced.
- Keep existing API calls, server validation, cache behavior and business logic intact unless a specific logic change is requested.
- Market and inventory are TOKYONIX-only screens; they should use the same new design language, not be copied as KnifeDrop pages.
- No Contracts page and no 3D item models.
- Prioritize responsive mobile layouts and low-cost animation; no scroll motion blur.
- Production remains untouched until the complete rebuild has been validated.

## Additional case pages sampled
The same case-detail structure was confirmed on these routes:
- https://knifedrop.win/cases/elements-coral — "Коралловый риф", 5,000; 35-item pool.
- https://knifedrop.win/cases/memes-fish — "Рыба моей мечты", 149; 35-item pool.
- https://knifedrop.win/cases/orbital-skyfall
- https://knifedrop.win/cases/treasury-vermilion
- https://knifedrop.win/cases/streets-nest
- https://knifedrop.win/cases/forge-reaper
- https://knifedrop.win/cases/budget-pocket
- https://knifedrop.win/cases/jackpot-scratch

The two fully inspected additional pools confirm that the contents list is not merely decorative: every entry has its own image, display name, price and drop percentage. The featured item row above the open controls is separate from the complete contents list below it.

## Asset inspection notes
- GTA category artwork is a transparent square WEBP logo rather than a flat background tile.
- The upgrade arena has a circular dark metal display plate; the transparent default weapon image is layered over it.
- Reuse the public GOLD icon only if licensing/usage is acceptable; otherwise use a TOKYONIX-owned currency mark with the same visual scale.

## Image URL patterns verified from live pages
- Case artwork route pattern: `https://assets.knifedrop.win/img/cases/collections-kd-v2/<case-slug>.webp`
- Item artwork is served as transparent WEBP under `https://assets.knifedrop.win/assets/items/<numeric-id>.<content-hash>.webp`.
- Examples inspected directly:
  - Coral Reef case art: https://assets.knifedrop.win/img/cases/collections-kd-v2/elements-coral.webp
  - M9 Bayonet item art: https://assets.knifedrop.win/assets/items/71005.b8b2c922.webp
  - AKR item art: https://assets.knifedrop.win/assets/items/84402.5db58c26.webp
  - Another weapon item art: https://assets.knifedrop.win/assets/items/240102.3c149827.webp
- Item images have transparent backgrounds and are composed on the card/arena surface; they should not be rendered as square thumbnails with opaque backgrounds.

## Mandatory TOKYONIX case artwork preservation
- Do not replace, rename, rewrite, re-host, or otherwise alter any existing TOKYONIX case image.
- Do not add new case artwork from KnifeDrop or any other source.
- Preserve the existing case image URLs and the existing case-to-image assignments in `frontend-next/public/skins/catalog.json`.
- KnifeDrop artwork may be inspected only as visual reference for layout/composition; it must not be imported into the TOKYONIX case catalogue.
- The redesign may change card structure, spacing, backgrounds, typography, image sizing/cropping behavior only if it does not change the underlying image source or the existing case-image assignment.
- Before completing the rebuild, compare the catalogue's case image URL mapping against the base branch and confirm it is unchanged.

## Latest live inspection (2026-12-15)
The live case detail page `/cases/gta-san-andreas` was opened successfully. It confirms:
- Case title and price at the top.
- A horizontal showcase of featured drops before the opening controls (the showcase is not the full pool).
- Quantity choices: 1, 2, 3, 4, 5, 10.
- Account action and quick-open toggle.
- Full contents heading "Что внутри 35" followed by per-item chance, image, model, skin name and price.
- The full pool uses a dense list/grid presentation and is distinct from the featured strip.
- The case catalogue home groups cards under category headers; category artwork is a separate decorative image in the reference site.

Implementation in TOKYONIX:
- The case catalogue is now grouped by TOKYONIX's existing four categories (Стартовый, Премиум, Элитный, Тематические).
- A category heading reuses the first existing case image already present in that group. No image URL or case-to-image assignment is changed; no new artwork is imported.
- Filtering still uses the original category/search/price/balance logic and the same case selection/opening handlers.

## Cross-category case samples
Additional live routes inspected:
- `/cases/elements-coral` — "Коралловый риф", 5,000 GOLD.
- `/cases/memes-fish` — "Рыба моей мечты", 149 GOLD.
- `/cases/orbital-skyfall` — Orbital Station category sample.
- `/cases/treasury-vermilion` — Treasury category sample.
- `/cases/streets-nest` — Night City category sample.
The Coral Reef and Fish pages both expose a featured item strip, the same six quantity options, quick-open control, and a 35-item pool. The contents are ordered from higher to lower item value, and each row shows an individual percentage chance.

## Navigation and page architecture notes
- The original site keeps the primary product navigation compact: Cases and Upgrade are the two functional sections relevant to TOKYONIX. Contracts is deliberately excluded.
- TOKYONIX needs additional first-class routes for Market, Inventory, Players, Chat, Profile and Settings. These remain accessible through a separate project navigation row rather than being hidden only in the profile dropdown.
- The full rebuild must preserve the TOKYONIX-specific pages and account flows; only the shared layout language and page composition are being reconstructed.

## TOKYONIX rebuild worklog (draft PR #336)
Implemented on `rebuild/knifedrop-full-site`:
- Case catalogue now groups the existing TOKYONIX case cards by the four existing project categories. Search, price range, affordability filter, case selection and opening handlers are retained.
- A dedicated navigation row exposes Market, Inventory, Players, Chat, Profile and Settings, while Cases and Upgrade remain in the main header. The old duplicate Inventory header shortcut was removed.
- Market category selection is a separate catalogue rail above the search/sort/price controls.
- Upgrade arena now previews the currently selected target item next to the source item and wheel; the target and chance remain supplied by the existing authenticated TOKYONIX API.
- Profile includes quick links to Inventory, GOLD transaction history and Settings.
- A shared footer includes project navigation, the 18+ notice and the internal-GOLD disclaimer.
- Newly introduced panels use active theme variables where available, including the winter theme.

Validation status:
- Case artwork manifest SHA remains `60afc3d4110acf18d73cf8d3006da183b786ebd6`, identical to `main`.
- Case assignment file SHA remains `a152e18eb224e61ab5395c989bd928a77658f51f`, identical to `main`.
- Draft pull request: https://github.com/ImNotXinuos/tokyonix-casino/pull/336
- No production merge or Render deployment has been performed.
- GitHub Actions run/status data was not returned for the draft head at the time of this check, so a successful build is not yet confirmed.
