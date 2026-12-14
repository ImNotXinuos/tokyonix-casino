import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js';

type KnifeItem = { game_model?: string; skin_name?: string; type?: string };
type Asset = { file: string; material: string; parts?: { file: string; position: [number, number, number] }[] };
const ASSETS: Record<string, Asset> = {
    'kunai|bone': { file: 'kunai_004.obj', material: 'Kunai_Bone_PBR' },
  'kunai|reaper': { file: 'kunai_004.obj', material: 'Kunai_Reaper_PBR' },
  'kunai|poison': { file: 'kunai_004.obj', material: 'Kunai_Poison_PBR' },
  'kunai|radiation': { file: 'kunai_004.obj', material: 'Kunai_Radiation_PBR' },
  'kunai|neon': { file: 'kunai_004.obj', material: 'Kunai_Neon_PBR' },
  'kunai|luxury': { file: 'kunai_004.obj', material: 'Kunai_Luxury_PBR' },
  'kunai|hentai': { file: 'kunai_004.obj', material: 'Kunai_Hentai_PBR' },
  'kunai|default': { file: 'kunai_004.obj', material: 'Kunai_PBR' },
  'tanto|flow': { file: 'tanto.obj', material: 'KnifeTanto_Flow_PBR' },
  'tanto|malachite': { file: 'tanto.obj', material: 'KnifeTanto_Malachite_PBR' },
  'tanto|abe': { file: 'tanto.obj', material: 'KnifeTanto_Abe_PBR' },
  'tanto|angel': { file: 'tanto.obj', material: 'KnifeTanto_Angel_PBR' },
  'tanto|cyber': { file: 'tanto.obj', material: 'KnifeTanto_Cyber_PBR' },
  'tanto|dojo': { file: 'tanto.obj', material: 'KnifeTanto_Dojo_PBR' },
  'tanto|mafia': { file: 'tanto.obj', material: 'KnifeTanto_Mafia_PBR' },
  'tanto|pearl abyss': { file: 'tanto.obj', material: 'KnifeTanto_PearlAbyss_PBR' },
  'tanto|restless': { file: 'tanto.obj', material: 'KnifeTanto_Restless_PBR' },
  'tanto|transistor': { file: 'tanto.obj', material: 'KnifeTanto_Transistor_PBR' },
  'tanto|year of the tiger': { file: 'tanto.obj', material: 'KnifeTanto_YearOfTheTiger_PBR' },
  'karambit|ancient': { file: 'karambit_LOD0.obj', material: 'Karambit_Ancient_PBR' },
  'karambit|blue carbon': { file: 'karambit_LOD0.obj', material: 'Karambit_BlueCarbon_PBR' },
  'karambit|claw': { file: 'karambit_LOD0.obj', material: 'Karambit_Claw_PBR' },
  'karambit|gold': { file: 'karambit_LOD0.obj', material: 'Karambit_Gold_PBR' },
  'karambit|ice dragon': { file: 'karambit_LOD0.obj', material: 'Karambit_IceDragon_PBR' },
  'karambit|neon ice': { file: 'karambit_LOD0.obj', material: 'Karambit_NeonIce_PBR' },
  'karambit|radiation': { file: 'karambit_LOD0.obj', material: 'Karambit_Radiation_PBR' },
  'karambit|scratch': { file: 'karambit_LOD0.obj', material: 'Karambit_Scratch_PBR' },
  'karambit|universe': { file: 'karambit_LOD0.obj', material: 'Karambit_Universe_PBR' },
  'm9 bayonet|ancient': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Ancient_PBR' },
  'm9 bayonet|blue blood': { file: 'm9_bayonet.obj', material: 'M9Bayonet_BlueBlood_PBR' },
  'm9 bayonet|galaxy': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Galaxy_PBR' },
  'm9 bayonet|graffiti': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Graffiti_PBR' },
  'm9 bayonet|dragon glass': { file: 'm9_bayonet.obj', material: 'M9Bayonet_GragonGlass_PBR' },
  'm9 bayonet|poison': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Poison_PBR' },
  'm9 bayonet|rings': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Rings_PBR' },
  'm9 bayonet|scratch': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Scratch_PBR' },
  'm9 bayonet|snow ice': { file: 'm9_bayonet.obj', material: 'M9Bayonet_SnowIce_PBR' },
  'm9 bayonet|universe': { file: 'm9_bayonet.obj', material: 'M9Bayonet_Universe_PBR' },
  'scorpion|camouflage': { file: 'scorpion_knife.obj', material: 'Scorpion_Camouflage_PBR' },
  'scorpion|green': { file: 'scorpion_knife.obj', material: 'Scorpion_Green_PBR' },
  'scorpion|neon': { file: 'scorpion_knife.obj', material: 'Scorpion_Neon_PBR' },
  'scorpion|scratch': { file: 'scorpion_knife.obj', material: 'Scorpion_Scratch_PBR' },
  'scorpion|sky': { file: 'scorpion_knife.obj', material: 'Scorpion_Sky_PBR' },
  'scorpion|cold flame': { file: 'scorpion_knife.obj', material: 'ScorpionKnife_ColdFlame_PBR' },
  'scorpion|holiday frost': { file: 'scorpion_knife.obj', material: 'ScorpionKnife_HolidayFrost_PBR' },
  'scorpion|default': { file: 'scorpion_knife.obj', material: 'Scorpion_PBR' },
  'butterfly|default': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_PBR' },
  'butterfly|blue shadow': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_BlueShadow_PBR' },
  'butterfly|bubblegum': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_Bubblegum_PBR' },
  'butterfly|christmas blood': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_ChristmasBlood_PBR' },
  'butterfly|dragon glass': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_DragonGlass_PBR' },
  'butterfly|gold': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_Gold_PBR' },
  'butterfly|hologram': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_Hologram_PBR' },
  'butterfly|malachite': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_Malachite_PBR' },
  'butterfly|new1': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_New1_PBR' },
  'butterfly|red': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_Red_PBR' },
  'butterfly|starfall': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'Butterfly_Starfall_PBR' },
  'butterfly|cold flame': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'KnifeButterfly_ColdFlam_PBR' },
  'butterfly|kumo': { file: 'lod0_butterfly1.obj', parts: [{ file: 'lod0_butterfly1.obj', position: [0,0,0] }, { file: 'lod0_butterfly3.obj', position: [-0.0125,0,0] }, { file: 'lod0_butterfly3.obj', position: [0,0,0] }], material: 'KnifeButterfly_Kumo_PBR' },
  'jagdkommando|default': { file: 'jagdkommando.obj', material: 'JagdkomandoPBR' },
  'jagdkommando|ancient': { file: 'jagdkommando.obj', material: 'jKommando_Ancient_PBR' },
  'jagdkommando|reaper': { file: 'jagdkommando.obj', material: 'jKommando_Reaper_PBR' },
  'jagdkommando|luxury': { file: 'jagdkommando.obj', material: 'jKommando_Luxury_PBR' },
  'jagdkommando|frozen': { file: 'jagdkommando.obj', material: 'jKommando_Frozen_PBR' },
  'jagdkommando|augustite': { file: 'jagdkommando.obj', material: 'jKommando_Augustite_PBR' },
  'jagdkommando|floral': { file: 'jagdkommando.obj', material: 'jKommando_Floral_PBR' },
  'jagdkommando|neon': { file: 'jagdkommando.obj', material: 'jKommando_Neon_PBR' }
};
const modelKey = (value: string) => {
  const name = value.trim().toLowerCase().replace(/[_-]+/g, ' ');
  if (name.includes('m9')) return 'm9 bayonet';
  if (name.includes('butterfly') || name.includes('balisong')) return 'butterfly';
  if (name.includes('jagd') || name === 'jkommando') return 'jagdkommando';
  if (name.includes('karambit')) return 'karambit';
  if (name.includes('scorpion')) return 'scorpion';
  if (name.includes('kunai')) return 'kunai';
  if (name.includes('tanto')) return 'tanto';
  return name;
};
const skinKey = (value: string) => value.trim().toLowerCase().replace(/[_-]+/g, ' ').replace(/\s+/g, ' ');
const keyOf = (item: KnifeItem) => `${modelKey(String(item.game_model || ''))}|${skinKey(String(item.skin_name || ''))}`;
export function hasStandKnifePreview(item: KnifeItem) {
  return (!item.type || item.type === 'knife_skin') && Boolean(ASSETS[keyOf(item)]);
}
type MaterialRecord = { maps?: Record<string,string>; metallic?: number; smoothness?: number; color?: number[] };
let manifest: Promise<Record<string,MaterialRecord>> | undefined;
const textures = new Map<string,Promise<THREE.Texture>>();
function getManifest() {
  manifest ||= fetch('/assets/standknife/materials.json').then(r => {
    if (!r.ok) throw new Error('Material manifest unavailable');
    return r.json();
  }).then(data => data.materials as Record<string,MaterialRecord>);
  return manifest;
}
function getTexture(path: string) {
  let value = textures.get(path);
  if (!value) { value = new THREE.TextureLoader().loadAsync(path); textures.set(path,value); }
  return value;
}
async function createMaterial(name: string) {
  const record = (await getManifest())[name];
  if (!record) throw new Error('Original material missing: ' + name);
  const maps = record.maps || {};
  const material = new THREE.MeshStandardMaterial({
    color: new THREE.Color(...(record.color?.slice(0,3) as [number,number,number] || [1,1,1])),
    metalness: record.metallic ?? .45,
    roughness: Math.max(.18,Math.min(.9,1-(record.smoothness ?? .55))),
    side: THREE.DoubleSide
  });
  const [map,normal,metal,occlusion,emission] = await Promise.all([
    maps._MainTex ? getTexture(maps._MainTex) : null,
    maps._BumpMap ? getTexture(maps._BumpMap) : null,
    maps._MetallicGlossMap ? getTexture(maps._MetallicGlossMap) : null,
    maps._OcclusionMap ? getTexture(maps._OcclusionMap) : null,
    maps._EmissionMap ? getTexture(maps._EmissionMap) : null
  ]);
  if (map) { map.colorSpace = THREE.SRGBColorSpace; material.map = map; }
  if (normal) material.normalMap = normal;
  if (metal) material.metalnessMap = metal;
  if (occlusion) { material.aoMap = occlusion; material.aoMapIntensity = 1; }
  if (emission) {
    emission.colorSpace = THREE.SRGBColorSpace;
    material.emissive = new THREE.Color(0xffffff);
    material.emissiveMap = emission;
    material.emissiveIntensity = 1;
  }
  material.needsUpdate = true;
  return material;
}

