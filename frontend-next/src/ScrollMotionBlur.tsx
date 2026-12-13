import { useEffect, useRef } from 'react';

type Props={enabled:boolean};

/**
 * A lightweight SVG motion-trail filter for the DOM scroll surface.
 * It only runs while the page is moving; the blur and directional ghost
 * are driven by measured scroll velocity and decay back to zero.
 */
export default function ScrollMotionBlur({enabled}:Props){
  const blurRef=useRef<SVGFEDisplacementMapElement|SVGGaussianBlurElement|null>(null);
  const offsetRef=useRef<SVGFEOffsetElement|null>(null);
  const fadeRef=useRef<SVGFEFuncAElement|null>(null);

  useEffect(()=>{
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches){
      blurRef.current?.setAttribute('stdDeviation','0 0');
      offsetRef.current?.setAttribute('dy','0');
      if(fadeRef.current)fadeRef.current.setAttribute('slope','0');
      return;
    }
    let previousY=window.scrollY;
    let previousTime=performance.now();
    let velocity=0;
    let raf=0;
    let disposed=false;

    const frame=()=>{
      if(disposed)return;
      velocity*=0.80;
      const speed=Math.abs(velocity);
      const sigma=Math.min(2.6,speed*1.15);
      const trail=Math.sign(velocity)*Math.min(7,speed*2.8);
      blurRef.current?.setAttribute('stdDeviation',`0 ${sigma.toFixed(2)}`);
      offsetRef.current?.setAttribute('dy',trail.toFixed(2));
      if(fadeRef.current)fadeRef.current.setAttribute('slope',(Math.min(.24,speed*.12)).toFixed(3));
      if(speed>.025)raf=requestAnimationFrame(frame);
      else{
        blurRef.current?.setAttribute('stdDeviation','0 0');
        offsetRef.current?.setAttribute('dy','0');
        if(fadeRef.current)fadeRef.current.setAttribute('slope','0');
        raf=0;
      }
    };
    const onScroll=()=>{
      const now=performance.now();
      const y=window.scrollY;
      const elapsed=Math.max(8,now-previousTime);
      const delta=y-previousY;
      previousY=y;
      previousTime=now;
      if(Math.abs(delta)>0)velocity=Math.max(-4,Math.min(4,delta/elapsed));
      if(!raf)raf=requestAnimationFrame(frame);
    };
    window.addEventListener('scroll',onScroll,{passive:true});
    return ()=>{
      disposed=true;
      window.removeEventListener('scroll',onScroll);
      if(raf)cancelAnimationFrame(raf);
      blurRef.current?.setAttribute('stdDeviation','0 0');
      offsetRef.current?.setAttribute('dy','0');
      if(fadeRef.current)fadeRef.current.setAttribute('slope','0');
    };
  },[enabled]);

  return <svg className="scroll-blur-defs" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <filter id="tokyonix-scroll-motion-blur" x="-10%" y="-15%" width="120%" height="130%" colorInterpolationFilters="sRGB">
        <feGaussianBlur ref={blurRef} in="SourceGraphic" stdDeviation="0 0" result="scroll-soft"/>
        <feOffset ref={offsetRef} in="scroll-soft" dx="0" dy="0" result="scroll-trail"/>
        <feComponentTransfer in="scroll-trail" result="scroll-fade">
          <feFuncA ref={fadeRef} type="linear" slope="0"/>
        </feComponentTransfer>
        <feMerge><feMergeNode in="scroll-fade"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>
  </svg>;
}
