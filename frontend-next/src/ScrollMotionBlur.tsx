import { useEffect } from 'react';

type Props={enabled:boolean};

/**
 * Directional scroll smear for Telegram WebView.
 * Resolve the active screen dynamically because App remounts .screen-content
 * when the user changes sections.
 */
export default function ScrollMotionBlur({enabled}:Props){
  useEffect(()=>{
    const getContent=()=>document.querySelector<HTMLElement>('.screen-content');
    let lastContent:HTMLElement|null=null;
    const reset=()=>{
      const current=getContent();
      for(const element of new Set([lastContent,current])){
        element?.style.setProperty('--scroll-blur','0px');
        element?.style.setProperty('--scroll-trail','0px');
      }
      lastContent=current;
    };
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches){
      reset();
      return;
    }

    let previousY=window.scrollY;
    let previousTime=performance.now();
    let previousTarget:EventTarget|null=document;
    let velocity=0;
    let raf=0;
    let disposed=false;

    const frame=()=>{
      if(disposed)return;
      const content=getContent();
      if(content!==lastContent){
        lastContent?.style.setProperty('--scroll-blur','0px');
        lastContent?.style.setProperty('--scroll-trail','0px');
        lastContent=content;
      }
      velocity*=0.86;
      const speed=Math.abs(velocity);
      const blur=Math.min(2.1,speed*0.92);
      const trail=-Math.sign(velocity)*Math.min(11,speed*3.2);
      content?.style.setProperty('--scroll-blur',blur.toFixed(2)+'px');
      content?.style.setProperty('--scroll-trail',trail.toFixed(2)+'px');
      if(speed>0.025)raf=requestAnimationFrame(frame);
      else{
        reset();
        raf=0;
      }
    };

    const onScroll=(event:Event)=>{
      const target=event.target;
      const y=target instanceof Document
        ? (target.scrollingElement?.scrollTop ?? window.scrollY)
        : target instanceof HTMLElement ? target.scrollTop : window.scrollY;
      const now=performance.now();
      if(target!==previousTarget){
        previousTarget=target;
        previousY=y;
        previousTime=now;
        return;
      }
      const elapsed=Math.max(8,now-previousTime);
      const delta=y-previousY;
      previousY=y;
      previousTime=now;
      if(Math.abs(delta)>0.25){
        velocity=Math.max(-4.5,Math.min(4.5,delta/elapsed));
        if(!raf)raf=requestAnimationFrame(frame);
      }
    };

    document.addEventListener('scroll',onScroll,{passive:true,capture:true});
    return ()=>{
      disposed=true;
      document.removeEventListener('scroll',onScroll,true);
      if(raf)cancelAnimationFrame(raf);
      reset();
    };
  },[enabled]);

  return null;
}
