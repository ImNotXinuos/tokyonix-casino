import { useEffect } from 'react';

type Props={enabled:boolean};

/**
 * Velocity-driven directional motion smear using an inline SVG filter graph.
 * The filter combines a vertical Gaussian sample, a displaced faded trail and
 * the crisp source frame. It deliberately does not use CSS filter: blur().
 */
export default function ScrollMotionBlur({enabled}:Props){
  useEffect(()=>{
    const content=()=>document.querySelector<HTMLElement>('.screen-content');
    const filter=document.getElementById('tokyonix-scroll-motion-filter');
    const gaussian=document.getElementById('tokyonix-scroll-gaussian');
    const offset=document.getElementById('tokyonix-scroll-offset');
    let previousY=window.scrollY;
    let previousTime=performance.now();
    let velocity=0;
    let raf=0;
    let disposed=false;

    const clear=()=>{
      const node=content();
      if(node){node.style.filter='none';node.style.willChange='auto';}
      gaussian?.setAttribute('stdDeviation','0 0');
      offset?.setAttribute('dy','0');
    };
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches || !filter || !gaussian || !offset){
      clear();
      return;
    }

    const render=()=>{
      raf=0;
      if(disposed)return;
      velocity*=.82;
      const speed=Math.abs(velocity);
      const node=content();
      if(node){
        if(speed>.12){
          const deviation=Math.min(5.2,Math.max(.7,speed*3.1));
          const trail=Math.sign(velocity)*Math.min(13,speed*7.5);
          gaussian!.setAttribute('stdDeviation','0 '+deviation.toFixed(2));
          offset!.setAttribute('dy',trail.toFixed(2));
          node.style.filter='url(#tokyonix-scroll-motion-filter)';
          node.style.willChange='filter';
        }else{
          node.style.filter='none';
          node.style.willChange='auto';
          gaussian!.setAttribute('stdDeviation','0 0');
          offset!.setAttribute('dy','0');
        }
      }
      if(speed>.025)raf=requestAnimationFrame(render);
    };

    const onScroll=()=>{
      const now=performance.now();
      const y=window.scrollY||document.scrollingElement?.scrollTop||0;
      const elapsed=Math.max(8,now-previousTime);
      const delta=y-previousY;
      previousY=y;
      previousTime=now;
      if(Math.abs(delta)>.15){
        velocity=Math.max(-7,Math.min(7,delta/elapsed));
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

  return <svg className="scroll-motion-filter-defs" aria-hidden="true" focusable="false">
    <defs>
      <filter id="tokyonix-scroll-motion-filter" x="-25%" y="-25%" width="150%" height="150%" colorInterpolationFilters="sRGB">
        <feGaussianBlur id="tokyonix-scroll-gaussian" in="SourceGraphic" stdDeviation="0 0" result="motionBlur"/>
        <feOffset id="tokyonix-scroll-offset" in="motionBlur" dx="0" dy="0" result="motionTrail"/>
        <feComponentTransfer in="motionTrail" result="fadedTrail"><feFuncA type="linear" slope=".28"/></feComponentTransfer>
        <feMerge><feMergeNode in="SourceGraphic"/><feMergeNode in="fadedTrail"/></feMerge>
      </filter>
    </defs>
  </svg>;
}
