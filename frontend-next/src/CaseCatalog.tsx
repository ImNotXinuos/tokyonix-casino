import React from 'react';

export type CaseCatalogItem = Record<string, any>;
type Props = {
  caseList: CaseCatalogItem[];
  filteredCaseList: CaseCatalogItem[];
  groupedCaseList: { category: string; items: CaseCatalogItem[] }[];
  caseCategories: string[];
  caseCategory: string;
  setCaseCategory: (value: string) => void;
  caseSearch: string;
  setCaseSearch: (value: string) => void;
  caseMinPrice: string;
  setCaseMinPrice: (value: string) => void;
  caseMaxPrice: string;
  setCaseMaxPrice: (value: string) => void;
  caseAffordableOnly: boolean;
  setCaseAffordableOnly: (value: boolean) => void;
  caseAccent: (id: string) => string;
  selectedCase: string;
  formatGold: (value: string | number) => string;
  onSelectCase: (item: CaseCatalogItem) => void;
};

const GoldMark = () => <img className="gold-currency-icon" src="https://assets.knifedrop.win/img/gold.webp" alt="GOLD" loading="lazy" decoding="async"/>;

export default function CaseCatalog(props: Props) {
  const {
    caseList, filteredCaseList, groupedCaseList, caseCategories, caseCategory, setCaseCategory,
    caseSearch, setCaseSearch, caseMinPrice, setCaseMinPrice, caseMaxPrice, setCaseMaxPrice,
    caseAffordableOnly, setCaseAffordableOnly, caseAccent, selectedCase, formatGold, onSelectCase
  } = props;

  return <div className="kd-case-catalog">
    <header className="kd-case-heading">
      <div className="kd-case-heading-copy">
        <span className="kd-eyebrow">TOKYONIX PROJECT <i/> CASE COLLECTION</span>
        <h1>Кейсы</h1>
        <p>Выбирай кейс, изучай коллекцию и открывай предметы.</p>
      </div>
      <div className="kd-case-total"><strong>{filteredCaseList.length}</strong><span>КЕЙСОВ</span></div>
    </header>

    <nav className="kd-case-categories" aria-label="Категории кейсов">
      <button type="button" className={caseCategory === 'all' ? 'is-active' : ''} aria-pressed={caseCategory === 'all'} onClick={() => setCaseCategory('all')}>Все кейсы</button>
      {caseCategories.map(category => <button type="button" key={category} className={caseCategory === category ? 'is-active' : ''} aria-pressed={caseCategory === category} onClick={() => setCaseCategory(category)}>{category}</button>)}
    </nav>

    <div className="kd-case-toolbar">
      <label className="kd-case-search"><span aria-hidden="true">⌕</span><input value={caseSearch} onChange={event => setCaseSearch(event.target.value)} placeholder="Найти кейс…" aria-label="Поиск кейса"/>{caseSearch && <button type="button" onClick={() => setCaseSearch('')} aria-label="Очистить поиск">×</button>}</label>
      <div className="kd-case-price-fields">
        <label><span>ОТ</span><input type="number" min="0" value={caseMinPrice} onChange={event => setCaseMinPrice(event.target.value)} placeholder="0"/></label>
        <label><span>ДО</span><input type="number" min="0" value={caseMaxPrice} onChange={event => setCaseMaxPrice(event.target.value)} placeholder="∞"/></label>
      </div>
      <label className="kd-case-affordable"><input type="checkbox" checked={caseAffordableOnly} onChange={event => setCaseAffordableOnly(event.target.checked)}/><span>Хватает баланса</span></label>
      <button type="button" className="kd-case-reset" onClick={() => {setCaseSearch('');setCaseCategory('all');setCaseMinPrice('');setCaseMaxPrice('');setCaseAffordableOnly(false);}}>Сбросить</button>
    </div>

    <div className="kd-case-results-line"><span>КОЛЛЕКЦИЯ КЕЙСОВ</span><small>{filteredCaseList.length} ИЗ {caseList.length}</small></div>
    <div className="kd-case-groups">
      {groupedCaseList.map(group => <section className="kd-case-group" key={group.category}>
        <header className="kd-case-group-heading"><div><span>КОЛЛЕКЦИЯ TOKYONIX</span><h2>{group.category}</h2></div><small>{group.items.length} {group.items.length === 1 ? 'КЕЙС' : group.items.length < 5 ? 'КЕЙСА' : 'КЕЙСОВ'}</small></header>
        <div className="kd-case-grid">
          {group.items.map(item => <button type="button" key={item.id} style={{'--kd-case-accent': caseAccent(item.id)} as React.CSSProperties} className={'kd-case-card'+(selectedCase === item.id ? ' is-selected' : '')+(!item.ready ? ' is-disabled' : '')} onClick={() => onSelectCase(item)}>
            <span className="kd-case-card-state">{item.ready ? 'ДОСТУПЕН' : 'СКОРО'}</span>
            <span className="kd-case-card-art"><img src={item.image_url} alt={item.name} loading="lazy" decoding="async"/></span>
            <span className="kd-case-card-copy"><b>{item.name}</b><small>{Number(item.items_count || 0)} предметов</small></span>
            <span className="kd-case-card-price">{item.ready ? <>{formatGold(item.price_gold)} <GoldMark/></> : 'СКОРО'}</span>
          </button>)}
        </div>
      </section>)}
      {!filteredCaseList.length && <div className="kd-case-empty">По заданным фильтрам кейсы не найдены.</div>}
    </div>
  </div>;
}
