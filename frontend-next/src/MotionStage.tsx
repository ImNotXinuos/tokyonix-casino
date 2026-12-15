import { useEffect, useRef } from 'react';
import { Application, Container, Graphics } from 'pixi.js';

type Theme='default'|'winter'|'spring'|'summer'|'autumn';
const PALETTES:Record<Theme,number[]> = {
  default:[0x8065ff,0x31c8b7,0xb36cff,0x5c82ff],
  winter:[0x79cfff,0xc8f4ff,0x6d9fff,0xe5fbff],
  spring:[0x70d69a,0xb6ed9c,0x43b879,0xe0f6b3],
  summer:[0xffd06f,0x42c8bf,0xf18a57,0xffe6a3],
  autumn:[0xe6a05d,0xc86b42,0xf0bd72,0x9b4935],
};
type MovingParticle={node:Container;phase:number;baseX:number;baseY:number;amplitudeX:number;amplitudeY:number};

function createMotif(theme:Theme,color:number,size:number){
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
  }else if(theme==='spring'){
    g.ellipse(0,0,size*.48,size).fill({color,alpha:.76});
    g.moveTo(0,-size*.72).lineTo(0,size*.72).stroke({color:0xffffff,alpha:.5,width:1});
  }else if(theme==='autumn'){
    g.moveTo(0,-size).quadraticCurveTo(size*1.05,-size*.15,0,size).quadraticCurveTo(-size*.8,size*.25,0,-size).closePath().fill({color,alpha:.76});
    g.moveTo(0,-size*.7).lineTo(0,size*.75).stroke({color:0xffe0b0,alpha:.55,width:1});
  }else if(theme==='summer'){
    for(let ray=0;ray<8;ray++){const a=ray*Math.PI/4;g.moveTo(Math.cos(a)*size*.38,Math.sin(a)*size*.38).lineTo(Math.cos(a)*size,Math.sin(a)*size).stroke({color,alpha:.75,width:1.5,cap:'round'});}
    g.circle(0,0,size*.34).fill({color,alpha:.82});
  }else{
    g.moveTo(0,-size).lineTo(size*.72,0).lineTo(0,size).lineTo(-size*.72,0).closePath().fill({color,alpha:.68});
    g.circle(0,0,size*.22).fill({color:0xffffff,alpha:.7});
  }
  return g;
}

export default function MotionStage({enabled,theme}:{enabled:boolean;theme:Theme}){
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(!enabled)return;
    let app:Application|undefined,disposed=false,resizeObserver:ResizeObserver|undefined,removeResize:(()=>void)|undefined;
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
      const count=36;
      const columns=Math.max(3,Math.ceil(w/150));
      const rows=Math.ceil(count/columns);
      const placeParticle=(index:number)=>{
        const column=index%columns,row=Math.floor(index/columns);
        const cellW=w/columns,cellH=h/rows;
        const jitterX=((index*37+13)%61)/100,jitterY=((index*53+29)%67)/100;
        return {x:(column+.18+jitterX*.64)*cellW,y:(row+.16+jitterY*.68)*cellH};
      };
      for(let i=0;i<count;i++){
        const color=colors[i%colors.length],size=4+(i%5)*2.1;
        const node=new Container();
        const motif=createMotif(theme,color,size);
        node.addChild(motif);
        const halo=new Graphics().circle(0,0,size*1.45).fill({color,alpha:.055});node.addChildAt(halo,0);
        const position=placeParticle(i);node.x=position.x;node.y=position.y;
        node.alpha=.28+(i%5)*.11;node.scale.set(.72+(i%4)*.17);
        stage.addChild(node);
        particles.push({node,phase:i,baseX:node.x,baseY:node.y,amplitudeX:12+(i%4)*5,amplitudeY:16+(i%5)*5});
      }
      let elapsed=0;
      instance.ticker.add((ticker)=>{
        elapsed+=ticker.deltaMS/1000;
        for(const p of particles){
          p.node.x=p.baseX+Math.sin(elapsed*.22+p.phase*1.7)*p.amplitudeX;
          p.node.y=p.baseY+Math.cos(elapsed*.19+p.phase*1.3)*p.amplitudeY;
          p.node.rotation=Math.sin(elapsed*.16+p.phase)*.12;
          p.node.alpha=.24+(.5+.5*Math.sin(elapsed*.35+p.phase*1.9))*.22;
        }
      });
      const resize=()=>{
        if(!app||!host.current)return;
        app.renderer.resize(host.current.clientWidth,host.current.clientHeight);
        const nextW=app.screen.width,nextH=app.screen.height;
        const nextColumns=Math.max(3,Math.ceil(nextW/150)),nextRows=Math.ceil(count/nextColumns);
        particles.forEach((p,index)=>{
          const column=index%nextColumns,row=Math.floor(index/nextColumns);
          const cellW=nextW/nextColumns,cellH=nextH/nextRows;
          const jitterX=((index*37+13)%61)/100,jitterY=((index*53+29)%67)/100;
          p.baseX=(column+.18+jitterX*.64)*cellW;
          p.baseY=(row+.16+jitterY*.68)*cellH;
        });
      };
      resizeObserver=new ResizeObserver(resize);resizeObserver.observe(element);
      window.addEventListener('resize',resize,{passive:true});removeResize=()=>window.removeEventListener('resize',resize);
    };
    void start();
    return ()=>{disposed=true;resizeObserver?.disconnect();removeResize?.();if(app){app.stop();app.destroy({removeView:true},{children:true,texture:true});}};
  },[enabled,theme]);
  if(!enabled)return null;
  return <div className="motion-stage" ref={host} aria-hidden="true"/>;
}
