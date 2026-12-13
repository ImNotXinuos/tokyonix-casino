import { useEffect, useRef } from 'react';

type Props={enabled:boolean};

/**
 * Directional scroll smear: the ghost trails opposite the scroll offset,
 * matching the direction the page content travels on the screen.
 */
export default function ScrollMotionBlur({enabled}:Props){
  const blurRef=useRef<SVGFEGaussianBlurElement|null>(null);
  const offsetRef=useRef<SVGFEOffsetElement|null>(null);
  const fadeRef=useRef<SVGFEFuncAElement|null>(null);

  useEffect(()=>{
    const reset=()=>{
      blurRef.current?.setAttribute('stdDeviation','0 0');
      offsetRef.current?.setAttribute('dy','0');
      fadeRef.current?.setAttribute('slope','0');
    };
    if(!enabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches){
      reset();
      return;
    }

    let previousY=document.scrollingElement?.scrollTop ?? window.scrollY;
    let previousTime=performance.now();
    let velocity=0;
    let raf=0;
    let disposed=false;

    const frame=()=>{
      if(disposed)return;
      velocity*=0.88;
      const speed=Math.abs(velocity);
      // A clearly visible vertical smear, scaled by the actual scroll speed.
      const sigma=Math.min(4.5,speed*1.65);
      // Page content moves opposite to scrollTop, so the trail follows that motion.
      const trail=-Math.sign(velocity)*Math.min(15,speed*5.2);
      blurRef.current?.setAttribute('stdDeviation',`0 ${sigma.toFixed(2)}`);
      offsetRef.current?.setAttribute('dy',trail.toFixed(2));
      fadeRef.current?.setAttribute('slope',(Math.min(.46,speed*.19)).toFixed(3));
      if(speed>.018)raf=requestAnimationFrame(frame);
      else{
        reset();
        raf=0;
      }
    };

    const onScroll=()=>{
      const now=performance.now();
      const y=document.scrollingElement?.scrollTop ?? window.scrollY;
      const elapsed=Math.max(8,now-previousTime);
      const delta=y-previousY;
      previousY=y;
      previousTime=now;
      if(Math.abs(delta)>0.1){
        velocity=Math.max(-5,Math.min(5,delta/elapsed));
        if(!raf)raf=requestAnimationFrame(frame);
      }
    };

    // Capture also catches scroll events from a nested scroll container/WebView.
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

  return <svg className="scroll-blur-defs" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <filter id="tokyonix-scroll-motion-blur" x="-18%" y="-25%" width="136%" height="150%" colorInterpolationFilters="sRGB">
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
