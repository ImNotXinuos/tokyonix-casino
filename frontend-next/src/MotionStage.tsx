import { useEffect, useRef } from 'react';
import { Application, Container, Graphics } from 'pixi.js';
import { MotionBlurFilter } from 'pixi-filters';
import { gsap } from 'gsap';

export default function MotionStage({enabled}:{enabled:boolean}) {
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    let app:Application|undefined, timeline:gsap.core.Timeline|undefined, disposed=false;
    let removeResize:(()=>void)|undefined;
    const start=async()=>{
      if(!host.current)return;
      app=new Application();
      await app.init({resizeTo:host.current,backgroundAlpha:0,antialias:false,autoDensity:true,resolution:Math.min(devicePixelRatio||1,1.5),powerPreference:'high-performance',preference:'webgl'});
      if(disposed||!host.current){app.destroy(true);return;}
      host.current.appendChild(app.canvas);
      const stage=new Container();app.stage.addChild(stage);
      const colors=[0x8065ff,0x31c8b7,0xb36cff,0x5c82ff];
      const blobs=colors.map((color,i)=>{
        const g=new Graphics().circle(0,0,76+i*13).fill({color,alpha:0.14});
        g.x=100+i*125;g.y=110+(i%2)*90;stage.addChild(g);return g;
      });
      const blur=new MotionBlurFilter({velocity:{x:18,y:0},kernelSize:9,offset:0});
      stage.filters=enabled?[blur]:[];
      timeline=gsap.timeline({repeat:-1,yoyo:true,defaults:{ease:'sine.inOut'}});
      blobs.forEach((blob,i)=>timeline!.to(blob,{x:blob.x+(i%2===0?100:-85),y:blob.y+(i%2===0?-38:52),duration:2.2+i*.35},0));
      const resize=()=>{if(app&&host.current)app.renderer.resize(host.current.clientWidth,host.current.clientHeight);};
      window.addEventListener('resize',resize,{passive:true});removeResize=()=>window.removeEventListener('resize',resize);
    };
    void start();
    return ()=>{disposed=true;removeResize?.();timeline?.kill();if(app){app.stop();app.destroy(true,{children:true,texture:true});}};
  },[enabled]);
  return <div className="motion-stage" ref={host} aria-hidden="true"/>;
}