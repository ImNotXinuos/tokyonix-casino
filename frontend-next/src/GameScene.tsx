import { useEffect, useRef } from 'react';
import { Application, Container, Graphics, Text } from 'pixi.js';
import { gsap } from 'gsap';

type Game='slots'|'roulette'|'dice'|'coin'|'blackjack'|'crash';
type Props={game:Game;busy:boolean;result:Record<string,any>|null;crash:Record<string,any>|null};

const K={bg:0x080d0c,deep:0x101715,panel:0x171f1b,edge:0x80602f,gold:0xd9b66f,bright:0xf4dfa0,cream:0xf4efdf,green:0x07513b,green2:0x0b684b,red:0x9b263c,black:0x111719,muted:0x9aa99e};
const SYMBOLS=['7','◆','♛','●','★','✦'];
const ROULETTE_ORDER=[0,32,15,19,4,21,2,25,17,34,6,27,13,36,11,30,8,23,10,5,24,16,33,1,20,14,31,9,22,18,29,7,28,12,35,3,26];
const ROULETTE_RED=new Set([1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36]);

function label(value:string,size:number,color=K.cream,weight:'400'|'500'|'600'|'700'|'800'|'900'='700'){
 const t=new Text({text:value,style:{fontFamily:'Georgia, Arial, sans-serif',fontSize:size,fontWeight:weight,fill:color,align:'center',letterSpacing:size>20?1:0,dropShadow:{color:0x000000,alpha:.5,blur:3,distance:2}}});
 t.anchor.set(.5);return t;
}
function rect(g:Graphics,x:number,y:number,w:number,h:number,r:number,fill:number,stroke?:number,sw=1){
 g.roundRect(x,y,w,h,r).fill(fill);if(stroke!==undefined)g.roundRect(x,y,w,h,r).stroke({color:stroke,width:sw,alpha:.95});
}
function txt(parent:Container,value:string,x:number,y:number,size:number,color=K.cream,weight:'400'|'500'|'600'|'700'|'800'|'900'='700'){
 const t=label(value,size,color,weight);t.position.set(x,y);parent.addChild(t);return t;
}
function line(g:Graphics,pts:number[],color:number,width=1,alpha=1){
 g.moveTo(pts[0],pts[1]);for(let i=2;i<pts.length;i+=2)g.lineTo(pts[i],pts[i+1]);g.stroke({color,width,alpha,cap:'round',join:'round'});
}
function panel(root:Container,x:number,y:number,w:number,h:number,r=18){
 const sh=new Graphics();sh.roundRect(x+4,y+7,w,h,r).fill({color:0x000000,alpha:.48});root.addChild(sh);
 const p=new Graphics();rect(p,x,y,w,h,r,K.panel,K.edge,2);p.roundRect(x+5,y+5,w-10,h-10,Math.max(8,r-5)).stroke({color:K.bright,width:1,alpha:.15});root.addChild(p);return p;
}
function chip(root:Container,x:number,y:number,color:number,value:string,scale=1){
 const c=new Container();c.position.set(x,y);c.scale.set(scale);
 const s=new Graphics();s.ellipse(2,7,30,12).fill({color:0x000000,alpha:.35});
 s.circle(0,0,29).fill({color:0x101514}).stroke({color:K.bright,width:2});
 s.circle(0,0,24).fill(color).stroke({color:0xf8e8bd,width:2});
 for(let i=0;i<8;i++){const a=i*Math.PI/4;s.moveTo(Math.cos(a)*20,Math.sin(a)*20).lineTo(Math.cos(a)*26,Math.sin(a)*26).stroke({color:K.cream,width:4});}
 s.circle(0,0,15).fill({color,alpha:.85}).stroke({color:K.cream,width:1,alpha:.75});c.addChild(s);
 const t=label(value,10,K.cream,'900');c.addChild(t);root.addChild(c);return c;
}
function table(root:Container){
 const halo=new Graphics().ellipse(0,32,390,205).fill({color:0x1b8c5c,alpha:.09});root.addChild(halo);
 const g=new Graphics();
 g.ellipse(0,35,366,192).fill({color:0x090d0c}).stroke({color:K.edge,width:9});
 g.ellipse(0,35,352,180).fill({color:0x06452f}).stroke({color:K.gold,width:2});
 g.ellipse(0,35,330,160).stroke({color:0xd7b56e,width:1.5,alpha:.48});
 g.ellipse(0,35,315,146).stroke({color:0xffffff,width:1,alpha:.11});
 for(let i=0;i<36;i++){const a=i*Math.PI/18;const x=Math.cos(a)*341,y=35+Math.sin(a)*169;g.circle(x,y,1.8).fill({color:K.bright,alpha:.55});}
 root.addChild(g);
 const plaque=new Graphics();rect(plaque,-102,177,204,27,10,0x111916,K.edge,1);txt(plaque,'TOKYONIX  •  CASINO',0,190,10,K.bright,'800');root.addChild(plaque);
}
function card(root:Container,value:string,suit:string,x:number,y:number,rotation=0,faceDown=false){
 const c=new Container();c.position.set(x,y);c.rotation=rotation;
 const shadow=new Graphics().roundRect(-39,-56,78,112,8).fill({color:0x000000,alpha:.48});shadow.position.set(3,5);c.addChild(shadow);
 const f=new Graphics();rect(f,-39,-56,78,112,8,faceDown?0x172b27:0xf6f0df,faceDown?K.gold:0xc9b98f,1.5);
 if(faceDown){
  f.roundRect(-33,-50,66,100,5).stroke({color:K.gold,width:1.5});
  for(let i=-5;i<=5;i++){line(f,[i*7,-47,i*7+47,0,i*7,47],K.gold,1,.28);line(f,[i*7,47,i*7-47,0,i*7,-47],K.gold,1,.28);}
 }else{
  c.addChild(f);const ink=suit==='♥'||suit==='♦'?K.red:0x18231f;
  txt(c,value,-24,-35,17,ink,'900');txt(c,suit,0,1,39,ink,'700');
  const bot=txt(c,value,24,36,16,ink,'900');bot.rotation=Math.PI;
 }
 if(faceDown)c.addChild(f);
 root.addChild(c);return c;
}
function die(root:Container,value:number,x:number,y:number,rotation=0){
 const d=new Container();d.position.set(x,y);d.rotation=rotation;
 const g=new Graphics();rect(g,-52,-52,104,104,20,0xe9e0cd,0xb7a57f,3);g.roundRect(-45,-45,90,90,15).stroke({color:0xffffff,width:1.2,alpha:.8});d.addChild(g);
 const pips:Record<number,number[][]>={1:[[0,0]],2:[[-1,-1],[1,1]],3:[[-1,-1],[0,0],[1,1]],4:[[-1,-1],[1,-1],[-1,1],[1,1]],5:[[-1,-1],[1,-1],[0,0],[-1,1],[1,1]],6:[[-1,-1],[1,-1],[-1,0],[1,0],[-1,1],[1,1]]};
 for(const [a,b] of pips[value]||pips[1]){const dot=new Graphics().circle(a*24,b*24,7.5).fill(K.red);d.addChild(dot);}
 root.addChild(d);return d;
}
function wheel(root:Container){
 const w=new Container();w.position.set(0,30);
 const rim=new Graphics();
 rim.circle(0,0,151).fill({color:0x07080d}).stroke({color:0xb5a0dc,width:2,alpha:.8});
 rim.circle(0,0,145).fill({color:0x181521}).stroke({color:0x76618f,width:5});
 rim.circle(0,0,137).fill({color:0x0d0e14}).stroke({color:0xd0c2e8,width:1,alpha:.5});
 rim.circle(0,0,128).fill({color:0x17141f}).stroke({color:0x9b83bd,width:2});
 w.addChild(rim);
 for(let i=0;i<37;i++){
  const a=i/37*Math.PI*2-Math.PI/2,b=(i+1)/37*Math.PI*2-Math.PI/2;
  const n=ROULETTE_ORDER[i],col=n===0?0x315d4b:ROULETTE_RED.has(n)?0x842f45:0x20212a;
  const wedge=new Graphics().moveTo(0,0).arc(0,0,124,a,b).lineTo(0,0).fill(col);w.addChild(wedge);
  const mid=(a+b)/2,number=label(String(n),10,0xf2edf9,'800');number.position.set(Math.cos(mid)*105,Math.sin(mid)*105);number.rotation=mid+Math.PI/2;w.addChild(number);
  const separator=new Graphics();line(separator,[Math.cos(a)*48,Math.sin(a)*48,Math.cos(a)*124,Math.sin(a)*124],0xcbb9e8,1,.28);w.addChild(separator);
  const stud=new Graphics().circle(Math.cos(mid)*132,Math.sin(mid)*132,2).fill({color:0xe0d4f4,alpha:.8});w.addChild(stud);
 }
 const inner=new Graphics().circle(0,0,48).fill({color:0x171420}).stroke({color:0xc2addf,width:3});
 inner.circle(0,0,37).fill({color:0x292235}).stroke({color:0x76618f,width:2});
 inner.circle(0,0,28).fill({color:0x111018}).stroke({color:0xb7a1d8,width:1});
 w.addChild(inner);
 const brand=label('T',25,0xe5d9f6,'900');brand.position.set(0,-3);w.addChild(brand);
 const brandSub=label('TOKYONIX',6,0xb7a1d8,'800');brandSub.position.set(0,17);w.addChild(brandSub);
 const ball=new Graphics().circle(0,-115,6).fill(0xf5f0ff).stroke({color:0x8e78b2,width:2});
 ball.filters=[];w.addChild(ball);
 const pointer=new Graphics();pointer.moveTo(-9,-157).lineTo(0,-143).lineTo(9,-157).closePath().fill(0xd7c4f4).stroke({color:0x40334f,width:1});root.addChild(pointer);
 root.addChild(w);return {wheel:w,ball,pointer};
}
function build(game:Game,root:Container){
 const it:Record<string,any>={};
 if(game==='slots'){
  panel(root,-208,-196,416,390,27);
  const crown=new Graphics();crown.moveTo(-145,-180).lineTo(-116,-211).lineTo(-72,-189).lineTo(-36,-215).lineTo(0,-189).lineTo(36,-215).lineTo(72,-189).lineTo(116,-211).lineTo(145,-180).closePath().fill({color:0x8c642d}).stroke({color:K.bright,width:2});root.addChild(crown);
  txt(root,'TOKYONIX',0,-169,27,K.bright,'900');txt(root,'ROYAL  •  JACKPOT',0,-142,10,0xd4b777,'800');
  const screen=new Graphics();rect(screen,-171,-119,342,183,16,0x050a08,K.gold,3);screen.roundRect(-164,-112,328,169,12).stroke({color:0xf4dfa0,width:1,alpha:.3});root.addChild(screen);
  const reels:Container[]=[];
  for(let i=0;i<3;i++){
   const x=-111+i*111,win=new Container();win.position.set(x,-27);
   const mask=new Graphics().roundRect(-48,-79,96,158,9).fill(0xffffff);win.addChild(mask);
   const strip=new Container();win.addChild(strip);strip.mask=mask;
   for(let j=0;j<18;j++){const v=label(SYMBOLS[(j+i*2)%SYMBOLS.length],44,j%3===0?K.bright:j%3===1?0xf0e6d0:0xc99b4c,'900');v.position.set(0,j*65-300);strip.addChild(v);}
   root.addChild(win);reels.push(strip);
   const bezel=new Graphics();rect(bezel,x-48,-106,96,158,9,0x000000,0x8e6d39,2);bezel.roundRect(x-43,-101,86,148,6).stroke({color:0xf2d999,width:1,alpha:.2});root.addChild(bezel);
   const shine=new Graphics();line(shine,[x-34,-96,x+28,-96],0xffffff,1,.17);root.addChild(shine);
  }
  const foot=new Graphics();rect(foot,-154,80,308,49,12,0x111916,K.edge,2);root.addChild(foot);
  txt(root,'SPIN TO WIN',0,104,15,K.bright,'900');
  const lever=new Container();lever.position.set(183,-14);const rod=new Graphics().roundRect(-5,-52,10,76,5).fill(K.gold);rod.roundRect(-2,-49,3,68,2).fill({color:0xffffff,alpha:.3});const knob=new Graphics().circle(0,-58,17).fill(K.red).stroke({color:K.bright,width:3});knob.circle(-5,-63,4).fill({color:0xffffff,alpha:.35});lever.addChild(rod,knob);root.addChild(lever);
  chip(root,-145,157,0x9b263c,'7',.65);chip(root,0,157,0x1d6a4e,'★',.65);chip(root,145,157,0x274b86,'T',.65);
  it.reels=reels;it.lever=lever;
 }
 if(game==='roulette'){
  table(root);const v=wheel(root);it.wheel=v.wheel;it.ball=v.ball;
  chip(root,-255,-95,0x9b263c,'10',.65);chip(root,255,-95,0x1d6a4e,'25',.65);
  txt(root,'EUROPEAN ROULETTE',0,-166,13,K.bright,'800');
 }
 if(game==='dice'){
  table(root);txt(root,'DICE  •  HIGH ROLLER',0,-159,14,K.bright,'800');
  it.dice=[die(root,2,-91,28,-.12),die(root,5,76,8,.14)];
  chip(root,-242,120,0x9b263c,'10',.65);chip(root,242,120,0x1d6a4e,'25',.65);
 }
 if(game==='coin'){
  table(root);txt(root,'DOUBLE OR NOTHING',0,-160,14,K.bright,'800');
  const coin=new Container();coin.position.set(0,8);
  const shadow=new Graphics().ellipse(0,79,100,23).fill({color:0x000000,alpha:.45});coin.addChild(shadow);
  const edge=new Graphics().circle(0,0,91).fill({color:0x8c5c25}).stroke({color:0xffe6a1,width:5});edge.circle(0,0,83).fill({color:0xd7a849}).stroke({color:0x7b4e1d,width:3});edge.circle(0,0,70).fill({color:0xb17b2e}).stroke({color:0xffe6a1,width:2});edge.circle(0,0,61).stroke({color:0x74491c,width:2});coin.addChild(edge);
  txt(coin,'T',0,-5,75,0x70451d,'900');txt(coin,'TOKYONIX',0,47,10,0xffe6a1,'900');root.addChild(coin);it.coin=coin;
  chip(root,-238,125,0x9b263c,'HEADS',.75);chip(root,238,125,0x274b86,'TAILS',.75);
 }
 if(game==='blackjack'){
  table(root);txt(root,'BLACKJACK',0,-164,17,K.bright,'900');
  const cards=[card(root,'A','♠',-112,10,-.1),card(root,'K','♥',-25,-2,.02),card(root,'?','♣',80,-12,.12,true)];
  it.cards=cards;txt(root,'PLAYER',-112,115,11,0xe5d1a0,'800');txt(root,'DEALER',100,115,11,0xe5d1a0,'800');
  chip(root,-245,143,0x9b263c,'25',.65);chip(root,245,143,0x1d6a4e,'50',.65);
 }
 if(game==='crash'){
  panel(root,-390,-190,780,380,22);
  txt(root,'TOKYONIX  •  CRASH',0,-160,14,K.bright,'900');
  const grid=new Graphics();for(let i=0;i<6;i++)line(grid,[-345,-115+i*47,345,-115+i*47],0x52665b,1,.24);for(let i=0;i<10;i++)line(grid,[-340+i*75,-130,-340+i*75,137],0x52665b,1,.2);root.addChild(grid);
  const area=new Graphics();area.moveTo(-335,126).lineTo(-335,126).lineTo(-255,112).lineTo(-180,91).lineTo(-100,55).lineTo(-28,12).lineTo(44,-39).lineTo(112,-96).lineTo(176,-133).lineTo(176,126).closePath().fill({color:0x1a9c6c,alpha:.15});root.addChild(area);
  const path=new Graphics();line(path,[-335,126,-255,112,-180,91,-100,55,-28,12,44,-39,112,-96,176,-133],0x6ce2ad,4,.95);root.addChild(path);
  const endpoint=new Graphics().circle(176,-133,7).fill(0xd6ffe8).stroke({color:0x52d5a0,width:3});root.addChild(endpoint);
  const glow=new Graphics().circle(176,-133,17).fill({color:0x4ce0b1,alpha:.13});root.addChild(glow);
  const plane=txt(root,'✦',176,-133,25,0xe0fff0,'900');it.path=path;it.plane=plane;it.area=area;
  txt(root,'LIVE MULTIPLIER',-255,-129,11,0xa7c3b4,'800');it.mult=txt(root,'1.00×',267,-130,24,K.bright,'900');
 }
 return it;
}

