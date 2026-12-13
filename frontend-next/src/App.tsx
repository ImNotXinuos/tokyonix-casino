import { useEffect, useState } from 'react';
import { gsap } from 'gsap';
import MotionStage from './MotionStage';
import ScrollMotionBlur from './ScrollMotionBlur';

const screens=['Главная','Игры','Профиль','Рынок'] as const;
type Screen=typeof screens[number];

export default function App(){
 const [screen,setScreen]=useState<Screen>('Главная'),[blur,setBlur]=useState(true),[particles,setParticles]=useState(true),[fps,setFps]=useState(0);
 useEffect(()=>{let frames=0,last=performance.now(),raf=0;const tick=(now:number)=>{frames++;if(now-last>=1000){setFps(Math.round(frames*1000/(now-last)));frames=0;last=now;}raf=requestAnimationFrame(tick);};raf=requestAnimationFrame(tick);return()=>cancelAnimationFrame(raf);},[]);
 useEffect(()=>{gsap.fromTo('.screen-content',{opacity:0,y:16},{opacity:1,y:0,duration:.55,ease:'power3.out'});},[screen]);
 return <main className="app-shell"><ScrollMotionBlur enabled={blur}/><MotionStage enabled={blur&&particles}/><header className="topbar"><div className="brand"><span className="brand-mark">T</span><div><b>TOKYONIX</b><small>PROJECT · NEXT ENGINE LAB</small></div></div><div className="fps"><i/>{fps} FPS</div></header>
 <section className={blur?'screen-content scroll-blur-enabled':'screen-content'}><div className="eyebrow">NEXT GENERATION TELEGRAM MINI APP</div><h1>{screen==='Главная'?'Новая скорость.':screen+'.'}<br/><span>Новый уровень ощущений.</span></h1><p className="lead">Изолированный прототип нового интерфейсного движка. Старые игровые данные и сервер пока не затрагиваются.</p>
 <div className="balance-card"><div><small>ТЕСТОВЫЙ БАЛАНС</small><strong>1 000 000 <em>GOLD</em></strong></div><div className="balance-orb">✦</div><span className="card-caption">TOKYONIX · ENGINE PREVIEW</span></div>
 <div className="section-title"><span>Визуальная лаборатория</span><small>GPU EFFECTS</small></div><div className="lab-grid"><button className={blur?'lab-card selected':'lab-card'} onClick={()=>setBlur(v=>!v)}><span className="lab-icon">◈</span><b>Motion Blur</b><small>{blur?'Размытие движения включено':'Размытие движения выключено'}</small></button><button className={particles?'lab-card selected':'lab-card'} onClick={()=>setParticles(v=>!v)}><span className="lab-icon">✧</span><b>GPU-сцена</b><small>{particles?'Анимация включена':'Анимация выключена'}</small></button></div>
 <div className="section-title"><span>Разделы приложения</span><small>LIVE TRANSITIONS</small></div><nav className="bottom-nav">{screens.map(item=><button key={item} className={screen===item?'active':''} onClick={()=>setScreen(item)}>{item}</button>)}</nav>
 <div className="notice"><b>Важно:</b> это стенд движка, а не замена действующего Mini App. Следующий этап — тест на Android/Telegram и подключение существующего API.</div></section><footer>WEBGL · REACT · PIXIJS · GSAP</footer></main>;
}
