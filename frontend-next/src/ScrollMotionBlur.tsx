import { useEffect } from 'react';

type Props={enabled:boolean};

/**
 * Directional SVG motion smear driven by real scroll events.
 * Captures viewport and nested-element scrolling (including Telegram WebViews).
 */
export default function ScrollMotionBlur({enabled}:Props){
  useEffect(()=>{
    const node=()=>document.querySelector<HTMLElement>('.screen-content');
    const gaussian=document.getElementById('tokyonix-scroll-gaussian');
    const offset=document.getElementById('tokyonix-scroll-offset');
    const filter=document.getElementById('tokyonix-scroll-motion-filter');
    let velocity=0;
    let raf=0;
    let disposed=false;
    const positions=new WeakMap<object,{y:number;time:number}>();

    const reset=()=>{
      const target=node();
      if(target){target.style.filter='none';target.style.willChange='auto';}
      gaussian?.setAttribute('stdDeviation','0 0');
      offset?.setAttribute('dy','0');
    };
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches || !filter || !gaussian || !offset){
      reset();
      return;
    }

    const render=()=>{
      raf=0;
      if(disposed)return;
      velocity*=.82;
      const speed=Math.abs(velocity);
      const target=node();
      if(target && speed>.025){
        const deviation=Math.min(6.5,Math.max(.35,speed*3.4));
        const trail=Math.sign(velocity)*Math.min(20,speed*19);
        gaussian.setAttribute('stdDeviation','0 '+deviation.toFixed(2));
        offset.setAttribute('dy',trail.toFixed(2));
        target.style.filter='url(#tokyonix-scroll-motion-filter)';
        target.style.willChange='filter';
      }else if(target){
        target.style.filter='none';
        target.style.willChange='auto';
        gaussian.setAttribute('stdDeviation','0 0');
        offset.setAttribute('dy','0');
      }
      if(speed>.018)raf=requestAnimationFrame(render);
    };

    const handleScroll=(event:Event)=>{
      const eventTarget=event.target;
      let key:object=window;
      let y=window.scrollY||document.scrollingElement?.scrollTop||0;
      if(eventTarget instanceof HTMLElement && eventTarget!==document.documentElement && eventTarget!==document.body){
        key=eventTarget;
        y=eventTarget.scrollTop;
      }
      const now=performance.now();
      const previous=positions.get(key);
      positions.set(key,{y,time:now});
      if(!previous)return;
      const elapsed=Math.max(8,now-previous.time);
      const delta=y-previous.y;
      if(Math.abs(delta)>.08){
        velocity=Math.max(-9,Math.min(9,delta/elapsed));
        if(!raf)raf=requestAnimationFrame(render);
      }
    };

    document.addEventListener('scroll',handleScroll,{passive:true,capture:true});
    window.addEventListener('scroll',handleScroll,{passive:true});
    return ()=>{
      disposed=true;
      document.removeEventListener('scroll',handleScroll,true);
      window.removeEventListener('scroll',handleScroll);
      if(raf)cancelAnimationFrame(raf);
      reset();
    };
  },[enabled]);

  return <svg className="scroll-motion-filter-defs" aria-hidden="true" focusable="false">
    <defs>
      <filter id="tokyonix-scroll-motion-filter" x="-35%" y="-35%" width="170%" height="170%" colorInterpolationFilters="sRGB">
        <feGaussianBlur id="tokyonix-scroll-gaussian" in="SourceGraphic" stdDeviation="0 0" result="motionBlur"/>
        <feOffset id="tokyonix-scroll-offset" in="motionBlur" dx="0" dy="0" result="motionTrail"/>
        <feComponentTransfer in="motionTrail" result="fadedTrail"><feFuncA type="linear" slope=".34"/></feComponentTransfer>
        <feMerge><feMergeNode in="SourceGraphic"/><feMergeNode in="fadedTrail"/></feMerge>
      </filter>
    </defs>
  </svg>;
}
