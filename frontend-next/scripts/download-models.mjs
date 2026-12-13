import { mkdir, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';

const assets = [
  {
    name: 'coin.glb',
    url: 'https://cdn.3dassets.dev/assets/19853/v1/model.glb',
    expectedBytes: 46644,
  },
];

const publicDir = resolve('public/models');

for (const asset of assets) {
  const target = resolve(publicDir, asset.name);
  await mkdir(dirname(target), { recursive: true });

  const response = await fetch(asset.url, { signal: AbortSignal.timeout(30000) });
  if (!response.ok) {
    throw new Error(`Could not download ${asset.name}: HTTP ${response.status}`);
  }

  const bytes = Buffer.from(await response.arrayBuffer());
  if (bytes.length < 12 || bytes.toString('ascii', 0, 4) !== 'glTF') {
    throw new Error(`Downloaded file is not a valid binary glTF: ${asset.name}`);
  }
  if (asset.expectedBytes && bytes.length !== asset.expectedBytes) {
    console.warn(`Asset size changed for ${asset.name}: expected ${asset.expectedBytes}, received ${bytes.length} bytes.`);
  }

  await writeFile(target, bytes);
  console.log(`Prepared local 3D asset: public/models/${asset.name} (${bytes.length} bytes)`);
}
