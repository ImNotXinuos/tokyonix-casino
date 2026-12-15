import React, { type MutableRefObject } from 'react';
import { createPortal } from 'react-dom';

type Item = Record<string, any>;
type Props = {
  selectedCase: string;
  theme: string;
  caseClosing: boolean;
  closeSelectedCase: () => void;
  caseRolling: boolean;
  selectedCaseInfo: Item | undefined;
  caseAccent: (id: string) => string;
  caseReelItems: Item[];
  caseContents: Item[];
  caseReelTrackRef: MutableRefObject<HTMLDivElement | null>;
  formatGold: (value: string | number) => string;
  caseUnitPrice: number;
  playerGold: number;
  visibleCaseContents: Item[];
  caseItemSearch: string;
  setCaseItemSearch: (value: string) => void;
  caseItemSort: 'price' | 'chance' | 'name';
  setCaseItemSort: (value: 'price' | 'chance' | 'name') => void;
  renderCaseItem: (item: Item) => React.ReactNode;
  caseQuantity: number;
  setCaseQuantity: (value: number) => void;
  caseBusy: boolean;
  caseFastOpen: boolean;
  setCaseFastOpen: (value: boolean) => void;
  caseProgress: number;
  openCase: () => Promise<void> | void;
  caseReveal: boolean;
  caseResult: Item | null;
  caseBatchResults: Item[];
  caseSellBusy: boolean;
  caseClaimBusy: boolean;
  caseError: string;
  setCaseClaimBusy: (value: boolean) => void;
  setCaseResult: (value: Item | null) => void;
  setCaseBatchResults: (value: Item[]) => void;
  setCaseReveal: (value: boolean) => void;
  setCaseError: (value: string) => void;
  refreshCollection: () => Promise<void> | void;
  sellCaseReward: () => Promise<void> | void;
};

const GoldIcon = () => <img className="gold-currency-icon" src="https://assets.knifedrop.win/img/gold.webp" alt="GOLD" loading="lazy" decoding="async"/>;

