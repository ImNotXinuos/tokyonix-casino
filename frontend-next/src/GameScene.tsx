import { useEffect, useRef } from 'react';
import { Application, BlurFilter, Container, Graphics, Text } from 'pixi.js';
import { gsap } from 'gsap';

type Game='slots'|'roulette'|'dice'|'coin'|'blackjack'|'crash';
type Props={game:Game;busy:boolean;result:Record<string,any>|null;crash:Record<string,any>|null};
const C={gold:0xe9c77d,gold2:0xb8873f,ink:0x080d12,panel:0x111a20,green:0x07533f,green2:0x0b7455,ivory:0xf5eddb,red:0x9d2945,muted:0x91a19a};
const symbols=['7','◆','★','●','✦','♛'];
const label=(value:any)=>String(value??'');
function text(value:string,size:number,color= C.ivory,weight='700'){
 const t=new Text({text:value,style:{fontFamily:'Arial, sans-serif',fontSize:size,fontWeight:weight,fill:color,align:'center',dropShadow:{color:0x000000,alpha:.35,blur:3,distance:2}}});
 t.anchor.set(.5);return t;
}
function rounded(g:Graphics,x:number,y:number,w:number,h:number,r:number,fill:number,stroke?:number,width=1){
 g.roundRect(x,y,w,h,r).fill(fill);
 if(stroke!==undefined)g.roundRect(x,y,w,h,r).stroke({color:stroke,width,alpha:.9});
}
function line(g:Graphics,points:number[],color:number,width=2,alpha=1){
 g.moveTo(points[0],points[1]);for(let i=2;i<points.length;i+=2)g.lineTo(points[i],points[i+1]);g.stroke({color,width,alpha,cap:'round',join:'round'});
}
function addLabel(parent:Container,value:string,x:number,y:number,size:number,color=C.ivory){
 const t=text(value,size,color);t.position.set(x,y);parent.addChild(t);return t;
}
function makeTable(root:Container){
 const glow=new Graphics().ellipse(0,36,385,210).fill({color:0x17a06f,alpha:.08});glow.filters=[new BlurFilter({strength:24,quality:2})];root.addChild(glow);
 const g=new Graphics();
 g.ellipse(0,36,360,190).fill({color:0x07100f}).stroke({color:C.gold2,width:5});
 g.ellipse(0,36,348,179).fill({color:C.green}).stroke({color:0x4c9a72,width:1.5,alpha:.8});
 g.ellipse(0,36,325,157).stroke({color:0xc9a45d,width:1,alpha:.26});
 g.ellipse(0,36,305,140).stroke({color:0xffffff,width:1,alpha:.07});
 root.addChild(g);
}
function makeCard(root:Container,value:string,suit:string,x:number,y:number,rotation=0){
 const card=new Container();card.position.set(x,y);card.rotation=rotation;
 const shadow=new Graphics().roundRect(-38,-54,76,108,8).fill({color:0x000000,alpha:.42});shadow.position.set(3,5);card.addChild(shadow);
 const face=new Graphics();rounded(face,-38,-54,76,108,8,0xf5efdf,0xd3c5a6,1.4);card.addChild(face);
 const red=suit==='♥'||suit==='♦';const ink=red?C.red:0x17232a;
 const a=addLabel(card,value,-23,-34,19,ink);a.anchor.set(.5);
 addLabel(card,suit,0,1,37,ink);
 const b=addLabel(card,value,23,35,18,ink);b.rotation=Math.PI;
 root.addChild(card);return card;
}
function makeDiceFace(root:Container,value:number,x:number,y:number,rotation=0){
 const die=new Container();die.position.set(x,y);die.rotation=rotation;
 const g=new Graphics();rounded(g,-57,-57,114,114,22,0xf4ead8,0xbda77f,3);
 g.roundRect(-50,-50,100,100,17).stroke({color:0xffffff,width:1.2,alpha:.7});die.addChild(g);
 const spots:Record<number,number[][]>={1:[[0,0]],2:[[-1,-1],[1,1]],3:[[-1,-1],[0,0],[1,1]],4:[[-1,-1],[1,-1],[-1,1],[1,1]],5:[[-1,-1],[1,-1],[0,0],[-1,1],[1,1]],6:[[-1,-1],[1,-1],[-1,0],[1,0],[-1,1],[1,1]]};
 for(const [px,py] of spots[value]||spots[1]){const p=new Graphics().circle(px*27,py*27,8).fill(C.red);die.addChild(p);}
 root.addChild(die);return die;
}
function buildScene(game:Game,root:Container){
 const animations:gsap.core.Tween[]=[];
 const items:Record<string,any>={};
 if(game==='slots'){
  const aura=new Graphics().roundRect(-210,-185,420,360,42).fill({color:0x9b6b27,alpha:.08});aura.filters=[new BlurFilter({strength:22,quality:2})];root.addChild(aura);
  const cabinet=new Graphics();rounded(cabinet,-194,-174,388,330,28,0x151b20,0x8e6a32,5);rounded(cabinet,-181,-160,362,302,22,0x222a2e,0xd8b66d,1.5);
  cabinet.roundRect(-160,-143,320,38,12).fill({color:0x10171b});root.addChild(cabinet);
  addLabel(root,'TOKYONIX  •  ROYAL REELS',0,-124,17,C.gold);
  const screen=new Graphics();rounded(screen,-158,-88,316,155,15,0x070b0d,0xc39a4e,2);root.addChild(screen);
  const reels:Container[]=[];
  for(let i=0;i<3;i++){
   const x=-103+i*103,window=new Container();window.position.set(x,0);
   const mask=new Graphics().roundRect(-43,-69,86,138,10).fill(0xffffff);window.addChild(mask);
   const strip=new Container();window.addChild(strip);strip.mask=mask;
   for(let j=0;j<12;j++){const sym=text(symbols[(j+i*2)%symbols.length],43,(j%2?C.gold:C.ivory));sym.position.set(0,j*68-110);strip.addChild(sym);}
   root.addChild(window);reels.push(strip);
   const bezel=new Graphics();bezel.roundRect(x-43,-69,86,138,10).stroke({color:C.gold,width:2,alpha:.85});root.addChild(bezel);
  }
  const foot=new Graphics();rounded(foot,-140,83,280,48,13,0x10171b,0x9b783e,2);root.addChild(foot);
  addLabel(root,'BET  •  SPIN  •  WIN',0,107,14,0xd7bd85);
  const lever=new Container();lever.position.set(178,-22);const rod=new Graphics().roundRect(-5,-52,10,75,5).fill(C.gold);const knob=new Graphics().circle(0,-56,15).fill(C.red).stroke({color:0xf0c977,width:3});lever.addChild(rod,knob);root.addChild(lever);
  items.reels=reels;items.lever=lever;
  if(true){animations.push(gsap.to(lever,{rotation:.12,duration:.65,repeat:-1,yoyo:true,ease:'sine.inOut',paused:true}));}
 }
 if(game==='roulette'){
  makeTable(root);
  const wheel=new Container();wheel.position.set(0,30);
  const outer=new Graphics().circle(0,0,145).fill({color:0x090d10}).stroke({color:C.gold,width:8});
  outer.circle(0,0,133).fill({color:0x9b7135}).stroke({color:0xe6c47b,width:2});
  wheel.addChild(outer);
  const count=37;
  for(let i=0;i<count;i++){
   const a=(i/count)*Math.PI*2-Math.PI/2,b=((i+1)/count)*Math.PI*2-Math.PI/2;
   const wedge=new Graphics().moveTo(0,0).arc(0,0,125,a,b).lineTo(0,0).fill(i===0?0x08754f:i%2?0x9e263e:0x11191e);
   wheel.addChild(wedge);
   const mid=(a+b)/2,tx=Math.cos(mid)*108,ty=Math.sin(mid)*108;
   const num=text(String(i===0?0:i),10,0xf4dfad);num.position.set(tx,ty);num.rotation=mid+Math.PI/2;wheel.addChild(num);
  }
  const hub=new Graphics().circle(0,0,45).fill({color:0x171c20}).stroke({color:C.gold,width:4});hub.circle(0,0,29).fill({color:0x98703a}).stroke({color:0xf0d58f,width:2});wheel.addChild(hub);
  const ball=new Graphics().circle(0,-116,8).fill(0xffffff).stroke({color:0xe8d6a5,width:2});wheel.addChild(ball);
  root.addChild(wheel);items.wheel=wheel;items.ball=ball;
 }
 if(game==='dice'){
  makeTable(root);
  const dice=[makeDiceFace(root,2,-105,10,-.12),makeDiceFace(root,5,45,-8,.14)];
  addLabel(root,'LUCKY DICE',0,-145,16,C.gold);items.dice=dice;
 }
 if(game==='coin'){
  makeTable(root);
  const coin=new Container();coin.position.set(0,6);
  const shadow=new Graphics().ellipse(0,69,105,24).fill({color:0x000000,alpha:.38});coin.addChild(shadow);
  const rim=new Graphics().circle(0,0,94).fill({color:0x9b692b}).stroke({color:0xf4d58c,width:5});rim.circle(0,0,82).fill({color:0xd9a94c}).stroke({color:0xffe6a1,width:2});rim.circle(0,0,68).fill({color:0xb78332}).stroke({color:0x80521e,width:2});
  coin.addChild(rim);addLabel(coin,'T',0,-2,76,0x70451d);addLabel(coin,'TOKYONIX',0,51,12,0xffe4a0);
  root.addChild(coin);items.coin=coin;
 }
 if(game==='blackjack'){
  makeTable(root);
  addLabel(root,'BLACKJACK',0,-144,17,C.gold);
  const cards=[makeCard(root,'A','♠',-115,8,-.12),makeCard(root,'K','♥',-25,-3,.03),makeCard(root,'?','♣',80,-12,.12)];
  items.cards=cards;
  addLabel(root,'PLAYER',-116,112,12,0xd7bd85);addLabel(root,'DEALER',110,112,12,0xd7bd85);
 }
 if(game==='crash'){
  const bg=new Graphics();rounded(bg,-390,-190,780,380,25,0x09131a,0x29434b,1);root.addChild(bg);
  for(let i=0;i<6;i++){const y=-130+i*48;line(bg,[-340,y,340,y],0x34535a,1,.35);}
  for(let i=0;i<9;i++){const x=-320+i*80;line(bg,[x,-145,x,145],0x34535a,1,.25);}
  const area=new Graphics();area.moveTo(-330,130).lineTo(-330,130).lineTo(330,-130).lineTo(330,130).closePath().fill({color:0x16b78b,alpha:.08});root.addChild(area);
  const path=new Graphics();line(path,[-330,130,-260,112,-190,92,-120,65,-50,26,20,-28,90,-88,160,-140],0x4ce0b1,4,.95);root.addChild(path);
  const glow=new Graphics().circle(160,-140,13).fill({color:0x4ce0b1,alpha:.22});glow.filters=[new BlurFilter({strength:14,quality:2})];root.addChild(glow);
  const rocket=addLabel(root,'✦',160,-140,31,0xc7ffe9);items.path=path;items.rocket=rocket;items.area=area;
  addLabel(root,'LIVE MULTIPLIER',-265,-153,12,0x8aa9a5);
  const mult=addLabel(root,'1.00×',245,-150,22,C.gold);items.mult=mult;
 }
 return items;
}
export default function GameScene({game,busy,result,crash}:Props){
 const host=useRef<HTMLDivElement>(null),state=useRef({busy,result,crash});
 state.current={busy,result,crash};
 useEffect(()=>{
  const element=host.current;if(!element)return;
  let disposed=false,app:Application|undefined,root:Container|undefined,items:Record<string,any>={},lastBusy=false,lastTime=0;
  const tweens:gsap.core.Tween[]=[];
  const init=async()=>{
   const instance=new Application();app=instance;
   await instance.init({resizeTo:element,backgroundAlpha:0,antialias:true,autoDensity:true,resolution:Math.min(window.devicePixelRatio||1,1.5),preference:'webgl',powerPreference:'high-performance'});
   if(disposed){instance.destroy({removeView:true},{children:true,texture:true});return;}
   element.appendChild(instance.canvas);
   const backdrop=new Graphics();backdrop.roundRect(0,0,900,520,30).fill({color:0x0a1015});instance.stage.addChild(backdrop);
   const topGlow=new Graphics().ellipse(450,165,360,200).fill({color:0x1d624b,alpha:.1});topGlow.filters=[new BlurFilter({strength:45,quality:2})];instance.stage.addChild(topGlow);
   root=new Container();root.position.set(450,260);instance.stage.addChild(root);
   items=buildScene(game,root);
   const resize=()=>{
    if(!app||!root)return;const w=app.screen.width,h=app.screen.height;
    const scale=Math.min(w/900,h/520);root.scale.set(scale);root.position.set(w/2,h/2);
    backdrop.clear().roundRect(0,0,w,h,22).fill({color:0x0a1015});
    topGlow.position.set(w/2,h*.33);topGlow.scale.set(w/900,h/520);
   };
   resize();const observer=new ResizeObserver(resize);observer.observe(element);
   const tick=(ticker:any)=>{
    if(disposed)return;const now=performance.now(),s=state.current,active=!!s.busy;
    if(active&&!lastBusy){
     if(game==='slots'){items.reels?.forEach((strip:Container,i:number)=>{tweens.push(gsap.to(strip,{y:-900,duration:1.1+i*.16,repeat:-1,ease:'none'}));});}
     if(game==='roulette'){tweens.push(gsap.to(items.wheel.rotation,{z:Math.PI*14,duration:6,ease:'power1.out'}));tweens.push(gsap.to(items.ball,{rotation:Math.PI*16,duration:5,ease:'power2.out'}));}
     if(game==='dice'){items.dice?.forEach((d:Container,i:number)=>tweens.push(gsap.to(d.rotation,{z:d.rotation+(i?9:-11),duration:1.4,repeat:-1,yoyo:true,ease:'sine.inOut'})));}
     if(game==='coin'){tweens.push(gsap.to(items.coin.scale,{x:.05,duration:.22,repeat:7,yoyo:true,ease:'sine.inOut'}));}
     if(game==='blackjack'){items.cards?.forEach((c:Container,i:number)=>tweens.push(gsap.to(c,{y:c.y-18,duration:.2,repeat:3,yoyo:true,delay:i*.08}))); }
     if(game==='crash'){tweens.push(gsap.to(items.rocket,{x:245,y:-185,duration:7,ease:'power1.in'}));}
    }
    if(!active&&lastBusy){
     tweens.splice(0).forEach(t=>t.kill());
     if(game==='slots'){
      const values=Array.isArray(s.result?.symbols)?s.result.symbols:[];
      items.reels?.forEach((strip:Container,i:number)=>{strip.y=0;const symbolsText=strip.children.filter((v:any)=>v instanceof Text) as Text[];const wanted=String(values[i]??symbols[i]);symbolsText.forEach((v:Text,j:number)=>v.text=j===1?wanted:symbols[(i+j)%symbols.length]);const target=-(68*(Math.max(0,symbols.indexOf(wanted))+1));gsap.fromTo(strip,{y:-600},{y:target,duration:.8+i*.18,ease:'back.out(1.2)'});});
     }
     if(game==='roulette'){const n=Number(s.result?.result?.number??s.result?.number??0);gsap.to(items.wheel.rotation,{z:Math.PI*14+(n/37)*Math.PI*2,duration:2.4,ease:'power4.out'});}
     if(game==='dice'){const value=Number(s.result?.result?.roll??s.result?.roll??1);items.dice?.forEach((d:Container,i:number)=>gsap.to(d.rotation,{z:(i?1:-1)*.08,duration:.45,ease:'back.out(2)'}));}
     if(game==='coin'){const side=String(s.result?.result?.side??s.result?.side??'heads').toLowerCase();gsap.to(items.coin.scale,{x:1,y:1,duration:.25,ease:'back.out(2)'});items.coin.rotation=Math.PI*(side==='tails'?1:0);}
     if(game==='blackjack'){const cards=items.cards||[];const val=String(s.result?.hand?.[0]?.rank??s.result?.result?.card??'A');if(cards[2]){cards[2].children.forEach((child:any)=>{if(child instanceof Text&&child.text==='?')child.text=val;});gsap.fromTo(cards[2],{y:-100,alpha:0},{y:-12,alpha:1,duration:.65,ease:'back.out(1.5)'});}}
    }
    if(game==='crash'){const m=Math.max(1,Number(s.crash?.multiplier||1));if(items.mult)items.mult.text=m.toFixed(2)+'×';}
    lastBusy=active;lastTime=now;
   };
   instance.ticker.add(tick);
   return ()=>observer.disconnect();
  };
  let cleanupObserver:(()=>void)|undefined;
  void init().then(fn=>{cleanupObserver=fn;});
  return ()=>{disposed=true;cleanupObserver?.();tweens.forEach(t=>t.kill());if(app){app.stop();app.destroy({removeView:true},{children:true,texture:true});}};
 },[game]);
 return <div className="pixi-game-stage" ref={host} role="img" aria-label={'Казино-сцена игры: '+game}/>;
}
