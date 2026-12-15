import React from 'react';

type Item = Record<string, any>;
type Props = {
  marketEnabled: boolean;
  marketBusy: boolean;
  marketError: string;
  filteredMarketItems: Item[];
  marketCategories: string[];
  marketCategory: string;
  setMarketCategory: (value: string) => void;
  marketSearch: string;
  setMarketSearch: (value: string) => void;
  marketSort: 'popular' | 'cheap' | 'expensive' | 'az' | 'za' | 'new';
  setMarketSort: (value: 'popular' | 'cheap' | 'expensive' | 'az' | 'za' | 'new') => void;
  marketMinPrice: string;
  setMarketMinPrice: (value: string) => void;
  marketMaxPrice: string;
  setMarketMaxPrice: (value: string) => void;
  visibleMarketItems: Item[];
  buyMarketItem: (id: number) => Promise<void> | void;
  setMarketVisibleCount: (value: number | ((current: number) => number)) => void;
  formatGold: (value: string | number) => string;
};

const GoldMark = () => <img className="gold-currency-icon" src="https://assets.knifedrop.win/img/gold.webp" alt="GOLD" loading="lazy" decoding="async"/>;
const categoryNames: Record<string,string> = {weapon_skin:'Оружие',knife_skin:'Ножи',glove_skin:'Перчатки',charm:'Брелоки',sticker:'Стикеры'};

export default function MarketCatalog(props: Props) {
  const {
    marketEnabled,marketBusy,marketError,filteredMarketItems,marketCategories,marketCategory,setMarketCategory,
    marketSearch,setMarketSearch,marketSort,setMarketSort,marketMinPrice,setMarketMinPrice,
    marketMaxPrice,setMarketMaxPrice,visibleMarketItems,buyMarketItem,setMarketVisibleCount,formatGold
  } = props;

  return <div className="kd-market">
    <header className="kd-market-heading">
      <div><span className="kd-eyebrow">TOKYONIX PROJECT <i/> ITEM EXCHANGE</span><h1>Рынок</h1><p>{marketEnabled?'Предметы коллекции, актуальные цены и покупки за GOLD.':'Рынок временно закрыт владельцем проекта.'}</p></div>
      <div className="kd-market-total"><strong>{filteredMarketItems.length}</strong><span>ПРЕДМЕТОВ</span></div>
    </header>
    {marketError&&<p className="game-error">{marketError}</p>}
    {marketBusy&&<div className="market-loading">Обновляем данные…</div>}
    {marketEnabled&&<>
      <nav className="kd-market-categories" aria-label="Категории рынка">
        <button type="button" className={marketCategory==='all'?'is-active':''} onClick={()=>setMarketCategory('all')}>Все предметы</button>
        {marketCategories.map(type=><button type="button" key={type} className={marketCategory===type?'is-active':''} onClick={()=>setMarketCategory(type)}>{categoryNames[type]||type}</button>)}
      </nav>
      <section className="kd-market-tools" aria-label="Поиск и фильтры">
        <label className="kd-market-search"><span aria-hidden="true">⌕</span><input value={marketSearch} onChange={event=>setMarketSearch(event.target.value)} placeholder="Название предмета…" aria-label="Поиск предметов"/>{marketSearch&&<button type="button" onClick={()=>setMarketSearch('')} aria-label="Очистить поиск">×</button>}</label>
        <select value={marketSort} onChange={event=>setMarketSort(event.target.value as Props['marketSort'])} aria-label="Сортировка"><option value="popular">Популярные</option><option value="cheap">Сначала дешевле</option><option value="expensive">Сначала дороже</option><option value="az">Название: А → Я</option><option value="za">Название: Я → А</option><option value="new">Сначала новые</option></select>
        <div className="kd-market-price"><label><span>ОТ</span><input type="number" min="0" value={marketMinPrice} onChange={event=>setMarketMinPrice(event.target.value)} placeholder="0"/></label><label><span>ДО</span><input type="number" min="0" value={marketMaxPrice} onChange={event=>setMarketMaxPrice(event.target.value)} placeholder="∞"/></label></div>
        <button className="kd-market-reset" type="button" onClick={()=>{setMarketMinPrice('');setMarketMaxPrice('');setMarketCategory('all');setMarketSearch('');setMarketSort('popular');}}>Сбросить</button>
      </section>
      <div className="kd-market-result-line"><span>КАТАЛОГ ПРЕДМЕТОВ</span><small>{filteredMarketItems.length} НАЙДЕНО</small></div>
      <div className="kd-market-grid">
        {visibleMarketItems.map(item=><article className={'kd-market-item rarity-'+String(item.rarity||'').toLowerCase()} key={item.id} style={{'--kd-item-rarity':String(item.rarity_color||'#8bd5ff')} as React.CSSProperties}>
          <div className="kd-market-art">{item.image_url?<img src={item.image_url} alt={item.name||''} loading="lazy" decoding="async"/>:<span>✦</span>}</div>
          <div className="kd-market-info"><small>{item.rarity||item.type}</small><b>{item.name}</b><p>{item.description||'Предмет TOKYONIX'}</p><strong>{formatGold(item.price_gold)} <GoldMark/></strong></div>
          <button type="button" disabled={marketBusy||item.owned} className={item.owned?'is-owned':''} onClick={()=>void buyMarketItem(Number(item.id))}>{item.owned?'Уже куплено':'Купить'}</button>
        </article>)}
      </div>
      {filteredMarketItems.length>visibleMarketItems.length&&<div className="kd-market-more"><button type="button" onClick={()=>setMarketVisibleCount(count=>Math.min(count+24,filteredMarketItems.length))}>Показать ещё · {filteredMarketItems.length-visibleMarketItems.length}</button></div>}
      {filteredMarketItems.length===0&&<div className="kd-market-empty">По заданным фильтрам предметы не найдены.</div>}
      <p className="kd-market-note">Цены рассчитываются сервером TOKYONIX. Поиск и сортировка не изменяют стоимость предметов.</p>
    </>}
  </div>;
}