export default function CaseDetailModal(props: Props) {
  const {
    selectedCase, theme, caseClosing, closeSelectedCase, caseRolling, selectedCaseInfo, caseAccent,
    caseReelItems, caseContents, caseReelTrackRef, formatGold, caseUnitPrice, playerGold,
    visibleCaseContents, caseItemSearch, setCaseItemSearch, caseItemSort, setCaseItemSort,
    renderCaseItem, caseQuantity, setCaseQuantity, caseBusy, caseFastOpen, setCaseFastOpen,
    caseProgress, openCase, caseReveal, caseResult, caseBatchResults, caseSellBusy, caseClaimBusy,
    caseError, setCaseClaimBusy, setCaseResult, setCaseBatchResults, setCaseReveal, setCaseError,
    refreshCollection, sellCaseReward
  } = props;

  if (!selectedCase) return null;
  return <>
    {createPortal(<div className={"kd-case-modal-backdrop theme-"+theme+(caseClosing?' is-closing':'')} onClick={closeSelectedCase}>
      <div className="kd-case-modal" role="dialog" aria-modal="true" aria-label="Выбранный кейс" onClick={event=>event.stopPropagation()}>
        <button className="kd-case-modal-back" onClick={closeSelectedCase}>← ВСЕ КЕЙСЫ</button>
        <div className={'case-static-roulette case-preview-roulette kd-case-stage'+((caseBusy||caseRolling||caseReveal)?' is-opening':'')} style={{'--case-texture':'url("'+(selectedCaseInfo?.image_url||'')+'")','--case-accent':caseAccent(selectedCase)} as React.CSSProperties}>
          <div className="case-preview-reel" aria-hidden="true">
            <div className="case-reel-window case-preview-reel-window"><div className={"case-reel-track case-preview-reel-track"+(caseBusy&&!caseFastOpen&&!caseReveal?" is-pending":"")} ref={caseReelTrackRef}>
              {(caseReelItems.length?caseReelItems:[...caseContents,...caseContents]).map((item,index)=><div className={'case-reel-item rarity-'+String(item.rarity||'').toLowerCase()} key={String(item.id)+'-preview-'+index}>
                {item.image_url?<img src={item.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}
                <b>{item.name}</b><small>{item.rarity}</small>
              </div>)}
            </div><i className="case-reel-pointer"/><div className="case-reel-center-glow"/></div>
          </div>
          <div className="case-preview-overlay"><div><small>КЕЙС TOKYONIX</small><b>{selectedCaseInfo?.name||'Выбранный кейс'}</b><span className="case-preview-price">{formatGold(caseUnitPrice)} <GoldIcon/></span></div>{selectedCaseInfo?.image_url&&<img src={selectedCaseInfo.image_url} alt={selectedCaseInfo.name||'Кейс'} loading="eager" decoding="async"/>}</div>
          {playerGold<caseUnitPrice&&<div className="case-insufficient-overlay"><b>НЕ ХВАТАЕТ GOLD</b><small>Пополните баланс, чтобы открыть этот кейс</small></div>}
        </div>
        <div className="kd-case-drops-heading"><b>ЧТО ВНУТРИ КЕЙСА</b><small>{visibleCaseContents.length} / {caseContents.length} ПРЕДМЕТОВ</small></div>
        <div className="kd-case-contents-tools"><input value={caseItemSearch} onChange={event=>setCaseItemSearch(event.target.value)} placeholder="Найти предмет в кейсе…" aria-label="Поиск предметов в кейсе"/><select value={caseItemSort} onChange={event=>setCaseItemSort(event.target.value as typeof caseItemSort)} aria-label="Сортировка предметов кейса"><option value="price">По стоимости</option><option value="chance">По вероятности</option><option value="name">По названию</option></select></div>
        <div className="kd-case-item-grid">
          {visibleCaseContents.map(item=>renderCaseItem(item))}
          {!caseContents.length&&<div className="empty-card">Пул предметов пока пуст.</div>}
          {!!caseContents.length&&!visibleCaseContents.length&&<div className="empty-card">Предметы по этому запросу не найдены.</div>}
        </div>
        <div className="kd-case-opening-controls">
          <div className="kd-case-quantity-control" role="group" aria-label="Количество кейсов">{[1,2,3,4,5,10].map(count=><button type="button" key={count} className={caseQuantity===count?'active':''} aria-pressed={caseQuantity===count} disabled={caseBusy} onClick={()=>setCaseQuantity(count)}>{count}×</button>)}</div>
          <label className="kd-case-fast-toggle"><input type="checkbox" checked={caseFastOpen} disabled={caseBusy} onChange={event=>setCaseFastOpen(event.target.checked)}/><span>Быстрое открытие</span></label>
          <small>Итого: {formatGold(caseUnitPrice*caseQuantity)} GOLD</small>
        </div>
        <button className="kd-case-open-button" disabled={!selectedCase||caseBusy||!selectedCaseInfo?.ready||!caseContents.length||playerGold<caseUnitPrice*caseQuantity} onClick={()=>void openCase()}>{caseBusy?'ОТКРЫВАЕТСЯ '+caseProgress+'/'+caseQuantity+'…':!selectedCaseInfo?.ready?'КЕЙС ЕЩЁ НЕ НАСТРОЕН':!caseContents.length?'НЕТ ПРЕДМЕТОВ':playerGold<caseUnitPrice*caseQuantity?'НЕ ХВАТАЕТ GOLD':(caseFastOpen?'БЫСТРО ОТКРЫТЬ ':'ОТКРЫТЬ ')+caseQuantity+' · '+formatGold(caseUnitPrice*caseQuantity)+' GOLD'}</button>
        {caseReveal&&createPortal(<div className={"case-opening-stage kd-case-result-stage theme-"+theme} role="dialog" aria-modal="true" aria-label="Результат открытия кейса">
          {caseResult&&<div className={'case-win'+(caseSellBusy?' is-selling':'')+(caseClaimBusy?' is-claiming':'')}>
            <div className="case-win-aura"></div>
            <small>{caseBatchResults.length>1?'РЕЗУЛЬТАТЫ · '+caseBatchResults.length+' ОТКРЫТИЙ':caseResult.duplicate?'ПОВТОРНЫЙ ПРЕДМЕТ':'ТВОЯ НАГРАДА'}</small>
            {caseBatchResults.length>1?<><div className="case-batch-summary"><span>Открыто: <b>{caseBatchResults.length}</b></span><span>Повторы: <b>{caseBatchResults.filter(result=>result.duplicate).length}</b></span><span>Стоимость предметов: <b>{formatGold(caseBatchResults.reduce((sum,result)=>sum+Number(result.item?.price_gold||0),0))} GOLD</b></span></div><div className="case-batch-results">{caseBatchResults.map((result,index)=><article className={'case-batch-result rarity-'+String(result.item?.rarity||'').toLowerCase()} key={result.request_id||index}>{result.item?.image_url?<img src={result.item.image_url} alt="" decoding="async"/>:<span>✦</span>}<b>{result.item?.name}</b><small>{result.item?.rarity}{result.duplicate?' · ПОВТОР':''}</small><small className="case-batch-value">{formatGold(result.item?.price_gold||0)} GOLD</small></article>)}</div></>:<>{caseResult.item?.image_url ? <img src={caseResult.item.image_url} alt="" decoding="async" /> : <div className="case-win-art">✦</div>}<b>{caseResult.item?.name}</b><span>{caseResult.item?.rarity}</span>{caseResult.duplicate&&<em>Предмет уже был в коллекции. Компенсация: {formatGold(caseResult.compensation)} <GoldIcon/></em>}</>}
            {caseError&&<p className="case-batch-error" role="status">{caseError}</p>}
            <div className="case-win-actions">
              <button className="case-claim-button" disabled={caseSellBusy||caseClaimBusy} onClick={event=>{const button=event.currentTarget;setCaseClaimBusy(true);const finish=()=>{setCaseResult(null);setCaseBatchResults([]);setCaseReveal(false);setCaseClaimBusy(false);setCaseError('');void refreshCollection();};if(window.matchMedia('(prefers-reduced-motion: reduce)').matches||typeof button.animate!=='function'){finish();return;}const animation=button.animate([{transform:'scale(1) translateY(0)'},{transform:'scale(.92) translateY(2px)'},{transform:'scale(1) translateY(0)'}],{duration:320,easing:'ease-in-out'});animation.onfinish=finish;animation.oncancel=finish;}}>{caseClaimBusy?'ЗАБИРАЕМ…':caseBatchResults.length>1?'ЗАБРАТЬ ВСЁ':caseResult.duplicate?'ЗАКРЫТЬ':'ЗАБРАТЬ'}</button>
              {caseBatchResults.length===1&&<button className="case-sell-button" disabled={caseResult.duplicate||caseSellBusy||caseClaimBusy} onClick={()=>void sellCaseReward()}>{'ПРОДАТЬ · '+formatGold(caseResult.item?.price_gold||0)+' GOLD'}</button>}
            </div>
          </div>}</div>,document.body)}
        {caseError&&<p className="kd-case-error">{caseError}</p>}
      </div>
    </div>,document.body)}
  </>;
}
