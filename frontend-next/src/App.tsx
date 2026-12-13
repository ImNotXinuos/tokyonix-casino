import { useEffect, useState } from 'react';
import { gsap } from 'gsap';
import MotionStage from './MotionStage';
import ScrollMotionBlur from './ScrollMotionBlur';

const screens=['Главная','Игры','Профиль','Рынок'] as const;
type Screen=typeof screens[number];
const demoItems=[
 ['01','Обзор аккаунта','Баланс, уровень и статус игрока','◈'],
 ['02','История операций','Последние пополнения и списания','↗'],
 ['03','Ежедневные задания','Награды за активность сегодня','✦'],
 ['04','Еженедельные задания','Большие цели на эту неделю','▤'],
 ['05','Постоянные достижения','Долгосрочный прогресс аккаунта','♛'],
 ['06','Коллекция предметов','Все предметы и косметика','◇'],
 ['07','Магазин титулов','Оформление имени игрока','✧'],
 ['08','VIP-привилегии','Дополнительные возможности','⬡'],
 ['09','Список игроков','Участники проекта','◎'],
 ['10','Игровая статистика','Результаты и личные рекорды','⌁'],
 ['11','Уведомления','События и новости аккаунта','◉'],
 ['12','Настройки интерфейса','Темы, эффекты и анимации','⚙'],
 ['13','Звуки и радио','Музыка и звуковые эффекты','♫'],
 ['14','Поддержка','Помощь и обратная связь','?'],
 ['15','Обновления проекта','История изменений TOKYONIX','⟳'],
] as const;

export default function App(){
 const [screen,setScreen]=useState<Screen>('Главная'),[blur,setBlur]=useState(true),[particles,setParticles]=useState(true),[fps,setFps]=useState(0);
 useEffect(()=>{let frames=0,last=performance.now(),raf=0;const tick=(now:number)=>{frames++;if(now-last>=1000){setFps(Math.round(frames*1000/(now-last)));frames=0;last=now;}raf=requestAnimationFrame(tick);};raf=requestAnimationFrame(tick);return()=>cancelAnimationFrame(raf);},[]);
 useEffect(()=>{gsap.fromTo('.screen-content',{opacity:0,y:16},{opacity:1,y:0,duration:.55,ease:'power3.out'});},[screen]);
 return <main className="app-shell"><ScrollMotionBlur enabled={blur}/><MotionStage enabled={blur&&particles}/><header className="topbar"><div className="brand"><span className="brand-mark">T</span><div><b>TOKYONIX</b><small>PROJECT · NEXT ENGINE LAB</small></div></div><div className="fps"><i/>{fps} FPS</div></header>
 <section className={blur?'screen-content scroll-blur-enabled':'screen-content'}><div className="eyebrow">NEXT GENERATION TELEGRAM MINI APP</div><h1>{screen==='Главная'?'Новая скорость.':screen+'.'}<br/><span>Новый уровень ощущений.</span></h1><p className="lead">Изолированный прототип нового интерфейсного движка. Старые игровые данные и сервер пока не затрагиваются.</p>
 <div className="balance-card"><div><small>ТЕСТОВЫЙ БАЛАНС</small><strong>1 000 000 <em>GOLD</em></strong></div><div className="balance-orb">✦</div><span className="card-caption">TOKYONIX · ENGINE PREVIEW</span></div>
 <div className="section-title"><span>Визуальная лаборатория</span><small>GPU EFFECTS</small></div><div className="lab-grid"><button className={blur?'lab-card selected':'lab-card'} onClick={()=>setBlur(v=>!v)}><span className="lab-icon">◈</span><b>Motion Blur</b><small>{blur?'Размытие движения включено':'Размытие движения выключено'}</small></button><button className={particles?'lab-card selected':'lab-card'} onClick={()=>setParticles(v=>!v)}><span className="lab-icon">✧</span><b>GPU-сцена</b><small>{particles?'Анимация включена':'Анимация выключена'}</small></button></div>
 <div className="section-title"><span>Разделы приложения</span><small>LIVE TRANSITIONS</small></div><nav className="bottom-nav">{screens.map(item=><button key={item} className={screen===item?'active':''} onClick={()=>setScreen(item)}>{item}</button>)}</nav>
 <div className="section-title scroll-test-heading"><span>Меню для теста прокрутки</span><small>15 ITEMS · SCROLL TEST</small></div><p className="scroll-test-caption">Прокрути этот длинный список быстрым свайпом вверх и вниз. На карточках должно быть заметнее направление и затухание размытия.</p>
 <div className="demo-menu">{demoItems.map(([number,title,description,icon])=><article className="demo-menu-item" key={number}><span className="demo-menu-number">{number}</span><span className="demo-menu-icon">{icon}</span><span className="demo-menu-copy"><b>{title}</b><small>{description}</small></span><span className="demo-menu-arrow">›</span></article>)}</div>
 <div className="notice"><b>Важно:</b> это стенд движка, а не замена действующего Mini App. Следующий этап — тест на Android/Telegram и подключение существующего API.</div></section><footer>WEBGL · REACT · PIXIJS · GSAP</footer></main>;
}
