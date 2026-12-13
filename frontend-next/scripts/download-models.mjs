import { mkdir, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';

const assets = [
  {
    name: 'coin.glb',
    url: 'https://cdn.3dassets.dev/assets/19853/v1/model.glb',
    expectedBytes: 46644,
    required: true,
  },
  {
    name: 'slot-machine.glb',
    url: 'https://mint.gg/examples/library-imports/arcade-slot-machine.glb',
    expectedBytes: 40256,
    required: true,
  },
  {
    name: 'die.glb',
    url: 'https://cdn.mint.gg/owned-artifacts/eae3b26c7defc1d78af2d9905a843f7ee868bbcb6b4ec8a2abcdeddbb8f2a163',
    expectedBytes: 1160064,
    required: true,
  },
  {
    name: 'rocket.glb',
    url: 'https://cdn.mint.gg/owned-artifacts/8f296b226377330407eb41be73367770b7ea4ecfdf9f2e83390c7518a3c0048d',
    expectedBytes: 1427784,
    required: true,
  },
  {
    name: 'slot-machine-vinish.glb',
    url: 'https://vinish-models.pages.dev/casino/slot-machine.glb',
    required: false,
  },
  {
    name: 'roulette-wheel.glb',
    url: 'https://vinish-models.pages.dev/casino/roulette-wheel.glb',
    required: false,
  },
  {
    name: 'blackjack-table.glb',
    url: 'https://vinish-models.pages.dev/casino/blackjack-table.glb',
    required: false,
  },
  {
    name: 'card-shoe-and-cards.glb',
    url: 'https://vinish-models.pages.dev/casino/card-shoe-and-cards.glb',
    required: false,
  },
];

const publicDir = resolve('public/models');
await mkdir(publicDir, { recursive: true });

for (const asset of assets) {
  const target = resolve(publicDir, asset.name);
  try {
    const response = await fetch(asset.url, { signal: AbortSignal.timeout(30000) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);

    const bytes = Buffer.from(await response.arrayBuffer());
    if (bytes.length < 12 || bytes.toString('ascii', 0, 4) !== 'glTF') {
      throw new Error('response is not a binary glTF file');
    }
    if (asset.expectedBytes && bytes.length !== asset.expectedBytes) {
      console.warn(`Asset size changed for ${asset.name}: expected ${asset.expectedBytes}, received ${bytes.length} bytes.`);
    }

    await writeFile(target, bytes);
    console.log(`Prepared local 3D asset: public/models/${asset.name} (${bytes.length} bytes)`);
  } catch (error) {
    if (asset.required) {
      throw new Error(`Required 3D asset ${asset.name} could not be prepared: ${error.message}`);
    }
    console.warn(`Optional 3D asset ${asset.name} unavailable; scene fallback will be used. ${error.message}`);
  }
}

await writeFile(
  resolve(publicDir, 'ASSET_CREDITS.txt'),
  [
    'TOKYONIX PROJECT — 3D asset credits',
    '',
    'White Six-Sided Die and Arcade Slot Machine: CC0 1.0, no attribution required.',
    'Retro Cartoon Rocket: CC0 1.0, no attribution required.',
    'Spinning coin: 3DAssets.dev, CC0 1.0, no attribution required.',
    'Slot Machine, Roulette Wheel, Blackjack Table and Card Shoe models (when available): vinish.dev, CC BY 4.0.',
    'The vinish.dev models may be modified for this project; credit is retained here.',
    '',
  ].join('\n'),
);
