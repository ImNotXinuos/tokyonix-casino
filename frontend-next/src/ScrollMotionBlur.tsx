import { useEffect } from 'react';

type Props={enabled:boolean};

/**
 * CSS-based scroll smear for Telegram Android WebView.
 * Avoids SVG filter primitives, which may be skipped or poorly accelerated
 * by embedded WebViews. The content follows the scroll direction briefly,
 * with a visible blur that decays to a perfectly sharp resting state.
 */
export default function ScrollMotionBlur({enabled}:Props){
  useEffect(()=>{
    const content=document.querySelector<HTMLElement>('.screen-content');
    if(!content)return;
    const reset=()=>{
      content.style.setProperty('--scroll-blur','0px');
      content.style.setProperty('--scroll-trail','0px');
    };
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches){
      reset();
      return;
    }

    let previousY=window.scrollY;
    let previousTime=performance.now();
    let velocity=0;
    let raf=0;
    let disposed=false;

    const frame=()=>{
      if(disposed)return;
      velocity*=0.90;
      const speed=Math.abs(velocity);
      const blur=Math.min(5.5,speed*3.1);
      // Content moves opposite to scrollTop.
      const trail=-Math.sign(velocity)*Math.min(13,speed*4.8);
      content.style.setProperty('--scroll-blur',blur.toFixed(2)+'px');
      content.style.setProperty('--scroll-trail',trail.toFixed(2)+'px');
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
    window.addEventListener('scroll',onScroll,{passive:true});
    return ()=>{
      disposed=true;
      document.removeEventListener('scroll',onScroll,true);
      window.removeEventListener('scroll',onScroll);
      if(raf)cancelAnimationFrame(raf);
      reset();
    };
  },[enabled]);

  return null;
}
