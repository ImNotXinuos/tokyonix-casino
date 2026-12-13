import { useEffect, useRef } from 'react';
import { Application, Container, Graphics } from 'pixi.js';
import { MotionBlurFilter } from 'pixi-filters';
import { gsap } from 'gsap';

type Theme = 'default'|'winter'|'spring'|'summer'|'autumn';

const PALETTES:Record<Theme,number[]> = {
  default:[0x8065ff,0x31c8b7,0xb36cff,0x5c82ff],
  winter:[0x79cfff,0xc8f4ff,0x6d9fff,0xe5fbff],
  spring:[0x7be39b,0xb6ed79,0x53c9a5,0xd1f2a0],
  summer:[0xffd166,0x42d6c5,0xff9f5a,0x8be0ff],
  autumn:[0xe58b45,0xc65d38,0xf0b65c,0x9d633f],
};

export default function MotionStage({enabled,theme}:{enabled:boolean;theme:Theme}) {
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(!enabled)return;
    let app:Application|undefined;
    let timeline:gsap.core.Timeline|undefined;
    let disposed=false;
    let removeResize:(()=>void)|undefined;
    const start=async()=>{
      const element=host.current;
      if(!element)return;
      const instance=new Application();
      app=instance;
      await instance.init({
        resizeTo:element, backgroundAlpha:0, antialias:false, autoDensity:true,
        resolution:Math.min(window.devicePixelRatio||1,1.25),
        powerPreference:'high-performance', preference:'webgl'
      });
      if(disposed||!host.current){
        instance.destroy({removeView:true},{children:true,texture:true});
        return;
      }
      element.appendChild(instance.canvas);
      const stage=new Container();
      instance.stage.addChild(stage);
      const colors=PALETTES[theme];
      const blobs=colors.map((color,i)=>{
        const graphic=new Graphics().circle(0,0,76+i*13).fill({color,alpha:0.13});
        graphic.x=90+i*145;
        graphic.y=100+(i%2)*110;
        const filter=new MotionBlurFilter({velocity:{x:0,y:0},kernelSize:5,offset:0});
        graphic.filters=[filter];
        stage.addChild(graphic);
        return {graphic,filter,lastX:graphic.x,lastY:graphic.y};
      });
      instance.ticker.add(()=>{
        for(const blob of blobs){
          const dx=blob.graphic.x-blob.lastX;
          const dy=blob.graphic.y-blob.lastY;
          blob.lastX=blob.graphic.x;
          blob.lastY=blob.graphic.y;
          const speed=Math.hypot(dx,dy);
          const scale=speed>0.08?1.15:0;
          blob.filter.velocity={x:dx*scale,y:dy*scale};
        }
      });
      timeline=gsap.timeline({repeat:-1,yoyo:true,defaults:{ease:'sine.inOut'}});
      blobs.forEach(({graphic},i)=>timeline!.to(graphic,{
        x:graphic.x+(i%2===0?105:-85),
        y:graphic.y+(i%2===0?-42:55),
        duration:2.6+i*.4
      },0));
      const resize=()=>{
        if(app&&host.current)app.renderer.resize(host.current.clientWidth,host.current.clientHeight);
      };
      window.addEventListener('resize',resize,{passive:true});
      removeResize=()=>window.removeEventListener('resize',resize);
    };
    void start();
    return ()=>{
      disposed=true;
      removeResize?.();
      timeline?.kill();
      if(app){
        app.stop();
        app.destroy({removeView:true},{children:true,texture:true});
      }
    };
  },[enabled,theme]);
  if(!enabled)return null;
  return <div className="motion-stage" ref={host} aria-hidden="true"/>;
}
