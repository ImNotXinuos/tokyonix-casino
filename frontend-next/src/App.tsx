import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Capacitor } from '@capacitor/core';
import { App as CapacitorApp } from '@capacitor/app';
import { Browser } from '@capacitor/browser';
import { createPortal } from 'react-dom';
const MotionStage = lazy(() => import('./MotionStage'));
import { getTelegramInitData, postApi, startNativeTelegramLogin, startWebTelegramLogin, redeemNativeTelegramTicket, type LoginResponse, type ProfileResponse, type Transaction } from './api';
import { readCache, readCacheSync, writeCache } from './dataCache';

const screens = ['Кейсы', 'Рынок', 'Игроки', 'Чат', 'Профиль', 'Настройки', 'Обновления'] as const;
const releaseHistory = [
  { version: 'v1.3.0', date: '14 декабря 2026', changes: [
    'Восстановлен поиск радиостанций Phonk и улучшена проверка доступности потоков.',
    'Обычная и зимняя темы получили отдельные фоновые эффекты без большой цветной заливки.',
    'Исправлены категории ножей и брелоков, включая Chibi.',
    'В кейсах предметы отсортированы по цене, а шанс выпадения показан у каждой карточки.',
    'Состав кейсов закреплён: он не меняется при перезаходе в приложение.'
  ]},
  { version: 'v1.2.0', date: '14 декабря 2026', changes: [
    'Обновлён профиль: уровень, опыт, префиксы и инвентарь собраны в одном месте.',
    'Добавлены отдельные профили участников, глобальный чат и счётчик игроков онлайн.',
    'Обновлены экран входа, логотип и оформление зимней темы.'
  ]},
  { version: 'v1.1.0', date: '13 декабря 2026', changes: [
    'Ускорена загрузка приложения и синхронизация данных аккаунта.',
    'Добавлены поиск, категории, фильтры и сортировка предметов на рынке.',
    'Обновлены навигация, игровые сцены и история версий.'
  ]}
];
type Screen = typeof screens[number] | 'Игроки' | 'Чат' | 'Админка' | 'Апгрейд' | 'Инвентарь';
type AdminSection = 'home' | 'promos' | 'players' | 'cases' | 'market';
type AdminCaseTab = 'availability' | 'odds';
type LoadState = 'loading' | 'ready' | 'locked' | 'error';
type ThemeKey = 'default' | 'winter';

const formatGold = (value: string | number) => new Intl.NumberFormat('ru-RU').format(Number(value || 0));
const GoldIcon = ({className=''}: {className?:string}) => <img className={'gold-currency-icon '+className} src="https://assets.knifedrop.win/img/gold.webp" alt="GOLD" title="GOLD" loading="lazy" decoding="async"/>;
const CASE_ACCENTS:Record<string,string> = {starter:'#7669f5',premium:'#d7a84c',elite:'#f4c85a',abyss:'#16b8c5',frost:'#8bdcff',phantom:'#8e63e6',blaze:'#ff6a32',blood:'#e32f4f',blizzard:'#c2efff',relic:'#b77c48',apex:'#43c9c5',ronin:'#d14d4d',pharaoh:'#e9b64d',cosmic:'#9460e8',carbon:'#7b202b',shadow:'#4f5b7a',leviathan:'#287da8',cyber:'#37c9bb',reactor:'#ff8738',venom:'#80c83e'};
const caseAccent = (id:string) => CASE_ACCENTS[id] || '#8bd5ff';
const caseCategoryFor = (item:Record<string,any>) => item.id==='starter'?'Стартовый':item.id==='premium'?'Премиум':item.id==='elite'?'Элитный':'Тематические';

const formatDate = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
};

const RADIO_GENRES = [
  {id:'hardcore',label:'Uptempo / Hardcore',names:['Happy Hardcore','HardbestFM Hardcore','Hardcore Power Radio','Technolovers Hardcore','Sunshine Love Hardcore'],allowed:['Happy Hardcore','HardbestFM Hardcore','Hardcore Power Radio','Technolovers Hardcore','Sunshine Love Hardcore'],exclude:[],match:[],related:[]},
  {id:'jumpstyle-hardstyle',label:'Jumpstyle / Hardstyle',names:['Jumpstyle','Jumpstyle Radio','Technolovers Jumpstyle','Jumpstyle FM','Radio Record Hardstyle','I Love Hardstyle','Kronehit Hardstyle','Real Hardstyle Radio','Technolovers Hardstyle'],allowed:['Jumpstyle','Jumpstyle Radio','Technolovers Jumpstyle','Jumpstyle FM','Radio Record Hardstyle','I Love Hardstyle','Kronehit Hardstyle','Real Hardstyle Radio','Technolovers Hardstyle'],exclude:[],match:[],related:[]},
  {id:'phonk',label:'Phonk',names:['phonk','drift phonk','house phonk','aggressive phonk','Radio Record Phonk','PHONK RADIO','Phonk Nation Radio','Phonkio Radio','1.FM Full Throttle Phonk','Laut FM Phonk','S1lhoutte Phonk FM','DOPEPHONK'],match:['phonk','drift phonk','house phonk','aggressive phonk'],related:[],allowed:[],exclude:['cliamp','ncs phonk']}
] as const;

