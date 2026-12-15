import React from 'react';
type Props = {
 player: any;
 prefixSelection: string[] | null;
 onTogglePrefix: (prefix:string,checked:boolean)=>void;
 prefixBusy: boolean;
 prefixMessage: string;
 onSavePrefixes: () => Promise<void> | void;
 isOwner: boolean;
 onOpenAdmin: () => void;
 onOpenInventory: () => void;
 onOpenTransactions: () => void;
 onOpenSettings: () => void;
 formatGold: (value:string|number)=>string;
 refreshProfile: () => Promise<void> | void;
};
const GoldIcon=()=> <img className="gold-currency-icon" src="https://assets.knifedrop.win/img/gold.webp" alt="GOLD" loading="lazy" decoding="async"/>;
export default function ProfileScreen(props:Props){
 const {player,prefixSelection,onTogglePrefix,prefixBusy,prefixMessage,onSavePrefixes,isOwner,onOpenAdmin,onOpenInventory,onOpenTransactions,onOpenSettings,formatGold,refreshProfile}=props;
 return player ? <div className="kd-profile">
  <header className="kd-profile-heading"><span className="kd-eyebrow">TOKYONIX PROJECT <i/> PLAYER ACCOUNT</span><h1>Профиль</h1><p>Твой уровень, баланс и персональная коллекция достижений.</p></header>
  <div className="kd-profile-card">
   <div className="kd-profile-avatar">{player.avatar?<img src={player.avatar} alt="" loading="lazy" decoding="async"/>:'✦'}</div>
   <div className="kd-profile-identity"><b>{player.first_name||player.username||'Игрок'}</b><small>ID игрока: {player.id}</small><span>{player.prefix||(player.vip?'VIP':'Игрок')}</span></div>
   <div className="kd-profile-level">LVL <b>{player.level}</b></div>
   <div className="kd-profile-balance" id="kd-profile-balance"><small>БАЛАНС</small><strong>{formatGold(player.gold)} <GoldIcon/></strong></div>
   <div className="kd-profile-meta"><span>Опыт: {formatGold(player.xp)}</span><span>{player.vip?'VIP активен':'VIP не активен'}</span></div>
   {player.prefix_description&&<p className="kd-profile-description">{player.prefix_description}</p>}
   <div className="kd-prefix-wardrobe">
    <div className="kd-kd-prefix-wardrobe-heading"><div><b>Мои префиксы</b><small>Выбирай оформление рядом с ником</small></div><span>{new Set([...(player.unlocked_titles||[]),...(player.task_titles||[])]).size} ОТКРЫТО</span></div>
    <div className="kd-kd-prefix-wardrobe-grid">
     {Array.from(new Set([...(player.unlocked_titles||[]),...(player.task_titles||[])])).length?Array.from(new Set([...(player.unlocked_titles||[]),...(player.task_titles||[])])).map(prefix=>{const selected=(prefixSelection??player.task_titles??[]).includes(prefix);return <label className={selected?'kd-kd-prefix-wardrobe-item equipped':'kd-kd-prefix-wardrobe-item'} key={prefix}>
      <input type="checkbox" checked={selected} onChange={event=>onTogglePrefix(prefix,event.target.checked)}/>
      <div className="kd-kd-prefix-wardrobe-preview"><span>{prefix}</span></div><b>{prefix}</b><small>{selected?'Выбран для отображения':'Нажми, чтобы выбрать'}</small>
     </label>;}) : <div className="kd-kd-prefix-wardrobe-empty">Пока нет открытых префиксов. Выполняй задания и повышай прогресс участника.</div>}
    </div>
    <button type="button" className="kd-prefix-save" disabled={prefixBusy} onClick={()=>void onSavePrefixes()}>{prefixBusy?'СОХРАНЯЕМ…':'СОХРАНИТЬ ПРЕФИКСЫ'}</button>
    {prefixMessage&&<small className="kd-prefix-message">{prefixMessage}</small>}
   </div>
   {isOwner&&<button className="primary-action admin-open" onClick={onOpenAdmin}>ОТКРЫТЬ АДМИН-ПАНЕЛЬ</button>}
  </div>
  <nav className="kd-profile-quick-links" aria-label="Быстрые разделы профиля">
   <button type="button" onClick={onOpenInventory}><span>▧</span><b>Инвентарь</b><small>Мои предметы</small></button>
   <button type="button" onClick={onOpenTransactions}><span>↗</span><b>Операции</b><small>История GOLD</small></button>
   <button type="button" onClick={onOpenSettings}><span>⚙</span><b>Настройки</b><small>Параметры аккаунта</small></button>
  </nav>
  <div className="kd-profile-progress-heading"><span>ПРОГРЕСС УЧАСТНИКА</span><small>PROJECT PROFILE</small></div>
  <div className="kd-profile-progress-grid"><div><span className="kd-profile-progress-icon">✦</span><small>УРОВЕНЬ</small><b>{formatGold(player.level||1)}</b><em>Текущий ранг</em></div><div><span className="kd-profile-progress-icon">⌁</span><small>ОПЫТ</small><b>{formatGold(player.xp||0)}</b><em>Очки прогресса</em></div></div>
 </div> : <div className="state-card"><b>Загружаем профиль</b><p>Получаем баланс и данные аккаунта с сервера.</p><button className="primary-action" onClick={()=>void refreshProfile()}>Обновить профиль</button></div>;
}
