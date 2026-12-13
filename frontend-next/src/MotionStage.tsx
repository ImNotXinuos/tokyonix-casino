type Theme = 'default'|'winter'|'spring'|'summer'|'autumn';

export default function MotionStage({enabled,theme}:{enabled:boolean;theme:Theme}) {
  if(!enabled)return null;
  return <div className={`motion-stage motion-stage-${theme}`} aria-hidden="true">
    {Array.from({length:14},(_,i)=><i key={i}/>)}
    <span className="motion-spark spark-one">✦</span>
    <span className="motion-spark spark-two">✧</span>
    <span className="motion-spark spark-three">✦</span>
  </div>;
}
