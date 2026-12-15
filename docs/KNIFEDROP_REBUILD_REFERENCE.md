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
