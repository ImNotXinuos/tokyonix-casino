import { useEffect, useMemo, useState } from 'react';
import type { CSSProperties } from 'react';

type Game = 'slots'|'roulette'|'dice'|'coin'|'blackjack'|'crash';
type Props = { game:Game; busy:boolean; result:Record<string,any>|null; crash:Record<string,any>|null };

const symbols=['🍒','🍋','🍇','🔔','💎','7️⃣'];
const redNumbers=new Set([1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36]);
const dicePose:Record<number,string>={1:'rotateX(0deg) rotateY(0deg)',2:'rotateX(0deg) rotateY(-90deg)',3:'rotateX(0deg) rotateY(180deg)',4:'rotateX(0deg) rotateY(90deg)',5:'rotateX(-90deg) rotateY(0deg)',6:'rotateX(90deg) rotateY(0deg)'};
const pipPositions:Record<number,number[][]>={1:[[2,2]],2:[[1,1],[3,3]],3:[[1,1],[2,2],[3,3]],4:[[1,1],[1,3],[3,1],[3,3]],5:[[1,1],[1,3],[2,2],[3,1],[3,3]],6:[[1,1],[2,1],[3,1],[1,3],[2,3],[3,3]]};

export default function GameScene({game,busy,result,crash}:Props){
  const [rouletteAngle,setRouletteAngle]=useState(0);
  const [diceRoll,setDiceRoll]=useState(1);
  const [coinSide,setCoinSide]=useState<'heads'|'tails'>('heads');
  const round=result?.result||result||{};
  useEffect(()=>{
    if(!busy && game==='roulette' && Number.isFinite(Number(round.number))){
      const n=Number(round.number);
      setRouletteAngle(360*5+(360-n*360/37));
    }
    if(!busy && game==='dice' && Number.isFinite(Number(round.roll)))setDiceRoll(Number(round.roll));
    if(!busy && game==='coin' && (round.side==='heads'||round.side==='tails'))setCoinSide(round.side);
  },[busy,game,round.number,round.roll,round.side]);
  const rouletteStyle=useMemo(()=>({transform:busy?'rotate(0deg)':`rotate(${rouletteAngle}deg)`} as CSSProperties),[busy,rouletteAngle]);
  const diceStyle=useMemo(()=>({transform:busy?'rotateX(720deg) rotateY(1080deg)':dicePose[diceRoll]||dicePose[1]} as CSSProperties),[busy,diceRoll]);
  const wheelBackground=useMemo(()=>`conic-gradient(${Array.from({length:37},(_,n)=>{const color=n===0?'#16865b':redNumbers.has(n)?'#b52d43':'#171a25';return color+` ${n*360/37}deg ${(n+1)*360/37}deg`;}).join(',')})`,[]);
  if(game==='slots')return <div className={'game-scene slot-scene '+(busy?'is-busy':'')+(result&&!busy?' is-result':'')} aria-label="Игровые барабаны">
    <div className="scene-kicker">TOKYONIX · SLOT MACHINE</div><div className="slot-cabinet"><div className="slot-topline"><span>LUCKY REELS</span><i>✦ ✦ ✦</i></div><div className="slot-reels">{[0,1,2].map((n)=><div className="slot-reel" key={n}><div className="slot-reel-window"><span>{busy?symbols[(n+1)%symbols.length]:(result?.symbols?.[n]||'✦')}</span><span>{busy?symbols[(n+3)%symbols.length]:(result?.symbols?.[n]||'✦')}</span><span>{busy?symbols[(n+4)%symbols.length]:(result?.symbols?.[n]||'✦')}</span></div></div>)}</div><div className="slot-bottomline"><span>777</span><b>{busy?'SPINNING':result?'ROUND COMPLETE':'READY TO PLAY'}</b><span>777</span></div></div>
    <div className="scene-caption">{busy?'Барабаны вращаются…':result?(Number(result.multiplier)>0?'Комбинация зафиксирована':'Попробуй ещё раз'):'Три барабана · серверный результат'}</div>
  </div>;
  if(game==='roulette')return <div className={'game-scene roulette-scene '+(busy?'is-busy':'')} aria-label="Колесо рулетки">
    <div className="scene-kicker">EUROPEAN ROULETTE · 0—36</div><div className="roulette-visual"><div className="roulette-rim"><div className="roulette-wheel-art" style={{...rouletteStyle,background:wheelBackground}}><div className="roulette-hub"><b>{busy?'…':round.number??'0'}</b><small>{busy?'SPIN':String(round.color||'ROULETTE').toUpperCase()}</small></div></div></div><div className="roulette-pointer">▼</div></div>
    <div className="scene-caption">{busy?'Колесо набирает скорость…':result?`Выпало ${round.number} · ${round.color||''}`:'Ставка определяется сервером'}</div>
  </div>;
  if(game==='dice')return <div className={'game-scene dice-scene '+(busy?'is-busy':'')} aria-label="Трёхмерный кубик">
    <div className="scene-kicker">DICE · SIX SIDES</div><div className="dice-stage-3d"><div className="dice-cube-3d" style={diceStyle}>{[1,2,3,4,5,6].map(n=><div className={`dice-face-3d face-${n}`} key={n}><span>{(pipPositions[n]||[]).map(([row,col],i)=><i key={i} style={{gridRow:row,gridColumn:col}}/>)}</span></div>)}</div></div>
    <div className="scene-caption">{busy?'Кубик вращается…':result?`Выпало ${round.roll}`:'Бросок шестигранного кубика'}</div>
  </div>;
  if(game==='coin')return <div className={'game-scene coin-scene '+(busy?'is-busy':'')} aria-label="Монета">
    <div className="scene-kicker">TOKYONIX COIN FLIP</div><div className="coin-stage-3d"><div className={'coin-disc '+(busy?'flipping':'')} style={{transform:busy?'rotateY(1080deg)':`rotateY(${coinSide==='heads'?0:180}deg)`}}><div className="coin-side coin-front"><b>₮</b><small>ОРЁЛ</small></div><div className="coin-side coin-back"><b>✦</b><small>РЕШКА</small></div></div></div>
    <div className="scene-caption">{busy?'Монета в воздухе…':result?(coinSide==='heads'?'Выпал орёл':'Выпала решка'):'Подбрось монету'}</div>
  </div>;
  if(game==='blackjack')return <div className={'game-scene blackjack-scene '+(busy?'is-busy':'')} aria-label="Карточный стол Blackjack">
    <div className="scene-kicker">BLACKJACK · TOKYONIX TABLE</div><div className="blackjack-table-visual"><div className="bj-hand"><div className="bj-label">ДИЛЕР <b>{busy?'…':round.dealer_total??''}</b></div><div className="bj-cards">{(round.dealer||[]).map((card:any,i:number)=><div className="bj-card" key={'d'+i} style={{'--card-i':i} as CSSProperties}><b>{card}</b><small>♠</small></div>)}{busy&&<div className="bj-card card-back">✦</div>}</div></div><div className="bj-table-mark">♠　TOKYONIX　♣</div><div className="bj-hand"><div className="bj-label">ТВОИ КАРТЫ <b>{busy?'…':round.player_total??''}</b></div><div className="bj-cards">{(round.player||[]).map((card:any,i:number)=><div className="bj-card" key={'p'+i} style={{'--card-i':i} as CSSProperties}><b>{card}</b><small>♦</small></div>)}{busy&&<div className="bj-card card-back">✦</div>}</div></div></div>
    <div className="scene-caption">{busy?'Раздаём карты…':result?(round.outcome==='win'?'Победа':round.outcome==='push'?'Ничья':'Раунд завершён'):'Карты появятся после раздачи'}</div>
  </div>;
  const multiplier=Number(crash?.multiplier||1).toFixed(2);
  return <div className={'game-scene crash-scene '+(crash?.status==='running'?'is-busy':'')} aria-label="График Crash">
    <div className="scene-kicker">CRASH · LIVE ROUND</div><div className="crash-visual"><div className="crash-multiplier-visual">{crash?.status==='crashed'?'КРАШ':`x${multiplier}`}</div><svg viewBox="0 0 320 130" preserveAspectRatio="none"><defs><linearGradient id="crashSceneFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="#b38aff" stopOpacity=".4"/><stop offset="1" stopColor="#b38aff" stopOpacity="0"/></linearGradient></defs><path d={crash?.status==='running'?'M0 124 Q80 120 130 98 T220 58 T320 8':'M0 124 L320 124'} fill="none" stroke="#c5a5ff" strokeWidth="4" strokeLinecap="round"/><path d={crash?.status==='running'?'M0 124 Q80 120 130 98 T220 58 T320 8 L320 130 L0 130Z':'M0 124 L320 124 L320 130 L0 130Z'} fill="url(#crashSceneFill)"/></svg><span className="crash-rocket-visual">🚀</span></div>
    <div className="scene-caption">{crash?.status==='betting'?'Ожидание ставок':crash?.status==='running'?'Множитель растёт — забирай вовремя':'Ожидание следующего раунда'}</div>
  </div>;
}
