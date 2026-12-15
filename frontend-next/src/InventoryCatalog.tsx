import React from 'react';
type Item = Record<string, any>;
type Props = {
  inventoryItems: Item[];
  filteredInventoryItems: Item[];
  inventoryCategories: string[];
  inventorySearch: string;
  setInventorySearch: (value: string) => void;
  inventoryCategory: string;
  setInventoryCategory: (value: string) => void;
  marketError: string;
  marketBusy: boolean;
  refreshCollection: () => Promise<void> | void;
};
const categoryNames:Record<string,string>={weapon_skin:'Оружие',knife_skin:'Ножи',glove_skin:'Перчатки',sticker:'Стикеры',charm:'Брелоки',prefix:'Префиксы',nickname_color:'Цвета ника',nickname_frame:'Рамки',nickname_effect:'Эффекты ника'};
const rarityNames:Record<string,string>={weapon_skin:'ОРУЖИЕ',knife_skin:'НОЖ',glove_skin:'ПЕРЧАТКИ',sticker:'СТИКЕР',charm:'БРЕЛОК'};
export default function InventoryCatalog(props:Props){
 const {inventoryItems,filteredInventoryItems,inventoryCategories,inventorySearch,setInventorySearch,inventoryCategory,setInventoryCategory,marketError,marketBusy,refreshCollection}=props;
 return <div className="kd-inventory">
  <header className="kd-inventory-heading"><div><span className="kd-eyebrow">TOKYONIX PROJECT <i/> PERSONAL COLLECTION</span><h1>Инвентарь</h1><p>Твоя коллекция предметов и находок.</p></div><div className="kd-inventory-total"><strong>{inventoryItems.length}</strong><span>ПРЕДМЕТОВ</span></div></header>
  <div className="kd-inventory-section-line"><span>МОЯ КОЛЛЕКЦИЯ</span><small>{filteredInventoryItems.length} ИЗ {inventoryItems.length}</small></div>
  <div className="kd-inventory-tools">
   <label><span>⌕</span><input type="search" value={inventorySearch} onChange={event=>setInventorySearch(event.target.value)} placeholder="Найти предмет…" aria-label="Поиск предмета в инвентаре"/>{inventorySearch&&<button type="button" onClick={()=>setInventorySearch('')} aria-label="Очистить поиск">×</button>}</label>
   <select value={inventoryCategory} onChange={event=>setInventoryCategory(event.target.value)} aria-label="Фильтр по типу предмета"><option value="all">Все категории</option>{inventoryCategories.map(type=><option key={type} value={type}>{categoryNames[type]||type}</option>)}</select>
   {(inventorySearch||inventoryCategory!=='all')&&<button type="button" className="kd-inventory-reset" onClick={()=>{setInventorySearch('');setInventoryCategory('all');}}>Сбросить</button>}
  </div>
  {marketError&&<p className="game-error">{marketError}</p>}
  <div className="kd-inventory-grid">{inventoryItems.length?filteredInventoryItems.map(item=><article className={'kd-inventory-item rarity-'+String(item.rarity||'').toLowerCase()} key={item.id} style={{'--kd-item-rarity':String(item.rarity_color||'#8bd5ff')} as React.CSSProperties}>
    <div className="kd-inventory-art">{item.image_url?<img src={item.image_url} alt={item.skin_name||item.name||''} loading="lazy" decoding="async"/>:<span>✦</span>}</div>
    <small>{item.rarity||rarityNames[String(item.type||'')]||'ПРЕДМЕТ'}</small><b>{item.skin_name||item.name}</b>
   </article>):<div className="kd-inventory-empty">Инвентарь пока пуст. Открывай кейсы, чтобы получить первые предметы.</div>}</div>
  {!filteredInventoryItems.length&&inventoryItems.length>0&&<div className="kd-inventory-empty">По этому запросу предметы не найдены.</div>}
  <button type="button" className="kd-inventory-refresh" disabled={marketBusy} onClick={()=>void refreshCollection()}>{marketBusy?'ОБНОВЛЯЕМ…':'ОБНОВИТЬ ИНВЕНТАРЬ'}</button>
 </div>;
}
