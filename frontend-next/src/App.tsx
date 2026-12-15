import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { gsap } from 'gsap';
import MotionStage from './MotionStage';
import ScrollMotionBlur from './ScrollMotionBlur';
import GameScene from './GameScene';
import { getTelegramInitData, postApi, type LoginResponse, type ProfileResponse, type Transaction } from './api';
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
type Screen = typeof screens[number] | 'Игры' | 'Игроки' | 'Чат' | 'Админка' | 'Апгрейд';
type AdminSection = 'home' | 'promos' | 'players' | 'cases' | 'market';
type AdminCaseTab = 'availability' | 'odds';
type LoadState = 'loading' | 'ready' | 'locked' | 'error';
type ThemeKey = 'default' | 'winter';
type GameKey = 'slots' | 'roulette' | 'dice' | 'coin' | 'blackjack' | 'crash';

const formatGold = (value: string | number) => new Intl.NumberFormat('ru-RU').format(Number(value || 0));
const GoldIcon = ({className=''}: {className?:string}) => <img className={'gold-currency-icon '+className} src="https://assets.knifedrop.win/img/gold.webp" alt="GOLD" title="GOLD" loading="lazy" decoding="async"/>;
const CASE_ACCENTS:Record<string,string> = {starter:'#7669f5',premium:'#d7a84c',elite:'#f4c85a',abyss:'#16b8c5',frost:'#8bdcff',phantom:'#8e63e6',blaze:'#ff6a32',blood:'#e32f4f',blizzard:'#c2efff',relic:'#b77c48',apex:'#43c9c5',ronin:'#d14d4d',pharaoh:'#e9b64d',cosmic:'#9460e8',carbon:'#7b202b',shadow:'#4f5b7a',leviathan:'#287da8',cyber:'#37c9bb',reactor:'#ff8738',venom:'#80c83e'};
const caseAccent = (id:string) => CASE_ACCENTS[id] || '#8bd5ff';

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
  const [blur, setBlur] = useState<boolean>(() => { try { return localStorage.getItem('tokyonix-next-blur') !== '0'; } catch { return true; } });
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
  const [game, setGame] = useState<GameKey>('slots');
  const [bet, setBet] = useState('100');
  const [choice, setChoice] = useState('red');
  const [gameBusy, setGameBusy] = useState(false);
  const [gameError, setGameError] = useState('');
  const [gameResult, setGameResult] = useState<Record<string, any> | null>(null);
  const [crashState, setCrashState] = useState<Record<string,any>|null>(null);
  const crashAnchor = useRef(0);
  const [marketItems, setMarketItems] = useState<Record<string, any>[]>(() => readCacheSync('market', []));
  const [marketEnabled, setMarketEnabled] = useState(true);
  const [caseList,setCaseList]=useState<Record<string,any>[]>([]);
  const [liveDrops,setLiveDrops]=useState<Record<string,any>[]>([]);
  const [caseContents,setCaseContents]=useState<Record<string,any>[]>([]);
  const [caseReelItems,setCaseReelItems]=useState<Record<string,any>[]>([]);
  const caseReelTrackRef=useRef<HTMLDivElement|null>(null);
  const [caseBusy,setCaseBusy]=useState(false);
  const [caseRolling,setCaseRolling]=useState(false);
  const [caseError,setCaseError]=useState('');
  const [caseResult,setCaseResult]=useState<Record<string,any>|null>(null);
  const [caseReveal,setCaseReveal]=useState(false);
  const [caseSellBusy,setCaseSellBusy]=useState(false);
  const [caseClaimBusy,setCaseClaimBusy]=useState(false);
  const [selectedCase,setSelectedCase]=useState('');
  const selectedCaseRef=useRef('');
  const [marketSort, setMarketSort] = useState<'popular'|'cheap'|'expensive'|'az'|'za'|'new'>('popular');
  const [marketSearch, setMarketSearch] = useState('');
  const [marketCategory, setMarketCategory] = useState('all');
  const [marketMinPrice, setMarketMinPrice] = useState('');
  const [marketMaxPrice, setMarketMaxPrice] = useState('');
  const [inventoryItems, setInventoryItems] = useState<Record<string, any>[]>(() => readCacheSync('inventory', []));
  const [inventoryOpen,setInventoryOpen]=useState(false);
  const [upgradeSource,setUpgradeSource]=useState<Record<string,any>|null>(null);
  const [upgradeTargets,setUpgradeTargets]=useState<Record<string,any>[]>([]);
  const [upgradeTargetId,setUpgradeTargetId]=useState('');
  const [upgradeBusy,setUpgradeBusy]=useState(false);
  const [upgradeMessage,setUpgradeMessage]=useState('');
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
    const initData = getTelegramInitData();
    if (!initData) {
      setLoadState('error');
      setError('Не удалось получить данные Telegram. Открой TOKYONIX NEXT через кнопку бота в Telegram.');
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
  useEffect(()=>{
    if(loadState!=='ready'||!appActive)return;
    void refreshLiveDrops();
    const timer=window.setInterval(()=>void refreshLiveDrops(),5000);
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
    setCaseBusy(true);setCaseRolling(true);setCaseError('');setCaseReveal(false);
    // Show a real preview reel immediately; the server decides the reward in parallel.
    const preview=[...caseContents];
    for(let index=preview.length-1;index>0;index--){const swap=Math.floor(Math.random()*(index+1));[preview[index],preview[swap]]=[preview[swap],preview[index]];}
    setCaseReelItems([...preview,...preview]);
    setCaseResult({pending:true});
    const requestId='case-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,12);
    try{
      const result=await postApi<Record<string,any>>('/api/cases/open',initData,{engine:'next',case_id:selectedCase,requestId});
      void refreshLiveDrops();
      const pool=caseContents.filter(item=>Number(item.id)!==Number(result.item?.id));
      for(let index=pool.length-1;index>0;index--){const swap=Math.floor(Math.random()*(index+1));[pool[index],pool[swap]]=[pool[swap],pool[index]];}
      const stopIndex=Math.min(27,pool.length);
      const reel=[...pool.slice(0,stopIndex),result.item,...pool.slice(stopIndex)];
      setCaseReelItems(reel);setCaseResult({...result,request_id:requestId});
      await new Promise<void>(resolve=>requestAnimationFrame(()=>resolve()));
      await new Promise<void>(resolve=>requestAnimationFrame(()=>resolve()));
      const track=caseReelTrackRef.current;
      if(track&&track.children.length>stopIndex){
        const winningCard=track.children[stopIndex] as HTMLElement;
        const reelWindow=track.parentElement;
        if(winningCard&&reelWindow){
          const cardRect=winningCard.getBoundingClientRect();
          const windowRect=reelWindow.getBoundingClientRect();
              const targetX=windowRect.left+windowRect.width/2-(cardRect.left+cardRect.width/2);
          gsap.killTweensOf(track);
          gsap.set(track,{x:0,force3D:true});
          await new Promise<void>(resolve=>gsap.to(track,{x:targetX,duration:window.matchMedia('(prefers-reduced-motion: reduce)').matches?0.9:5.2,ease:'power3.out',overwrite:true,onComplete:resolve}));
        }
      }
      setCaseRolling(false);setCaseReveal(true);
      const balance=String(result.balance||'').replace(/^G/,'');
      setProfile(current=>current?.player?({...current,player:{...current.player,gold:balance}}):current);
      void refreshCases();
      void refreshCollection();
    }catch(err){
      setCaseError(err instanceof Error?err.message:'Не удалось открыть кейс.');
      setCaseRolling(false);setCaseResult(null);setCaseReelItems([]);
    }finally{setCaseBusy(false);}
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
  useEffect(() => { void loadAccount(); }, [loadAccount]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-theme', theme); } catch { /* storage may be unavailable in Telegram WebView */ } }, [theme]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-blur', blur ? '1' : '0'); } catch {} }, [blur]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-particles', particles ? '1' : '0'); } catch {} }, [particles]);
  useEffect(() => { try { localStorage.setItem('tokyonix-next-sounds', soundEnabled ? '1' : '0'); } catch {} }, [soundEnabled]);
  useEffect(() => { if (screen === 'Рынок' && loadState === 'ready' && appActive) { void refreshMarket(); void refreshEconomy(); } }, [screen, loadState, appActive, refreshMarket, refreshEconomy]);
  useEffect(() => { if (screen === 'Апгрейд' && loadState === 'ready' && appActive) void refreshCollection(); }, [screen, loadState, appActive, refreshCollection]);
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
  const equipInventoryItem = async (itemId:number,action:'equip'|'unequip') => {
    const initData=getTelegramInitData(); if(!initData)return;
    setMarketBusy(true); setMarketError('');
    try {
      await postApi('/api/inventory/equip',initData,{item_id:itemId,action});
      await refreshMarket();
      const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);
      setProfile(fresh);
    } catch(err) { setMarketError(err instanceof Error ? err.message : 'Не удалось изменить предмет.'); }
    finally { setMarketBusy(false); }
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
    gsap.fromTo('.screen-content', { opacity: 0, y: 22, scale: .992, filter: 'blur(7px)' }, { opacity: 1, y: 0, scale: 1, filter: 'blur(0px)', duration: .72, ease: 'power3.out', clearProps: 'transform,filter' });
  }, [screen, loadState]);

  const player = profile?.player;
  const playerGold = Number(String(player?.gold||0).replace(/^G/i,''))||0;
  const selectedCaseInfo = caseList.find(item=>item.id===selectedCase);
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
  const marketCategories = [...new Set(marketItems.filter(item=>['weapon_skin','knife_skin','glove_skin','charm','sticker'].includes(String(item.type||''))).map(item=>String(item.type||'other')))].sort();
  const filteredMarketItems = marketItems.filter(item => {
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
  });
  const refreshCrash = useCallback(async () => {
    const initData=getTelegramInitData(); if(!initData)return;
    try {
      const state=await postApi<Record<string,any>>('/api/crash/state',initData);
      crashAnchor.current=performance.now();
      setCrashState(state);
    } catch(err) { setGameError(err instanceof Error ? err.message : 'Не удалось получить состояние Crash.'); }
  },[]);
  useEffect(()=>{
    if(screen!=='Игры' || game!=='crash' || loadState!=='ready' || !appActive)return;
    void refreshCrash();
    const timer=window.setInterval(()=>void refreshCrash(),1000);
    return ()=>window.clearInterval(timer);
  },[screen,game,loadState,appActive,refreshCrash]);
  const placeCrashBet = async () => {
    const initData=getTelegramInitData(), amount=Number(bet);
    if(!initData || !Number.isSafeInteger(amount) || amount<=0){setGameError('Укажи корректную ставку в GOLD.');return;}
    setGameBusy(true);setGameError('');
    try {
      const requestId='next-crash-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,12);
      await postApi('/api/crash/bet',initData,{bet:amount,requestId});
      await refreshCrash();
      const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);setProfile(fresh);
    } catch(err){setGameError(err instanceof Error?err.message:'Не удалось поставить ставку.');}
    finally{setGameBusy(false);}
  };
  const cashoutCrash = async () => {
    const initData=getTelegramInitData();
    if(!initData || !crashState || crashState.status!=='running' || !crashState.bet || crashState.bet.status!=='pending')return;
    const clickElapsed=Number(crashState.elapsed||0)+Math.max(0,(performance.now()-crashAnchor.current)/1000);
    setGameBusy(true);setGameError('');
    try {
      const result=await postApi<Record<string,any>>('/api/crash/cashout',initData,{roundId:crashState.round_id,clickElapsed});
      setGameResult(result);
      const fresh=await postApi<ProfileResponse>('/api/profile/stats',initData);setProfile(fresh);
      await refreshCrash();
    } catch(err){setGameError(err instanceof Error?err.message:'Не удалось вывести ставку.');await refreshCrash();}
    finally{setGameBusy(false);}
  };
  const playGame = async () => {
    if(game==='crash')return;
    const initData = getTelegramInitData();
    const amount = Number(bet);
    if (!initData || !Number.isSafeInteger(amount) || amount <= 0) { setGameError('Укажи корректную ставку в GOLD.'); return; }
    setGameBusy(true); setGameError(''); setGameResult(null);
    try {
      const requestId = 'next-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 14);
      const result = game === 'slots'
        ? await postApi<Record<string, any>>('/api/slots/play', initData, { bet: amount, requestId })
        : await postApi<Record<string, any>>('/api/games/play', initData, { game, bet: amount, choice: game === 'blackjack' ? 'play' : choice, requestId });
      setGameResult(result);
      setGameBusy(false);
      setProfile(current => current?.player ? ({ ...current, player: { ...current.player, gold: String(result.balance), xp: result.xp ?? current.player.xp, level: result.level ?? current.player.level } }) : current);
      void Promise.all([postApi<ProfileResponse>('/api/profile/stats', initData), postApi<{transactions:Transaction[]}>('/api/transactions', initData)])
        .then(([freshProfile, history]) => { setProfile(freshProfile); setTransactions(history.transactions || []); })
        .catch(() => { /* Keep server-confirmed result and local balance visible. */ });
    } catch (err) { setGameError(err instanceof Error ? err.message : 'Не удалось сыграть.'); }
    finally { setGameBusy(false); }
  };

  return <main className={'app-shell app-enter theme-' + theme} onClickCapture={handleUiSound}>
    <ScrollMotionBlur enabled={blur && appActive} />
    <MotionStage enabled={particles && appActive} theme={theme} />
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
        <div className={'profile-menu-panel'+(profileMenuOpen?' is-open':'')} role="menu" aria-label="Меню аккаунта" aria-hidden={!profileMenuOpen}>
          <div className="profile-menu-identity"><span className="profile-menu-avatar">{player?.avatar?<img src={player.avatar} alt=""/>:'✦'}</span><span><b>{player?.first_name||player?.username||'Твой профиль'}</b><small>{player?.id?'Игровой ID · '+player.id:'Аккаунт TOKYONIX'}</small></span></div>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} onClick={()=>openProfileMenuDestination('profile')}><span>◉</span>Профиль</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} className="profile-menu-balance-item" onClick={()=>openProfileMenuDestination('balance')}><span>＋</span>Пополнить баланс</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} onClick={()=>openProfileMenuDestination('promo')}><span>◇</span>Промокод</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} onClick={()=>openProfileMenuDestination('settings')}><span>⚙</span>Настройки</button>
          <button type="button" role="menuitem" tabIndex={profileMenuOpen?0:-1} className="profile-menu-updates" onClick={()=>openProfileMenuDestination('updates')}><span>↻</span>Обновления</button>
        </div>
      </div>
    </header>
    {promoModalOpen && createPortal(<div className={"promo-modal-backdrop theme-"+theme} role="presentation" onClick={()=>setPromoModalOpen(false)}><section className="promo-modal" role="dialog" aria-modal="true" aria-label="Активация промокода" onClick={e=>e.stopPropagation()}><div className="promo-modal-head"><div><small>TOKYONIX PROJECT</small><b>Промокод</b></div><button type="button" aria-label="Закрыть окно промокода" onClick={()=>setPromoModalOpen(false)}>×</button></div><p>Введи промокод, чтобы получить награду на баланс.</p><div className="promo-modal-form"><input autoComplete="off" value={promoCode} maxLength={40} onChange={e=>setPromoCode(e.target.value.toUpperCase())} placeholder="Введи промокод"/><button type="button" disabled={!promoCode.trim()} onClick={()=>void redeemPromo()}>Активировать</button></div>{promoMessage&&<small className="promo-modal-message">{promoMessage}</small>}</section></div>,document.body)}
    {loadState==='ready' && <section className="global-live-drops" aria-label="LIVE DROP">
      <div className="global-live-drops-head"><span className="live-drops-indicator"/><b>LIVE DROP</b></div>
      <div className="global-live-drops-track">
        {liveDrops.length ? liveDrops.map((drop,index)=>{
          const dropId=String(drop.id||drop.created_at||index);
          const playerName=drop.player_name||'Игрок';
          const rarityColor=String(drop.item?.rarity_color||'#a58aff');
          return <div className="global-live-drop-card" key={dropId}
            aria-label={`Дроп ${drop.item?.name||'Предмет'}. Игрок ${playerName}, ID ${drop.player_id||0}.`}
            style={{'--drop-rarity-color':rarityColor,'--drop-rarity-background':drop.item?.rarity_background||'linear-gradient(145deg,#191a29,#11121d)'} as React.CSSProperties}>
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

    <section key={`${loadState}-${screen}`} className={blur ? 'screen-content scroll-blur-enabled' : 'screen-content'}>
      {loadState === 'loading' && <div className="app-loading-skeleton" aria-hidden="true"><span className="skeleton-heading"/><span className="skeleton-subheading"/><div className="skeleton-case-grid"><i/><i/><i/><i/></div></div>}
      {loadState === 'locked' && <div className="state-card locked-state"><div className="intro-emblem"><img src="https://i.ibb.co/fzMQsnkd/Gemini-Generated-Image-b0gc5rb0gc5rb0gc.png" alt="TOKYONIX PROJECT" /><span className="intro-ring intro-ring-one"/><span className="intro-ring intro-ring-two"/></div><b>Приложение временно закрыто</b><p>Владелец TOKYONIX PROJECT включил режим блокировки. Попробуй зайти позже.</p></div>}
      {loadState === 'error' && <div className="state-card"><b>Не удалось открыть аккаунт</b><p>{error}</p><button className="primary-action" onClick={() => void loadAccount()}>Повторить подключение</button></div>}

      {loadState === 'ready' && <>

        {screen === 'Апгрейд' && <>
          <div className="upgrade-page-intro"><div><small>TOKYONIX PROJECT · UPGRADE ARENA</small><h1>АПГРЕЙД СКИНОВ</h1><p>Выбери свой предмет, затем цель выше по редкости. Колесо покажет запуск, а шанс и результат определяет сервер.</p></div><div className="upgrade-page-balance"><small>ТВОЙ ИНВЕНТАРЬ</small><b>{inventoryItems.filter(item=>['weapon_skin','knife_skin'].includes(String(item.type||''))).length}</b><span>ДОСТУПНЫХ СКИНОВ</span></div></div>
          <section className={'upgrade-wheel-panel'+(upgradeBusy?' is-spinning':'')}>
            <div className="upgrade-wheel-stage"><div className="upgrade-wheel-aura"></div><div className="upgrade-wheel-pointer"></div><div className="upgrade-wheel-rotor"><div className="upgrade-wheel-ticks"></div><div className="upgrade-wheel-inner"><b>T</b><small>TOKYONIX</small></div></div><div className="upgrade-wheel-orbit upgrade-wheel-orbit-a"></div><div className="upgrade-wheel-orbit upgrade-wheel-orbit-b"></div></div>
            <div className="upgrade-wheel-caption"><b>{upgradeBusy?'АПГРЕЙД В ПРОЦЕССЕ':upgradeSource?'ВЫБЕРИ ЦЕЛЬ':'АРЕНА ГОТОВА'}</b><span>{upgradeBusy?'Колесо определяет момент результата':upgradeSource?'Выбери карточку скина, который хочешь получить':'Колесо вращается · стрелка фиксирует сектор'}</span></div>
          </section>
          <section className="upgrade-select-section">
            <div className="upgrade-select-heading"><div><small>ШАГ 01</small><b>ВЫБЕРИ СВОЙ СКИН</b><span>Предметы из твоего инвентаря</span></div><em>{inventoryItems.filter(item=>['weapon_skin','knife_skin'].includes(String(item.type||''))).length} КАРТОЧЕК</em></div>
            <div className="upgrade-skin-grid">
              {inventoryItems.filter(item=>['weapon_skin','knife_skin'].includes(String(item.type||''))).map(item=><button type="button" key={item.id} className={'upgrade-skin-card source-card'+(String(upgradeSource?.id)===String(item.id)?' selected':'')} disabled={upgradeBusy} onClick={()=>void openUpgrade(item)}>
                <span className="upgrade-skin-rarity">{item.rarity||'SKIN'}</span><div className="upgrade-skin-art">{item.image_url?<img src={item.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}</div><b>{item.skin_name||item.name}</b><small>{item.type==='knife_skin'?'НОЖ':'ОРУЖИЕ'}</small><i>{String(upgradeSource?.id)===String(item.id)?'ВЫБРАНО':'ВЫБРАТЬ'}</i>
              </button>)}
              {!inventoryItems.some(item=>['weapon_skin','knife_skin'].includes(String(item.type||'')))&&<div className="empty-card">В инвентаре пока нет скинов для апгрейда. Сначала получи оружие или нож из кейса.</div>}
            </div>
          </section>
          {upgradeSource && <>
            <div className="upgrade-flow-selected"><div className="upgrade-flow-line"></div><span>ИСХОДНЫЙ ПРЕДМЕТ</span><b>{upgradeSource.skin_name||upgradeSource.name}</b><small>{upgradeSource.rarity||'Скин'} · готов к апгрейду</small></div>
            <section className="upgrade-select-section upgrade-target-section">
              <div className="upgrade-select-heading"><div><small>ШАГ 02</small><b>ВЫБЕРИ ЦЕЛЕВОЙ СКИН</b><span>Доступные предметы выше по редкости</span></div><em>{upgradeTargets.length} ЦЕЛЕЙ</em></div>
              {upgradeMessage&&!upgradeTargets.length&&<p className="upgrade-inline-message">{upgradeMessage}</p>}
              <div className="upgrade-skin-grid">
                {upgradeTargets.map(target=><button type="button" key={target.id} className={'upgrade-skin-card target-card'+(upgradeTargetId===String(target.id)?' selected':'')} disabled={upgradeBusy} onClick={()=>setUpgradeTargetId(String(target.id))}>
                  <span className="upgrade-skin-rarity">{target.rarity||'SKIN'}</span><div className="upgrade-skin-art">{target.image_url?<img src={target.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}</div><b>{target.name}</b><small>{target.type==='knife_skin'?'НОЖ':'ОРУЖИЕ'}</small><i>{target.chance_percent}% ШАНСА</i>
                </button>)}
              </div>
              {upgradeTargets.length>0&&<div className="upgrade-launch-panel">
                <div className="upgrade-launch-chance"><small>ВЕРОЯТНОСТЬ УСПЕХА</small><b>{upgradeTargets.find(target=>String(target.id)===upgradeTargetId)?.chance_percent??0}%</b></div>
                <div className="upgrade-launch-copy"><b>{upgradeTargets.find(target=>String(target.id)===upgradeTargetId)?.name||'ЦЕЛЬ НЕ ВЫБРАНА'}</b><span>При неудаче исходный предмет будет потерян. Шанс рассчитан сервером.</span></div>
                <button type="button" className="upgrade-launch-button" disabled={!upgradeTargetId||upgradeBusy} onClick={()=>void runUpgrade()}>{upgradeBusy?'КОЛЕСО ВРАЩАЕТСЯ…':'ЗАПУСТИТЬ АПГРЕЙД ↗'}</button>
              </div>}
            </section>
          </>}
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
          <div className="setting-row"><div><b>Motion Blur</b><small>Направленный след при прокрутке экрана</small></div><button className={blur?'setting-toggle on':'setting-toggle'} onClick={()=>setBlur(v=>!v)}>{blur?'Вкл':'Выкл'}</button></div>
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
          <p className="lead">Твой профиль участника TOKYONIX PROJECT: прогресс, инвентарь и персональные достижения.</p>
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
          <div className="section-title"><span>Прогресс участника</span><small>PROJECT PROFILE</small></div>
          <div className="profile-progress-grid">
            <div><span className="profile-progress-icon">✦</span><small>УРОВЕНЬ</small><b>{formatGold(player.level||1)}</b><em>Текущий ранг</em></div>
            <div><span className="profile-progress-icon">⌁</span><small>ОПЫТ</small><b>{formatGold(player.xp||0)}</b><em>Очки прогресса</em></div>
            <div><span className="profile-progress-icon">◇</span><small>ИНВЕНТАРЬ</small><b>{formatGold(inventoryItems.length)}</b><em>Предметов собрано</em></div>
            
          </div>
          <div className="profile-inventory-launch"><div><b>Инвентарь TOKYONIX</b><small>{inventoryItems.length} ПРЕДМЕТОВ</small></div><button className="primary-action" onClick={()=>setInventoryOpen(true)}>ОТКРЫТЬ ИНВЕНТАРЬ ↗</button></div>
          
          {inventoryOpen && createPortal(<div className="inventory-modal-backdrop" role="presentation" onClick={()=>setInventoryOpen(false)}><section className="inventory-modal" role="dialog" aria-modal="true" aria-label="Инвентарь TOKYONIX" onClick={e=>e.stopPropagation()}>
            <div className="inventory-modal-head"><div><small>TOKYONIX PROJECT</small><b>Твой инвентарь</b><span>{inventoryItems.length} предметов</span></div><button type="button" aria-label="Закрыть инвентарь" onClick={()=>setInventoryOpen(false)}>×</button></div>
            {marketError && <p className="game-error">{marketError}</p>}
            <div className="profile-inventory-grid">{inventoryItems.length ? inventoryItems.map(item=><article className="profile-inventory-item" key={item.id}>{item.image_url ? <div className="profile-inventory-art"><img src={item.image_url} alt="" loading="lazy" decoding="async"/></div> : null}<b className="profile-inventory-name">{item.skin_name||item.name}</b><div className="inventory-item-actions"><button type="button" className={item.equipped?'inventory-toggle equipped':'inventory-toggle'} disabled={marketBusy} onClick={()=>void equipInventoryItem(Number(item.id),item.equipped?'unequip':'equip')}>{item.equipped?'Снять':'Надеть'}</button></div></article>) : <div className="empty-card">Инвентарь пока пуст. Открывай кейсы, чтобы получить первые предметы.</div>}</div>
          </section></div>,document.body)}
        </> : <div className="state-card"><b>Загружаем профиль</b><p>Получаем баланс и данные аккаунта с сервера.</p><button className="primary-action" onClick={()=>void refreshProfile()}>Обновить профиль</button></div>)}


        {screen === 'Кейсы' && <>
          <p className="lead">Открывай кейсы, собирай редкие предметы и пополняй коллекцию. Каждый результат выбирается сервером и сразу попадает в инвентарь.</p>
          <div className="case-hero">
            <div className="case-hero-copy"><small>TOKYONIX CASE COLLECTION</small><b>20 уникальных кейсов</b><span>Каждый контейнер имеет собственный визуал и отдельный пул предметов. Шансы рассчитываются сервером.</span></div>
            <div className="case-hero-art">{selectedCase ? <img src={caseList.find(x=>x.id===selectedCase)?.image_url||''} alt="" loading="eager" decoding="async"/> : <span className="case-hero-placeholder">ВЫБЕРИ КЕЙС</span>}</div>
          </div>
          <div className="section-title"><span>Выбери кейс</span><small>{caseList.length} КЕЙСОВ</small></div>
          <div className="case-grid">
            {caseList.map(item=><button key={item.id} style={{'--case-accent':caseAccent(item.id)} as any} className={'case-card case-'+item.id+(selectedCase===item.id?' selected':'')+(item.ready?'':' case-disabled')} onClick={()=>{selectedCaseRef.current=item.id;setSelectedCase(item.id);setCaseContents(sortCaseContents(item.contents||[]));setCaseResult(null);setCaseReveal(false);setCaseReelItems([]);}}>
              <span className="case-card-tag">{item.ready?'ДОСТУПЕН':'НАСТРОЙКА'}</span>
              <div className="case-card-art"><img className="case-art-image" src={item.image_url} alt={item.name} loading="lazy" decoding="async"/></div>
              <b className="case-card-name">{item.name}</b>
              <span className="case-card-count">{(item.items_count||0)+' предметов'}</span>
              <strong>{item.ready?<>{formatGold(item.price_gold)} <GoldIcon/></>:'СКОРО'}</strong>
            </button>)}
          </div>

          {selectedCase ? createPortal(<div className={"case-detail-backdrop theme-"+theme} onClick={()=>{if(!caseBusy){selectedCaseRef.current='';setSelectedCase('');setCaseContents([]);setCaseResult(null);setCaseReveal(false);setCaseReelItems([]);}}}><div className="case-detail" role="dialog" aria-modal="true" aria-label="Выбранный кейс" onClick={e=>e.stopPropagation()}>
            <button className="case-back-button" onClick={()=>{if(caseBusy)return;selectedCaseRef.current='';setSelectedCase('');setCaseContents([]);setCaseResult(null);setCaseReveal(false);setCaseReelItems([]);}}>← ВСЕ КЕЙСЫ</button>
            <div className="case-detail-heading"><div><small>КЕЙС · {selectedCaseInfo?.name||'TOKYONIX'}</small><h2>{selectedCaseInfo?.name||'Выбранный кейс'}</h2><span>{caseContents.length} ПРЕДМЕТОВ · {formatGold(selectedCaseInfo?.price_gold||0)} GOLD</span></div></div>
            <div className="case-static-roulette case-preview-roulette" style={{'--case-texture':'url("'+(selectedCaseInfo?.image_url||'')+'")','--case-accent':caseAccent(selectedCase)} as any}>
              <div className="case-preview-reel" aria-hidden="true">
                <div className="case-reel-window case-preview-reel-window"><div className="case-reel-track case-preview-reel-track">
                  {[...caseContents,...caseContents].map((item,index)=><div className={'case-reel-item rarity-'+String(item.rarity||'').toLowerCase()} key={String(item.id)+'-preview-'+index}>
                    {item.image_url?<img src={item.image_url} alt="" loading="lazy" decoding="async"/>:<span>✦</span>}
                    <b>{item.name}</b><small>{item.rarity}</small>
                  </div>)}
                </div><i className="case-reel-pointer"/><div className="case-reel-center-glow"/></div>
              </div>
              <div className="case-preview-overlay"><div><small>КЕЙС TOKYONIX</small><b>{selectedCaseInfo?.name||'Выбранный кейс'}</b></div>{selectedCaseInfo?.image_url&&<img src={selectedCaseInfo.image_url} alt={selectedCaseInfo.name||'Кейс'} loading="eager" decoding="async"/>}</div>
              {playerGold<Number(selectedCaseInfo?.price_gold||0)&&<div className="case-insufficient-overlay"><b>НЕ ХВАТАЕТ GOLD</b><small>Пополните баланс, чтобы открыть этот кейс</small></div>}
            </div>
            <div className="case-drops-heading"><b>ДРОП КЕЙСА</b><small>{caseContents.length} ПРЕДМЕТОВ</small></div>
            <div className="case-item-grid case-item-grid-all">
              {caseContents.map(item=>renderCaseItem(item))}
              {!caseContents.length&&<div className="empty-card">Пул предметов пока пуст.</div>}
            </div>
            <button className="case-open-button" disabled={!selectedCase||caseBusy||!selectedCaseInfo?.ready||!caseContents.length||playerGold<Number(selectedCaseInfo?.price_gold||0)} onClick={()=>void openCase()}>{caseBusy?'КЕЙС ОТКРЫВАЕТСЯ…':!selectedCaseInfo?.ready?'КЕЙС ЕЩЁ НЕ НАСТРОЕН':!caseContents.length?'НЕТ ПРЕДМЕТОВ':playerGold<Number(selectedCaseInfo?.price_gold||0)?'НЕ ХВАТАЕТ GOLD':'ОТКРЫТЬ ЗА '+formatGold(selectedCaseInfo?.price_gold||0)+' GOLD'}</button>
            {(caseRolling||caseReveal)&&createPortal(<div className={"case-opening-stage theme-"+theme} role="dialog" aria-modal="true" aria-label="Открытие кейса">
              <div className="case-opening-ambient" aria-hidden="true"><i></i><i></i><i></i></div>
              <div className="case-opening-head">
                <span className="case-opening-emblem">✦</span>
                <small>{caseReveal?'НАГРАДА ПОЛУЧЕНА':'TOKYONIX · CASE OPENING'}</small>
                <b>{caseReveal?'ТВОЙ ВЫПАВШИЙ ПРЕДМЕТ':'ОТКРЫТИЕ КЕЙСА'}</b>
              </div>
              {!caseReveal&&caseResult&&<div className="case-reel-shell">
                <div className="case-reel-window"><div className="case-reel-track" ref={caseReelTrackRef}>
                  {caseReelItems.map((item,index)=><div className={'case-reel-item rarity-'+String(item?.rarity||'').toLowerCase()} key={String(item?.id)+'-'+index}>
                    {item.image_url ? <img src={item.image_url} alt="" loading="lazy" decoding="async"/> : <span>✦</span>}
                    <b>{item.name}</b><small>{item.rarity}</small>
                  </div>)}
                </div><i className="case-reel-pointer"></i><div className="case-reel-center-glow"></div></div>
              </div>}
              {caseResult&&caseReveal&&<div className={'case-win'+(caseSellBusy?' is-selling':'')+(caseClaimBusy?' is-claiming':'')}>
                <div className="case-win-aura"></div>
                <small>{caseResult.duplicate?'ПОВТОРНЫЙ ПРЕДМЕТ':'ТВОЯ НАГРАДА'}</small>
                {caseResult.item?.image_url ? <img src={caseResult.item.image_url} alt="" decoding="async" /> : <div className="case-win-art">✦</div>}
                <b>{caseResult.item?.name}</b><span>{caseResult.item?.rarity}</span>
                {caseResult.duplicate&&<em>Предмет уже был в коллекции. Компенсация: {formatGold(caseResult.compensation)} <GoldIcon/></em>}
                <div className="case-win-actions">
                  <button className="case-claim-button" disabled={caseSellBusy||caseClaimBusy} onClick={(event)=>{const button=event.currentTarget;setCaseClaimBusy(true);gsap.fromTo(button,{scale:1,y:0},{scale:.92,y:2,duration:.16,yoyo:true,repeat:1,ease:'power2.inOut',overwrite:true,onComplete:()=>{setCaseResult(null);setCaseReveal(false);setCaseClaimBusy(false);setCaseError('');void refreshCollection();}});}}>{caseClaimBusy?'ЗАБИРАЕМ…':caseResult.duplicate?'ЗАКРЫТЬ':'ЗАБРАТЬ'}</button>
                  <button className="case-sell-button" disabled={caseResult.duplicate||caseSellBusy||caseClaimBusy} onClick={()=>void sellCaseReward()}>{caseSellBusy?'ПРОДАЁМ…':'ПРОДАТЬ · '+formatGold(caseResult.item?.price_gold||0)+' GOLD'}</button>
                </div>
              </div>}</div>,document.body)}
            {caseError&&<p className="case-error">{caseError}</p>}
          </div></div>,document.body) : null}
        </>}
        {screen === 'Игры' && <>
          <p className="lead">Игры подключены к действующему серверу. Ставки, результаты и начисления рассчитываются backend-ом TOKYONIX.</p>
          <div className="game-picker">
            {([{id:'slots',name:'Слоты',icon:'🎰',hint:'Три символа'}, {id:'roulette',name:'Рулетка',icon:'🎯',hint:'Цвет или число'}, {id:'dice',name:'Кости',icon:'🎲',hint:'1–3 или 4–6'}, {id:'coin',name:'Монетка',icon:'🪙',hint:'Орёл или решка'}, {id:'blackjack',name:'Blackjack',icon:'🂡',hint:'Карты против дилера'}, {id:'crash',name:'Crash',icon:'📈',hint:'Забери до краша'}] as const).map(item =>
              <button key={item.id} className={game===item.id?'game-choice active':'game-choice'} onClick={()=>{setGame(item.id);setGameResult(null);setGameError('');setChoice(item.id==='dice'?'low':item.id==='coin'?'heads':'red');}}>
                <span>{item.icon}</span><b>{item.name}</b><small>{item.hint}</small>
              </button>)}
          </div>
          <div className="game-panel">
            <div className="section-title"><span>{({slots:'Слоты',roulette:'Рулетка',dice:'Кости',coin:'Монетка',blackjack:'Blackjack',crash:'Crash'} as Record<GameKey,string>)[game]}</span><small>SERVER GAME</small></div>
            <GameScene game={game} busy={gameBusy} result={gameResult} crash={crashState}/>
            <label className="game-label">Размер ставки · GOLD</label>
            <input className="game-input" inputMode="numeric" type="number" min="1" value={bet} onChange={e=>setBet(e.target.value)} placeholder="Сумма ставки"/>
            {game==='roulette' && <><label className="game-label">Выбор</label><div className="choice-row">{[['red','Красное'],['black','Чёрное'],['green','Зелёное']].map(([v,l])=><button key={v} className={choice===v?'choice active':'choice'} onClick={()=>setChoice(v)}>{l}</button>)}</div><div className="number-choice"><label className="game-label">Или точное число 0–36</label><input className="game-input" type="number" min="0" max="36" placeholder="Номер" onChange={e=>{if(e.target.value!=='' && Number(e.target.value)>=0 && Number(e.target.value)<=36)setChoice(e.target.value);}}/></div></>}
            {game==='dice' && <div className="choice-row">{[['low','1–3'],['high','4–6']].map(([v,l])=><button key={v} className={choice===v?'choice active':'choice'} onClick={()=>setChoice(v)}>{l}</button>)}</div>}
            {game==='coin' && <div className="choice-row">{[['heads','Орёл'],['tails','Решка']].map(([v,l])=><button key={v} className={choice===v?'choice active':'choice'} onClick={()=>setChoice(v)}>{l}</button>)}</div>}
            {game==='blackjack' && <p className="game-hint">Карты игрока и дилера раздаются автоматически на сервере. Натуральный Blackjack учитывается сервером.</p>}
            {game==='crash' && <p className="game-hint">Поставь до старта раунда, затем выведи ставку до краша. Множитель и момент вывода проверяет сервер.</p>}
            {game==='slots' && <p className="game-hint">Три одинаковых символа дают выигрыш по коэффициенту символа. Выпадение определяется сервером.</p>}
            {game==='crash' ? <button className="primary-action game-play" disabled={gameBusy || !!crashState?.bet && crashState.bet.status==='pending' || crashState?.status!=='betting'} onClick={()=>void placeCrashBet()}>{gameBusy?'Обрабатываем…':crashState?.status==='betting'?'Поставить · '+formatGold(bet||0)+' GOLD':'Ожидание следующего раунда'}</button> : <button className="primary-action game-play" disabled={gameBusy} onClick={()=>void playGame()}>{gameBusy?'Обрабатываем ставку…':'Играть · '+formatGold(bet||0)+' GOLD'}</button>}
            {gameError && <p className="game-error">{gameError}</p>}
            {game==='crash' && <div className="crash-board"><small>{crashState?.status==='betting'?'ПРИЁМ СТАВОК':crashState?.status==='running'?'РАУНД ИДЁТ':'РАУНД ЗАВЕРШЁН'}</small><strong>{crashState?.status==='crashed'?'КРАШ x'+(crashState.crash_at??'—'):'x'+Number(crashState?.multiplier||1).toFixed(2)}</strong><span>{crashState?.status==='betting'?'До старта: '+Number(crashState.betting_remaining||0).toFixed(1)+' сек.':crashState?.status==='running'?'Следи за множителем и выводи вовремя':'Новый раунд скоро начнётся'}</span>{crashState?.bet && <b>{crashState.bet.status==='pending'?'Твоя ставка: '+formatGold(crashState.bet.amount)+' GOLD':crashState.bet.status==='cashed_out'?'Выведено на x'+(crashState.bet.cashout_multiplier||'—'):crashState.bet.status==='lost'?'Ставка проиграла':''}</b>}{crashState?.status==='running' && crashState?.bet?.status==='pending' && <button className="crash-cashout" disabled={gameBusy} onClick={()=>void cashoutCrash()}>ЗАБРАТЬ ВЫИГРЫШ</button>}{gameResult && <span className="positive">Вывод: +{formatGold(gameResult.payout||0)} GOLD</span>}</div>}
            {game!=='crash' && gameResult && <div className="game-result">
              <small>{gameResult.duplicate?'Повтор запроса · результат восстановлен':'РЕЗУЛЬТАТ РАУНДА'}</small>
              {game==='slots' ? <><div className="slot-symbols">{(gameResult.symbols||[]).map((s:string,i:number)=><span key={i}>{s}</span>)}</div><b>{gameResult.multiplier>0?'Выигрыш · x'+gameResult.multiplier:'Не повезло в этот раз'}</b></> :
                <><div className="result-label">{gameResult.result?.label || gameResult.result?.outcome || 'Раунд завершён'}</div><b>{gameResult.result?.win || gameResult.result?.outcome==='win'?'Победа':gameResult.result?.outcome==='push'?'Ничья':'Результат рассчитан'}</b></>}
              <strong className={Number(gameResult.net)>=0?'positive':'negative'}>{Number(gameResult.net)>0?'+':''}{formatGold(gameResult.net||0)} <GoldIcon/></strong>
              <span>Баланс: {formatGold(gameResult.balance)} <GoldIcon/></span>
            </div>}
          </div>
          <div className="notice"><b>Важно:</b> результат определяет сервер. При ошибке интерфейс не подменяет исход и не списывает ставку повторно с новым идентификатором автоматически.</div>
        </>}
        {screen === 'Рынок' && <>
          <p className="lead">{marketEnabled?'Покупай предметы за GOLD и собирай собственный стиль.':'Рынок временно закрыт владельцем проекта.'}</p>
          {marketError && <p className="game-error">{marketError}</p>}
          {marketBusy && <div className="market-loading">Обновляем данные…</div>}

          {marketEnabled && marketSection==='market' && <>
            <div className="market-filter-panel">
              <input className="market-search" value={marketSearch} onChange={e=>setMarketSearch(e.target.value)} placeholder="Поиск предметов…" aria-label="Поиск предметов"/>
              <div className="market-filter-row"><select value={marketSort} onChange={e=>setMarketSort(e.target.value as typeof marketSort)} aria-label="Сортировка"><option value="popular">По популярности</option><option value="cheap">Сначала дешёвые</option><option value="expensive">Сначала дорогие</option><option value="az">По алфавиту: А → Я</option><option value="za">По алфавиту: Я → А</option><option value="new">Сначала новые</option></select><select value={marketCategory} onChange={e=>setMarketCategory(e.target.value)} aria-label="Категория"><option value="all">Все категории</option>{marketCategories.map(type=><option key={type} value={type}>{({prefix:'Префиксы',nickname_color:'Цвета ника',nickname_frame:'Рамки',nickname_effect:'Эффекты ника'} as Record<string,string>)[type]||type}</option>)}</select></div>
              <div className="market-price-range"><input type="number" min="0" value={marketMinPrice} onChange={e=>setMarketMinPrice(e.target.value)} placeholder="Цена от"/><input type="number" min="0" value={marketMaxPrice} onChange={e=>setMarketMaxPrice(e.target.value)} placeholder="Цена до"/><button onClick={()=>{setMarketMinPrice('');setMarketMaxPrice('');setMarketCategory('all');setMarketSearch('');setMarketSort('popular');}}>Сбросить</button></div><small>Найдено предметов: {filteredMarketItems.length}</small>
            </div>
            <div className="market-grid">{filteredMarketItems.map(item=><article className="market-item" key={item.id}>
            <div className="market-item-art">{item.image_url ? <img src={item.image_url} alt="" loading="lazy"/> : <span>✦</span>}</div>
            <div className="market-item-info"><small>{item.rarity || item.type}</small><b>{item.name}</b><p>{item.description || 'Предмет TOKYONIX'}</p><strong>{formatGold(item.price_gold)} <GoldIcon/></strong></div>
            <button disabled={marketBusy || item.owned} className={item.owned?'market-action owned':'market-action'} onClick={()=>void buyMarketItem(Number(item.id))}>{item.owned?'Уже куплено':'Купить'}</button>
          </article>)}</div>{filteredMarketItems.length===0&&<div className="empty-card">По заданным фильтрам предметы не найдены.</div>}</>}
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

  </main>;
}

