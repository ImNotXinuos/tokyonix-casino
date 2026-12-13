import { useEffect, useRef } from 'react';
import { Application, BlurFilter, Container, Graphics } from 'pixi.js';
import { MotionBlurFilter } from 'pixi-filters';
import { gsap } from 'gsap';

type Theme='default'|'winter'|'spring'|'summer'|'autumn';
const PALETTES:Record<Theme,number[]> = {
  default:[0x8065ff,0x31c8b7,0xb36cff,0x5c82ff],
  winter:[0x79cfff,0xc8f4ff,0x6d9fff,0xe5fbff],
  spring:[0x7be39b,0xb6ed79,0x53c9a5,0xd1f2a0],
  summer:[0xffd166,0x42d6c5,0xff9f5a,0x8be0ff],
  autumn:[0xe58b45,0xc65d38,0xf0b65c,0x9d633f],
};
type MovingParticle={node:Container;blur:MotionBlurFilter|null;lastX:number;lastY:number;phase:number};

function createMotif(theme:Theme,index:number,color:number,size:number){
  const g=new Graphics();
  if(theme==='winter'){
    for(let arm=0;arm<6;arm++){
      const a=arm*Math.PI/3;
      g.moveTo(0,0).lineTo(Math.cos(a)*size,Math.sin(a)*size).stroke({color,alpha:.82,width:1.6,cap:'round'});
      for(const side of [-1,1]){
        const bx=Math.cos(a)*size*.62,by=Math.sin(a)*size*.62;
        const ba=a+side*.72;
        g.moveTo(bx,by).lineTo(bx+Math.cos(ba)*size*.28,by+Math.sin(ba)*size*.28).stroke({color,alpha:.65,width:1.2,cap:'round'});
      }
    }
    g.circle(0,0,size*.12).fill({color,alpha:.9});
  }else if(theme==='spring'||theme==='autumn'){
    g.ellipse(0,0,size*.48,size).fill({color,alpha:.76}).stroke({color:0xffffff,alpha:.25,width:1});
    g.moveTo(0,-size*.78).lineTo(0,size*.78).stroke({color:0xffffff,alpha:.42,width:1});
    g.moveTo(0,-size*.1).lineTo(size*.25,-size*.34).stroke({color:0xffffff,alpha:.25,width:.8});
    g.moveTo(0,size*.22).lineTo(-size*.24,size*.02).stroke({color:0xffffff,alpha:.25,width:.8});
  }else if(theme==='summer'){
    for(let p=0;p<8;p++){
      const a=p*Math.PI/4;
      g.moveTo(Math.cos(a)*size*.18,Math.sin(a)*size*.18).lineTo(Math.cos(a)*size,Math.sin(a)*size).stroke({color,alpha:p%2?.45:.9,width:p%2?1:2,cap:'round'});
    }
    g.circle(0,0,size*.2).fill({color,alpha:.85});
  }else{
    g.moveTo(0,-size).lineTo(size*.72,0).lineTo(0,size).lineTo(-size*.72,0).closePath().fill({color,alpha:.68});
    g.circle(0,0,size*.22).fill({color:0xffffff,alpha:.7});
  }
  if(index%4===0)g.filters=[new BlurFilter({strength:2.5,quality:2})];
  return g;
}

export default function MotionStage({enabled,theme}:{enabled:boolean;theme:Theme}){
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(!enabled)return;
    let app:Application|undefined,disposed=false,removeResize:(()=>void)|undefined;
    const tweens:gsap.core.Tween[]=[];
    const particles:MovingParticle[]=[];
    const start=async()=>{
      const element=host.current;if(!element)return;
      const instance=new Application();app=instance;
      await instance.init({resizeTo:element,backgroundAlpha:0,antialias:true,autoDensity:true,
        resolution:Math.min(window.devicePixelRatio||1,1.25),powerPreference:'high-performance',preference:'webgl'});
      if(disposed||!host.current){instance.destroy({removeView:true},{children:true,texture:true});return;}
      element.appendChild(instance.canvas);
      const stage=new Container();instance.stage.addChild(stage);
      const w=instance.screen.width,h=instance.screen.height,colors=PALETTES[theme];
      const atmosphere=new Graphics().ellipse(w*.5,h*.48,w*.52,h*.5).fill({color:colors[0],alpha:.055});
      atmosphere.filters=[new BlurFilter({strength:62,quality:3})];stage.addChild(atmosphere);
      const beam=new Graphics().moveTo(w*.08,h*.08).lineTo(w*.55,h*.08).lineTo(w*.82,h*.9).lineTo(w*.36,h*.9).closePath().fill({color:colors[1],alpha:.025});
      beam.filters=[new BlurFilter({strength:32,quality:2})];stage.addChild(beam);
      const count=22;
      for(let i=0;i<count;i++){
        const color=colors[i%colors.length],size=4+(i%5)*2.1;
        const node=new Container();
        const motif=createMotif(theme,i,color,size);
        node.addChild(motif);
        const halo=new Graphics().circle(0,0,size*1.8).fill({color,alpha:.1});
        halo.filters=[new BlurFilter({strength:10,quality:2})];node.addChildAt(halo,0);
        node.x=(i*137+31)%Math.max(1,w);node.y=(i*89+47)%Math.max(1,h);
        node.alpha=.28+(i%5)*.11;node.scale.set(.72+(i%4)*.17);
        stage.addChild(node);
        const blur=i%5===0?new MotionBlurFilter({velocity:{x:0,y:0},kernelSize:5,offset:0}):null;
        if(blur)node.filters=[blur];
        particles.push({node,blur,lastX:node.x,lastY:node.y,phase:i});
        const duration=8+(i%7)*2.2;
        tweens.push(gsap.to(node,{x:node.x+((i%2)?1:-1)*(26+(i%4)*16),y:node.y-35-(i%6)*14,
          rotation:(i%2?1:-1)*(.35+(i%5)*.16),alpha:.18+(i%4)*.12,
          duration,ease:'sine.inOut',repeat:-1,yoyo:true,delay:(i%6)*.3}));
      }
      const rings=new Container();rings.x=w*.78;rings.y=h*.28;stage.addChild(rings);
      for(let i=0;i<3;i++){
        const ring=new Graphics().circle(0,0,22+i*16).stroke({color:colors[(i+1)%colors.length],alpha:.16-i*.035,width:1});
        rings.addChild(ring);
        tweens.push(gsap.to(ring.scale,{x:1.35+i*.08,y:1.35+i*.08,duration:3.8+i*.8,repeat:-1,yoyo:true,ease:'sine.inOut',delay:i*.25}));
      }
      instance.ticker.add(()=>{
        for(const p of particles){
          if(!p.blur)continue;
          const dx=p.node.x-p.lastX,dy=p.node.y-p.lastY;
          p.lastX=p.node.x;p.lastY=p.node.y;
          p.blur.velocity={x:Math.max(-7,Math.min(7,dx*2.2)),y:Math.max(-7,Math.min(7,dy*2.2))};
        }
      });
      const resize=()=>{if(app&&host.current)app.renderer.resize(host.current.clientWidth,host.current.clientHeight);};
      window.addEventListener('resize',resize,{passive:true});removeResize=()=>window.removeEventListener('resize',resize);
    };
    void start();
    return ()=>{disposed=true;removeResize?.();tweens.forEach(t=>t.kill());if(app){app.stop();app.destroy({removeView:true},{children:true,texture:true});}};
  },[enabled,theme]);
  if(!enabled)return null;
  return <div className="motion-stage" ref={host} aria-hidden="true"/>;
}
