import { useEffect, useRef } from 'react';
import { Application, BlurFilter, Container, Graphics, Text } from 'pixi.js';
import { MotionBlurFilter } from 'pixi-filters';
import { gsap } from 'gsap';

type Game = 'slots'|'roulette'|'dice'|'coin'|'blackjack'|'crash';
type Props = { game:Game; busy:boolean; result:Record<string,any>|null; crash:Record<string,any>|null };

const palette = {
  gold: 0xf2c879, pale: 0xffe9b5, ink: 0x080b14, panel: 0x111827,
  violet: 0x9b7cff, mint: 0x65e0c0, red: 0xe85c70, blue: 0x70b9ff
};
const colors = [0xf3c66e,0x77dfc4,0xa88bff,0xf08d76,0x75b8ff,0xf1d88a];
const addText = (parent:Container, value:string, x:number, y:number, size:number, color:number, weight='700') => {
  const item = new Text({text:value,style:{fontFamily:'Arial, sans-serif',fontSize:size,fontWeight:weight,fill:color,letterSpacing:1}});
  item.anchor.set(0.5); item.x=x; item.y=y; parent.addChild(item); return item;
};
const rounded = (parent:Container,x:number,y:number,w:number,h:number,r:number,fill:number,alpha=1,stroke?:number) => {
  const g=new Graphics().roundRect(x,y,w,h,r).fill({color:fill,alpha});
  if(stroke!==undefined)g.stroke({color:stroke,width:1.5,alpha:.8});
  parent.addChild(g); return g;
};
const glow = (target:Graphics|Container,color:number,blur=14) => {
  target.filters=[new BlurFilter({strength:blur,quality:2})];
  target.alpha=1;
  return color;
};
const addOrnament = (parent:Container,w:number,h:number) => {
  const bg=new Graphics().roundRect(0,0,w,h,22).fill({color:0x0b1020,alpha:.97}).stroke({color:0x7d70aa,alpha:.28,width:1});
  parent.addChild(bg);
  const halo=new Graphics().ellipse(w*.5,h*.42,w*.34,h*.36).fill({color:0x6f54b8,alpha:.075});
  halo.filters=[new BlurFilter({strength:34,quality:3})]; parent.addChild(halo);
  for(let i=0;i<34;i++){
    const x=(i*83+29)%Math.max(1,w), y=(i*47+17)%Math.max(1,h);
    const dot=new Graphics().circle(0,0,i%5===0?1.8:1).fill({color:colors[i%colors.length],alpha:i%4===0?.45:.2});
    dot.x=x;dot.y=y;parent.addChild(dot);
  }
  const line=new Graphics().roundRect(18,17,w-36,1,1).fill({color:palette.gold,alpha:.2});parent.addChild(line);
};
const addMotion = (target:Container|Graphics) => {
  const filter=new MotionBlurFilter({velocity:{x:0,y:0},kernelSize:7,offset:0});
  target.filters=[filter];
  return filter;
};

