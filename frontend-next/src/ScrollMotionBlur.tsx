import { useEffect } from 'react';

type Props={enabled:boolean};

/** Directional motion smear for the active screen while the document scrolls. */
export default function ScrollMotionBlur({enabled}:Props){
  useEffect(()=>{
    const getContent=()=>document.querySelector<HTMLElement>('.screen-content');
    let content:HTMLElement|null=null;
    let previousY=window.scrollY;
    let previousTime=performance.now();
    let velocity=0;
    let raf=0;
    let disposed=false;

    const clear=()=>{
      const current=getContent();
      for(const node of new Set([content,current])){
        node?.style.setProperty('--scroll-blur','0px');
        node?.style.setProperty('--scroll-trail','0px');
      }
      content=current;
    };
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches){
      clear();
      return;
    }

    const render=()=>{
      raf=0;
      if(disposed)return;
      const current=getContent();
      if(current!==content){
        content?.style.setProperty('--scroll-blur','0px');
        content?.style.setProperty('--scroll-trail','0px');
        content=current;
      }
      velocity*=0.84;
      const speed=Math.abs(velocity);
      if(content){
        const blur=Math.min(2.4,speed*1.35);
        const trail=-Math.sign(velocity)*Math.min(8,speed*3.4);
        content.style.setProperty('--scroll-blur',blur.toFixed(2)+'px');
        content.style.setProperty('--scroll-trail',trail.toFixed(2)+'px');
      }
      if(speed>0.025)raf=requestAnimationFrame(render);
      else clear();
    };

    const onScroll=()=>{
      const now=performance.now();
      const y=window.scrollY || document.scrollingElement?.scrollTop || 0;
      const elapsed=Math.max(8,now-previousTime);
      const delta=y-previousY;
      previousY=y;
      previousTime=now;
      if(Math.abs(delta)>0.2){
        velocity=Math.max(-5,Math.min(5,delta/elapsed));
        const current=getContent();
        if(current!==content){
          content?.style.setProperty('--scroll-blur','0px');
          content=current;
        }
        if(content){
          content.style.setProperty('--scroll-blur',Math.min(2.4,Math.abs(velocity)*1.35).toFixed(2)+'px');
          content.style.setProperty('--scroll-trail',(-Math.sign(velocity)*Math.min(8,Math.abs(velocity)*3.4)).toFixed(2)+'px');
        }
        if(!raf)raf=requestAnimationFrame(render);
      }
    };

    window.addEventListener('scroll',onScroll,{passive:true});
    return ()=>{
      disposed=true;
      window.removeEventListener('scroll',onScroll);
      if(raf)cancelAnimationFrame(raf);
      clear();
    };
  },[enabled]);
  return null;
}
