import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js';

type KnifeItem = { game_model?: string; skin_name?: string; type?: string };
type Asset = { file: string; material: string };
const ASSETS: Record<string, Asset> = {
  'kunai|bone': { file: 'kunai_004.obj', material: 'Kunai_Bone_PBR' },
  'kunai|reaper': { file: 'kunai_004.obj', material: 'Kunai_Reaper_PBR' },
  'tanto|flow': { file: 'tanto.obj', material: 'KnifeTanto_Flow_PBR' },
  'tanto|malachite': { file: 'tanto.obj', material: 'KnifeTanto_Malachite_PBR' }
};
const keyOf = (item: KnifeItem) => `${String(item.game_model || '').trim().toLowerCase()}|${String(item.skin_name || '').trim().toLowerCase()}`;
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
  const [map,normal,metal] = await Promise.all([
    maps._MainTex ? getTexture(maps._MainTex) : null,
    maps._BumpMap ? getTexture(maps._BumpMap) : null,
    maps._MetallicGlossMap ? getTexture(maps._MetallicGlossMap) : null
  ]);
  if (map) { map.colorSpace = THREE.SRGBColorSpace; material.map = map; }
  if (normal) material.normalMap = normal;
  if (metal) material.metalnessMap = metal;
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
    let object: THREE.Group | null = null, material: THREE.MeshStandardMaterial | null = null;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(32,1,.01,1000);
    scene.add(new THREE.HemisphereLight(0xffffff,0x35354a,2.1));
    const key = new THREE.DirectionalLight(0xffffff,3.2); key.position.set(3,5,6); scene.add(key);
    const fill = new THREE.DirectionalLight(0xaac2ff,1.2); fill.position.set(-4,1,-3); scene.add(fill);
    try {
      renderer = new THREE.WebGLRenderer({canvas:target,alpha:true,antialias:true,powerPreference:'low-power'});
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1,1.5));
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.15;
    } catch { return; }
    const draw = () => {
      if (!renderer || disposed) return;
      const w=Math.max(1,node.clientWidth),h=Math.max(1,node.clientHeight);
      renderer.setSize(w,h,false); camera.aspect=w/h; camera.updateProjectionMatrix(); renderer.render(scene,camera);
    };
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(draw) : null;
    observer?.observe(node); window.addEventListener('resize',draw);
    Promise.all([
      createMaterial(asset.material),
      new Promise<THREE.Group>((resolve,reject)=>new OBJLoader().load('/assets/standknife/'+asset.file,resolve,undefined,reject))
    ]).then(([mat,mesh]) => {
      if (disposed) { mat.dispose(); return; }
      material=mat; object=mesh;
      mesh.traverse(child=>{ if ((child as THREE.Mesh).isMesh) (child as THREE.Mesh).material=mat; });
      const bounds=new THREE.Box3().setFromObject(mesh), center=bounds.getCenter(new THREE.Vector3()), sphere=bounds.getBoundingSphere(new THREE.Sphere());
      mesh.position.sub(center); scene.add(mesh);
      const radius=Math.max(sphere.radius,.25);
      camera.position.set(radius*1.45,radius*.92,radius*2.55);
      camera.near=Math.max(.001,radius/100); camera.far=radius*30; camera.lookAt(0,0,0);
      draw();
    }).catch(()=>{ /* Keep the existing catalog artwork if WebGL or an asset is unavailable. */ });
    draw();
    return () => {
      disposed=true; observer?.disconnect(); window.removeEventListener('resize',draw);
      object?.traverse(child=>{if((child as THREE.Mesh).isMesh)(child as THREE.Mesh).geometry.dispose();});
      material?.dispose(); renderer?.dispose();
    };
  },[item.game_model,item.skin_name,item.type]);
  return <div ref={host} className={`standknife-preview ${className}`} aria-label={`${item.game_model || 'Нож'} — ${item.skin_name || ''}`}><canvas ref={canvas}/></div>;
}