export default function GameScene({game,busy,result,crash}:Props){
 const host=useRef<HTMLDivElement>(null),state=useRef({busy,result,crash});state.current={busy,result,crash};
 useEffect(()=>{
  const element=host.current;if(!element)return;
  let disposed=false,app:Application|undefined,root:Container|undefined,items:Record<string,any>={},lastBusy=false,observer:ResizeObserver|undefined;
  const tweens:gsap.core.Tween[]=[];
  const init=async()=>{
   const instance=new Application();app=instance;
   await instance.init({resizeTo:element,backgroundAlpha:0,antialias:true,autoDensity:true,resolution:Math.min(window.devicePixelRatio||1,1.5),preference:'webgl',powerPreference:'high-performance'});
   if(disposed){instance.destroy({removeView:true},{children:true,texture:true});return;}
   element.appendChild(instance.canvas);
   const backdrop=new Graphics();instance.stage.addChild(backdrop);
   const top=new Graphics();instance.stage.addChild(top);
   root=new Container();root.position.set(450,260);instance.stage.addChild(root);
   items=build(game,root);
   const resize=()=>{if(!app||!root)return;const w=app.screen.width,h=app.screen.height,s=Math.min(w/900,h/520);root.scale.set(s);root.position.set(w/2,h/2);backdrop.clear().roundRect(0,0,w,h,20).fill(K.bg);top.clear().ellipse(w/2,h*.2,w*.42,h*.34).fill({color:0x94713a,alpha:.045});};
   resize();observer=new ResizeObserver(resize);observer.observe(element);
   const tick=()=>{
    if(disposed)return;const s=state.current,active=!!s.busy;
    if(active&&!lastBusy){
     if(game==='slots'){items.reels?.forEach((strip:Container,i:number)=>{tweens.push(gsap.to(strip,{y:strip.y-780,duration:1.0+i*.13,repeat:-1,ease:'none'}));});tweens.push(gsap.to(items.lever,{rotation:-.45,duration:.16,yoyo:true,repeat:1,ease:'power2.in'}));}
     if(game==='roulette'){tweens.push(gsap.to(items.wheel,{rotation:items.wheel.rotation+Math.PI*18,duration:6,ease:'power2.out'}));tweens.push(gsap.to(items.ball,{rotation:Math.PI*22,duration:5,ease:'power2.out'}));}
     if(game==='dice'){items.dice?.forEach((d:Container,i:number)=>tweens.push(gsap.to(d,{rotation:d.rotation+(i?9:-11),duration:.65,repeat:-1,yoyo:true,ease:'sine.inOut'})));}
     if(game==='coin'){tweens.push(gsap.to(items.coin.scale,{x:.06,duration:.2,repeat:9,yoyo:true,ease:'sine.inOut'}));tweens.push(gsap.to(items.coin,{rotation:Math.PI*8,duration:1.8,ease:'power2.out'}));}
     if(game==='blackjack'){items.cards?.forEach((c:Container,i:number)=>tweens.push(gsap.to(c,{y:c.y-18,duration:.22,repeat:3,yoyo:true,delay:i*.08}))); }
     if(game==='crash'){tweens.push(gsap.to(items.plane,{x:270,y:-176,duration:7,ease:'power1.in'}));}
    }
    if(!active&&lastBusy){
     tweens.splice(0).forEach(t=>t.kill());
     if(game==='slots'){const values=Array.isArray(s.result?.symbols)?s.result.symbols:[];items.reels?.forEach((strip:Container,i:number)=>{strip.y=0;const labels=strip.children.filter((v:any)=>v instanceof Text) as Text[];const wanted=String(values[i]??SYMBOLS[i]);labels.forEach((v:Text,j:number)=>v.text=j===4?wanted:SYMBOLS[(i+j)%SYMBOLS.length]);gsap.fromTo(strip,{y:-360},{y:-260,duration:.75+i*.17,ease:'back.out(1.3)'});});}
     if(game==='roulette'){const n=Number(s.result?.result?.number??s.result?.number??0);const index=Math.max(0,ROULETTE_ORDER.indexOf(n));const pocketOffset=((-(index/37)*Math.PI*2-items.wheel.rotation)%(Math.PI*2)+Math.PI*2)%(Math.PI*2);gsap.to(items.wheel,{rotation:items.wheel.rotation+Math.PI*12+pocketOffset,duration:2.8,ease:'power4.out'});}
     if(game==='dice'){items.dice?.forEach((d:Container,i:number)=>gsap.to(d,{rotation:(i?1:-1)*.08,duration:.45,ease:'back.out(2)'}));}
     if(game==='coin'){const side=String(s.result?.result?.side??s.result?.side??'heads').toLowerCase();gsap.to(items.coin.scale,{x:1,y:1,duration:.3,ease:'back.out(2)'});gsap.to(items.coin,{rotation:side==='tails'?Math.PI:0,duration:.25,ease:'power2.out'});}
     if(game==='blackjack'){const cards=items.cards||[];const val=String(s.result?.hand?.[0]?.rank??s.result?.result?.card??'A');if(cards[2]){cards[2].children.forEach((child:any)=>{if(child instanceof Text&&child.text==='?')child.text=val;});gsap.fromTo(cards[2],{y:-105,alpha:0},{y:-12,alpha:1,duration:.65,ease:'back.out(1.5)'});}}
    }
    if(game==='crash'){const m=Math.max(1,Number(s.crash?.multiplier||1));if(items.mult)items.mult.text=m.toFixed(2)+'×';}
    lastBusy=active;
   };
   instance.ticker.add(tick);
  };
  void init();
  return ()=>{disposed=true;observer?.disconnect();tweens.forEach(t=>t.kill());if(app){app.stop();app.destroy({removeView:true},{children:true,texture:true});}};
 },[game]);
 return <div className="pixi-game-stage" ref={host} role="img" aria-label={'Казино-сцена игры: '+game}/>;
}
