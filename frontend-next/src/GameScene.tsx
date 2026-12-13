import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { gsap } from 'gsap';

type Game='slots'|'roulette'|'dice'|'coin'|'blackjack'|'crash';
type Props={game:Game;busy:boolean;result:Record<string,any>|null;crash:Record<string,any>|null};
const GOLD=0xe8c477;
const symbols=['7','◆','★','●','✦','♛'];
const mat=(color:number,metalness=.1,roughness=.45)=>new THREE.MeshStandardMaterial({color,metalness,roughness});
function labelTexture(text:string,color:string='#f8e7c2'){
 const c=document.createElement('canvas');c.width=256;c.height=256;const x=c.getContext('2d')!;
 x.clearRect(0,0,256,256);x.fillStyle=color;x.font='900 130px Arial';x.textAlign='center';x.textBaseline='middle';x.fillText(text,128,132);
 const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;return t;
}
function makeReel(){
 const group=new THREE.Group();
 const strip=document.createElement('canvas');strip.width=256;strip.height=1024;
 const c=strip.getContext('2d')!;c.fillStyle='#eee4ce';c.fillRect(0,0,256,1024);
 symbols.concat(symbols).forEach((s,i)=>{c.fillStyle=i%2?'#f4ead8':'#fff8e9';c.fillRect(4,i*128+4,248,120);c.fillStyle=['#a72f49','#a87924','#287c69','#334b88','#8a4c9c','#9b6b22'][i%6];c.font='900 82px Arial';c.textAlign='center';c.textBaseline='middle';c.fillText(s,128,i*128+64);});
 const texture=new THREE.CanvasTexture(strip);texture.colorSpace=THREE.SRGBColorSpace;texture.wrapT=THREE.RepeatWrapping;texture.repeat.set(1,1);
 const cylinder=new THREE.Mesh(new THREE.CylinderGeometry(.34,.34,.23,48,1,true),new THREE.MeshStandardMaterial({map:texture,metalness:.18,roughness:.28,side:THREE.DoubleSide}));
 cylinder.rotation.z=Math.PI/2;group.add(cylinder);
 const rim=mat(GOLD,.8,.2);
 for(const x of [-.12,.12]){const ring=new THREE.Mesh(new THREE.TorusGeometry(.34,.018,8,48),rim);ring.rotation.y=Math.PI/2;ring.position.x=x;group.add(ring);}
 return {group,cylinder,texture};
}
function pipFace(value:number){
 const g=new THREE.Group();const p=mat(0x9d2945,.05,.35);
 const coords:Record<number,number[][]>={1:[[0,0]],2:[[-1,-1],[1,1]],3:[[-1,-1],[0,0],[1,1]],4:[[-1,-1],[1,-1],[-1,1],[1,1]],5:[[-1,-1],[1,-1],[0,0],[-1,1],[1,1]],6:[[-1,-1],[1,-1],[-1,0],[1,0],[-1,1],[1,1]]};
 for(const [x,y] of coords[value]){const dot=new THREE.Mesh(new THREE.SphereGeometry(.075,16,12),p);dot.position.set(x*.23,y*.23,.205);g.add(dot);}
 return g;
}
function orientDie(value:number){
 // Face 1 is +Z, 6 is -Z, 2/5 are +Y/-Y, 3/4 are +X/-X.
 const map:Record<number,THREE.Euler>={1:new THREE.Euler(0,0,0),6:new THREE.Euler(Math.PI,0,0),2:new THREE.Euler(-Math.PI/2,0,0),5:new THREE.Euler(Math.PI/2,0,0),3:new THREE.Euler(0,Math.PI/2,0),4:new THREE.Euler(0,-Math.PI/2,0)};
 return map[value]||map[1];
}
export default function GameScene({game,busy,result,crash}:Props){
 const host=useRef<HTMLDivElement>(null),props=useRef({busy,result,crash});
 props.current={busy,result,crash};
 useEffect(()=>{
  const element=host.current;if(!element)return;
  let disposed=false,frame=0,lastBusy=false,spinStart=0,stopped=false,lastTick=0;
  const scene=new THREE.Scene();scene.background=null;scene.fog=new THREE.FogExp2(0x090d18,.075);
  const camera=new THREE.PerspectiveCamera(36,1,.1,80);camera.position.set(0,1.35,6.6);camera.lookAt(0,.15,0);
  const renderer=new THREE.WebGLRenderer({alpha:true,antialias:false,powerPreference:'high-performance'});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.25));renderer.setSize(element.clientWidth,element.clientHeight);renderer.outputColorSpace=THREE.SRGBColorSpace;
  renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.15;element.appendChild(renderer.domElement);
  scene.add(new THREE.HemisphereLight(0xb8c9ff,0x17101d,2.1));
  const key=new THREE.DirectionalLight(0xffe0ad,3.2);key.position.set(-3,5,5);scene.add(key);
  const rim=new THREE.PointLight(0x8a6cff,18,9);rim.position.set(3,2,-2);scene.add(rim);
  const floor=new THREE.Mesh(new THREE.CircleGeometry(3.2,64),new THREE.MeshBasicMaterial({color:0x151a29,transparent:true,opacity:.78}));floor.rotation.x=-Math.PI/2;floor.position.y=-1.05;scene.add(floor);
  const gold=mat(GOLD,.82,.22), dark=mat(0x171b29,.55,.3), ivory=mat(0xf4ead8,.08,.28), red=mat(0xa92d49,.25,.3), green=mat(0x0d7357,.35,.32);
  let group=new THREE.Group();scene.add(group);
  const reels:{group:THREE.Group;cylinder:THREE.Mesh;texture:THREE.CanvasTexture}[]=[];
  const fallbackParts:THREE.Object3D[]=[];
  let die:THREE.Group|null=null,coin:THREE.Group|null=null,coinAsset:THREE.Group|null=null,coinMixer:THREE.AnimationMixer|null=null,coinSpin:THREE.AnimationAction|null=null,coinBob:THREE.AnimationAction|null=null,wheel:THREE.Object3D|null=null,crashLine:THREE.Line|null=null,rocket:THREE.Object3D|null=null,slotLever:THREE.Object3D|null=null;
  const addFrame=(w:number,h:number,d:number)=>{const body=new THREE.Mesh(new RoundedBoxGeometry(w,h,d,5,.12),dark);group.add(body);fallbackParts.push(body);return body;};
  if(game==='slots'){
   addFrame(3.25,2.8,.65);
   const trim=new THREE.Mesh(new RoundedBoxGeometry(2.82,1.22,.12,4,.09),gold);trim.position.set(0,.35,.4);group.add(trim);fallbackParts.push(trim);
   const screen=new THREE.Mesh(new RoundedBoxGeometry(2.68,1.05,.08,4,.05),mat(0x090b13,.2,.2));screen.position.set(0,.35,.48);group.add(screen);fallbackParts.push(screen);
   const loader=new GLTFLoader();
   const addSlotModel=(g:THREE.Group,vinish:boolean)=>{if(disposed||game!=='slots')return;const model=g;model.scale.setScalar(vinish?1.25:1.12);model.position.set(0,vinish?-1.02:-.28,0);group.add(model);fallbackParts.forEach(part=>part.visible=false);if(vinish)slotLever=model.getObjectByName('Slot_Lever')||model.getObjectByName('lever')||null;};
   loader.load('./models/slot-machine-vinish.glb',g=>addSlotModel(g.scene,true),undefined,()=>loader.load('./models/slot-machine.glb',g=>addSlotModel(g.scene,false),undefined,()=>{}));
   for(let i=0;i<3;i++){const reel=makeReel();reel.group.scale.setScalar(.36);reel.group.position.set((i-1)*.255,.27,.68);group.add(reel.group);reels.push(reel);}
   const top=new THREE.Mesh(new THREE.BoxGeometry(2.4,.13,.1),gold);top.position.set(0,1.17,.43);group.add(top);fallbackParts.push(top);
   const lever=new THREE.Group();lever.position.set(1.53,.1,.25);group.add(lever);
   const rod=new THREE.Mesh(new THREE.CylinderGeometry(.045,.045,.95,16),gold);rod.position.y=.35;lever.add(rod);
   const knob=new THREE.Mesh(new THREE.SphereGeometry(.15,24,16),red);knob.position.y=.86;lever.add(knob);fallbackParts.push(lever);
   gsap.to(lever.rotation,{z:-.4,duration:.32,repeat:-1,yoyo:true,paused:true});
  }
  if(game==='dice'){
   die=new THREE.Group();group.add(die);
   const fallbackDie=new THREE.Group();die.add(fallbackDie);
   const cube=new THREE.Mesh(new RoundedBoxGeometry(1.7,1.7,1.7,8,.18),ivory);fallbackDie.add(cube);
   for(let v=1;v<=6;v++){const face=pipFace(v);const e=orientDie(v);face.rotation.copy(e);face.position.set(0,0,0);fallbackDie.add(face);}
   die.rotation.set(.5,.7,.2);
   new GLTFLoader().load('./models/die.glb',g=>{if(disposed||game!=='dice'||!die)return;g.scene.scale.setScalar(.82);die.add(g.scene);fallbackDie.visible=false;},undefined,()=>{});
  }
  if(game==='coin'){
   coin=new THREE.Group();group.add(coin);
   const body=new THREE.Mesh(new THREE.CylinderGeometry(.92,.92,.16,48),gold);body.rotation.x=Math.PI/2;coin.add(body);
   const face=new THREE.Mesh(new THREE.CircleGeometry(.82,48),mat(0xe4b955,.72,.2));face.position.z=.09;coin.add(face);
   const back=new THREE.Mesh(new THREE.CircleGeometry(.82,48),mat(0xc18a35,.72,.22));back.position.z=-.09;back.rotation.y=Math.PI;coin.add(back);
   const t=new THREE.Mesh(new THREE.CircleGeometry(.48,32),new THREE.MeshBasicMaterial({map:labelTexture('T','#70451a'),transparent:true}));t.position.z=.1;coin.add(t);
   const fallbackCoin=coin;
   const loader=new GLTFLoader();
   loader.load('./models/coin.glb',g=>{
    if(disposed||game!=='coin')return;
    coinAsset=new THREE.Group();coinAsset.add(g.scene);coinAsset.scale.setScalar(3.2);group.add(coinAsset);fallbackCoin.visible=false;
    coinMixer=new THREE.AnimationMixer(g.scene);
    const spin=g.animations.find(a=>a.name.toLowerCase().includes('spin'));
    const bob=g.animations.find(a=>a.name.toLowerCase().includes('bob'));
    if(spin)coinSpin=coinMixer.clipAction(spin);
    if(bob)coinBob=coinMixer.clipAction(bob);
    if(props.current.busy)coinSpin?.play();else coinBob?.play();
   },undefined,()=>{});
  }
  if(game==='roulette'){
   const fallbackWheel=new THREE.Group();group.add(fallbackWheel);wheel=fallbackWheel;
   const base=new THREE.Mesh(new THREE.CylinderGeometry(1.55,1.55,.22,96),dark);fallbackWheel.add(base);
   for(let i=0;i<37;i++){const a=i*Math.PI*2/37;const wedge=new THREE.Mesh(new THREE.BoxGeometry(.23,.035,1.2),i===0?green:(i%2?red:dark));wedge.position.set(Math.sin(a)*.78,.13,Math.cos(a)*.78);wedge.rotation.y=a;fallbackWheel.add(wedge);}
   const hub=new THREE.Mesh(new THREE.CylinderGeometry(.4,.48,.28,48),gold);hub.position.y=.2;fallbackWheel.add(hub);
   const ball=new THREE.Mesh(new THREE.SphereGeometry(.07,20,16),ivory);ball.position.set(0,.3,1.25);fallbackWheel.add(ball);
   new GLTFLoader().load('./models/roulette-wheel.glb',g=>{if(disposed||game!=='roulette')return;const model=g.scene;model.scale.setScalar(1.75);model.position.y=-.55;group.add(model);fallbackWheel.visible=false;wheel=model.getObjectByName('Roulette_Wheel_Rotor')||model.getObjectByName('rotor')||model;},undefined,()=>{});
  }
  if(game==='blackjack'){
   const fallbackTable=new THREE.Mesh(new THREE.CylinderGeometry(2.1,2.1,.18,64),green);fallbackTable.scale.z=.66;fallbackTable.position.y=-.25;group.add(fallbackTable);
   new GLTFLoader().load('./models/blackjack-table.glb',g=>{if(disposed||game!=='blackjack')return;g.scene.scale.setScalar(.82);g.scene.position.y=-.75;group.add(g.scene);fallbackTable.visible=false;},undefined,()=>{});
   new GLTFLoader().load('./models/card-shoe-and-cards.glb',g=>{if(disposed||game!=='blackjack')return;g.scene.scale.setScalar(1.7);g.scene.position.set(1.35,.05,.35);group.add(g.scene);},undefined,()=>{});
   for(let i=0;i<5;i++){const card=new THREE.Mesh(new RoundedBoxGeometry(.65,.94,.045,4,.04),ivory);card.position.set((i-2)*.73,.35,.1);card.rotation.y=(i-2)*-.12;group.add(card);gsap.fromTo(card.position,{y:-1.2},{y:.35,duration:.55,delay:i*.12,ease:'back.out(1.5)'});}
  }
  if(game==='crash'){
   const pts:THREE.Vector3[]=[];for(let i=0;i<32;i++){const x=-2.3+i*.15;pts.push(new THREE.Vector3(x,-.8+Math.pow(i/31,1.8)*1.8,0));}
   const geo=new THREE.BufferGeometry().setFromPoints(pts);crashLine=new THREE.Line(geo,new THREE.LineBasicMaterial({color:0x61e5bd,linewidth:3}));group.add(crashLine);
   const orb=new THREE.Mesh(new THREE.SphereGeometry(.12,24,16),new THREE.MeshBasicMaterial({color:0x9ffff0}));orb.position.copy(pts[pts.length-1]);group.add(orb);
   gsap.to(orb.scale,{x:1.55,y:1.55,z:1.55,duration:.65,repeat:-1,yoyo:true,ease:'sine.inOut'});
   new GLTFLoader().load('./models/rocket.glb',g=>{if(disposed||game!=='crash')return;rocket=g.scene;rocket.scale.setScalar(.58);rocket.rotation.z=-.68;rocket.position.set(-2.2,-.8,.22);group.add(rocket);},undefined,()=>{});
  }
  const resize=()=>{const w=element.clientWidth,h=element.clientHeight;if(!w||!h)return;camera.aspect=w/h;camera.updateProjectionMatrix();renderer.setSize(w,h,false);};
  const observer=new ResizeObserver(resize);observer.observe(element);
  const tick=(now:number)=>{
   if(disposed)return;frame=requestAnimationFrame(tick);const delta=lastTick?Math.min((now-lastTick)/1000,.05):1/60;lastTick=now;
   const state=props.current;const isBusy=!!state.busy;
   if(isBusy&&!lastBusy){spinStart=now;stopped=false;}
   if(!isBusy&&lastBusy){stopped=false;
    if(game==='dice'&&die){const value=Math.max(1,Math.min(6,Number(state.result?.result?.roll??state.result?.roll??1)||1));const target=orientDie(value);gsap.to(die.rotation,{x:target.x+Math.PI*4,y:target.y+Math.PI*4,z:target.z+Math.PI*4,duration:1.25,ease:'power4.out'});}
    if(game==='coin'&&coin){const tails=String(state.result?.result?.side??state.result?.side).toLowerCase()==='tails';coinSpin?.stop();coinBob?.reset().play();gsap.to((coinAsset||coin).rotation,{x:0,y:(tails?Math.PI:0)+Math.PI*12,z:0,duration:1.6,ease:'power3.out'});}
    if(game==='roulette'&&wheel){const n=Number(state.result?.result?.number??state.result?.number??0);gsap.to(wheel.rotation,{y:Math.PI*12+(n/37)*Math.PI*2,duration:3.1,ease:'power4.out'});}
   }
   if(game==='slots'&&reels.length){
    if(isBusy){const elapsed=(now-spinStart)/1000;reels.forEach((r,i)=>{r.group.rotation.x+=.22+(i*.035);r.group.position.y=.27+Math.sin(elapsed*18+i)*.018;});if(slotLever)slotLever.rotation.x=-.48+Math.sin(now*.025)*.12;}
    else if(lastBusy&&!stopped){stopped=true;const values=Array.isArray(state.result?.symbols)?state.result.symbols:[];reels.forEach((r,i)=>{const symbolIndex=Math.max(0,symbols.indexOf(String(values[i]??symbols[i])));const target=((symbolIndex/6)*Math.PI*2)+Math.PI*2*(8+i*2);gsap.to(r.group.rotation,{x:target,duration:1.1+i*.48,delay:i*.22,ease:'power4.out'});});}
    if(!isBusy&&slotLever)slotLever.rotation.x=0;
   }
   if(game==='dice'&&die&&isBusy){die.rotation.x+=.17;die.rotation.y+=.21;die.rotation.z+=.13;}
   if(game==='coin'&&coin&&isBusy){if(coinAsset){coinBob?.stop();coinSpin?.play();}else{coin.rotation.y+=.35;coin.rotation.x=Math.sin(now*.012)*.12;}}
   if(game==='roulette'&&wheel&&isBusy)wheel.rotation.y+=.13;
   if(game==='crash'&&crashLine){const mult=Math.max(1,Number(state.crash?.multiplier||1));const a=crashLine.geometry.getAttribute('position') as THREE.BufferAttribute;for(let i=0;i<a.count;i++){a.setY(i,-.8+Math.pow(i/31,1.8)*Math.min(2.5,mult/2));}a.needsUpdate=true;if(rocket){const progress=Math.min(.96,Math.log(mult)/Math.log(25));rocket.position.set(-2.2+progress*4.3,-.8+Math.pow(progress,1.8)*Math.min(2.5,mult/2)+.18,.22);if(isBusy)rocket.rotation.z=-.68+Math.sin(now*.009)*.035;}}
   coinMixer?.update(delta);lastBusy=isBusy;renderer.render(scene,camera);
  };
  frame=requestAnimationFrame(tick);
  return ()=>{disposed=true;cancelAnimationFrame(frame);observer.disconnect();renderer.dispose();renderer.forceContextLoss();renderer.domElement.remove();scene.traverse(o=>{const m=o as THREE.Mesh;if(m.geometry)m.geometry.dispose();if(m.material){const ms=Array.isArray(m.material)?m.material:[m.material];ms.forEach(v=>v.dispose());}});};
 },[game]);
 return <div className="pixi-game-stage" ref={host} role="img" aria-label={'3D-сцена игры: '+game}/>;
}
