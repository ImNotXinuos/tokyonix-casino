import React from 'react';
type Item=Record<string,any>;
type Props={
 inventoryItems:Item[];
 upgradeInventoryItems:Item[];
 upgradeSourceSearch:string;
 setUpgradeSourceSearch:(value:string)=>void;
 upgradeSource:Item|null;
 openUpgrade:(item:Item)=>Promise<void>|void;
 upgradeBusy:boolean;
 upgradeMessage:string;
 upgradeTargets:Item[];
 upgradeTargetSearch:string;
 setUpgradeTargetSearch:(value:string)=>void;
 upgradeTargetType:'all'|'weapon_skin'|'knife_skin';
 setUpgradeTargetType:(value:'all'|'weapon_skin'|'knife_skin')=>void;
 upgradeChanceFilter:'all'|'high'|'medium'|'low';
 setUpgradeChanceFilter:(value:'all'|'high'|'medium'|'low')=>void;
 upgradeVisibleTargets:Item[];
 upgradeTargetId:string;
 setUpgradeTargetId:(value:string)=>void;
 runUpgrade:()=>Promise<void>|void;
};
export default function UpgradeScreen(p:Props){
 const {inventoryItems,upgradeInventoryItems,upgradeSourceSearch,setUpgradeSourceSearch,upgradeSource,openUpgrade,upgradeBusy,upgradeMessage,upgradeTargets,upgradeTargetSearch,setUpgradeTargetSearch,upgradeTargetType,setUpgradeTargetType,upgradeChanceFilter,setUpgradeChanceFilter,upgradeVisibleTargets,upgradeTargetId,setUpgradeTargetId,runUpgrade}=p;
 const selectedTarget=upgradeTargets.find(target=>String(target.id)===upgradeTargetId);
 return <div className="kd-upgrade">
  <header className="kd-upgrade-heading"><div><span className="kd-eyebrow">TOKYONIX PROJECT <i/> UPGRADE ARENA</span><h1>Апгрейд скинов</h1><p>Выбери предмет из коллекции и цель. Шанс и результат рассчитывает сервер.</p></div><div className="kd-upgrade-total"><strong>{inventoryItems.filter(item=>['weapon_skin','knife_skin'].includes(String(item.type||''))).length}</strong><span>ТВОИХ СКИНОВ</span></div></header>
  <div className="kd-upgrade-steps"><span><i>01</i> Исходный предмет</span><span><i>02</i> Целевой предмет</span><span><i>03</i> Попытка апгрейда</span></div>
  <div className="kd-upgrade-layout">
   <section className="kd-upgrade-column">
    <header><span>ШАГ 01</span><b>ВЫБЕРИ СВОЙ СКИН</b></header>
    <label className="kd-upgrade-search"><span>⌕</span><input type="search" value={upgradeSourceSearch} onChange={event=>setUpgradeSourceSearch(event.target.value)} placeholder="Найти свой скин…" aria-label="Поиск своего скина"/></label>
    <div className="kd-upgrade-items">{upgradeInventoryItems.map(item=><button type="button" key={item.id} style={{'--kd-upgrade-rarity':String(item.rarity_color||'#8bd5ff')} as React.CSSProperties} className={'kd-upgrade-item'+(String(upgradeSource?.id)===String(item.id)?' is-selected':'')} disabled={upgradeBusy} onClick={()=>void openUpgrade(item)}>
     <small>{item.rarity||'SKIN'}</small><div><img src={item.image_url||''} alt="" loading="lazy" decoding="async"/></div><b>{item.skin_name||item.name}</b><span>{item.type==='knife_skin'?'НОЖ':'ОРУЖИЕ'}</span>
    </button>)}{upgradeInventoryItems.length===0&&<div className="kd-upgrade-empty">{inventoryItems.some(item=>['weapon_skin','knife_skin'].includes(String(item.type||'')))?'По этому запросу скины не найдены.':'В инвентаре пока нет скинов для апгрейда.'}</div>}</div>
   </section>
   <section className={'kd-upgrade-arena'+(upgradeBusy?' is-spinning':'')}>
    <div className="kd-upgrade-wheel"><div className="upgrade-wheel-aura"/><div className="upgrade-wheel-pointer"/><div className="upgrade-wheel-rotor"><div className="upgrade-wheel-ticks"/><div className="upgrade-wheel-inner"><b>T</b><small>TOKYONIX</small></div></div><div className="upgrade-wheel-orbit upgrade-wheel-orbit-a"/><div className="upgrade-wheel-orbit upgrade-wheel-orbit-b"/></div>
    <div className="kd-upgrade-caption"><b>{upgradeBusy?'АПГРЕЙД В ПРОЦЕССЕ':upgradeSource?'АРЕНА ГОТОВА':'ВЫБЕРИ ИСХОДНЫЙ СКИН'}</b><span>{upgradeBusy?'Стрелка вращается и указывает сектор':upgradeSource?(upgradeSource.skin_name||upgradeSource.name)+' → '+(selectedTarget?.name||'выбери цель'):'Колесо неподвижно · вращается только стрелка'}</span></div>
    {upgradeSource&&<div className="kd-upgrade-selected"><small>ИСХОДНЫЙ ПРЕДМЕТ</small><b>{upgradeSource.skin_name||upgradeSource.name}</b><span>{upgradeSource.rarity||'SKIN'}</span></div>}
    {upgradeSource&&selectedTarget&&<div className="kd-upgrade-selected kd-upgrade-target"><small>ЦЕЛЕВОЙ ПРЕДМЕТ</small><div><img src={selectedTarget.image_url||''} alt="" loading="lazy" decoding="async"/><span><b>{selectedTarget.name}</b><small>{selectedTarget.rarity||'SKIN'} · {selectedTarget.chance_percent}% ШАНСА</small></span></div></div>}
   </section>
   <section className="kd-upgrade-column kd-upgrade-target-column">
    <header><span>ШАГ 02</span><b>ДОСТУПНЫЕ ЦЕЛИ</b><small>Предметы выше по редкости</small></header>
    {!upgradeSource&&<div className="kd-upgrade-empty">Сначала выбери свой скин слева</div>}
    {upgradeSource&&upgradeMessage&&!upgradeTargets.length&&<p className="kd-upgrade-message">{upgradeMessage}</p>}
    {upgradeSource&&upgradeTargets.length>0&&<div className="kd-upgrade-filters">
     <label className="kd-upgrade-search"><span>⌕</span><input type="search" value={upgradeTargetSearch} onChange={event=>setUpgradeTargetSearch(event.target.value)} placeholder="Поиск целевого скина…" aria-label="Поиск целевого скина"/></label>
     <div><select value={upgradeTargetType} onChange={event=>setUpgradeTargetType(event.target.value as Props['upgradeTargetType'])} aria-label="Тип целевого скина"><option value="all">Все предметы</option><option value="weapon_skin">Оружие</option><option value="knife_skin">Ножи</option></select><select value={upgradeChanceFilter} onChange={event=>setUpgradeChanceFilter(event.target.value as Props['upgradeChanceFilter'])} aria-label="Фильтр шанса"><option value="all">Любой шанс</option><option value="high">От 50%</option><option value="medium">20–49%</option><option value="low">До 20%</option></select></div><small>Подходящих целей: {upgradeVisibleTargets.length} из {upgradeTargets.length}</small>
    </div>}
    <div className="kd-upgrade-items">{upgradeVisibleTargets.map(target=><button type="button" key={target.id} style={{'--kd-upgrade-rarity':String(target.rarity_color||'#8bd5ff')} as React.CSSProperties} className={'kd-upgrade-item'+(upgradeTargetId===String(target.id)?' is-selected':'')} disabled={upgradeBusy} onClick={()=>setUpgradeTargetId(String(target.id))}>
     <small>{target.rarity||'SKIN'}</small><div><img src={target.image_url||''} alt="" loading="lazy" decoding="async"/></div><b>{target.name}</b><span>{target.type==='knife_skin'?'НОЖ':'ОРУЖИЕ'}</span><em>{target.chance_percent}% ШАНСА</em>
    </button>)}</div>
    {upgradeSource&&upgradeTargets.length>0&&upgradeVisibleTargets.length===0&&<div className="kd-upgrade-empty">По выбранным фильтрам целей нет. Измени поиск или фильтры.</div>}
    {upgradeSource&&upgradeVisibleTargets.length>0&&<div className="kd-upgrade-launch"><span><small>ШАНС</small><b>{selectedTarget?.chance_percent??0}%</b></span><button type="button" disabled={!upgradeTargetId||upgradeBusy} onClick={()=>void runUpgrade()}>{upgradeBusy?'АПГРЕЙД…':'ЗАПУСТИТЬ ↗'}</button></div>}
   </section>
  </div>
  {upgradeMessage&&(upgradeMessage.startsWith('УСПЕХ')||upgradeMessage.startsWith('НЕУДАЧА'))&&<div className={'kd-upgrade-result '+(upgradeMessage.startsWith('УСПЕХ')?'success':'fail')}>{upgradeMessage}</div>}
 </div>;
}