export default function GameScene({game,busy,result,crash}:Props){
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    let app:Application|undefined, timeline:gsap.core.Timeline|undefined, disposed=false;
    let observer:ResizeObserver|undefined;
    const init=async()=>{
      const element=host.current;if(!element)return;
      const instance=new Application();app=instance;
      await instance.init({resizeTo:element,backgroundAlpha:0,antialias:true,autoDensity:true,
        resolution:Math.min(window.devicePixelRatio||1,1.5),powerPreference:'high-performance',preference:'webgl'});
      if(disposed||!host.current){instance.destroy({removeView:true},{children:true,texture:true});return;}
      element.appendChild(instance.canvas);
      const w=instance.screen.width,h=instance.screen.height;
      const root=new Container();instance.stage.addChild(root);addOrnament(root,w,h);
      addText(root,'TOKYONIX  /  '+({slots:'LUCKY REELS',roulette:'EUROPEAN ROULETTE',dice:'DICE ARENA',coin:'COIN FLIP',blackjack:'BLACKJACK TABLE',crash:'CRASH FLIGHT'} as Record<Game,string>)[game],w/2,30,9,0xc8b7f4,'800');
      addText(root,busy?'ROUND IN PROGRESS':'LIVE GAME  ·  SERVER RESULT',w/2,h-20,8,0x9b9bb4,'600');
      const centerX=w/2, centerY=h*.51;
      const effects:gsap.TweenVars={ease:'power2.inOut'};
      const animate=(target:any,vars:gsap.TweenVars)=>{timeline??=gsap.timeline({repeat:-1,yoyo:true});timeline.to(target,{...vars,...effects,duration:1.5},0);};

      if(game==='slots'){
        const cabinet=new Container();cabinet.x=centerX;cabinet.y=centerY;root.addChild(cabinet);
        const frame=new Graphics().roundRect(-w*.39,-76,w*.78,152,19).fill({color:0x38243a}).stroke({color:palette.gold,width:3});
        cabinet.addChild(frame);
        const inner=new Graphics().roundRect(-w*.36,-65,w*.72,130,13).fill({color:0x0b0d17}).stroke({color:0xffe3a0,alpha:.45,width:1});
        cabinet.addChild(inner);
        addText(cabinet,'✦  TOKYONIX JACKPOT  ✦',0,-51,9,palette.pale,'900');
        const reelGroup=new Container();cabinet.addChild(reelGroup);
        const serverSymbols=Array.isArray(result?.symbols)?result.symbols:[];
        const symbols=busy?['7','◆','✦']:serverSymbols.length?serverSymbols.map(String):['7','◆','✦'];
        const reelItems:Text[]=[];
        for(let i=0;i<3;i++){
          rounded(reelGroup,-w*.31+i*w*.21,-28,w*.18,82,9,0xf0e7d4,1,palette.gold);
          const sym=addText(reelGroup,symbols[i]||'✦',-w*.22+i*w*.21,11,30,i===1?0x9e2948:0x9a6a22,'900');
          reelItems.push(sym);
          if(busy){const blur=addMotion(sym);let last=0;timeline??=gsap.timeline({repeat:-1});timeline.to(sym,{y:18,duration:.12,repeat:-1,yoyo:true,ease:'none',onUpdate:()=>{const v=sym.y-last;last=sym.y;blur.velocity={x:0,y:v*2.5};}},0);}
        }
        const shine=new Graphics().roundRect(-w*.31,-28,w*.6,5,3).fill({color:0xffffff,alpha:.45});reelGroup.addChild(shine);
        if(!busy){const win=new Graphics().roundRect(-w*.31,4,w*.6,3,2).fill({color:palette.gold,alpha:.9});reelGroup.addChild(win);}
        addText(cabinet,'777',0,54,16,palette.gold,'900');
        if(busy){animate(cabinet,{rotation:.008});}
        else if(result){gsap.fromTo(cabinet.scale,{x:.92,y:.92},{x:1,y:1,duration:.55,ease:'back.out(2)'});}
      }

      if(game==='roulette'){
        const wheel=new Container();wheel.x=centerX;wheel.y=centerY;root.addChild(wheel);
        const radius=Math.min(w*.34,94);
        new Graphics().circle(0,0,radius+15).fill({color:0x241a19}).stroke({color:palette.gold,width:5}).circle(0,0,radius+8).stroke({color:0xffe9b5,alpha:.55,width:2});
        const rim=new Graphics().circle(0,0,radius+13).fill({color:0x35231b}).stroke({color:palette.gold,width:4});wheel.addChild(rim);
        const sectors=new Graphics();
        for(let i=0;i<37;i++){
          const start=-Math.PI/2+i*Math.PI*2/37,end=-Math.PI/2+(i+1)*Math.PI*2/37;
          const c=i===0?0x16865b:([1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36].includes(i)?0xb52d43:0x151a25);
          sectors.moveTo(0,0).arc(0,0,radius,start,end).lineTo(0,0).fill(c);
          const a=(start+end)/2;const label=addText(wheel,String(i),Math.cos(a)*(radius-13),Math.sin(a)*(radius-13),Math.max(6,radius*.075),0xfff0d2,'700');
          label.rotation=a+Math.PI/2;
        }
        sectors.circle(0,0,radius*.43).fill({color:0x34251c}).stroke({color:palette.gold,width:3});wheel.addChildAt(sectors,1);
        const hub=new Graphics().circle(0,0,radius*.23).fill({color:0x17121a}).stroke({color:palette.gold,width:4});wheel.addChild(hub);
        addText(wheel,String(result?.result?.number??result?.number??'0'),0,0,24,palette.pale,'900');
        const blur=addMotion(wheel);
        if(busy){let last=0;timeline=gsap.timeline({repeat:-1});timeline.to(wheel,{rotation:Math.PI*2,duration:1.1,ease:'none',repeat:-1,onUpdate:()=>{const d=wheel.rotation-last;last=wheel.rotation;blur.velocity={x:-d*radius*.7,y:d*radius*.7};}});}
        else {const n=Number(result?.result?.number??result?.number??0);gsap.fromTo(wheel,{rotation:0},{rotation:Math.PI*10+(Math.PI*2-n*Math.PI*2/37),duration:3.2,ease:'power4.out'});}
        const pin=new Graphics().moveTo(-8,-radius-24).lineTo(8,-radius-24).lineTo(0,-radius-8).closePath().fill(palette.pale);pin.x=centerX;pin.y=centerY;root.addChild(pin);
      }

      if(game==='dice'){
        const die=new Container();die.x=centerX;die.y=centerY;root.addChild(die);
        const size=Math.min(w*.34,100),face=new Graphics().roundRect(-size/2,-size/2,size,size,18).fill({color:0xf5f2e9}).stroke({color:palette.gold,width:3});
        face.filters=[new BlurFilter({strength:busy?1.2:0,quality:2})];die.addChild(face);
        const value=Math.max(1,Math.min(6,Number(result?.result?.roll??result?.roll??4)||4));
        const positions:Record<number,number[][]>={1:[[0,0]],2:[[-1,-1],[1,1]],3:[[-1,-1],[0,0],[1,1]],4:[[-1,-1],[1,-1],[-1,1],[1,1]],5:[[-1,-1],[1,-1],[0,0],[-1,1],[1,1]],6:[[-1,-1],[1,-1],[-1,0],[1,0],[-1,1],[1,1]]};
        for(const [x,y] of positions[value])new Graphics().circle(x*size*.27,y*size*.27,size*.065).fill(0x9e2440).parent===die;
        for(const [x,y] of positions[value]){const pip=new Graphics().circle(x*size*.27,y*size*.27,size*.065).fill(0x9e2440);die.addChild(pip);}
        const blur=addMotion(die);
        if(busy){timeline=gsap.timeline({repeat:-1});timeline.to(die,{rotation:Math.PI*4,duration:.65,ease:'none',repeat:-1,onUpdate:()=>{blur.velocity={x:Math.sin(die.rotation)*8,y:Math.cos(die.rotation)*8};}});}
        else gsap.fromTo(die,{rotation:-Math.PI*3,scale:.6},{rotation:Math.PI*2,duration:1.2,scale:1,ease:'elastic.out(1,.55)'});
        addText(root,'RESULT  '+value,centerX,centerY+size*.9,11,palette.pale,'900');
      }

      if(game==='coin'){
        const coin=new Container();coin.x=centerX;coin.y=centerY;root.addChild(coin);
        const radius=Math.min(w*.24,67);
        const edge=new Graphics().ellipse(0,8,radius,radius*.83).fill({color:0x8e571d}).stroke({color:palette.gold,width:7});coin.addChild(edge);
        const face=new Graphics().circle(0,0,radius).fill({color:0xd9a94f}).stroke({color:0xffe6a1,width:5});coin.addChild(face);
        new Graphics().circle(0,0,radius-10).stroke({color:0x80521d,width:2}).parent===coin;
        const ring=new Graphics().circle(0,0,radius-10).stroke({color:0x80521d,width:2});coin.addChild(ring);
        addText(coin,'T',0,-5,radius*.9,0x593713,'900');addText(coin,'TOKYONIX',0,radius*.43,7,0x593713,'900');
        const blur=addMotion(coin);
        if(busy){timeline=gsap.timeline({repeat:-1});timeline.to(coin,{rotationY:Math.PI*2,duration:.34,ease:'none',repeat:-1,onUpdate:()=>{blur.velocity={x:Math.sin(coin.rotationY)*12,y:0};}});}
        else gsap.fromTo(coin,{rotation:Math.PI*5,scale:.65},{rotation:Math.PI*6+(String(result?.result?.side??result?.side)==='tails'?Math.PI:0),scale:1,duration:1.8,ease:'power3.out'});
        addText(root,'FLIP  /  '+(busy?'IN MOTION':String(result?.result?.side??result?.side??'READY').toUpperCase()),centerX,centerY+radius+35,10,palette.pale,'800');
      }

      if(game==='blackjack'){
        const tableW=w*.82,tableH=h*.68;
        const table=new Graphics().roundRect(centerX-tableW/2,centerY-tableH/2,tableW,tableH,48).fill({color:0x07533f}).stroke({color:palette.gold,width:5});
        table.filters=[new BlurFilter({strength:.25,quality:1})];root.addChild(table);
        const inset=new Graphics().roundRect(centerX-tableW/2+8,centerY-tableH/2+8,tableW-16,tableH-16,42).stroke({color:0xc9a66a,alpha:.45,width:1.5});root.addChild(inset);
        addText(root,'TOKYONIX  •  BLACKJACK',centerX,centerY-tableH/2+19,8,0xe6d4a6,'900');
        const dealer=result?.result?.dealer??result?.dealer??[];
        const player=result?.result?.player??result?.player??[];
        const card=(x:number,y:number,label:string,index:number)=>{
          const c=new Container();c.x=x;c.y=y;root.addChild(c);
          rounded(c,-18,-27,36,54,5,0xf6f2e8,1,0xd4c9ac);
          addText(c,label,0,-2,14,String(label).includes('♥')||String(label).includes('♦')?0xb52d43:0x18202d,'900');
          gsap.fromTo(c,{y:y-24,rotation:-.2,alpha:0},{y,duration:.36,delay:index*.1,ease:'back.out(1.7)',alpha:1});
        };
        addText(root,'ДИЛЕР',centerX-70,centerY-tableH*.25,8,0xf3dca7,'800');
        dealer.forEach((v:string,i:number)=>card(centerX+(i-(dealer.length-1)/2)*43,centerY-tableH*.25+25,String(v),i));
        addText(root,'ИГРОК',centerX-70,centerY+tableH*.17,8,0xf3dca7,'800');
        player.forEach((v:string,i:number)=>card(centerX+(i-(player.length-1)/2)*43,centerY+tableH*.17+25,String(v),i+2));
      }

      if(game==='crash'){
        const graph=new Container();root.addChild(graph);
        const left=34,top=75,gw=w-68,gh=h-120;
        for(let i=0;i<5;i++)new Graphics().moveTo(left,top+i*gh/4).lineTo(left+gw,top+i*gh/4).stroke({color:0x9c9bb8,alpha:.12,width:1}).parent===graph;
        for(let i=0;i<5;i++){const grid=new Graphics().moveTo(left+i*gw/4,top).lineTo(left+i*gw/4,top+gh).stroke({color:0x9c9bb8,alpha:.1,width:1});graph.addChild(grid);}
        const running=crash?.status==='running', crashed=crash?.status==='crashed';
        const multiplier=Math.max(1,Number(crash?.multiplier||1));
        const points=Array.from({length:18},(_,i)=>({x:left+i*gw/17,y:top+gh-gh*Math.pow(i/17,1.8)*Math.min(1,multiplier/4)}));
        const curve=new Graphics().moveTo(points[0].x,points[0].y);
        points.slice(1).forEach(p=>curve.lineTo(p.x,p.y));
        curve.stroke({color:crashed?palette.red:palette.mint,width:3.5,cap:'round',join:'round'});
        graph.addChild(curve);
        const end=points[points.length-1];
        const orb=new Graphics().circle(end.x,end.y,7).fill({color:crashed?palette.red:palette.mint,alpha:.95});
        orb.filters=[new BlurFilter({strength:10,quality:2})];graph.addChild(orb);
        addText(root,crashed?'CRASHED':'x'+multiplier.toFixed(2),centerX,55,30,crashed?palette.red:palette.pale,'900');
        if(running){animate(orb,{alpha:.3,scale:.7});animate(curve,{alpha:.65});}
        else if(crashed)gsap.fromTo(orb,{scale:2},{scale:1,duration:.6,ease:'elastic.out(1,.5)'});
      }

      const resize=()=>{if(!app||!host.current)return;app.renderer.resize(host.current.clientWidth,host.current.clientHeight);};
      observer=new ResizeObserver(resize);observer.observe(element);
    };
    void init();
    return ()=>{disposed=true;observer?.disconnect();timeline?.kill();if(app){app.stop();app.destroy({removeView:true},{children:true,texture:true});}};
  },[game,busy,result,crash]);
  return <div className="pixi-game-stage" ref={host} role="img" aria-label={'Анимированная сцена: '+game}/>;
}