export default function KnifePreview({ item, className = '' }: { item: KnifeItem; className?: string }) {
  const host = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const node = host.current, target = canvas.current, asset = ASSETS[keyOf(item)];
    if (!node || !target || !asset) return;
    let disposed = false, renderer: THREE.WebGLRenderer | null = null;
    let generation = 0;
    let object: THREE.Group | null = null, material: THREE.MeshStandardMaterial | null = null;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(32,1,.01,1000);
    scene.add(new THREE.HemisphereLight(0xffffff,0x35354a,2.1));
    const key = new THREE.DirectionalLight(0xffffff,3.2); key.position.set(3,5,6); scene.add(key);
    const fill = new THREE.DirectionalLight(0xaac2ff,1.2); fill.position.set(-4,1,-3); scene.add(fill);
    let resizeObserver: ResizeObserver | null = null;
    const draw = () => {
      if (!renderer || disposed) return;
      const w=Math.max(1,node.clientWidth),h=Math.max(1,node.clientHeight);
      renderer.setSize(w,h,false); camera.aspect=w/h; camera.updateProjectionMatrix(); renderer.render(scene,camera);
    };
    const releaseRenderer = () => {
      resizeObserver?.disconnect();
      resizeObserver = null;
      window.removeEventListener('resize',draw);
      object?.traverse(child=>{if((child as THREE.Mesh).isMesh)(child as THREE.Mesh).geometry.dispose();});
      object = null;
      material?.dispose();
      material = null;
      generation += 1;
      if (renderer) {
        renderer.forceContextLoss();
        renderer.dispose();
        renderer = null;
      }
    };
    const initialize = () => {
      if (disposed || renderer) return;
      try {
        renderer = new THREE.WebGLRenderer({canvas:target,alpha:true,antialias:true,powerPreference:'low-power'});
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1,1.5));
        renderer.outputColorSpace = THREE.SRGBColorSpace;
        renderer.toneMapping = THREE.ACESFilmicToneMapping;
        renderer.toneMappingExposure = 1.15;
      } catch { return; }
      const currentGeneration = ++generation;
      resizeObserver = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(draw) : null;
    resizeObserver?.observe(node); window.addEventListener('resize',draw);
    const parts = asset.parts || [{ file: asset.file, position: [0,0,0] as [number,number,number] }];
    Promise.all([
      createMaterial(asset.material),
      Promise.all(parts.map(part => new Promise<THREE.Group>((resolve,reject)=>new OBJLoader().load('/assets/standknife/'+part.file,resolve,undefined,reject)).then(mesh => {
        mesh.position.set(...part.position);
        return mesh;
      })))
    ]).then(([mat,loadedParts]) => {
      if (disposed || currentGeneration !== generation) {
        mat.dispose();
        loadedParts.forEach(part=>part.traverse(child=>{if((child as THREE.Mesh).isMesh)(child as THREE.Mesh).geometry.dispose();}));
        return;
      }
      material=mat;
      const mesh = new THREE.Group();
      loadedParts.forEach(part => mesh.add(part));
      object=mesh;
      mesh.traverse(child=>{
        const current = child as THREE.Mesh;
        if (!current.isMesh) return;
        current.material=mat;
        const uv = current.geometry.getAttribute('uv');
        if (uv && !current.geometry.getAttribute('uv2')) current.geometry.setAttribute('uv2',uv.clone());
      });
      const bounds=new THREE.Box3().setFromObject(mesh), center=bounds.getCenter(new THREE.Vector3()), sphere=bounds.getBoundingSphere(new THREE.Sphere());
      mesh.position.sub(center); scene.add(mesh);
      const radius=Math.max(sphere.radius,.25);
      camera.position.set(radius*1.45,radius*.92,radius*2.55);
      camera.near=Math.max(.001,radius/100); camera.far=radius*30; camera.lookAt(0,0,0);
      draw();
    }).catch(()=>{ /* Keep the existing catalog artwork if WebGL or an asset is unavailable. */ });
      draw();
    };
    let visibilityObserver: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== 'undefined') {
      visibilityObserver = new IntersectionObserver(entries => {
        for (const entry of entries) {
          if (entry.isIntersecting) initialize();
          else releaseRenderer();
        }
      }, { rootMargin: '100px' });
      visibilityObserver.observe(node);
    } else initialize();
    return () => {
      disposed=true;
      visibilityObserver?.disconnect();
      releaseRenderer();
    };
  },[item.game_model,item.skin_name,item.type]);
  return <div ref={host} className={`standknife-preview ${className}`} aria-label={`${item.game_model || 'Нож'} — ${item.skin_name || ''}`}><canvas ref={canvas}/></div>;
}