export default function App() {
  const [screen, setScreen] = useState<Screen>('Кейсы');
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [profileJumpTarget, setProfileJumpTarget] = useState<'profile-balance'|null>(null);
  const [promoModalOpen,setPromoModalOpen]=useState(false);
  const [adminSection, setAdminSection] = useState<AdminSection>('home');
  const [adminCaseTab, setAdminCaseTab] = useState<AdminCaseTab>('availability');
  const [settingsTab, setSettingsTab] = useState<'general'|'audio'|'account'>('general');
  const [accountSection, setAccountSection] = useState<'transactions'|'activity'|'management'>('transactions');
  const [particles, setParticles] = useState<boolean>(() => { try { return localStorage.getItem('tokyonix-next-particles') !== '0'; } catch { return true; } });
  const [soundEnabled, setSoundEnabled] = useState<boolean>(() => { try { return localStorage.getItem('tokyonix-next-sounds') !== '0'; } catch { return true; } });
  const [theme, setTheme] = useState<ThemeKey>(() => { try { const saved=localStorage.getItem('tokyonix-next-theme'); return saved==='winter'?'winter':'default'; } catch { return 'default'; } });
  const [radioGenre,setRadioGenre]=useState<'hardcore'|'jumpstyle-hardstyle'|'phonk'>('hardcore');
  const [radioQuery,setRadioQuery]=useState('');
  const [radioStations,setRadioStations]=useState<Record<string,any>[]>([]);
  const [radioSelected,setRadioSelected]=useState<Record<string,any>|null>(null);
  const [radioShowAll,setRadioShowAll]=useState(false);
  const [radioLoading,setRadioLoading]=useState(false);
  const [radioError,setRadioError]=useState('');
  const [radioStatus,setRadioStatus]=useState('Выбери радиостанцию');
  const [radioTrack,setRadioTrack]=useState('');
  const [radioVolume,setRadioVolume]=useState<number>(()=>{try{const n=Number(localStorage.getItem('tokyonix-radio-volume'));return Number.isFinite(n)&&n>=0&&n<=100?n:65;}catch{return 65;}});
  const [radioPlaying,setRadioPlaying]=useState(false);
  const audioRef=useRef<HTMLAudioElement|null>(null);
  const uiSoundContext=useRef<AudioContext|null>(null);
  const handleUiSound=(event:any)=>{
    if(!soundEnabled)return;
    const target=event.target as HTMLElement|null;
    if(!target?.closest('button,[role="button"],a,input[type="checkbox"],select'))return;
    if(target.closest('button:disabled,input[type="range"],input:not([type="checkbox"]),textarea'))return;
    try{
      const AudioContextClass=window.AudioContext||((window as any).webkitAudioContext);
      if(!AudioContextClass)return;
      const ctx=uiSoundContext.current||(uiSoundContext.current=new AudioContextClass());
      if(ctx.state==='suspended')void ctx.resume();
      const now=ctx.currentTime;
      const oscillator=ctx.createOscillator(),gain=ctx.createGain();
      oscillator.type='triangle';
      oscillator.frequency.setValueAtTime(760,now);
      oscillator.frequency.exponentialRampToValueAtTime(470,now+0.065);
      gain.gain.setValueAtTime(0.018,now);
      gain.gain.exponentialRampToValueAtTime(0.0001,now+0.075);
      oscillator.connect(gain);gain.connect(ctx.destination);
      oscillator.start(now);oscillator.stop(now+0.08);
    }catch{}
  };
  const [onlinePlayers, setOnlinePlayers] = useState<number | null>(null);
  const profileSyncInFlight = useRef(false);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [appActive, setAppActive] = useState<boolean>(() => typeof document === 'undefined' || document.visibilityState === 'visible');
  const [error, setError] = useState('');
  const [profile, setProfile] = useState<ProfileResponse | null>(() => readCacheSync('profile', null));
  const [transactions, setTransactions] = useState<Transaction[]>(() => readCacheSync('transactions', []));
  const [marketItems, setMarketItems] = useState<Record<string, any>[]>(() => readCacheSync('market', []));
  const [marketEnabled, setMarketEnabled] = useState(true);
  const [caseList,setCaseList]=useState<Record<string,any>[]>([]);
  const [caseSearch,setCaseSearch]=useState('');
  const [caseCategory,setCaseCategory]=useState('all');
  const [caseMinPrice,setCaseMinPrice]=useState('');
  const [caseMaxPrice,setCaseMaxPrice]=useState('');
  const [caseAffordableOnly,setCaseAffordableOnly]=useState(false);
  const [liveDrops,setLiveDrops]=useState<Record<string,any>[]>([]);
  const [caseContents,setCaseContents]=useState<Record<string,any>[]>([]);
  const [caseReelItems,setCaseReelItems]=useState<Record<string,any>[]>([]);
  const caseReelTrackRef=useRef<HTMLDivElement|null>(null);
  const [caseBusy,setCaseBusy]=useState(false);
  const [caseRolling,setCaseRolling]=useState(false);
  const [caseClosing,setCaseClosing]=useState(false);
  const [caseError,setCaseError]=useState('');
  const [caseResult,setCaseResult]=useState<Record<string,any>|null>(null);
  const [caseBatchResults,setCaseBatchResults]=useState<Record<string,any>[]>([]);
  const [caseQuantity,setCaseQuantity]=useState(1);
  const [caseProgress,setCaseProgress]=useState(0);
  const [caseFastOpen,setCaseFastOpen]=useState(false);
  const [caseReveal,setCaseReveal]=useState(false);
  const [caseSellBusy,setCaseSellBusy]=useState(false);
  const [caseClaimBusy,setCaseClaimBusy]=useState(false);
  const [selectedCase,setSelectedCase]=useState('');
  const [caseItemSearch,setCaseItemSearch]=useState('');
  const [caseItemSort,setCaseItemSort]=useState<'price'|'chance'|'name'>('price');
  const selectedCaseRef=useRef('');
  const [marketSort, setMarketSort] = useState<'popular'|'cheap'|'expensive'|'az'|'za'|'new'>('popular');
  const [marketSearch, setMarketSearch] = useState('');
  const [marketCategory, setMarketCategory] = useState('all');
  const [marketMinPrice, setMarketMinPrice] = useState('');
  const [marketMaxPrice, setMarketMaxPrice] = useState('');
  const [marketVisibleCount,setMarketVisibleCount]=useState(24);
  const [inventoryItems, setInventoryItems] = useState<Record<string, any>[]>(() => readCacheSync('inventory', []));
  const [inventorySearch,setInventorySearch]=useState('');
  const [inventoryCategory,setInventoryCategory]=useState('all');
  const [upgradeSource,setUpgradeSource]=useState<Record<string,any>|null>(null);
  const [upgradeTargets,setUpgradeTargets]=useState<Record<string,any>[]>([]);
  const [upgradeTargetId,setUpgradeTargetId]=useState('');
  const [upgradeBusy,setUpgradeBusy]=useState(false);
  const [upgradeMessage,setUpgradeMessage]=useState('');
  const [upgradeSourceSearch,setUpgradeSourceSearch]=useState('');
  const [upgradeTargetSearch,setUpgradeTargetSearch]=useState('');
  const [upgradeTargetType,setUpgradeTargetType]=useState<'all'|'weapon_skin'|'knife_skin'>('all');
  const [upgradeChanceFilter,setUpgradeChanceFilter]=useState<'all'|'high'|'medium'|'low'>('all');
  const [prefixSelection,setPrefixSelection]=useState<string[]|null>(null);
  const [prefixBusy,setPrefixBusy]=useState(false);
  const [prefixMessage,setPrefixMessage]=useState('');
  const [marketBusy, setMarketBusy] = useState(false);
  const [marketError, setMarketError] = useState('');
  const [marketSection]=useState<'market'|'inventory'|'auction'|'trades'>('market');
  const [promoCode,setPromoCode]=useState('');
  const [promoMessage,setPromoMessage]=useState('');
  const [auctionListings,setAuctionListings]=useState<Record<string,any>[]>([]);
  const [auctionItemId,setAuctionItemId]=useState('');
  const [auctionStart,setAuctionStart]=useState('10000');
  const [auctionHours,setAuctionHours]=useState('24');
  const [tradeOffers,setTradeOffers]=useState<Record<string,any>[]>([]);
  const [tradeOfferedItem,setTradeOfferedItem]=useState('');
  const [tradeRequestedItem,setTradeRequestedItem]=useState('');
  const [leaderboardType, setLeaderboardType] = useState<'gold'|'level'>('gold');
  const [leaderboard, setLeaderboard] = useState<Record<string,any>[]>(() => readCacheSync('leaderboard', []));
  const [publicProfile, setPublicProfile] = useState<Record<string,any>|null>(null);
  const [publicProfileLoading, setPublicProfileLoading] = useState(false);
  const [communityError, setCommunityError] = useState('');
  const [chatMessages, setChatMessages] = useState<Record<string,any>[]>([]);
  const [chatText, setChatText] = useState('');
  const [chatMuted, setChatMuted] = useState<string|null>(null);
  const [chatBusy, setChatBusy] = useState(false);
  const [isOwner, setIsOwner] = useState(false);
  const [adminOverview, setAdminOverview] = useState<Record<string,any>|null>(null);
  const [adminPlayers, setAdminPlayers] = useState<Record<string,any>[]>([]);
  const [adminQuery, setAdminQuery] = useState('');
  const [adminSelected, setAdminSelected] = useState<Record<string,any>|null>(null);
  const [adminEdit, setAdminEdit] = useState<Record<string,any>>({});
  const [adminLocked, setAdminLocked] = useState(false);
  const [adminBusy, setAdminBusy] = useState(false);
  const [adminError, setAdminError] = useState('');
  const [adminMessage, setAdminMessage] = useState('');
  const [adminPromos,setAdminPromos]=useState<Record<string,any>[]>([]);
  const [adminMarketItems,setAdminMarketItems]=useState<Record<string,any>[]>([]);
  const [caseConfigList,setCaseConfigList]=useState<Record<string,any>[]>([]);
  const [caseConfigDraft,setCaseConfigDraft]=useState<Record<string,any>|null>(null);
  const [promoDraft,setPromoDraft]=useState({id:0,code:'',reward_gold:'1000',max_uses:'0',expires_at:'',enabled:true});
  const [activityItems, setActivityItems] = useState<Record<string,any>[]>([]);
  const [activityCategory, setActivityCategory] = useState('all');
  const [activityBusy, setActivityBusy] = useState(false);
  const [activityError, setActivityError] = useState('');
  const [deleteBusy, setDeleteBusy] = useState(false);

  const loadAccount = useCallback(async () => {
    setError('');
    let initData = getTelegramInitData();
    if (!Capacitor.isNativePlatform() && !initData) {
      const params = new URLSearchParams(window.location.search);
      const ticket = params.get('auth_ticket');
      if (ticket) {
        try {
          await redeemNativeTelegramTicket(ticket);
          params.delete('auth_ticket');
          const query = params.toString();
          window.history.replaceState({}, '', window.location.pathname + (query ? '?' + query : '') + window.location.hash);
          initData = getTelegramInitData();
        } catch (err) {
          setLoadState('error');
          setError(err instanceof Error ? err.message : 'Не удалось завершить вход через Telegram.');
          return;
        }
      }
    }
    if (!initData && Capacitor.isNativePlatform()) {
      try { await startNativeTelegramLogin(); return; }
      catch (err) { setLoadState('error'); setError(err instanceof Error ? err.message : 'Не удалось открыть Telegram для входа.'); return; }
    }
    if (!initData) {
      setLoadState('error');
      setError('Для входа на сайт авторизуйся через Telegram.');
      return;
    }
    try {
      const status = await postApi<{ locked: boolean }>('/api/app-status', initData);
      if (status.locked) { setLoadState('locked'); return; }
      const login = await postApi<LoginResponse>('/api/login', initData);
      if (login.account_deleted) throw new Error('Этот аккаунт удалён. Для восстановления обратись к владельцу проекта.');
      if (login.banned) throw new Error(login.ban_reason || 'Доступ к аккаунту ограничен администрацией.');
      setLoadState('ready');
      void postApi<{owner:boolean}>('/api/admin/check',initData).then(access=>setIsOwner(!!access.owner)).catch(()=>setIsOwner(false));
      void postApi<ProfileResponse>('/api/profile/stats', initData).then(profileData => {
        setProfile(profileData);
      }).catch(err => {
        if (!readCacheSync('profile', null)) setError(err instanceof Error ? err.message : 'Не удалось загрузить профиль.');
      });
      void postApi<{ transactions: Transaction[] }>('/api/transactions', initData)
        .then(historyData => setTransactions(historyData.transactions || []))
        .catch(() => { /* History must not block profile and balance loading. */ });
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Не удалось загрузить аккаунт.';
      if (message.includes('APP_LOCKED')) setLoadState('locked');
      else { setError(message); setLoadState('error'); }
    }
  }, []);

  const refreshProfile = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData || profileSyncInFlight.current)return;
    profileSyncInFlight.current=true;
    try {
      const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);
      setProfile(fresh);
      try{
        const balance=await postApi<{balance:string}>('/api/balance',initData);
        setProfile(current=>current?({...current,player:{...current.player,gold:balance.balance}}):current);
      }catch{ /* The full profile endpoint already contains the authoritative balance. */ }
    } catch { /* retain cached snapshot */ }
    finally { profileSyncInFlight.current=false; }
  }, []);

  useEffect(() => {
    const syncVisibility = () => setAppActive(document.visibilityState === 'visible');
    const pauseOnHide = () => setAppActive(false);
    document.addEventListener('visibilitychange', syncVisibility);
    window.addEventListener('pageshow', syncVisibility);
    window.addEventListener('pagehide', pauseOnHide);
    return () => { document.removeEventListener('visibilitychange', syncVisibility); window.removeEventListener('pageshow', syncVisibility); window.removeEventListener('pagehide', pauseOnHide); };
  }, []);
  useEffect(() => {
    let cancelled=false;
    void Promise.all([readCache<ProfileResponse|null>('profile',null),readCache<Transaction[]>('transactions',[]),readCache<Record<string,any>[]>('market',[]),readCache<Record<string,any>[]>('inventory',[]),readCache<Record<string,any>[]>('leaderboard',[])]).then(([cachedProfile,cachedTransactions,cachedMarket,cachedInventory,cachedLeaders])=>{
      if(cancelled)return;
      if(cachedProfile)setProfile(current=>current||cachedProfile);
      if(cachedTransactions.length)setTransactions(current=>current.length?current:cachedTransactions);
      if(cachedMarket.length)setMarketItems(current=>current.length?current:cachedMarket);
      if(cachedInventory.length)setInventoryItems(current=>current.length?current:cachedInventory);
      if(cachedLeaders.length)setLeaderboard(current=>current.length?current:cachedLeaders);
    });
    return ()=>{cancelled=true;};
  }, []);
  useEffect(() => { if(profile) writeCache('profile', profile); }, [profile]);
  useEffect(() => { writeCache('transactions', transactions); }, [transactions]);
  useEffect(() => { if(marketItems.length) writeCache('market', marketItems); }, [marketItems]);
  useEffect(() => { if(inventoryItems.length) writeCache('inventory', inventoryItems); }, [inventoryItems]);
  useEffect(() => { if(leaderboard.length) writeCache('leaderboard', leaderboard); }, [leaderboard]);
  useEffect(() => {
    if(loadState !== 'ready' || !appActive) return;
    void refreshProfile();
    const timer=window.setInterval(()=>void refreshProfile(), 10000);
    return ()=>window.clearInterval(timer);
  }, [loadState, appActive, refreshProfile]);

  const radioRequestRef=useRef(0);
  const loadRadioStations = useCallback(async (customQuery='') => {
    const requestId=++radioRequestRef.current;
    const query=customQuery.trim().toLowerCase();
    const config=RADIO_GENRES.find(x=>x.id===radioGenre)||RADIO_GENRES[0];
    const cacheKey='tokyonix-radio-stations-v4:'+radioGenre+':'+(query||'default');
    let cached:Record<string,any>[]=[];
    try {
      const raw=localStorage.getItem(cacheKey);
      if(raw){const parsed=JSON.parse(raw);if(parsed&&Array.isArray(parsed.stations))cached=parsed.stations;}
    } catch {}
    if(requestId!==radioRequestRef.current)return;
    if(cached.length){setRadioStations(cached);setRadioError('');}
    else {setRadioStations([]);}
    setRadioLoading(true);setRadioError('');setRadioShowAll(false);
    const servers=['https://de1.api.radio-browser.info/json','https://nl1.api.radio-browser.info/json','https://all.api.radio-browser.info/json'];
    const rows:Record<string,any>[]=[];
    let sourceErrors=0,sourceSuccesses=0;
    const fetchList=async(base:string,path:string,params:URLSearchParams)=>{
      const response=await fetch(base+path+(params.toString()?'?'+params.toString():''),{
        headers:{Accept:'application/json'},signal:AbortSignal.timeout(7500),cache:'no-store'
      });
      if(!response.ok)throw new Error('HTTP '+response.status);
      const data=await response.json();return Array.isArray(data)?data:[];
    };
    const names=query?[query]:[...config.names];
    const tags=query?[query]:(radioGenre==='phonk'?['phonk','drift phonk','house phonk','drift-phonk','house-phonk','phonk house']:[]);
    const normalizeWords=(value:string)=>String(value||'').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/&/g,' and ').replace(/[^a-z0-9]+/g,' ').trim().split(/\s+/).filter(Boolean);
    const phraseMatch=(source:string,phrase:string)=>{const hay=normalizeWords(source).join(' '),needle=normalizeWords(phrase).join(' ');return !!needle&&(' '+hay+' ').includes(' '+needle+' ');};
    const searchable=(station:Record<string,any>)=>String(station.name||'')+' '+String(station.tags||'');
    const isBroken=(station:Record<string,any>)=>station.lastcheckok===0||station.lastcheckok===false||station.lastcheckok==='0';
    const genreScore=(station:Record<string,any>)=>{
      const name=String(station.name||''),all=searchable(station);
      if((config.exclude||[]).some((term:string)=>phraseMatch(name,term)))return 0;
      if(config.allowed?.length)return config.allowed.some((term:string)=>phraseMatch(name,term))?150:0;
      const direct=(config.match||[]).reduce((best:number,term:string)=>phraseMatch(all,term)?Math.max(best,100):best,0);
      const related=(config.related||[]).reduce((best:number,term:string)=>phraseMatch(all,term)?Math.max(best,45):best,0);
      return Math.max(direct,related);
    };
    try {
      for(const base of servers){
        const jobs=[
          ...names.map(name=>fetchList(base,'/stations/search',new URLSearchParams({name,limit:'100',order:'clickcount',reverse:'true',hidebroken:'true'}))),
          ...tags.flatMap(tag=>[
            fetchList(base,'/stations/search',new URLSearchParams({tag,limit:'100',order:'clickcount',reverse:'true',hidebroken:'true'})),
            fetchList(base,'/stations/bytagexact/'+encodeURIComponent(tag),new URLSearchParams({limit:'100',order:'clickcount',reverse:'true',hidebroken:'true'}))
          ])
        ];
        const settled=await Promise.allSettled(jobs);
        for(const result of settled){if(result.status==='fulfilled'){rows.push(...result.value);sourceSuccesses++;}else sourceErrors++;}
        const interim=[...new Map(rows.filter(st=>st?.stationuuid).map(st=>[String(st.stationuuid),st])).values()];
        const relevant=interim.filter(st=>{
          const stream=String(st.url_resolved||st.url||'');
          return /^https:\/\//i.test(stream)&&!isBroken(st)&&
            (query?normalizeWords(query).every(word=>normalizeWords(searchable(st)).includes(word)):genreScore(st)>0);
        });
        if(relevant.length>=8)break;
      }
      if(requestId!==radioRequestRef.current)return;
      const unique=[...new Map(rows.filter(st=>st?.stationuuid).map(st=>[String(st.stationuuid),st])).values()];
      const playable:Record<string,any>[]=unique.map(st=>({...st,url_resolved:st.url_resolved||st.url||''})).filter(st=>{
        const stream=String(st.url_resolved||'');
        if(!/^https:\/\//i.test(stream)||isBroken(st))return false;
        if(query)return normalizeWords(query).every(word=>normalizeWords(searchable(st)).includes(word));
        return genreScore(st)>0;
      }).sort((a,b)=>query?Number((b as Record<string,any>).clickcount||0)-Number((a as Record<string,any>).clickcount||0):genreScore(b)-genreScore(a)||Number((b as Record<string,any>).clickcount||0)-Number((a as Record<string,any>).clickcount||0)).slice(0,40);
      if(playable.length){
        setRadioStations(playable);setRadioError('');
        try{localStorage.setItem(cacheKey,JSON.stringify({savedAt:Date.now(),stations:playable}));}catch{}
      }else if(cached.length){
        setRadioStations(cached);setRadioError('Новые станции не найдены. Показан последний сохранённый список.');
      }else{
        setRadioStations([]);setRadioError(sourceErrors>0&&sourceSuccesses===0?'Каталог временно недоступен. Проверь соединение и попробуй ещё раз.':query?'Совпадений пока нет. Попробуй другое название.':'Подходящие HTTPS-станции пока не найдены. Попробуй обновить список позже.');
      }
    }catch{
      if(requestId!==radioRequestRef.current)return;
      if(cached.length){setRadioStations(cached);setRadioError('Нет соединения с каталогом. Показан сохранённый список станций.');}
      else{setRadioStations([]);setRadioError('Каталог радиостанций временно недоступен. Попробуй позже.');}
    }finally{if(requestId===radioRequestRef.current)setRadioLoading(false);}
  },[radioGenre]);

  useEffect(()=>{if(screen==='Настройки' && settingsTab==='audio' && loadState==='ready')void loadRadioStations();},[screen,settingsTab,loadState,radioGenre,loadRadioStations]);
  const refreshActivity = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData)return;
    setActivityBusy(true); setActivityError('');
    try { const data=await postApi<{items:Record<string,any>[]}>('/api/activity',initData,{category:activityCategory}); setActivityItems(data.items||[]); }
    catch(err) { setActivityError(err instanceof Error?err.message:'Не удалось загрузить историю активности.'); }
    finally { setActivityBusy(false); }
  },[activityCategory]);
  useEffect(()=>{if(screen==='Настройки' && settingsTab==='account' && loadState==='ready')void refreshActivity();},[screen,settingsTab,loadState,refreshActivity]);
  const deleteAccount = async () => {
    if(deleteBusy || isOwner)return;
    const confirmed=window.confirm('Удалить аккаунт TOKYONIX PROJECT? Профиль будет деактивирован, а для восстановления понадобится обратиться к владельцу проекта. Это действие нельзя отменить самостоятельно.');
    if(!confirmed)return;
    const initData=getTelegramInitData(); if(!initData)return;
    setDeleteBusy(true);
    try { await postApi<{success:boolean}>('/api/account/delete',initData); setLoadState('error'); setError('Аккаунт удалён. Для восстановления обратись к владельцу TOKYONIX PROJECT.'); }
    catch(err) { setActivityError(err instanceof Error?err.message:'Не удалось удалить аккаунт.'); }
    finally { setDeleteBusy(false); }
  };
  useEffect(()=>{if(audioRef.current)audioRef.current.volume=radioVolume/100;try{localStorage.setItem('tokyonix-radio-volume',String(radioVolume));}catch{}},[radioVolume]);
  const updateRadioTrack = async (stationUuid:string, activeCheck?:()=>boolean) => {
    try{
      const data=await postApi<Record<string,any>>('/api/radio/track',getTelegramInitData(),{stationuuid:stationUuid});
      if(activeCheck&&!activeCheck())return;
      if(data.status==='ok')setRadioTrack('♫ '+(data.artist?data.artist+' — ':'')+data.title+(data.genre?' · '+data.genre:''));
      else setRadioTrack('Информация о текущем треке недоступна.');
    }catch{if(!activeCheck||activeCheck())setRadioTrack('Не удалось обновить информацию о треке.');}
  };
  useEffect(()=>{
    const stationUuid=String(radioSelected?.stationuuid||'');
    if(!radioPlaying||!stationUuid)return;
    let active=true;
    const timer=window.setInterval(()=>{void updateRadioTrack(stationUuid,()=>active&&audioRef.current?.paused===false);},20000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[radioPlaying,radioSelected?.stationuuid]);
  const selectRadioStation = async (station:Record<string,any>) => {
    const audio=audioRef.current;if(!audio)return;
    const url=String(station.url_resolved||'');
    if(!url.startsWith('https://')){setRadioStatus('Станция не поддерживает защищённый поток.');return;}
    setRadioSelected(station);setRadioTrack('Проверяем текущий трек…');setRadioStatus('Подключаем эфир…');
    try{localStorage.setItem('tokyonix-radio-station',JSON.stringify({id:station.stationuuid,name:station.name,url,genre:radioGenre}));}catch{}
    audio.pause();audio.src=url;audio.load();audio.volume=radioVolume/100;
    try{await audio.play();setRadioPlaying(true);setRadioStatus('ЭФИР · ВОСПРОИЗВОДИТСЯ');}
    catch{setRadioPlaying(false);setRadioStatus('Нажми ▶, чтобы начать воспроизведение.');}
    await updateRadioTrack(String(station.stationuuid));
  };
  const toggleRadioPlayback = async () => {
    const audio=audioRef.current;if(!audio || !radioSelected){setRadioStatus('Сначала выбери станцию.');return;}
    if(audio.paused){try{await audio.play();setRadioPlaying(true);setRadioStatus('ЭФИР · ВОСПРОИЗВОДИТСЯ');}catch{setRadioStatus('Не удалось запустить поток. Попробуй другую станцию.');}}
    else{audio.pause();setRadioPlaying(false);setRadioStatus('Пауза');}
  };
  const stopRadio = () => {const audio=audioRef.current;if(audio){audio.pause();audio.currentTime=0;}setRadioPlaying(false);setRadioStatus('Остановлено');};

  const sortCaseContents=(items:Record<string,any>[])=>items
    .map((item,index):Record<string,any>=>({...item,__originalOrder:index}))
    .sort((a:Record<string,any>,b:Record<string,any>)=>(Number(b.price_gold)||0)-(Number(a.price_gold)||0)||a.__originalOrder-b.__originalOrder)
    .map(({__originalOrder,...item}:Record<string,any>)=>item);
  const refreshCases=useCallback(async()=>{
    const initData=getTelegramInitData();if(!initData)return;
    setCaseError('');
    try{
      const data=await postApi<{ cases: Record<string, any>[]; recent: Record<string, any>[] }>('/api/cases',initData,{engine:'next'});
      const cases=(data.cases||[]).filter((item:any)=>!String(item.id||'').startsWith('kd_'));
      setCaseList(cases);
      const selected=selectedCaseRef.current?cases.find((item:any)=>item.id===selectedCaseRef.current):null;
      if(!selected){selectedCaseRef.current='';setSelectedCase('');setCaseContents([]);}
      else setCaseContents(sortCaseContents(selected.contents||[]));
    }catch(err){setCaseError(err instanceof Error?err.message:'Не удалось загрузить кейсы.');}
  },[]);
  useEffect(()=>{if(screen==='Кейсы'&&loadState==='ready'&&appActive)void refreshCases();},[screen,loadState,appActive,refreshCases]);
  useEffect(()=>{if(!selectedCase)return;const previous=document.body.style.overflow;document.body.style.overflow='hidden';return()=>{document.body.style.overflow=previous;};},[selectedCase]);
  const liveDropsFetchInFlight=useRef(false);
  const refreshLiveDrops=useCallback(async()=>{
    const initData=getTelegramInitData();
    if(!initData||liveDropsFetchInFlight.current)return;
    liveDropsFetchInFlight.current=true;
    try{
      const data=await postApi<{drops:Record<string,any>[]}>( '/api/live-drops',initData);
      setLiveDrops(Array.isArray(data.drops)?data.drops.slice(0,12):[]);
    }catch{ /* Keep the last confirmed feed visible during temporary network issues. */ }
    finally{liveDropsFetchInFlight.current=false;}
  },[]);
  const openLiveDropCase=useCallback(async(caseId:string)=>{
    if(!caseId)return;
    let target=caseList.find((item:any)=>String(item.id)===caseId);
    if(!target){
      const initData=getTelegramInitData();
      if(!initData)return;
      try{
        const data=await postApi<{cases:Record<string,any>[];recent:Record<string,any>[]} >('/api/cases',initData,{engine:'next'});
        const cases=(data.cases||[]).filter((item:any)=>!String(item.id||'').startsWith('kd_'));
        setCaseList(cases);
        target=cases.find((item:any)=>String(item.id)===caseId);
      }catch{return;}
    }
    if(!target)return;
    selectedCaseRef.current=String(target.id);setSelectedCase(String(target.id));
    setCaseContents(sortCaseContents(target.contents||[]));setCaseResult(null);setCaseReveal(false);setCaseReelItems([]);
    setScreen('Кейсы');
  },[caseList]);
  useEffect(()=>{
    if(loadState!=='ready'||!appActive)return;
    void refreshLiveDrops();
    const timer=window.setInterval(()=>void refreshLiveDrops(),2500);
    return()=>window.clearInterval(timer);
  },[loadState,appActive,refreshLiveDrops]);

  const sellCaseReward=async()=>{
    const initData=getTelegramInitData(),reward=caseResult,item=reward?.item;
    if(!initData||!item?.id||!reward?.request_id||reward.duplicate||caseSellBusy)return;
    setCaseSellBusy(true);setCaseError('');
    try{
      const sold=await postApi<Record<string,any>>('/api/cases/sell',initData,{item_id:item.id,request_id:reward.request_id});
      const balance=String(sold.balance||'').replace(/^G/,'');
      setProfile(current=>current?.player?({...current,player:{...current.player,gold:balance}}):current);
      setCaseResult(null);setCaseReveal(false);setCaseError('');
      void refreshCollection();
    }catch(err){
      setCaseResult(reward);setCaseReveal(true);
      setCaseError(err instanceof Error?err.message:'Не удалось продать предмет.');
    }finally{setCaseSellBusy(false);}
  };
  const openCase=async()=>{
    const initData=getTelegramInitData();if(!initData||caseBusy||!caseContents.length)return;
    const quantity=Math.max(1,Math.min(10,Number(caseQuantity)||1));
    const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const skipAnimation=caseFastOpen||reduceMotion;
    const totalPrice=caseUnitPrice*quantity;
    if(playerGold<totalPrice){setCaseError('Недостаточно GOLD для выбранного количества открытий.');return;}
    setCaseBusy(true);setCaseProgress(0);setCaseRolling(!skipAnimation);setCaseError('');setCaseReveal(false);setCaseBatchResults([]);setCaseResult(null);
    let reelAnimation:Animation|null=null;
    try{
      const preview=[...caseContents];
      for(let index=preview.length-1;index>0;index--){const swap=Math.floor(Math.random()*(index+1));[preview[index],preview[swap]]=[preview[swap],preview[index]];}
      setCaseReelItems([...preview,...preview,...preview]);
      setCaseResult({pending:true});
      await new Promise<void>(resolve=>requestAnimationFrame(()=>resolve()));
      const liveTrack=caseReelTrackRef.current;
      if(!skipAnimation&&liveTrack){
        const loopStart=liveTrack.children[0] as HTMLElement|undefined;
        const nextLoop=liveTrack.children[preview.length] as HTMLElement|undefined;
        const loopWidth=loopStart&&nextLoop?nextLoop.offsetLeft-loopStart.offsetLeft:0;
        if(loopWidth>0&&typeof liveTrack.animate==='function'){
          reelAnimation=liveTrack.animate([{transform:'translate3d(0,0,0)'},{transform:'translate3d('+(-loopWidth)+'px,0,0)'}],{duration:2600,easing:'linear',iterations:Infinity});
        }
      }
      const results:Record<string,any>[]=[];
      let failure:unknown=null;
      for(let index=0;index<quantity;index++){
        const requestId='case-'+Date.now().toString(36)+'-'+index+'-'+Math.random().toString(36).slice(2,10);
        try{
          let result:Record<string,any>;
          try{
            result=await postApi<Record<string,any>>('/api/cases/open',initData,{engine:'next',case_id:selectedCase,requestId});
          }catch(firstError){
            // Reuse the same idempotency key so a lost response cannot cause a second charge.
            result=await postApi<Record<string,any>>('/api/cases/open',initData,{engine:'next',case_id:selectedCase,requestId});
          }
          results.push({...result,request_id:requestId});
          setCaseProgress(results.length);
        }catch(error){failure=error;break;}
      }
      if(!results.length)throw failure||new Error('Не удалось открыть кейс.');
      const last=results[results.length-1];
      setCaseBatchResults(results);setCaseResult(last);
      if(reelAnimation){reelAnimation.cancel();reelAnimation=null;}
      if(!skipAnimation){
        const pool=caseContents.filter(item=>Number(item.id)!==Number(last.item?.id));
        for(let index=pool.length-1;index>0;index--){const swap=Math.floor(Math.random()*(index+1));[pool[index],pool[swap]]=[pool[swap],pool[index]];}
        const stopIndex=45;
        const reel=[...Array.from({length:stopIndex},(_,index)=>pool.length?pool[index%pool.length]:last.item),last.item];
        setCaseReelItems(reel);
        await new Promise<void>(resolve=>requestAnimationFrame(()=>resolve()));
        await new Promise<void>(resolve=>requestAnimationFrame(()=>resolve()));
        const track=caseReelTrackRef.current;
        if(track&&track.children.length>stopIndex){
          const winningCard=track.children[stopIndex] as HTMLElement;
          const reelWindow=track.parentElement;
          if(winningCard&&reelWindow&&typeof track.animate==='function'){
            const cardRect=winningCard.getBoundingClientRect();
            const windowRect=reelWindow.getBoundingClientRect();
            const targetX=windowRect.left+windowRect.width/2-(cardRect.left+cardRect.width/2);
            const duration=5200;
            const animation=track.animate([{transform:'translate3d(0,0,0)'},{transform:'translate3d('+targetX+'px,0,0)'}],{duration,easing:'cubic-bezier(.08,.72,.12,1)',fill:'forwards'});
            await animation.finished.catch(()=>undefined);
          }
        }
      }
      setCaseRolling(false);setCaseReveal(true);
      const balance=String(last.balance||'').replace(/^G/,'');
      setProfile(current=>current?.player?({...current,player:{...current.player,gold:balance}}):current);
      void refreshLiveDrops();void refreshCases();void refreshCollection();
      if(failure)setCaseError('Открыто '+results.length+' из '+quantity+'. Остальные открытия остановлены: '+(failure instanceof Error?failure.message:'ошибка сервера'));
      else if(quantity>1)void refreshLiveDrops();
    }catch(err){
      reelAnimation?.cancel();
      setCaseError(err instanceof Error?err.message:'Не удалось открыть кейс.');
      setCaseRolling(false);setCaseResult(null);setCaseReelItems([]);
    }finally{reelAnimation?.cancel();setCaseBusy(false);setCaseRolling(false);setCaseProgress(0);}
  };
  const renderCaseItem=(item:Record<string,any>)=>(
    <article className={'case-item rarity-'+String(item.rarity||'').toLowerCase()} key={item.id}>
      {item.image_url?<img src={item.image_url} alt="" loading="lazy" decoding="async"/>:<div className="case-item-placeholder">✦</div>}
      <span className="case-item-price">{formatGold(item.price_gold)} <GoldIcon/></span>
      <b>{item.name}</b>
      <small className="case-item-rarity">{item.rarity}</small>
      <small className="case-item-chance">{Number(item.drop_chance||0).toFixed(5)}% шанс</small>
    </article>
  );
  const refreshMarket = useCallback(async () => {
    const initData = getTelegramInitData();
    if (!initData) return;
    setMarketBusy(true); setMarketError('');
    try {
      const [market, inventory] = await Promise.all([
        postApi<{items:Record<string,any>[],enabled?:boolean}>('/api/market', initData),
        postApi<{items:Record<string,any>[]}>('/api/inventory', initData)
      ]);
      setMarketItems(market.items || []);
      if(typeof market.enabled==='boolean')setMarketEnabled(market.enabled);
      setInventoryItems(inventory.items || []);
    } catch (err) { setMarketError(err instanceof Error ? err.message : 'Не удалось загрузить рынок.'); }
    finally { setMarketBusy(false); }
  }, []);
  const refreshCollection = useCallback(async () => {
    const initData=getTelegramInitData();if(!initData)return;
    try{const data=await postApi<{items:Record<string,any>[],active?:Record<string,any>}>('/api/inventory',initData);setInventoryItems(data.items||[]);}
    catch(err){setMarketError(err instanceof Error?err.message:'Не удалось загрузить коллекцию.');}
  },[]);
  const refreshEconomy = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData)return;
    try {
      const [auctions,trades]=await Promise.all([
        postApi<{auctions:Record<string,any>[]}>('/api/auction',initData),
        postApi<{offers:Record<string,any>[]}>('/api/trades',initData)
      ]);
      setAuctionListings(auctions.auctions||[]);
      setTradeOffers(trades.offers||[]);
    } catch(err) { setMarketError(err instanceof Error?err.message:'Не удалось загрузить экономику.'); }
  }, []);
  const redeemPromo = async () => {
    const initData=getTelegramInitData(); if(!initData)return;
    setPromoMessage('');
    try {
      const result=await postApi<Record<string,any>>('/api/promo/redeem',initData,{code:promoCode});
      setPromoMessage(result.message+' · +'+formatGold(result.amount)+' GOLD');
      setPromoCode('');
      const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);setProfile(fresh);
    } catch(err) { setPromoMessage(err instanceof Error?err.message:'Не удалось активировать промокод.'); }
  };
  const auctionAction = async (action:string,extra:Record<string,unknown>={}) => {
    const initData=getTelegramInitData();if(!initData)return;
    setMarketBusy(true);setMarketError('');
    try {
      const result=await postApi<Record<string,any>>('/api/auction',initData,{action,...extra});
      setAuctionListings(result.auctions||[]);
      if(result.balance!==undefined){const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);setProfile(fresh);}
      if(action==='create'||action==='cancel')await refreshMarket();
      setMarketError('');
    } catch(err){setMarketError(err instanceof Error?err.message:'Операция аукциона не выполнена.');}
    finally{setMarketBusy(false);}
  };
  const tradeAction = async (action:string,extra:Record<string,unknown>={}) => {
    const initData=getTelegramInitData();if(!initData)return;
    setMarketBusy(true);setMarketError('');
    try {
      const result=await postApi<{offers:Record<string,any>[]}>('/api/trades',initData,{action,...extra});
      setTradeOffers(result.offers||[]);
      if(action==='accept')await refreshMarket();
      setMarketError('');
    } catch(err){setMarketError(err instanceof Error?err.message:'Операция обмена не выполнена.');}
    finally{setMarketBusy(false);}
  };
  const loadAdminPromos = async () => {
    const initData=getTelegramInitData();if(!initData)return;
    try{const data=await postApi<{promos:Record<string,any>[]}>('/api/admin/promos',initData);setAdminPromos(data.promos||[]);}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось загрузить промокоды.');}
  };
  const saveAdminPromo = async () => {
    const initData=getTelegramInitData();if(!initData)return;
    setAdminBusy(true);setAdminError('');setAdminMessage('');
    try{
      const data=await postApi<{promos:Record<string,any>[]}>('/api/admin/promos',initData,{action:'save',...promoDraft,reward_gold:Number(promoDraft.reward_gold),max_uses:Number(promoDraft.max_uses)});
      setAdminPromos(data.promos||[]);setPromoDraft({id:0,code:'',reward_gold:'1000',max_uses:'0',expires_at:'',enabled:true});setAdminMessage('Промокод сохранён.');
    }catch(err){setAdminError(err instanceof Error?err.message:'Не удалось сохранить промокод.');}
    finally{setAdminBusy(false);}
  };
  const deleteAdminPromo = async (id:number) => {
    const initData=getTelegramInitData();if(!initData||!isOwner)return;
    if(!window.confirm('Удалить этот промокод? Его больше нельзя будет активировать.'))return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{promos:Record<string,any>[]}>( '/api/admin/promos',initData,{action:'delete',id});setAdminPromos(data.promos||[]);if(Number(promoDraft.id)===id)setPromoDraft({id:0,code:'',reward_gold:'1000',max_uses:'0',expires_at:'',enabled:true});setAdminMessage('Промокод удалён.');}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось удалить промокод.');}
    finally{setAdminBusy(false);}
  };
  const toggleAdminPromo = async (id:number) => {
    const initData=getTelegramInitData();if(!initData)return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{promos:Record<string,any>[]}>('/api/admin/promos',initData,{action:'toggle',id});setAdminPromos(data.promos||[]);}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось изменить промокод.');}
    finally{setAdminBusy(false);}
  };
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return;
    let disposed = false;
    let listener: { remove: () => Promise<void> } | undefined;
    const pending = CapacitorApp.addListener('appUrlOpen', async ({ url }) => {
      try {
        const callback = new URL(url);
        if (callback.hostname !== 'auth' || callback.pathname !== '/callback') return;
        const ticket = callback.searchParams.get('ticket');
        if (!ticket) throw new Error('Telegram не вернул билет авторизации.');
        await redeemNativeTelegramTicket(ticket);
        await Browser.close().catch(() => undefined);
        if (!disposed) await loadAccount();
      } catch (err) {
        if (!disposed) {
          setLoadState('error');
          setError(err instanceof Error ? err.message : 'Не удалось завершить вход через Telegram.');
        }
      }
    });
    void pending.then(handle => {
      if (disposed) void handle.remove();
      else listener = handle;
    });
    return () => {
      disposed = true;
      if (listener) void listener.remove();
    };
  }, [loadAccount]);
  useEffect(() => { void loadAccount(); }, [loadAccount]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-theme', theme); } catch { /* storage may be unavailable in Telegram WebView */ } }, [theme]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-particles', particles ? '1' : '0'); } catch {} }, [particles]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-sounds', soundEnabled ? '1' : '0'); } catch {} }, [soundEnabled]);
  useEffect(() => { if (screen === 'Рынок' && loadState === 'ready' && appActive) { void refreshMarket(); void refreshEconomy(); } }, [screen, loadState, appActive, refreshMarket, refreshEconomy]);
  useEffect(() => { if ((screen === 'Апгрейд' || screen === 'Инвентарь') && loadState === 'ready' && appActive) void refreshCollection(); }, [screen, loadState, appActive, refreshCollection]);
  const refreshAdminMarket=useCallback(async()=>{
    const initData=getTelegramInitData();if(!initData||!isOwner)return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{items:Record<string,any>[],success?:boolean,market_enabled?:boolean}>('/api/admin/market',initData,{action:'list'});setAdminMarketItems(data.items||[]);setMarketEnabled(data.market_enabled!==false);}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось загрузить рынок.');}
    finally{setAdminBusy(false);}
  },[isOwner]);
  const toggleAdminMarket=async()=>{
    const initData=getTelegramInitData();if(!initData||!isOwner)return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{items:Record<string,any>[],market_enabled:boolean}>('/api/admin/market',initData,{action:'toggle_market'});setAdminMarketItems(data.items||[]);setMarketEnabled(!!data.market_enabled);setAdminMessage(data.market_enabled?'Рынок включён.':'Рынок выключен.');}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось изменить доступность рынка.');}
    finally{setAdminBusy(false);}
  };
  const toggleAdminMarketItem=async(id:number)=>{
    const initData=getTelegramInitData();if(!initData||!isOwner)return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{items:Record<string,any>[],success?:boolean}>('/api/admin/market',initData,{action:'toggle',id});setAdminMarketItems(data.items||[]);setAdminMessage('Доступность товара обновлена.');}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось изменить доступность товара.');}
    finally{setAdminBusy(false);}
  };
  useEffect(()=>{if(screen==='Админка'&&adminSection==='market'&&loadState==='ready'&&isOwner)void refreshAdminMarket();},[screen,adminSection,loadState,isOwner,refreshAdminMarket]);
  const refreshCaseConfig=useCallback(async()=>{
    const initData=getTelegramInitData();if(!initData||!isOwner)return;
    try{
      const data=await postApi<{cases:Record<string,any>[]}>('/api/admin/cases',initData,{action:'list'});
      const cases=data.cases||[];setCaseConfigList(cases);
      setCaseConfigDraft(current=>current&&cases.some(item=>item.id===current.case_id)?current:null);
    }catch(err){setAdminError(err instanceof Error?err.message:'Не удалось загрузить настройки кейсов.');}
  },[isOwner]);
  useEffect(()=>{if(screen==='Админка'&&adminSection==='cases'&&loadState==='ready'&&isOwner)void refreshCaseConfig();},[screen,adminSection,loadState,isOwner,refreshCaseConfig]);
  const selectCaseConfig=(caseId:string)=>{
    const item=caseConfigList.find(x=>x.id===caseId);if(!item)return;
    setCaseConfigDraft({case_id:item.id,price_gold:String(item.price||0),knife_weight:String((Number(item.knife_weight||0)/100).toFixed(2)),enabled:!!item.enabled,odds:Object.fromEntries(['Rare','Epic','Legendary','Arcane','Nameless'].map(k=>[k,String((Number(item.odds?.[k]||0)/100).toFixed(2))]))});
  };
  const saveCaseConfigFor=async(next:any)=>{
    const initData=getTelegramInitData();if(!initData||!isOwner)return;
    setAdminBusy(true);setAdminError('');setAdminMessage('');
    try{
      const payload={action:'save',case_id:next.id,price_gold:Number(next.price||0),knife_weight:Number(next.knife_weight||0),enabled:!!next.enabled,odds:next.odds||{}};
      const data=await postApi<{cases:Record<string,any>[]}>( '/api/admin/cases',initData,payload);
      setCaseConfigList(data.cases||[]);setAdminMessage('Доступность кейса обновлена.');void refreshCases();
    }catch(err){setAdminError(err instanceof Error?err.message:'Не удалось изменить кейс.');}
    finally{setAdminBusy(false);}
  };
  const saveCaseConfig=async()=>{
    const initData=getTelegramInitData();if(!initData||!isOwner||!caseConfigDraft)return;
    setAdminBusy(true);setAdminError('');setAdminMessage('');
    try{
      const payload={action:'save',case_id:caseConfigDraft.case_id,price_gold:Number(caseConfigDraft.price_gold||0),knife_weight:Math.round(Number(caseConfigDraft.knife_weight||0)*100),enabled:!!caseConfigDraft.enabled,odds:Object.fromEntries(['Rare','Epic','Legendary','Arcane','Nameless'].map(k=>[k,Math.round(Number(caseConfigDraft.odds?.[k]||0)*100)]))};
      const data=await postApi<{cases:Record<string,any>[]}>('/api/admin/cases',initData,payload);
      setCaseConfigList(data.cases||[]);setAdminMessage('Настройки кейса сохранены.');void refreshCases();
      const saved=(data.cases||[]).find(x=>x.id===caseConfigDraft.case_id);if(saved)setCaseConfigDraft({case_id:saved.id,price_gold:String(saved.price||0),knife_weight:String((Number(saved.knife_weight||0)/100).toFixed(2)),enabled:!!saved.enabled,odds:Object.fromEntries(['Rare','Epic','Legendary','Arcane','Nameless'].map(k=>[k,String((Number(saved.odds?.[k]||0)/100).toFixed(2))]))});
    }catch(err){setAdminError(err instanceof Error?err.message:'Не удалось сохранить настройки кейса.');}
    finally{setAdminBusy(false);}
  };
  const refreshAdmin = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData || !isOwner)return;
    setAdminBusy(true);setAdminError('');
    try {
      const [overview,players,lock,market]=await Promise.all([
        postApi<Record<string,any>>('/api/admin/overview',initData),
        postApi<{players:Record<string,any>[]}>('/api/admin/players',initData),
        postApi<{enabled:boolean}>('/api/admin/app-lock',initData),
        postApi<{items:Record<string,any>[],market_enabled:boolean}>('/api/admin/market',initData,{action:'list'})
      ]);
      setAdminOverview(overview);setAdminPlayers(players.players||[]);setAdminLocked(lock.enabled);
      setAdminMarketItems(market.items||[]);setMarketEnabled(market.market_enabled!==false);
      await loadAdminPromos();
    } catch(err){setAdminError(err instanceof Error?err.message:'Не удалось загрузить админ-панель.');}
    finally{setAdminBusy(false);}
  },[isOwner]);
  useEffect(()=>{if(screen==='Админка' && loadState==='ready' && isOwner)void refreshAdmin();},[screen,loadState,isOwner,refreshAdmin]);
  const searchAdminPlayers = async () => {
    const initData=getTelegramInitData();if(!initData)return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{players:Record<string,any>[]}>('/api/admin/players',initData,{query:adminQuery});setAdminPlayers(data.players||[]);setAdminSelected(null);}
    catch(err){setAdminError(err instanceof Error?err.message:'Поиск игроков не выполнен.');}
    finally{setAdminBusy(false);}
  };
  const saveAdminPlayer = async () => {
    const initData=getTelegramInitData();if(!initData || !adminSelected)return;
    setAdminBusy(true);setAdminError('');setAdminMessage('');
    try{
      const data=await postApi<Record<string,any>>('/api/admin/player/update',initData,{
        target_id:adminSelected.id,gold:adminEdit.gold,xp:adminEdit.xp,level:adminEdit.level,
        vip:!!adminEdit.vip,banned:!!adminEdit.banned,ban_reason:adminEdit.ban_reason||'',
        ban_hours:Number(adminEdit.ban_hours||0),warning_count:Number(adminEdit.warning_count||0)
      });
      setAdminMessage('Данные игрока сохранены.');
      setAdminSelected({...adminSelected,...data.player,gold:data.player.gold,id:adminSelected.id});
      await refreshAdmin();
    }catch(err){setAdminError(err instanceof Error?err.message:'Не удалось сохранить игрока.');}
    finally{setAdminBusy(false);}
  };
  const toggleAppLock = async () => {
    const initData=getTelegramInitData();if(!initData)return;
    setAdminBusy(true);setAdminError('');
    try{const data=await postApi<{enabled:boolean}>('/api/admin/app-lock',initData,{save:true,enabled:!adminLocked});setAdminLocked(data.enabled);setAdminMessage(data.enabled?'Блокировка приложения включена.':'Блокировка приложения выключена.');}
    catch(err){setAdminError(err instanceof Error?err.message:'Не удалось изменить блокировку.');}
    finally{setAdminBusy(false);}
  };
  const refreshLeaderboard = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData)return;
    setCommunityError('');
    try {
      const data=await postApi<{players:Record<string,any>[]}>('/api/leaderboard',initData,{record_type:leaderboardType});
      setLeaderboard(data.players||[]);
    } catch(err) { setCommunityError(err instanceof Error ? err.message : 'Не удалось загрузить игроков.'); }
  },[leaderboardType]);
  useEffect(()=>{
    if(screen!=='Игроки' || loadState!=='ready' || !appActive)return;
    void refreshLeaderboard();
    const timer=window.setInterval(()=>void refreshLeaderboard(),45000);
    return ()=>window.clearInterval(timer);
  },[screen,loadState,appActive,refreshLeaderboard]);
  const openPublicProfile = async (id:number) => {
    const initData=getTelegramInitData(); if(!initData)return;
    setCommunityError(''); setPublicProfile(null); setPublicProfileLoading(true);
    try {
      const data=await postApi<Record<string,any>>('/api/player/profile',initData,{player_id:id});
      setPublicProfile(data);
      void refreshMarket();
    } catch(err) { setCommunityError(err instanceof Error ? err.message : 'Не удалось открыть профиль.'); }
    finally { setPublicProfileLoading(false); }
  };
  const refreshChat = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData)return;
    try {
      const data=await postApi<{messages:Record<string,any>[],muted_until:string|null}>('/api/chat',initData,{action:'list'});
      setChatMessages(data.messages||[]); setChatMuted(data.muted_until);
    } catch(err) { setCommunityError(err instanceof Error ? err.message : 'Не удалось загрузить чат.'); }
  },[]);
  useEffect(()=>{
    if(screen!=='Чат' || loadState!=='ready' || !appActive)return;
    void refreshChat();
    const timer=window.setInterval(()=>void refreshChat(),5000);
    return ()=>window.clearInterval(timer);
  },[screen,loadState,appActive,refreshChat]);
  const sendChatMessage = async () => {
    const initData=getTelegramInitData(), message=chatText.trim();
    if(!initData || !message || chatBusy)return;
    setChatBusy(true); setCommunityError('');
    try {
      const data=await postApi<{messages:Record<string,any>[],muted_until:string|null}>('/api/chat',initData,{action:'send',message});
      setChatMessages(data.messages||[]); setChatMuted(data.muted_until); setChatText('');
    } catch(err) { setCommunityError(err instanceof Error ? err.message : 'Не удалось отправить сообщение.'); }
    finally { setChatBusy(false); }
  };
  const buyMarketItem = async (itemId:number) => {
    const initData=getTelegramInitData(); if(!initData||marketBusy)return;
    setMarketBusy(true); setMarketError('');
    try {
      const result=await postApi<{balance:string}>('/api/market/buy',initData,{item_id:itemId});
      const bought=marketItems.find(item=>Number(item.id)===itemId);
      setMarketItems(current=>current.filter(item=>Number(item.id)!==itemId));
      if(bought)setInventoryItems(current=>[...current.filter(item=>Number(item.id)!==itemId),{...bought,owned:true}]);
      setProfile(current=>current?.player?({...current,player:{...current.player,gold:String(result.balance||current.player.gold).replace(/^G/, '')}}):current);
      setMarketBusy(false);
      void Promise.all([
        postApi<{items:Record<string,any>[],enabled?:boolean}>('/api/market',initData).then(data=>{setMarketItems(data.items||[]);if(typeof data.enabled==='boolean')setMarketEnabled(data.enabled);}),
        postApi<{items:Record<string,any>[]}>('/api/inventory',initData).then(data=>setInventoryItems(data.items||[])),
        postApi<ProfileResponse>('/api/profile/stats',initData).then(setProfile)
      ]).catch(()=>{});
    } catch(err) { setMarketError(err instanceof Error ? err.message : 'Покупка не выполнена.'); }
    finally { setMarketBusy(false); }
  };
  const openUpgrade = async (item:Record<string,any>) => {
    if(!['weapon_skin','knife_skin'].includes(String(item.type||'')))return;
    const initData=getTelegramInitData();if(!initData)return;
    setUpgradeSource(item);setUpgradeTargets([]);setUpgradeTargetId('');setUpgradeMessage('Загружаем цели апгрейда…');
    try{
      const data=await postApi<{targets:Record<string,any>[]}>('/api/upgrade',initData,{action:'options',source_id:Number(item.id)});
      setUpgradeTargets(data.targets||[]);setUpgradeTargetId(String(data.targets?.[0]?.id||''));
      setUpgradeMessage(data.targets?.length?'Выбери предмет, который хочешь получить.':'Нет доступных целей выше по редкости.');
    }catch(err){setUpgradeMessage(err instanceof Error?err.message:'Не удалось загрузить цели апгрейда.');}
  };
  const runUpgrade = async () => {
    const initData=getTelegramInitData();if(!initData||!upgradeSource||!upgradeTargetId||upgradeBusy)return;
    setUpgradeBusy(true);setUpgradeMessage('КОЛЕСО ЗАПУЩЕНО · УДАЧИ!');
    try{
      const attempt=postApi<Record<string,any>>('/api/upgrade',initData,{action:'attempt',source_id:Number(upgradeSource.id),target_id:Number(upgradeTargetId)});
      const [result]=await Promise.all([attempt,new Promise(resolve=>window.setTimeout(resolve,3600))]);
      setUpgradeMessage(result.success?'УСПЕХ! Получен '+(result.item?.name||'новый скин')+'.':'НЕУДАЧА. Исходный скин потерян.');
      await refreshCollection();
      const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);setProfile(fresh);
      setUpgradeSource(null);setUpgradeTargets([]);setUpgradeTargetId('');
    }catch(err){setUpgradeMessage(err instanceof Error?err.message:'Не удалось выполнить апгрейд.');}
    finally{setUpgradeBusy(false);}
  };
  useEffect(() => {
    if(loadState!=='ready' || !appActive)return;
    let cancelled=false;
    const refreshPresence=async()=>{
      try{
        const result=await postApi<{online:number}>('/api/presence',getTelegramInitData());
        if(!cancelled && Number.isFinite(Number(result.online)))setOnlinePlayers(Math.max(0,Number(result.online)));
      }catch{ /* Keep the last known online count during temporary network loss. */ }
    };
    void refreshPresence();
    const timer=window.setInterval(()=>void refreshPresence(),30000);
    return ()=>{cancelled=true;window.clearInterval(timer);};
  },[loadState,appActive]);
  useEffect(() => {
    const element = document.querySelector<HTMLElement>('.screen-content');
    if (!element || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const animation = element.animate(
      [
        { opacity: 0, transform: 'translateY(22px) scale(.992)', filter: 'blur(7px)' },
        { opacity: 1, transform: 'translateY(0) scale(1)', filter: 'blur(0px)' }
      ],
      { duration: 720, easing: 'cubic-bezier(.22,1,.36,1)' }
    );
    return () => animation.cancel();
  }, [screen, loadState]);

  const player = profile?.player;
  const playerGold = Number(String(player?.gold||0).replace(/^G/i,''))||0;
  const selectedCaseInfo = caseList.find(item=>item.id===selectedCase);
  const caseUnitPrice=Math.floor(Number(selectedCaseInfo?.price_gold||0)*(player?.vip?0.5:1));
  const filteredInventoryItems=useMemo(()=>inventoryItems.filter(item=>{
    const name=String(item.skin_name||item.name||'').toLocaleLowerCase('ru');
    const type=String(item.type||'other');
    return (!inventorySearch.trim()||name.includes(inventorySearch.trim().toLocaleLowerCase('ru')))&&(inventoryCategory==='all'||type===inventoryCategory);
  }),[inventoryItems,inventorySearch,inventoryCategory]);
  const inventoryCategories=useMemo(()=>[...new Set(inventoryItems.map(item=>String(item.type||'other')))].sort(),[inventoryItems]);
  const upgradeInventoryItems=inventoryItems.filter(item=>['weapon_skin','knife_skin'].includes(String(item.type||'')) && String(item.skin_name||item.name||'').toLowerCase().includes(upgradeSourceSearch.trim().toLowerCase()));
  const upgradeVisibleTargets=upgradeTargets.filter(target=>{
    const matchesSearch=String(target.name||'').toLowerCase().includes(upgradeTargetSearch.trim().toLowerCase());
    const matchesType=upgradeTargetType==='all'||String(target.type)===upgradeTargetType;
    const chance=Number(target.chance_percent)||0;
    const matchesChance=upgradeChanceFilter==='all'||(upgradeChanceFilter==='high'?chance>=50:upgradeChanceFilter==='medium'?chance>=20&&chance<50:chance<20);
    return matchesSearch&&matchesType&&matchesChance;
  });
  const closeSelectedCase=()=>{
    if(caseBusy||caseClosing)return;
    setCaseClosing(true);
    window.setTimeout(()=>{
      selectedCaseRef.current='';setSelectedCase('');setCaseContents([]);setCaseResult(null);setCaseReveal(false);setCaseReelItems([]);setCaseClosing(false);
    },320);
  };
  useEffect(()=>{setPrefixSelection(null);setPrefixMessage('');},[player?.id]);
  useEffect(()=>{
    if(screen!=='Профиль'||!profileJumpTarget||!player)return;
    const frame=requestAnimationFrame(()=>{
      document.getElementById(profileJumpTarget)?.scrollIntoView({behavior:'smooth',block:'center'});
      setProfileJumpTarget(null);
    });
    return ()=>cancelAnimationFrame(frame);
  },[screen,profileJumpTarget,player?.id]);
  const openProfileMenuDestination=(destination:'profile'|'balance'|'promo'|'settings'|'updates')=>{
    setProfileMenuOpen(false);
    if(destination==='settings'){setScreen('Настройки');return;}
    if(destination==='updates'){setScreen('Обновления');return;}
    if(destination==='profile'){setScreen('Профиль');return;}
    if(destination==='promo'){setPromoModalOpen(true);return;}
    setProfileJumpTarget('profile-balance');
    setScreen('Профиль');
  };
  const caseCategories = ['Стартовый','Премиум','Элитный','Тематические'];
  const visibleCaseContents = useMemo(()=>caseContents.filter(item=>!caseItemSearch.trim()||String(item.name||'').toLocaleLowerCase('ru').includes(caseItemSearch.trim().toLocaleLowerCase('ru'))).sort((a,b)=>caseItemSort==='chance'?Number(b.drop_chance||0)-Number(a.drop_chance||0):caseItemSort==='name'?String(a.name||'').localeCompare(String(b.name||''),'ru'):Number(b.price_gold||0)-Number(a.price_gold||0)),[caseContents,caseItemSearch,caseItemSort]);
  const filteredCaseList = useMemo(()=>caseList.filter(item=>{
    const name=String(item.name||'').toLocaleLowerCase('ru');
    const category=caseCategoryFor(item);
    const price=Number(item.price_gold||0);
    return (!caseSearch.trim()||name.includes(caseSearch.trim().toLocaleLowerCase('ru')))
      && (caseCategory==='all'||category===caseCategory)
      && (caseMinPrice===''||price>=Number(caseMinPrice))
      && (caseMaxPrice===''||price<=Number(caseMaxPrice))
      && (!caseAffordableOnly||price<=playerGold);
  }),[caseList,caseSearch,caseCategory,caseMinPrice,caseMaxPrice,caseAffordableOnly,playerGold]);
  const groupedCaseList = useMemo(()=>caseCategories
    .map(category=>({category,items:filteredCaseList.filter(item=>caseCategoryFor(item)===category)}))
    .filter(group=>group.items.length>0),[filteredCaseList]);
  const marketCategories = useMemo(()=>[...new Set(marketItems.filter(item=>['weapon_skin','knife_skin','glove_skin','charm','sticker'].includes(String(item.type||''))).map(item=>String(item.type||'other')))].sort(),[marketItems]);
  const filteredMarketItems = useMemo(()=>marketItems.filter(item => {
    if(!['weapon_skin','knife_skin','glove_skin','charm','sticker'].includes(String(item.type||'')))return false;
    const name=String(item.name||'').toLocaleLowerCase('ru'); const price=Number(item.price_gold||0);
    return (!marketSearch.trim() || name.includes(marketSearch.trim().toLocaleLowerCase('ru'))) && (marketCategory==='all' || String(item.type||'other')===marketCategory) && (marketMinPrice==='' || price>=Number(marketMinPrice)) && (marketMaxPrice==='' || price<=Number(marketMaxPrice));
  }).sort((a,b)=>{
    if(marketSort==='cheap')return Number(a.price_gold||0)-Number(b.price_gold||0);
    if(marketSort==='expensive')return Number(b.price_gold||0)-Number(a.price_gold||0);
    if(marketSort==='az')return String(a.name||'').localeCompare(String(b.name||''),'ru');
    if(marketSort==='za')return String(b.name||'').localeCompare(String(a.name||''),'ru');
    if(marketSort==='new')return Number(b.id||0)-Number(a.id||0);
    return Number(b.purchase_count||0)-Number(a.purchase_count||0) || Number(b.id||0)-Number(a.id||0);
  }),[marketItems,marketSearch,marketCategory,marketMinPrice,marketMaxPrice,marketSort]);
  const visibleMarketItems = filteredMarketItems.slice(0,marketVisibleCount);
  useEffect(()=>{setMarketVisibleCount(24);},[marketSearch,marketCategory,marketMinPrice,marketMaxPrice,marketSort,screen]);

  return <main className={'app-shell app-enter theme-' + theme} onClickCapture={handleUiSound}>
    <Suspense fallback={null}><MotionStage enabled={particles && appActive} theme={theme} /></Suspense>
    <header className="topbar">
      <div className="brand"><span className="brand-mark"><img src="https://i.ibb.co/fzMQsnkd/Gemini-Generated-Image-b0gc5rb0gc5rb0gc.png" alt="TOKYONIX PROJECT" /></span><div><b>TOKYONIX</b><small>PROJECT · NEXT ENGINE</small></div></div>
      <div className="topbar-primary-links"><button type="button" className={screen==='Кейсы'?'topbar-cases-link active':'topbar-cases-link'} aria-label="Открыть кейсы" onClick={()=>setScreen('Кейсы')}><span>Кейсы</span><i aria-hidden="true">↗</i></button><button type="button" className={screen==='Апгрейд'?'topbar-upgrade-link active':'topbar-upgrade-link'} aria-label="Открыть апгрейд" onClick={()=>{setScreen('Апгрейд');setUpgradeMessage('Выбери скин из инвентаря, чтобы начать.');}}><span>Апгрейд</span></button></div>
      <div className="online-counter"><i />{onlinePlayers===null?'':`${onlinePlayers} ${onlinePlayers===1?'игрок онлайн':onlinePlayers>=2&&onlinePlayers<=4?'игрока онлайн':'игроков онлайн'}`}</div>
      <div className="topbar-balance" aria-label="Баланс"><b>{formatGold(String(player?.gold||0).replace(/^G/i,''))}</b><GoldIcon/></div>
      <div className="profile-menu-wrap">
        <button type="button" className="profile-menu-trigger" aria-expanded={profileMenuOpen} aria-haspopup="menu" onClick={()=>setProfileMenuOpen(v=>!v)}>
          <span className="profile-menu-trigger-avatar">{player?.avatar?<img src={player.avatar} alt=""/>:'✦'}</span><span className={'profile-menu-chevron'+(profileMenuOpen?' open':'')} aria-hidden="true"/>
        </button>
        <button type="button" className={'profile-menu-backdrop'+(profileMenuOpen?' is-open':'')} aria-label="Закрыть меню профиля" onClick={()=>setProfileMenuOpen(false)}/>
        <div className={'profile-menu-panel account-dropdown-glass'+(profileMenuOpen?' is-open':'')} role="menu" aria-label="Меню аккаунта" aria-hidden={!profileMenuOpen}>
          <div className="profile-menu-identity"><span className="profile-menu-avatar">{player?.avatar?<img src={player.avatar} alt=""/>:'✦'}</span><span><b>{player?.first_name||player?.username||'Твой профиль'}</b><small>{player?.id?'Игровой ID · '+player.id:'Аккаунт TOKYONIX'}</small></span></div>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} onClick={()=>openProfileMenuDestination('profile')}><span>◉</span>Профиль</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} className="profile-menu-balance-item" onClick={()=>openProfileMenuDestination('balance')}><span>＋</span>Пополнить баланс</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} onClick={()=>openProfileMenuDestination('promo')}><span>◇</span>Промокод</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} onClick={()=>openProfileMenuDestination('settings')}><span>⚙</span>Настройки</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} className="profile-menu-updates" onClick={()=>openProfileMenuDestination('updates')}><span>↻</span>Обновления</button>
        </div>
      </div>
    </header>
    <nav className="project-nav" aria-label="Навигация TOKYONIX">
      <div className="project-nav-primary">
        <button type="button" className={screen==='Рынок'?'active':''} onClick={()=>setScreen('Рынок')}>Рынок</button>
        <button type="button" className={screen==='Инвентарь'?'active':''} onClick={()=>setScreen('Инвентарь')}>Инвентарь</button>
      </div>
      <div className="project-nav-secondary">
        <button type="button" className={screen==='Игроки'?'active':''} onClick={()=>setScreen('Игроки')}>Игроки</button>
        <button type="button" className={screen==='Чат'?'active':''} onClick={()=>setScreen('Чат')}>Чат</button>
        <button type="button" className={screen==='Профиль'?'active':''} onClick={()=>setScreen('Профиль')}>Профиль</button>
        <button type="button" className={screen==='Настройки'?'active':''} onClick={()=>setScreen('Настройки')}>Настройки</button>
      </div>
    </nav>

    {promoModalOpen && createPortal(<div className={"promo-modal-backdrop theme-"+theme} role="presentation" onClick={()=>setPromoModalOpen(false)}><section className="promo-modal" role="dialog" aria-modal="true" aria-label="Активация промокода" onClick={e=>e.stopPropagation()}><div className="promo-modal-head"><div><small>TOKYONIX PROJECT</small><b>Промокод</b></div><button type="button" aria-label="Закрыть окно промокода" onClick={()=>setPromoModalOpen(false)}>×</button></div><p>Введи промокод, чтобы получить награду на баланс.</p><div className="promo-modal-form"><input autoComplete="off" value={promoCode} maxLength={40} onChange={e=>setPromoCode(e.target.value.toUpperCase())} placeholder="Введи промокод"/><button type="button" disabled={!promoCode.trim()} onClick={()=>void redeemPromo()}>Активировать</button></div>{promoMessage&&<small className="promo-modal-message">{promoMessage}</small>}</section></div>,document.body)}
    {loadState==='ready' && <section className="global-live-drops" aria-label="LIVE DROP">
      <div className="global-live-drops-head"><span className="live-drops-indicator"/><b>LIVE DROP</b></div>
      <div className="global-live-drops-track">
        {liveDrops.length ? liveDrops.map((drop,index)=>{
          const dropId=String(drop.id||drop.created_at||index);
          const playerName=drop.player_name||'Игрок';
          const rarityColor=String(drop.item?.rarity_color||'#a58aff');
          return <div className="global-live-drop-card" key={dropId} role={drop.case_id?'button':undefined} tabIndex={drop.case_id?0:undefined} onClick={drop.case_id?()=>void openLiveDropCase(String(drop.case_id)):undefined}
            aria-label={`Дроп ${drop.item?.name||'Предмет'}. Игрок ${playerName}, ID ${drop.player_id||0}.`}
            style={{'--drop-rarity-color':rarityColor} as React.CSSProperties}>
            <span className="global-live-drop-art">
              {drop.item?.image_url?<img className="live-drop-item-art" src={drop.item.image_url} alt={drop.item?.name||'Предмет'} loading="lazy" decoding="async"/>:<span className="live-drop-item-placeholder">✦</span>}
              {drop.case_image_url&&<img className="live-drop-case-art" src={drop.case_image_url} alt={drop.case_name||'Кейс'} loading="lazy" decoding="async"/>}
              <span className="live-drop-rarity-label">{drop.item?.rarity||'DROP'}</span>
            </span>
            <span className="global-live-drop-copy">
              <span className="live-drop-title"><b className="live-drop-item-name">{drop.item?.name||'Предмет'}</b><b className="live-drop-case-name">{drop.case_name||drop.case_id||'Кейс'}</b></span>
              <strong>{formatGold(drop.item?.price_gold||0)} <GoldIcon/></strong>
              <span className="live-drop-player"><span className="live-drop-player-names"><b>{playerName}</b><small>ID {drop.player_id||0}</small></span></span>
            </span>
            <span className="live-drop-case-hint">КЕЙС</span>
          </div>
        }) : <div className="global-live-drops-empty">Ожидаем первые подтверждённые открытия кейсов…</div>}
      </div>
    </section>}
    <audio ref={audioRef} preload="none" onPlaying={()=>{setRadioPlaying(true);setRadioStatus('ЭФИР · ВОСПРОИЗВОДИТСЯ');}} onPause={()=>setRadioPlaying(false)} onWaiting={()=>setRadioStatus('Подключаем эфир…')} onError={()=>{setRadioPlaying(false);setRadioStatus('Поток недоступен. Выбери другую станцию.');}} />
    {radioSelected && screen!=='Настройки' && <div className="radio-dock">
      <div className="radio-dock-copy"><small>ТОКИОНИКС RADIO</small><b>{radioSelected.name}</b><span>{radioStatus}</span></div>
      <button aria-label={radioPlaying?'Пауза радио':'Продолжить радио'} onClick={()=>void toggleRadioPlayback()}>{radioPlaying?'Ⅱ':'▶'}</button>
      <button aria-label="Остановить радио" onClick={stopRadio}>■</button>
      <button className="radio-dock-change" onClick={()=>{setScreen('Настройки');setSettingsTab('audio');}}>Станции</button>
    </div>}

    <section key={`${loadState}-${screen}`} className="screen-content">
      {loadState === 'loading' && <div className="app-loading-skeleton" aria-hidden="true"><span className="skeleton-heading"/><span className="skeleton-subheading"/><div className="skeleton-case-grid"><i/><i/><i/><i/></div></div>}
      {loadState === 'locked' && <div className="state-card locked-state"><div className="intro-emblem"><img src="https://i.ibb.co/fzMQsnkd/Gemini-Generated-Image-b0gc5rb0gc5rb0gc.png" alt="TOKYONIX PROJECT" /><span className="intro-ring intro-ring-one"/><span className="intro-ring intro-ring-two"/></div><b>Приложение временно закрыто</b><p>Владелец TOKYONIX PROJECT включил режим блокировки. Попробуй зайти позже.</p></div>}
      {loadState === 'error' && <div className="state-card"><b>Не удалось открыть аккаунт</b><p>{error}</p>{!Capacitor.isNativePlatform() && !getTelegramInitData() && <button className="primary-action" onClick={() => void startWebTelegramLogin().catch(err => { setError(err instanceof Error ? err.message : 'Не удалось начать вход.'); })}>Войти через Telegram</button>}<button className="primary-action" onClick={() => void loadAccount()}>Повторить подключение</button></div>}

      {loadState === 'ready' && <>

        {screen === 'Инвентарь' && <>
          <div className="marketplace-page-heading collection-page-heading"><div><small>TOKYONIX PROJECT · COLLECTION</small><h1>Инвентарь</h1><p>Твоя коллекция предметов TOKYONIX. Следи за находками и их редкостью.</p></div><div className="marketplace-page-count"><b>{inventoryItems.length}</b><span>ПРЕДМЕТОВ</span></div></div>
          <div className="section-title collection-section-title"><span>Моя коллекция</span><small>{filteredInventoryItems.length} ИЗ {inventoryItems.length}</small></div>
          <div className="inventory-filter-panel">
            <input type="search" value={inventorySearch} onChange={e=>setInventorySearch(e.target.value)} placeholder="Найти предмет…" aria-label="Поиск предмета в инвентаре"/>
            <select value={inventoryCategory} onChange={e=>setInventoryCategory(e.target.value)} aria-label="Фильтр по типу предмета">
              <option value="all">Все предметы</option>
              {inventoryCategories.map(type=><option key={type} value={type}>{({weapon_skin:'Оружие',knife_skin:'Ножи',glove_skin:'Перчатки',sticker:'Стикеры',charm:'Брелоки',prefix:'Префиксы',nickname_color:'Цвета ника',nickname_frame:'Рамки',nickname_effect:'Эффекты ника'} as Record<string,string>)[type]||type}</option>)}
            </select>
            {(inventorySearch||inventoryCategory!=='all')&&<button type="button" onClick={()=>{setInventorySearch('');setInventoryCategory('all');}}>Сбросить</button>}
          </div>
          {marketError && <p className="game-error">{marketError}</p>}
          <div className="profile-inventory-grid">{inventoryItems.length ? filteredInventoryItems.map(item=><article className={'profile-inventory-item rarity-'+String(item.rarity||'').toLowerCase()} key={item.id} style={{'--item-rarity':String(item.rarity_color||'#8bd5ff')} as React.CSSProperties}><div className="profile-inventory-art">{item.image_url ? <img src={item.image_url} alt="" loading="lazy" decoding="async"/> : <span>✦</span>}</div><small className="profile-inventory-rarity">{item.rarity||({'weapon_skin':'ОРУЖИЕ','knife_skin':'НОЖ','glove_skin':'ПЕРЧАТКИ','sticker':'СТИКЕР','charm':'БРЕЛОК'} as Record<string,string>)[String(item.type||'')]||'ПРЕДМЕТ'}</small><b className="profile-inventory-name">{item.skin_name||item.name}</b></article>) : <div className="empty-card">Инвентарь пока пуст. Открывай кейсы, чтобы получить первые предметы.</div>}</div>
          {!filteredInventoryItems.length&&inventoryItems.length>0&&<div className="empty-card inventory-filter-empty">По этому запросу предметы не найдены.</div>}
          <button type="button" className="small-action" disabled={marketBusy} onClick={()=>void refreshCollection()}>ОБНОВИТЬ ИНВЕНТАРЬ</button>
        </>}

        {screen === 'Апгрейд' && <>
          <div className="marketplace-page-heading collection-page-heading upgrade-marketplace-heading"><div><small>TOKYONIX PROJECT · UPGRADE ARENA</small><h1>Апгрейд скинов</h1><p>Выбери предмет из своей коллекции, затем цель. Шанс и результат рассчитывает сервер.</p></div><div className="marketplace-page-count"><b>{inventoryItems.filter(item=>['weapon_skin','knife_skin'].includes(String(item.type||''))).length}</b><span>ТВОИХ СКИНОВ</span></div></div>
          <div className="upgrade-step-legend"><span><i>01</i> Исходный предмет</span><span><i>02</i> Целевой предмет</span><span><i>03</i> Попытка апгрейда</span></div>
          <div className="upgrade-arena-layout">
            <section className="upgrade-select-section upgrade-inventory-column">
              <div className="upgrade-select-heading"><div><small>ШАГ 01</small><b>ВЫБЕРИ СВОЙ СКИН</b></div></div>
              <input className="upgrade-search-input" type="search" value={upgradeSourceSearch} onChange={e=>setUpgradeSourceSearch(e.target.value)} placeholder="Найти свой скин…" aria-label="Поиск своего скина"/>
              <div className="upgrade-skin-grid">
                {upgradeInventoryItems.map(item=><button type="button" key={item.id} style={{'--item-rarity':String(item.rarity_color||'#8bd5ff')} as React.CSSProperties} className={'upgrade-skin-card source-card rarity-'+String(item.rarity||'').toLowerCase()+(String(upgradeSource?.id)===String(item.id)?' selected':'')} disabled={upgradeBusy} onClick={()=>void openUpgrade(item)}>
                  <span className="upgrade-skin-rarity">{item.rarity||'SKIN'}</span><div className="upgrade-skin-art">{item.image_url?<img src={item.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}</div><b>{item.skin_name||item.name}</b><small>{item.type==='knife_skin'?'НОЖ':'ОРУЖИЕ'}</small><i>{String(upgradeSource?.id)===String(item.id)?'ВЫБРАНО':'ВЫБРАТЬ'}</i>
                </button>)}
                {upgradeInventoryItems.length===0&&<div className="empty-card">{inventoryItems.some(item=>['weapon_skin','knife_skin'].includes(String(item.type||'')))?'По этому запросу скины не найдены.':'В инвентаре пока нет скинов для апгрейда.'}</div>}
              </div>
            </section>
            <section className={'upgrade-wheel-panel'+(upgradeBusy?' is-spinning':'')}>
              <div className="upgrade-wheel-stage"><div className="upgrade-wheel-aura"></div><div className="upgrade-wheel-pointer"></div><div className="upgrade-wheel-rotor"><div className="upgrade-wheel-ticks"></div><div className="upgrade-wheel-inner"><b>T</b><small>TOKYONIX</small></div></div><div className="upgrade-wheel-orbit upgrade-wheel-orbit-a"></div><div className="upgrade-wheel-orbit upgrade-wheel-orbit-b"></div></div>
              <div className="upgrade-wheel-caption"><b>{upgradeBusy?'АПГРЕЙД В ПРОЦЕССЕ':upgradeSource?'АРЕНА ГОТОВА':'ВЫБЕРИ ИСХОДНЫЙ СКИН'}</b><span>{upgradeBusy?'Стрелка вращается и указывает сектор':upgradeSource?(upgradeSource.skin_name||upgradeSource.name)+' → '+(upgradeTargets.find(target=>String(target.id)===upgradeTargetId)?.name||'выбери цель'):'Колесо неподвижно · вращается только стрелка'}</span></div>
              {upgradeSource&&<div className="upgrade-arena-selected"><b>{upgradeSource.skin_name||upgradeSource.name}</b><small>{upgradeSource.rarity||'SKIN'} · ИСХОДНЫЙ ПРЕДМЕТ</small></div>}
              {upgradeSource&&upgradeTargetId&&upgradeTargets.some(target=>String(target.id)===upgradeTargetId)&&(()=>{
                const target=upgradeTargets.find(item=>String(item.id)===upgradeTargetId)!;
                return <div className="upgrade-arena-target">
                  <span className="upgrade-arena-target-label">ЦЕЛЕВОЙ ПРЕДМЕТ</span>
                  <div className="upgrade-arena-target-art">{target.image_url?<img src={target.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}</div>
                  <b>{target.name}</b><small>{target.rarity||'SKIN'} · {target.chance_percent}% ШАНСА</small>
                </div>;
              })()}
            </section>
            <section className="upgrade-select-section upgrade-target-section">
              <div className="upgrade-select-heading"><div><small>ШАГ 02</small><b>ДОСТУПНЫЕ ЦЕЛИ</b><span>Предметы выше по редкости</span></div></div>
              {!upgradeSource&&<div className="upgrade-target-placeholder">Сначала выбери свой скин слева</div>}
              {upgradeSource&&upgradeMessage&&!upgradeTargets.length&&<p className="upgrade-inline-message">{upgradeMessage}</p>}
              {upgradeSource&&upgradeTargets.length>0&&<div className="upgrade-target-filters"><input className="upgrade-search-input" type="search" value={upgradeTargetSearch} onChange={e=>setUpgradeTargetSearch(e.target.value)} placeholder="Поиск целевого скина…" aria-label="Поиск целевого скина"/><div className="upgrade-filter-row"><select value={upgradeTargetType} onChange={e=>setUpgradeTargetType(e.target.value as typeof upgradeTargetType)} aria-label="Тип целевого скина"><option value="all">Все предметы</option><option value="weapon_skin">Оружие</option><option value="knife_skin">Ножи</option></select><select value={upgradeChanceFilter} onChange={e=>setUpgradeChanceFilter(e.target.value as typeof upgradeChanceFilter)} aria-label="Фильтр шанса"><option value="all">Любой шанс</option><option value="high">От 50%</option><option value="medium">20–49%</option><option value="low">До 20%</option></select></div><small>Подходящих целей: {upgradeVisibleTargets.length} из {upgradeTargets.length}</small></div>}
              <div className="upgrade-skin-grid">
                {upgradeVisibleTargets.map(target=><button type="button" key={target.id} className={'upgrade-skin-card target-card'+(upgradeTargetId===String(target.id)?' selected':'')} disabled={upgradeBusy} onClick={()=>setUpgradeTargetId(String(target.id))}>
                  <span className="upgrade-skin-rarity">{target.rarity||'SKIN'}</span><div className="upgrade-skin-art">{target.image_url?<img src={target.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}</div><b>{target.name}</b><small>{target.type==='knife_skin'?'НОЖ':'ОРУЖИЕ'}</small><i>{target.chance_percent}% ШАНСА</i>
                </button>)}
              </div>
              {upgradeSource&&upgradeTargets.length>0&&upgradeVisibleTargets.length===0&&<div className="upgrade-target-placeholder">По выбранным фильтрам целей нет. Измени поиск или фильтры.</div>}
              {upgradeSource&&upgradeTargets.length>0&&upgradeVisibleTargets.length>0&&<div className="upgrade-launch-panel">
                <div className="upgrade-launch-chance"><small>ШАНС</small><b>{upgradeTargets.find(target=>String(target.id)===upgradeTargetId)?.chance_percent??0}%</b></div>
                <button type="button" className="upgrade-launch-button" disabled={!upgradeTargetId||upgradeBusy} onClick={()=>void runUpgrade()}>{upgradeBusy?'АПГРЕЙД…':'ЗАПУСТИТЬ ↗'}</button>
              </div>}
            </section>
          </div>
          {upgradeMessage&&(upgradeMessage.startsWith('УСПЕХ')||upgradeMessage.startsWith('НЕУДАЧА'))&&<div className={'upgrade-result-banner '+(upgradeMessage.startsWith('УСПЕХ')?'success':'fail')}>{upgradeMessage}</div>}
        </>}
        {screen === 'Игроки' && <>
          <p className="lead">Таблица лидеров и открытые профили участников TOKYONIX PROJECT.</p>
          <div className="leader-tabs leader-tabs-two">{([['gold','GOLD'],['level','Топ по уровню']] as const).map(([id,label])=><button key={id} className={leaderboardType===id?'active':''} onClick={()=>setLeaderboardType(id)}>{label}</button>)}</div>
          {communityError && <p className="game-error">{communityError}</p>}
          {publicProfileLoading && <div className="profile-loading-card"><div className="intro-emblem"><img src="https://i.ibb.co/fzMQsnkd/Gemini-Generated-Image-b0gc5rb0gc5rb0gc.png" alt="TOKYONIX PROJECT" /><span className="intro-ring intro-ring-one"/><span className="intro-ring intro-ring-two"/></div><b>Открываем профиль…</b></div>}
          {publicProfile ? createPortal(<div className="public-profile-backdrop" role="presentation" onClick={()=>setPublicProfile(null)}><section className="public-profile-card" role="dialog" aria-modal="true" aria-label="Профиль участника" onClick={e=>e.stopPropagation()}>
            <div className="public-profile-topline"><span>УЧАСТНИК TOKYONIX PROJECT</span><button type="button" aria-label="Закрыть профиль" onClick={()=>setPublicProfile(null)}>×</button></div>
            <div className="public-profile-identity"><div className="public-profile-avatar">{publicProfile.player?.avatar?<img src={publicProfile.player.avatar} alt="" loading="lazy"/>:'✦'}</div><div className="profile-identity"><b>{publicProfile.player?.first_name || publicProfile.player?.username || 'Игрок'}</b><small>ID участника · {publicProfile.player?.id}</small><span>{publicProfile.player?.prefix || (publicProfile.player?.vip?'VIP':'Участник')}</span></div><div className="public-profile-level">LVL <b>{publicProfile.player?.level||1}</b></div></div>
            <div className="public-profile-stats"><div><small>ОПЫТ</small><b>{formatGold(publicProfile.player?.xp||0)} XP</b></div><div><small>ПРЕДМЕТЫ ДЛЯ ОБМЕНА</small><b>{formatGold(publicProfile.tradable_items?.length||0)}</b></div><div><small>ПРЕФИКСЫ</small><b>{(publicProfile.player?.task_titles||[]).join(' · ')||publicProfile.player?.prefix||'—'}</b></div></div>
            {publicProfile.can_trade && publicProfile.tradable_items?.length>0 && inventoryItems.some(i=>i.trade_available) && <div className="profile-trade-form"><b>Обмен предметами</b><label>Твой предмет<select value={tradeOfferedItem} onChange={e=>setTradeOfferedItem(e.target.value)}><option value="">Выбери свой предмет</option>{inventoryItems.filter(i=>i.trade_available).map(i=><option key={i.id} value={i.id}>{i.name}</option>)}</select></label><label>Предмет участника<select value={tradeRequestedItem} onChange={e=>setTradeRequestedItem(e.target.value)}><option value="">Выбери предмет участника</option>{publicProfile.tradable_items.map((i:Record<string,any>)=><option key={i.id} value={i.id}>{i.name}</option>)}</select></label><button className="primary-action" disabled={!tradeOfferedItem||!tradeRequestedItem||marketBusy} onClick={()=>void tradeAction('create',{to_player_id:Number(publicProfile.player.id),offered_item_id:Number(tradeOfferedItem),requested_item_id:Number(tradeRequestedItem)})}>Предложить обмен</button></div>}
          </section></div>, document.body) : <div className="leader-list">{leaderboard.map((item,index)=><button className="leader-row" key={item.id} onClick={()=>void openPublicProfile(Number(item.id))}><span className="leader-place">#{index+1}</span><span className="leader-name"><b>{item.first_name||item.username||'Игрок'}</b><small>{item.prefix||'Уровень '+item.level}</small></span><strong>{formatGold(item.value)}{leaderboardType==='gold'?' G':leaderboardType==='level'?' LVL':''}</strong></button>)}</div>}
        </>}
        {screen === 'Чат' && <>
          <p className="lead">Глобальный чат TOKYONIX. Сообщения и ограничения синхронизируются с сервером.</p>
          {communityError && <p className="game-error">{communityError}</p>}
          {chatMuted && <div className="notice">Тебе временно запрещено отправлять сообщения. Ограничение действует до {formatDate(chatMuted)}.</div>}
          <div className="chat-panel"><div className="chat-messages">{chatMessages.map(msg=><article className="chat-message" key={msg.id}><div className="chat-message-head"><b>{msg.name}</b>{msg.prefix && <span>{msg.prefix}</span>}{msg.task_titles?.slice(0,3).map((title:string)=><span className="chat-title-chip" key={title}>{title}</span>)}<small>{formatDate(msg.created_at)}</small></div><p>{msg.message}</p><button onClick={()=>{setScreen('Игроки');void openPublicProfile(Number(msg.player_id));}}>Профиль · ID {msg.player_id}</button></article>)}</div>
          <div className="chat-compose"><textarea value={chatText} maxLength={400} rows={2} placeholder="Напиши сообщение…" onChange={e=>setChatText(e.target.value)}/><button disabled={chatBusy || !chatText.trim() || !!chatMuted} onClick={()=>void sendChatMessage()}>{chatBusy?'…':'Отправить'}</button></div></div>
        </>}
        {screen === 'Админка' && isOwner && <>
          <div className="admin-heading">
            {adminSection !== 'home' && <button className="back-link" onClick={()=>setAdminSection('home')}>← Все разделы админки</button>}
            <p className="lead">Управление TOKYONIX PROJECT. Все изменения применяются через защищённые серверные методы владельца.</p>
            {adminError && <p className="game-error">{adminError}</p>}{adminMessage && <p className="task-success">{adminMessage}</p>}
          </div>
          {adminSection === 'home' && <>
            <div className="admin-overview"><div><small>Игроков</small><b>{formatGold(adminOverview?.players||0)}</b></div><div><small>Активны 15 мин</small><b>{formatGold(adminOverview?.active||0)}</b></div><div><small>Игр сыграно</small><b>{formatGold(adminOverview?.games||0)}</b></div><div><small>Оборот GOLD</small><b>{formatGold(adminOverview?.wagered||0)}</b></div></div>
            <div className="admin-control-card"><div><b>Блокировка приложения</b><small>{adminLocked?'Включена — пользователи не могут войти':'Выключена — вход доступен'}</small></div><button disabled={adminBusy} className={adminLocked?'admin-danger':'admin-action'} onClick={()=>void toggleAppLock()}>{adminLocked?'Отключить':'Включить'}</button></div>
            <div className="admin-control-card"><div><b>Рынок</b><small>{marketEnabled?'Включён — раздел доступен игрокам':'Выключен — покупки и каталог закрыты'}</small></div><button disabled={adminBusy} className={marketEnabled?'admin-danger':'admin-action'} onClick={()=>void toggleAdminMarket()}>{marketEnabled?'Выключить':'Включить'}</button></div>
            <div className="section-title"><span>Разделы управления</span><small>OWNER PANEL</small></div>
            <div className="admin-section-grid">
              <button className="admin-section-card" onClick={()=>setAdminSection('promos')}><span>🎟️</span><b>Промокоды</b><small>Создание, редактирование и активация</small><em>Открыть →</em></button>
              <button className="admin-section-card" onClick={()=>setAdminSection('players')}><span>👥</span><b>Игроки</b><small>Поиск, баланс, уровни и ограничения</small><em>Открыть →</em></button>
              <button className="admin-section-card" onClick={()=>{setAdminSection('cases');setAdminCaseTab('availability');}}><span>🎁</span><b>Кейсы</b><small>Доступность и отдельная настройка шансов</small><em>Открыть →</em></button>
              <button className="admin-section-card" onClick={()=>setAdminSection('market')}><span>🛍️</span><b>Рынок</b><small>Включение и отключение товаров</small><em>Открыть →</em></button>
            </div>
          </>}
          {adminSection === 'cases' && <>
            <div className="section-title"><span>Управление кейсами</span><small>OWNER PANEL</small></div>
            <div className="admin-subtabs">
              <button className={adminCaseTab==='availability'?'active':''} onClick={()=>setAdminCaseTab('availability')}>Включение кейсов</button>
              <button className={adminCaseTab==='odds'?'active':''} onClick={()=>setAdminCaseTab('odds')}>Шансы выпадения</button>
            </div>
            {adminCaseTab==='availability' && <>
              <p className="admin-catalog-hint">Здесь меняется только доступность кейсов для игроков. Настройки выпадения находятся в соседнем подразделе.</p>
              <div className="admin-promo-list">{caseConfigList.map(item=><article className="admin-promo-row" key={item.id}>
                <div><b>{item.name}</b><small>{item.enabled?'Доступен игрокам':'Скрыт от игроков'} · {formatGold(item.price||0)} <GoldIcon/></small></div>
                <button disabled={adminBusy} className={item.enabled?'admin-action':'admin-danger'} onClick={()=>{const next={...item,enabled:!item.enabled};void saveCaseConfigFor(next);}}>{item.enabled?'Выключить':'Включить'}</button>
              </article>)}</div>
            </>}
            {adminCaseTab==='odds' && <div className="admin-edit-card">
              <b>Шансы выпадения</b>
              <div className="case-odds-picker"><span className="case-odds-picker-label">ВЫБЕРИ КЕЙС ДЛЯ НАСТРОЙКИ</span><div className="case-odds-picker-grid">{caseConfigList.map(item=><button type="button" key={item.id} className={'case-odds-choice'+(caseConfigDraft?.case_id===item.id?' active':'')} style={{'--case-accent':caseAccent(item.id)} as any} onClick={()=>selectCaseConfig(item.id)}><i/><b>{item.name}</b><small>{item.enabled?'АКТИВЕН':'ОТКЛЮЧЁН'}</small></button>)}</div></div>
              {caseConfigDraft && <>
                <p className="admin-catalog-hint">Вводи значения вручную в процентах. Сумма всех редкостей и шанса ножа должна составлять 100%.</p>
                {(['Rare','Epic','Legendary','Arcane','Nameless'] as const).map(key=><label key={key}>{key} · %<input type="text" inputMode="decimal" pattern="[0-9]*[.,]?[0-9]*" value={caseConfigDraft.odds?.[key]??''} onChange={e=>setCaseConfigDraft(v=>v?({...v,odds:{...v.odds,[key]:e.target.value.replace(',','.')}}):v)}/></label>)}
                <label>Шанс ножа · % (меньше 2)<input type="text" inputMode="decimal" pattern="[0-9]*[.,]?[0-9]*" value={caseConfigDraft.knife_weight??'0'} onChange={e=>setCaseConfigDraft(v=>v?({...v,knife_weight:e.target.value.replace(',','.')}):v)}/></label>
                <label>Цена открытия · GOLD<input type="text" inputMode="numeric" pattern="[0-9]*" value={caseConfigDraft.price_gold} onChange={e=>setCaseConfigDraft(v=>v?({...v,price_gold:e.target.value.replace(/[^0-9]/g,'')}):v)}/></label>
                <button className="primary-action" disabled={adminBusy} onClick={()=>void saveCaseConfig()}>Сохранить шансы для {caseConfigList.find(x=>x.id===caseConfigDraft.case_id)?.name||'кейса'}</button>
              </>}
            </div>}
          </>}{adminSection === 'promos' && <>
          <div className="section-title"><span>Промокоды</span><small>OWNER ONLY</small></div>
          <div className="admin-edit-card">
            <b>{promoDraft.id?'Редактирование промокода':'Создать промокод'}</b>
            <label>Код<input value={promoDraft.code} maxLength={40} onChange={e=>setPromoDraft(v=>({...v,code:e.target.value.toUpperCase()}))} placeholder="TOKYO2026"/></label>
            <label>Награда GOLD<input type="number" min="1" value={promoDraft.reward_gold} onChange={e=>setPromoDraft(v=>({...v,reward_gold:e.target.value}))}/></label>
            <label>Лимит активаций · 0 = без лимита<input type="number" min="0" value={promoDraft.max_uses} onChange={e=>setPromoDraft(v=>({...v,max_uses:e.target.value}))}/></label>
            <label>Истекает (необязательно)<input type="datetime-local" value={promoDraft.expires_at} onChange={e=>setPromoDraft(v=>({...v,expires_at:e.target.value}))}/></label>
            <button className="primary-action" disabled={adminBusy} onClick={()=>void saveAdminPromo()}>{promoDraft.id?'Сохранить промокод':'Создать промокод'}</button>
            {promoDraft.id>0 && <button className="small-action" onClick={()=>setPromoDraft({id:0,code:'',reward_gold:'1000',max_uses:'0',expires_at:'',enabled:true})}>Отменить редактирование</button>}
          </div>
          <div className="admin-promo-list">{adminPromos.map(p=><article key={p.id} className="admin-promo-row"><div><b>{p.code}</b><small>+{formatGold(p.reward_gold)} <GoldIcon/> · {p.used_count}/{p.max_uses||'∞'} · {p.enabled?'активен':'выключен'}</small></div><div><button className="small-action" onClick={()=>setPromoDraft({id:Number(p.id),code:p.code,reward_gold:String(p.reward_gold),max_uses:String(p.max_uses),expires_at:p.expires_at?new Date(p.expires_at).toISOString().slice(0,16):'',enabled:!!p.enabled})}>Изменить</button><button className={p.enabled?'admin-danger':'admin-action'} onClick={()=>void toggleAdminPromo(Number(p.id))}>{p.enabled?'Выключить':'Включить'}</button><button className="small-action" disabled={adminBusy} onClick={()=>void deleteAdminPromo(Number(p.id))}>Удалить</button></div></article>)}</div>
          </>}
          {adminSection === 'market' && <>
            <div className="section-title"><span>Управление рынком</span><small>{adminMarketItems.length} АКТУАЛЬНЫХ ТОВАРОВ</small></div>
            <div className="admin-promo-list">{adminMarketItems.map(item=><article className="admin-promo-row" key={item.id}><div><b>{item.name}</b><small>{item.type} · {formatGold(item.price_gold||0)} <GoldIcon/> · {item.enabled?'Доступен':'Скрыт'}</small></div><button disabled={adminBusy} className={item.enabled?'admin-action':'admin-danger'} onClick={()=>void toggleAdminMarketItem(Number(item.id))}>{item.enabled?'Выключить':'Включить'}</button></article>)}</div>
          </>}
          {adminSection === 'players' && <>
          <div className="section-title"><span>Управление игроками</span><small>OWNER ONLY</small></div>
          <div className="admin-search"><input value={adminQuery} onChange={e=>setAdminQuery(e.target.value)} placeholder="Имя, username, ID игрока или Telegram ID"/><button disabled={adminBusy} onClick={()=>void searchAdminPlayers()}>Найти</button></div>
          <div className="admin-player-list">{adminPlayers.map(p=><button key={p.id} className={adminSelected?.id===p.id?'admin-player selected':'admin-player'} onClick={()=>{setAdminSelected(p);setAdminEdit({gold:p.gold||'0',xp:p.xp||0,level:p.level||1,vip:!!p.vip,banned:!!p.banned,ban_reason:p.ban_reason||'',ban_hours:0,warning_count:p.warning_count||0});}}><span><b>{p.first_name||p.username||'Игрок'}</b><small>ID {p.player_id} · {p.username?'@'+p.username:'без username'}</small></span><strong>{p.banned?'Заблокирован':p.vip?'VIP':'Игрок'}</strong></button>)}</div>
          {adminSelected && <div className="admin-edit-card"><b>Редактирование игрока · {adminSelected.first_name||adminSelected.username||adminSelected.id}</b>
            <label>Баланс GOLD<input type="number" value={adminEdit.gold??''} onChange={e=>setAdminEdit(v=>({...v,gold:e.target.value}))}/></label>
            <label>Опыт XP<input type="number" value={adminEdit.xp??0} onChange={e=>setAdminEdit(v=>({...v,xp:e.target.value}))}/></label>
            <label>Уровень (1–250)<input type="number" min="1" max="250" value={adminEdit.level??1} onChange={e=>setAdminEdit(v=>({...v,level:e.target.value}))}/></label>
            <label>Причина блокировки<input value={adminEdit.ban_reason??''} onChange={e=>setAdminEdit(v=>({...v,ban_reason:e.target.value}))}/></label>
            <label>Срок блокировки, часы (0 = навсегда)<input type="number" min="0" value={adminEdit.ban_hours??0} onChange={e=>setAdminEdit(v=>({...v,ban_hours:e.target.value}))}/></label>
            <label>Предупреждения<input type="number" min="0" value={adminEdit.warning_count??0} onChange={e=>setAdminEdit(v=>({...v,warning_count:e.target.value}))}/></label>
            <div className="admin-checks"><label><input type="checkbox" checked={!!adminEdit.vip} onChange={e=>setAdminEdit(v=>({...v,vip:e.target.checked}))}/> VIP</label><label><input type="checkbox" checked={!!adminEdit.banned} onChange={e=>setAdminEdit(v=>({...v,banned:e.target.checked}))}/> Заблокирован</label></div>
            <button className="primary-action" disabled={adminBusy} onClick={()=>void saveAdminPlayer()}>Сохранить изменения</button>
          </div>}
          </>}
        </>}
        {screen === 'Обновления' && <>
          <p className="lead">Полная история версий TOKYONIX PROJECT: дата публикации и список изменений каждого выпуска.</p>
          <div className="release-list">{releaseHistory.map(release=><article className="release-detail-card" key={release.version}><div className="release-row"><b>{release.version}</b><time>{release.date}</time></div><ul>{release.changes.map((change,i)=><li key={i}>{change}</li>)}</ul></article>)}</div>
        </>}

        {screen === 'Настройки' && <>
          <div className="settings-tabs"><button className={settingsTab==='general'?'active':''} onClick={()=>setSettingsTab('general')}>Внешний вид</button><button className={settingsTab==='audio'?'active':''} onClick={()=>setSettingsTab('audio')}>Звуки и музыка</button><button className={settingsTab==='account'?'active':''} onClick={()=>setSettingsTab('account')}>Аккаунт</button></div>
          {settingsTab==='general' && <>
          <p className="lead">Выбери обычное или зимнее оформление.</p>
          <div className="section-title"><span>Сезон оформления</span><small>MANUAL THEME</small></div>
          <div className="theme-grid">
            {([['default','Обычная','Классическое оформление TOKYONIX','◈'],['winter','Зима','Зимняя атмосфера и снег','❄']] as const).map(([id,label,desc,icon])=><button key={id} className={theme===id?'theme-choice selected':'theme-choice'} onClick={()=>setTheme(id)}><span>{icon}</span><b>{label}</b><small>{desc}</small></button>)}
          </div>
          <div className="section-title"><span>Анимации и эффекты</span><small>VISUAL SETTINGS</small></div>
          <div className="setting-row"><div><b>Фоновые анимации</b><small>Отключает движущуюся GPU-сцену для экономии ресурсов</small></div><button className={particles?'setting-toggle on':'setting-toggle'} onClick={()=>setParticles(v=>!v)}>{particles?'Вкл':'Выкл'}</button></div>
          <div className="notice"><b>Производительность:</b> настройки сохраняются на этом устройстве. Для максимальной плавности можно отключить оба эффекта.</div>
          </>}
          {settingsTab==='audio' && <>
          <div className="section-title"><span>Звуки интерфейса</span><small>AUDIO</small></div>
          <div className="setting-row"><div><b>Звуки интерфейса</b><small>Мягкий короткий щелчок на кнопках, вкладках и действиях</small></div><button className={soundEnabled?'setting-toggle on':'setting-toggle'} onClick={()=>setSoundEnabled(v=>!v)}>{soundEnabled?'Вкл':'Выкл'}</button></div>
          <div className="section-title"><span>TOKYONIX Radio</span><small>ONLINE STREAMS</small></div>
          <div className="radio-genres">{RADIO_GENRES.map(item=><button key={item.id} className={radioGenre===item.id?'active':''} onClick={()=>{radioRequestRef.current++;audioRef.current?.pause();setRadioPlaying(false);setRadioStatus('Выбери станцию для воспроизведения.');setRadioGenre(item.id);setRadioQuery('');setRadioStations([]);setRadioShowAll(false);setRadioError('');setRadioSelected(null);setRadioTrack('');}}>{item.label}</button>)}</div>
          <div className="radio-search"><input value={radioQuery} onChange={e=>setRadioQuery(e.target.value)} placeholder="Поиск по названию радиостанции…"/><button onClick={()=>void loadRadioStations(radioQuery)}>Найти</button></div>
          {radioLoading && <div className="market-loading">Ищем станции…</div>}
          {radioError && <p className="game-error">{radioError}</p>}
          <div className="radio-station-list">{(radioShowAll?radioStations:radioStations.slice(0,3)).map(st=><button key={st.stationuuid} className={radioSelected?.stationuuid===st.stationuuid?'radio-station selected':'radio-station'} onClick={()=>void selectRadioStation(st)}><span className="radio-station-icon">{radioSelected?.stationuuid===st.stationuuid?'♫':'▶'}</span><span className="radio-station-copy"><b>{st.name}</b><small>{[st.country,(st.tags||'').split(',').slice(0,3).join(' · '),st.bitrate?st.bitrate+' kbps':''].filter(Boolean).join(' · ')}</small></span><span className="radio-station-action">{radioSelected?.stationuuid===st.stationuuid?'ВЫБРАНО':'СЛУШАТЬ'}</span></button>)}</div>
          {radioStations.length>3 && <button className="radio-show-more" onClick={()=>setRadioShowAll(v=>!v)}>{radioShowAll?'Скрыть':'Показать ещё ('+(radioStations.length-3)+')'}</button>}
          <div className="radio-player">
            <div className="radio-player-top"><div><small>СЕЙЧАС ИГРАЕТ</small><b>{radioSelected?.name||'Радиостанция не выбрана'}</b><span>{radioStatus}</span></div><div className={radioPlaying?'radio-playing':'radio-idle'}>♫</div></div>
            <p className="radio-track">{radioTrack||'Информация о треке появится после выбора станции.'}</p>
            <div className="radio-controls"><button onClick={()=>void toggleRadioPlayback()}>{radioPlaying?'Пауза':'Играть'}</button><button onClick={stopRadio}>Стоп</button></div>
            <label className="radio-volume">Громкость <input type="range" min="0" max="100" value={radioVolume} style={{'--radio-volume-progress':radioVolume+'%'} as any} onChange={e=>setRadioVolume(Number(e.target.value))}/><b>{radioVolume}%</b></label>
          </div>

          <div className="notice"><b>Радио работает потоково.</b> Воспроизведение начинается только после выбора станции и нажатия пользователем, громкость сохраняется на устройстве.</div>
          </>}
          {settingsTab==='account' && player && <>
          <p className="lead">Все данные учётной записи собраны здесь: операции с GOLD, история действий и управление аккаунтом.</p>
          <div className="account-tabs">
            <button className={accountSection==='transactions'?'active':''} onClick={()=>setAccountSection('transactions')}>История операций</button>
            <button className={accountSection==='activity'?'active':''} onClick={()=>setAccountSection('activity')}>История активности</button>
            <button className={accountSection==='management'?'active':''} onClick={()=>setAccountSection('management')}>Управление</button>
          </div>
          {accountSection==='transactions' && <>
            <div className="section-title"><span>История операций</span><small>GOLD · ВСЕ ОПЕРАЦИИ</small></div>
            {transactions.length ? <div className="transaction-list">{transactions.map((item,index)=><article className="transaction-row" key={String(item.created_at)+index}><div><b>{item.description||item.kind||'Операция'}</b><small>{formatDate(item.created_at)}</small></div><strong className={Number(item.amount)>=0?'positive':'negative'}>{Number(item.amount)>0?'+':''}{formatGold(item.amount)} G</strong></article>)}</div> : <div className="empty-card">Операций пока нет.</div>}
            <button className="small-action" onClick={()=>void loadAccount()}>Обновить операции</button>
          </>}
          {accountSection==='activity' && <>
            <div className="section-title"><span>История активности</span><small>СОБЫТИЯ АККАУНТА</small></div>
            <div className="activity-filters">{[['all','Всё'],['purchases','Покупки'],['spending','Расходы'],['credits','Начисления'],['trades','Обмены'],['auction','Аукцион'],['wins','Выигрыши'],['losses','Проигрыши']].map(([key,label])=><button key={key} className={activityCategory===key?'active':''} onClick={()=>setActivityCategory(key)}>{label}</button>)}</div>
            {activityError && <p className="game-error">{activityError}</p>}
            {activityBusy ? <div className="market-loading">Загружаем историю…</div> : activityItems.length ? <div className="transaction-list">{activityItems.map((item,index)=><article className="transaction-row" key={String(item.created_at)+index}><div><b>{item.description||item.category||'Событие'}</b><small>{formatDate(item.created_at)}</small></div><strong className={Number(item.amount)>=0?'positive':'negative'}>{Number(item.amount)>0?'+':''}{formatGold(item.amount)} G</strong></article>)}</div> : <div className="empty-card">В этой категории пока нет событий.</div>}
            <button className="small-action" disabled={activityBusy} onClick={()=>void refreshActivity()}>Обновить активность</button>
          </>}
          {accountSection==='management' && <>
            <div className="section-title"><span>Управление аккаунтом</span><small>ACCOUNT</small></div>
            <div className="account-management-card"><div className="account-management-copy"><b>Удаление аккаунта</b><p>{isOwner?'Удаление аккаунта владельца отключено серверной защитой.':'Аккаунт будет деактивирован. Для восстановления потребуется обратиться к владельцу проекта.'}</p></div><button className="danger-action" disabled={deleteBusy||isOwner} onClick={()=>void deleteAccount()}>{isOwner?'Недоступно владельцу':deleteBusy?'Удаляем…':'Удалить аккаунт'}</button></div>
          </>}
          </>}
        </>}

        {screen === 'Профиль' && (player ? <>
          <p className="lead">Твой профиль участника TOKYONIX PROJECT: уровень, опыт и персональные достижения.</p>
          <div className="profile-card">
            <div className="profile-avatar">{player.avatar ? <img src={player.avatar} alt="" /> : '✦'}</div>
            <div className="profile-identity"><b>{player.first_name || player.username || 'Игрок'}</b><small>ID игрока: {player.id}</small><span>{player.prefix || (player.vip ? 'VIP' : 'Игрок')}</span></div>
            <div className="profile-level">LVL <b>{player.level}</b></div>
            <div className="profile-balance" id="profile-balance"><small>БАЛАНС</small><strong>{formatGold(player.gold)} <GoldIcon/></strong></div>
            <div className="profile-meta"><span>Опыт: {formatGold(player.xp)}</span><span>{player.vip ? 'VIP активен' : 'VIP не активен'}</span></div>
            {player.prefix_description && <p className="profile-description">{player.prefix_description}</p>}
            <div className="prefix-wardrobe">
              <div className="prefix-wardrobe-heading"><div><b>Мои префиксы</b><small>Открывай их за прогресс и выбирай оформление рядом с ником</small></div><span>{new Set([...(player.unlocked_titles||[]),...(player.task_titles||[])]).size} ОТКРЫТО</span></div>
              <div className="prefix-wardrobe-grid">
                {Array.from(new Set([...(player.unlocked_titles||[]),...(player.task_titles||[])])).length ? Array.from(new Set([...(player.unlocked_titles||[]),...(player.task_titles||[])])).map(prefix=>{const selected=(prefixSelection??player.task_titles??[]).includes(prefix);return <label className={selected?'prefix-wardrobe-item equipped':'prefix-wardrobe-item'} key={prefix}>
                  <input type="checkbox" checked={selected} onChange={e=>{const current=[...(prefixSelection??player.task_titles??[])];if(e.target.checked){if(current.length>=3){setPrefixMessage('Можно выбрать не более трёх префиксов.');return;}if(!current.includes(prefix))current.push(prefix);}else{const index=current.indexOf(prefix);if(index>=0)current.splice(index,1);}setPrefixSelection(current);setPrefixMessage('');}}/>
                  <div className="prefix-wardrobe-preview"><span>{prefix}</span></div>
                  <b>{prefix}</b>
                  <small>{selected?'Выбран для отображения':'Нажми, чтобы выбрать'}</small>
                </label>;}) : <div className="prefix-wardrobe-empty">Пока нет открытых префиксов. Выполняй задания и повышай прогресс участника.</div>}
              </div>
              <button type="button" className="prefix-save" disabled={prefixBusy} onClick={async()=>{setPrefixBusy(true);setPrefixMessage('');try{const requested=prefixSelection??player.task_titles??[];const result=await postApi<{titles:string[]}>('/api/profile/titles',getTelegramInitData(),{titles:requested});const saved=Array.isArray(result.titles)?result.titles:requested;setProfile(prev=>prev?({...prev,player:{...prev.player,task_titles:saved,prefix:saved.join(' · '),prefix_description:saved.length?'Префиксы участника':(prev.player.vip?'VIP':'')}}):prev);setPrefixSelection(saved);setPrefixMessage('Префиксы сохранены');}catch(err){setPrefixMessage(err instanceof Error?err.message:'Не удалось сохранить префиксы');}finally{setPrefixBusy(false);}}}>{prefixBusy?'СОХРАНЯЕМ…':'СОХРАНИТЬ ПРЕФИКСЫ'}</button>
              {prefixMessage&&<small className="prefix-message">{prefixMessage}</small>}
            </div>
          {isOwner && <button className="primary-action admin-open" onClick={()=>{setAdminSection('home');setScreen('Админка')}}>ОТКРЫТЬ АДМИН-ПАНЕЛЬ</button>}
          </div>
          <nav className="profile-quick-links" aria-label="Быстрые разделы профиля">
            <button type="button" onClick={()=>setScreen('Инвентарь')}><span>▧</span><b>Инвентарь</b><small>Мои предметы</small></button>
            <button type="button" onClick={()=>{setScreen('Настройки');setSettingsTab('account');setAccountSection('transactions');}}><span>↗</span><b>Операции</b><small>История GOLD</small></button>
            <button type="button" onClick={()=>setScreen('Настройки')}><span>⚙</span><b>Настройки</b><small>Параметры аккаунта</small></button>
          </nav>
          <div className="section-title"><span>Прогресс участника</span><small>PROJECT PROFILE</small></div>
          <div className="profile-progress-grid">
            <div><span className="profile-progress-icon">✦</span><small>УРОВЕНЬ</small><b>{formatGold(player.level||1)}</b><em>Текущий ранг</em></div>
            <div><span className="profile-progress-icon">⌁</span><small>ОПЫТ</small><b>{formatGold(player.xp||0)}</b><em>Очки прогресса</em></div>
          </div>
        </> : <div className="state-card"><b>Загружаем профиль</b><p>Получаем баланс и данные аккаунта с сервера.</p><button className="primary-action" onClick={()=>void refreshProfile()}>Обновить профиль</button></div>)}


        {screen === 'Кейсы' && <>
          <div className="marketplace-page-heading">
            <div><small>KNIFEDROP-STYLE CASE MARKET</small><h1>Кейсы</h1><p>Выбирай контейнер, изучай содержимое и открывай предметы. Все результаты подтверждаются сервером TOKYONIX.</p></div>
            <div className="marketplace-page-count"><b>{filteredCaseList.length}</b><span>КЕЙСОВ</span></div>
          </div>
          <nav className="case-category-rail" aria-label="Категории кейсов">
            <button type="button" className={caseCategory==='all'?'active':''} onClick={()=>setCaseCategory('all')}>Все кейсы</button>
            {caseCategories.map(category=><button type="button" key={category} className={caseCategory===category?'active':''} onClick={()=>setCaseCategory(category)}>{category}</button>)}
          </nav>
          <div className="case-catalog-filters">
            <input className="case-catalog-search" value={caseSearch} onChange={e=>setCaseSearch(e.target.value)} placeholder="Поиск кейса…" aria-label="Поиск кейса"/>
            <div className="case-catalog-price"><input type="number" min="0" value={caseMinPrice} onChange={e=>setCaseMinPrice(e.target.value)} placeholder="Цена от"/><input type="number" min="0" value={caseMaxPrice} onChange={e=>setCaseMaxPrice(e.target.value)} placeholder="До"/></div>
            <label className="case-affordable-filter"><input type="checkbox" checked={caseAffordableOnly} onChange={e=>setCaseAffordableOnly(e.target.checked)}/> Хватает баланса</label>
            <button type="button" className="case-filter-reset" onClick={()=>{setCaseSearch('');setCaseCategory('all');setCaseMinPrice('');setCaseMaxPrice('');setCaseAffordableOnly(false);}}>Сбросить</button>
          </div>
          <div className="section-title"><span>Выбери кейс</span><small>{filteredCaseList.length} ИЗ {caseList.length}</small></div>
          <div className="case-catalog-groups">
            {groupedCaseList.map(group=>{
              const categoryCover=group.items.find(item=>item.image_url)?.image_url;
              return <section className="case-category-section" key={group.category}>
                <header className="case-category-heading">
                  {categoryCover&&<span className="case-category-cover"><img src={categoryCover} alt="" loading="lazy" decoding="async"/></span>}
                  <div><small>КОЛЛЕКЦИЯ TOKYONIX</small><h2>{group.category}</h2><span>{group.items.length} {group.items.length===1?'КЕЙС':group.items.length<5?'КЕЙСА':'КЕЙСОВ'}</span></div>
                  <i aria-hidden="true">↗</i>
                </header>
                <div className="case-grid">
                  {group.items.map(item=><button key={item.id} style={{'--case-accent':caseAccent(item.id)} as any} className={'case-card case-'+item.id+(selectedCase===item.id?' selected':'')+(item.ready?'':' case-disabled')} onClick={()=>{selectedCaseRef.current=item.id;setSelectedCase(item.id);setCaseContents(sortCaseContents(item.contents||[]));setCaseItemSearch('');setCaseItemSort('price');setCaseResult(null);setCaseReveal(false);setCaseReelItems([]);}}>
                    <span className="case-card-tag">{item.ready?'ДОСТУПЕН':'НАСТРОЙКА'}</span>
                    <div className="case-card-art"><img className="case-art-image" src={item.image_url} alt={item.name} loading="lazy" decoding="async"/></div>
                    <b className="case-card-name">{item.name}</b>
                    <span className="case-card-count">{(item.items_count||0)+' предметов'}</span>
                    <strong>{item.ready?<>{formatGold(item.price_gold)} <GoldIcon/></>:'СКОРО'}</strong>
                  </button>)}
                </div>
              </section>;
            })}
            {!filteredCaseList.length&&<div className="empty-card case-filter-empty">По этим фильтрам кейсы не найдены.</div>}
          </div>

          {selectedCase ? createPortal(<div className={"case-detail-backdrop theme-"+theme+(caseClosing?' is-closing':'')} onClick={closeSelectedCase}><div className="case-detail" role="dialog" aria-modal="true" aria-label="Выбранный кейс" onClick={e=>e.stopPropagation()}>
            <button className="case-back-button" onClick={closeSelectedCase}>← ВСЕ КЕЙСЫ</button>
            <div className={'case-static-roulette case-preview-roulette'+(caseRolling?' is-opening':'')} style={{'--case-texture':'url("'+(selectedCaseInfo?.image_url||'')+'")','--case-accent':caseAccent(selectedCase)} as any}>
              <div className="case-preview-reel" aria-hidden="true">
                <div className="case-reel-window case-preview-reel-window"><div className="case-reel-track case-preview-reel-track" ref={caseReelTrackRef}>
                  {(caseReelItems.length?caseReelItems:[...caseContents,...caseContents]).map((item,index)=><div className={'case-reel-item rarity-'+String(item.rarity||'').toLowerCase()} key={String(item.id)+'-preview-'+index}>
                    {item.image_url?<img src={item.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}
                    <b>{item.name}</b><small>{item.rarity}</small>
                  </div>)}
                </div><i className="case-reel-pointer"/><div className="case-reel-center-glow"/></div>
              </div>
              <div className="case-preview-overlay"><div><small>КЕЙС TOKYONIX</small><b>{selectedCaseInfo?.name||'Выбранный кейс'}</b><span className="case-preview-price">{formatGold(caseUnitPrice)} <GoldIcon/></span></div>{selectedCaseInfo?.image_url&&<img src={selectedCaseInfo.image_url} alt={selectedCaseInfo.name||'Кейс'} loading="eager" decoding="async"/>}</div>
              {playerGold<caseUnitPrice&&<div className="case-insufficient-overlay"><b>НЕ ХВАТАЕТ GOLD</b><small>Пополните баланс, чтобы открыть этот кейс</small></div>}
            </div>
            <div className="case-drops-heading"><b>ЧТО ВНУТРИ КЕЙСА</b><small>{visibleCaseContents.length} / {caseContents.length} ПРЕДМЕТОВ</small></div>
            <div className="case-contents-tools"><input value={caseItemSearch} onChange={e=>setCaseItemSearch(e.target.value)} placeholder="Найти предмет в кейсе…" aria-label="Поиск предметов в кейсе"/><select value={caseItemSort} onChange={e=>setCaseItemSort(e.target.value as typeof caseItemSort)} aria-label="Сортировка предметов кейса"><option value="price">По стоимости</option><option value="chance">По вероятности</option><option value="name">По названию</option></select></div>
            <div className="case-item-grid case-item-grid-all">
              {visibleCaseContents.map(item=>renderCaseItem(item))}
              {!caseContents.length&&<div className="empty-card">Пул предметов пока пуст.</div>}
              {!!caseContents.length&&!visibleCaseContents.length&&<div className="empty-card">Предметы по этому запросу не найдены.</div>}
            </div>
            <div className="case-opening-controls">
              <div className="case-quantity-control" role="group" aria-label="Количество кейсов">{[1,2,3,4,5,10].map(count=><button type="button" key={count} className={caseQuantity===count?'active':''} aria-pressed={caseQuantity===count} disabled={caseBusy} onClick={()=>setCaseQuantity(count)}>{count}×</button>)}</div>
              <label className="case-fast-toggle"><input type="checkbox" checked={caseFastOpen} disabled={caseBusy} onChange={event=>setCaseFastOpen(event.target.checked)}/><span>Быстрое открытие</span></label>
              <small>Итого: {formatGold(caseUnitPrice*caseQuantity)} GOLD</small>
            </div>
            <button className="case-open-button" disabled={!selectedCase||caseBusy||!selectedCaseInfo?.ready||!caseContents.length||playerGold<caseUnitPrice*caseQuantity} onClick={()=>void openCase()}>{caseBusy?'ОТКРЫВАЕТСЯ '+caseProgress+'/'+caseQuantity+'…':!selectedCaseInfo?.ready?'КЕЙС ЕЩЁ НЕ НАСТРОЕН':!caseContents.length?'НЕТ ПРЕДМЕТОВ':playerGold<caseUnitPrice*caseQuantity?'НЕ ХВАТАЕТ GOLD':(caseFastOpen?'БЫСТРО ОТКРЫТЬ ':'ОТКРЫТЬ ')+caseQuantity+' · '+formatGold(caseUnitPrice*caseQuantity)+' GOLD'}</button>
            {caseReveal&&createPortal(<div className={"case-opening-stage theme-"+theme} role="dialog" aria-modal="true" aria-label="Результат открытия кейса">
              {caseResult&&<div className={'case-win'+(caseSellBusy?' is-selling':'')+(caseClaimBusy?' is-claiming':'')}>
                <div className="case-win-aura"></div>
                <small>{caseBatchResults.length>1?'РЕЗУЛЬТАТЫ · '+caseBatchResults.length+' ОТКРЫТИЙ':caseResult.duplicate?'ПОВТОРНЫЙ ПРЕДМЕТ':'ТВОЯ НАГРАДА'}</small>
                {caseBatchResults.length>1?<><div className="case-batch-summary"><span>Открыто: <b>{caseBatchResults.length}</b></span><span>Повторы: <b>{caseBatchResults.filter(result=>result.duplicate).length}</b></span><span>Стоимость предметов: <b>{formatGold(caseBatchResults.reduce((sum,result)=>sum+Number(result.item?.price_gold||0),0))} GOLD</b></span></div><div className="case-batch-results">{caseBatchResults.map((result,index)=><article className={'case-batch-result rarity-'+String(result.item?.rarity||'').toLowerCase()} key={result.request_id||index}>{result.item?.image_url?<img src={result.item.image_url} alt="" decoding="async"/>:<span>✦</span>}<b>{result.item?.name}</b><small>{result.item?.rarity}{result.duplicate?' · ПОВТОР':''}</small><small className="case-batch-value">{formatGold(result.item?.price_gold||0)} GOLD</small></article>)}</div></>:<>{caseResult.item?.image_url ? <img src={caseResult.item.image_url} alt="" decoding="async" /> : <div className="case-win-art">✦</div>}<b>{caseResult.item?.name}</b><span>{caseResult.item?.rarity}</span>{caseResult.duplicate&&<em>Предмет уже был в коллекции. Компенсация: {formatGold(caseResult.compensation)} <GoldIcon/></em>}</>}
                {caseError&&<p className="case-batch-error" role="status">{caseError}</p>}
                <div className="case-win-actions">
                  <button className="case-claim-button" disabled={caseSellBusy||caseClaimBusy} onClick={(event)=>{const button=event.currentTarget;setCaseClaimBusy(true);const finish=()=>{setCaseResult(null);setCaseBatchResults([]);setCaseReveal(false);setCaseClaimBusy(false);setCaseError('');void refreshCollection();};if(window.matchMedia('(prefers-reduced-motion: reduce)').matches||typeof button.animate!=='function'){finish();return;}const animation=button.animate([{transform:'scale(1) translateY(0)'},{transform:'scale(.92) translateY(2px)'},{transform:'scale(1) translateY(0)'}],{duration:320,easing:'ease-in-out'});animation.onfinish=finish;animation.oncancel=finish;}}>{caseClaimBusy?'ЗАБИРАЕМ…':caseBatchResults.length>1?'ЗАБРАТЬ ВСЁ':caseResult.duplicate?'ЗАКРЫТЬ':'ЗАБРАТЬ'}</button>
                  {caseBatchResults.length===1&&<button className="case-sell-button" disabled={caseResult.duplicate||caseSellBusy||caseClaimBusy} onClick={()=>void sellCaseReward()}>{'ПРОДАТЬ · '+formatGold(caseResult.item?.price_gold||0)+' GOLD'}</button>}
                </div>
              </div>}</div>,document.body)}
            {caseError&&<p className="case-error">{caseError}</p>}
          </div></div>,document.body) : null}
        </>}
        {screen === 'Рынок' && <>
          <div className="marketplace-page-heading collection-page-heading"><div><small>TOKYONIX PROJECT · ITEM MARKET</small><h1>Рынок</h1><p>{marketEnabled?'Выбирай предметы, изучай цены и пополняй свою коллекцию за GOLD.':'Рынок временно закрыт владельцем проекта.'}</p></div><div className="marketplace-page-count"><b>{filteredMarketItems.length}</b><span>ТОВАРОВ</span></div></div>
          {marketError && <p className="game-error">{marketError}</p>}
          {marketBusy && <div className="market-loading">Обновляем данные…</div>}

          {marketEnabled && marketSection==='market' && <>
            <section className="market-category-section" aria-label="Категории рынка">
              <div className="market-category-heading"><div><small>КАТАЛОГ TOKYONIX</small><b>Выбери категорию</b></div><span>{filteredMarketItems.length} ПРЕДМЕТОВ</span></div>
              <div className="market-category-rail" role="group" aria-label="Категории рынка"><button type="button" className={marketCategory==='all'?'active':''} aria-pressed={marketCategory==='all'} onClick={()=>setMarketCategory('all')}>Все</button>{marketCategories.map(type=><button type="button" key={type} className={marketCategory===type?'active':''} aria-pressed={marketCategory===type} onClick={()=>setMarketCategory(type)}>{({weapon_skin:'Оружие',knife_skin:'Ножи',glove_skin:'Перчатки',charm:'Брелоки',sticker:'Стикеры'} as Record<string,string>)[type]||type}</button>)}</div>
            </section>
            <div className="market-filter-panel">
              <input className="market-search" value={marketSearch} onChange={e=>setMarketSearch(e.target.value)} placeholder="Поиск предметов…" aria-label="Поиск предметов"/>
              <div className="market-filter-row"><select value={marketSort} onChange={e=>setMarketSort(e.target.value as typeof marketSort)} aria-label="Сортировка"><option value="popular">По популярности</option><option value="cheap">Сначала дешёвые</option><option value="expensive">Сначала дорогие</option><option value="az">По алфавиту: А → Я</option><option value="za">По алфавиту: Я → А</option><option value="new">Сначала новые</option></select></div>
              <div className="market-price-range"><input type="number" min="0" value={marketMinPrice} onChange={e=>setMarketMinPrice(e.target.value)} placeholder="Цена от"/><input type="number" min="0" value={marketMaxPrice} onChange={e=>setMarketMaxPrice(e.target.value)} placeholder="Цена до"/><button onClick={()=>{setMarketMinPrice('');setMarketMaxPrice('');setMarketCategory('all');setMarketSearch('');setMarketSort('popular');}}>Сбросить</button></div>
              <small>Найдено предметов: {filteredMarketItems.length} · Сортировка и фильтры не меняют серверные цены</small>
            </div>
            <div className="market-grid">{visibleMarketItems.map(item=><article className={'market-item rarity-'+String(item.rarity||'').toLowerCase()} key={item.id} style={{'--item-rarity':String(item.rarity_color||'#8bd5ff')} as React.CSSProperties}>
            <div className="market-item-art">{item.image_url ? <img src={item.image_url} alt="" loading="lazy" decoding="async"/> : <span>✦</span>}</div>
            <div className="market-item-info"><small>{item.rarity || item.type}</small><b>{item.name}</b><p>{item.description || 'Предмет TOKYONIX'}</p><strong>{formatGold(item.price_gold)} <GoldIcon/></strong></div>
            <button disabled={marketBusy || item.owned} className={item.owned?'market-action owned':'market-action'} onClick={()=>void buyMarketItem(Number(item.id))}>{item.owned?'Уже куплено':'Купить'}</button>
          </article>)}</div>{filteredMarketItems.length>visibleMarketItems.length&&<div className="market-load-more-wrap"><button className="small-action" onClick={()=>setMarketVisibleCount(count=>Math.min(count+24,filteredMarketItems.length))}>Показать ещё · {filteredMarketItems.length-visibleMarketItems.length}</button></div>}{filteredMarketItems.length===0&&<div className="empty-card">По заданным фильтрам предметы не найдены.</div>}</>}
          {false && marketSection==='auction' && <>
            <div className="economy-form"><b>Выставить предмет на аукцион</b><label>Предмет из инвентаря<select value={auctionItemId} onChange={e=>setAuctionItemId(e.target.value)}><option value="">Выбери предмет</option>{inventoryItems.filter(i=>i.auction_available).map(i=><option key={i.id} value={i.id}>{i.name}</option>)}</select></label><div className="economy-form-row"><label>Стартовая цена GOLD<input type="number" min="10000" value={auctionStart} onChange={e=>setAuctionStart(e.target.value)}/></label><label>Срок<select value={auctionHours} onChange={e=>setAuctionHours(e.target.value)}><option value="1">1 час</option><option value="6">6 часов</option><option value="12">12 часов</option><option value="24">24 часа</option><option value="48">48 часов</option><option value="72">72 часа</option></select></label></div><button className="primary-action" disabled={marketBusy||!auctionItemId} onClick={()=>void auctionAction('create',{item_id:Number(auctionItemId),starting_price:Number(auctionStart),hours:Number(auctionHours)})}>Выставить на аукцион</button><small>Минимальная стартовая цена — 10 000 GOLD. Пока на предмет нет ставок, его можно снять.</small></div>
            <div className="section-title"><span>Активные аукционы</span><button className="small-action" onClick={()=>void refreshEconomy()}>Обновить</button></div>
            {auctionListings.length?auctionListings.map(a=><article className="economy-list-row" key={a.id}>{a.image_url?<img src={a.image_url} alt="" loading="lazy"/>:<span className="economy-art">✦</span>}<div><b>{a.name}</b><small>Продавец · #{a.seller_id} · до {formatDate(a.ends_at)}</small><strong>Текущая ставка: {formatGold(a.current_bid||a.starting_price)} GOLD</strong></div><div className="economy-actions">{a.seller_id===player?.id?<button className="admin-danger" disabled={marketBusy||a.has_bid} onClick={()=>void auctionAction('cancel',{listing_id:Number(a.id)})}>Снять</button>:<button className="market-action" disabled={marketBusy} onClick={()=>{const bid=window.prompt('Введи ставку не ниже '+formatGold(Math.max(Number(a.starting_price),Number(a.current_bid)+1))+' GOLD');if(bid&&/^\\d+$/.test(bid))void auctionAction('bid',{listing_id:Number(a.id),bid:Number(bid)});}}>Сделать ставку</button>}</div></article>):<div className="empty-card">Активных аукционов пока нет.</div>}
          </>}
          {false && marketSection==='trades' && <>
            <div className="notice">Чтобы предложить обмен, открой профиль игрока во вкладке «Люди» и выбери предметы из доступной коллекции.</div>
            <div className="section-title"><span>Мои предложения</span><button className="small-action" onClick={()=>void refreshEconomy()}>Обновить</button></div>
            {tradeOffers.length?tradeOffers.map(o=><article className="economy-list-row trade-row" key={o.id}><div className="trade-copy"><b>{o.offered_name} ⇄ {o.requested_name}</b><small>{o.incoming?'От игрока':'Для игрока'} #{o.incoming?o.from_player:o.to_player} · {o.status==='pending'?'Ожидает':o.status==='accepted'?'Принят':o.status==='rejected'?'Отклонён':'Отменён'}</small></div>{o.status==='pending'&&<div className="economy-actions">{o.incoming?<><button className="admin-action" onClick={()=>void tradeAction('accept',{offer_id:Number(o.id)})}>Принять</button><button className="admin-danger" onClick={()=>void tradeAction('reject',{offer_id:Number(o.id)})}>Отклонить</button></>:<button className="admin-danger" onClick={()=>void tradeAction('cancel',{offer_id:Number(o.id)})}>Отменить</button>}</div>}</article>):<div className="empty-card">Предложений пока нет.</div>}
          </>}
          <div className="notice"><b>Защита сделок.</b> Сервер проверяет владельцев предметов, блокирует одновременную продажу и обмен одного предмета и возвращает перебитые ставки на баланс.</div>
        </>}


      </>}
    </section>
    <footer className="project-footer">
      <div className="project-footer-brand">
        <span className="project-footer-logo"><img src="https://i.ibb.co/fzMQsnkd/Gemini-Generated-Image-b0gc5rb0gc5rb0gc.png" alt="TOKYONIX PROJECT" loading="lazy" decoding="async"/></span>
        <div><b>TOKYONIX PROJECT</b><small>CASE OPENING · ITEM MARKET · GAMES</small></div>
      </div>
      <div className="project-footer-links" aria-label="Разделы проекта">
        <button type="button" onClick={()=>setScreen('Кейсы')}>Кейсы</button>
        <button type="button" onClick={()=>setScreen('Апгрейд')}>Апгрейд</button>
        <button type="button" onClick={()=>setScreen('Рынок')}>Рынок</button>
        <button type="button" onClick={()=>setScreen('Профиль')}>Профиль</button>
      </div>
      <div className="project-footer-note">
        <span>18+ · Только для совершеннолетних</span>
        <p>GOLD — внутренняя игровая валюта TOKYONIX. Она не является реальными деньгами и не переводится за пределы проекта.</p>
        <small>© 2026 TOKYONIX PROJECT</small>
      </div>
    </footer>
  </main>;
}

