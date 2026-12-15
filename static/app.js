const tg = window.Telegram?.WebApp;
const $ = (id) => document.getElementById(id);
let initData = "";
let busy = false;
let selectedGame = "roulette";
let gamePanelOpen = false;
let crashPollTimer = null;
let crashPolling = false;
let crashActionBusy = false;
let crashCurrentState = null;
let currentPlayerId = null;
let currentPlayerVip = false;
let isOwnerAdmin = false;
let currentTradeTargetPlayerId = null;
let userReducedMotion = false;
try { userReducedMotion = localStorage.getItem("tokyonix-reduce-motion")==="1"; } catch {}
if(userReducedMotion) document.documentElement.classList.add("reduce-motion");
let currentGoldBalance = 0n;
let crashPrefetchedState = null;
let crashStateVersion = 0;
// Initialize admin state before any UI handlers can call admin functions.
let adminPlayersCache = {};
let adminItemsCache = {};
let adminPlayerOffset = 0;
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
const fmt = n => { try { return BigInt(String(n)).toLocaleString("ru-RU"); } catch { return "0"; } };

// Capture important mobile taps at document level, before nested UI handlers.
document.addEventListener("click", event => {
  const target = event.target instanceof Element ? event.target : event.target?.parentElement;
  if (!target) return;
  const adminSearchButton = target.closest("#admPlayerSearch");
  if (adminSearchButton) {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    loadAdminPlayers(true);
    return;
  }
  const adminSavePlayerButton = target.closest("#admSavePlayer");
  if (adminSavePlayerButton) {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    saveAdminPlayer();
    return;
  }
  const adminPlayerButton = target.closest("#admPlayerList [data-admin-player]");
  if (adminPlayerButton) {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    selectAdminPlayer(adminPlayerButton.dataset.adminPlayer);
    return;
  }
  const adminTabButton = target.closest(".admin-tab");
  if (adminTabButton) {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    const tabName = adminTabButton.dataset.adminTab;
    if (tabName) {
      adminTab(tabName);
      if (tabName === "player-list") loadAdminPlayers(true);
    }
    return;
  }
  const adminButton = target.closest("#adminEntry");
  if (adminButton) {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    openAdminPanel();
    return;
  }
  const playerButton = target.closest("#dailyLeaders button[data-player-id], #leaderList button[data-player-id]");
  if (playerButton) {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    openPlayerProfile(playerButton.dataset.playerId);
  }
}, true);
function prefixBadge(prefix,description){
  if(!prefix)return "";
  const info=cleanItemText(description,"Особое обозначение игрока");
  const tag=cleanItemText(prefix,"✦").replace(/^\[+|\]+$/g,"").trim()||"✦";
  const palettes={
    ADMIN:"linear-gradient(100deg,#ff9aa8,#e11d48,#ff6b81)",
    DEVELOPER:"linear-gradient(100deg,#67e8f9,#8b5cf6,#ec4899)",
    NEW:"linear-gradient(100deg,#a7f3d0,#34d399,#059669)",
    PLAYER:"linear-gradient(100deg,#93c5fd,#3b82f6,#1d4ed8)",
    VETERAN:"linear-gradient(100deg,#bae6fd,#0ea5e9,#2563eb)",
    ELITE:"linear-gradient(100deg,#f9a8d4,#db2777,#9d174d)",
    LEGEND:"linear-gradient(100deg,#fff1a6,#e8ad35,#b7791f)",
    TITAN:"linear-gradient(100deg,#cbd5e1,#64748b,#334155)",
    EMPEROR:"linear-gradient(100deg,#fef08a,#d97706,#92400e)",
    OVERLORD:"linear-gradient(100deg,#c4b5fd,#7c3aed,#3b0764)",
    ABSOLUTE:"linear-gradient(100deg,#fda4af,#be123c,#4c0519)",
    TRANSCENDENT:"linear-gradient(100deg,#a5f3fc,#818cf8,#f0abfc)",
    ETERNAL:"linear-gradient(100deg,#b9f5ff,#9d8bff,#f7c5ff)",
    PHOENIX:"linear-gradient(100deg,#ffe28b,#ff7043,#b91c1c)",
    NOBLE:"linear-gradient(100deg,#f5d0fe,#a855f7,#6b21a8)",
    STRATEGIST:"linear-gradient(100deg,#99f6e4,#0d9488,#134e4a)",
    PREDATOR:"linear-gradient(100deg,#bef264,#65a30d,#365314)",
    MASTER:"linear-gradient(100deg,#fecaca,#ef4444,#7f1d1d)"
  };
  const key=(tag.match(/[A-Z]+/i)||[""])[0].toUpperCase();
  let hash=0;for(let i=0;i<key.length;i++)hash=(hash*31+key.charCodeAt(i))>>>0;
  const hue=hash%360;
  const gradient=palettes[key]||("linear-gradient(100deg,hsl("+hue+" 92% 82%),hsl("+((hue+28)%360)+" 78% 58%),hsl("+((hue+52)%360)+" 78% 38%))");
  return '<button type="button" class="prefix-badge" data-prefix-tag="'+esc(key)+'" data-prefix-info="'+esc(info)+'" style="--prefix-gradient:'+gradient+'">'+esc(tag)+'</button>';
}
function safeNicknameColor(value){
  const color=String(value||"").trim();
  if(/^#[0-9a-f]{3,4}([0-9a-f]{2}){0,2}$/i.test(color))return color;
  if(/^(rgba?|hsla?)\([0-9.% ,+-]+\)$/i.test(color))return color;
  return "var(--season-ink)";
}
function marketAccent(item){
  const effect=String(item?.effect_value||"").trim().toLowerCase();
  if(/^#[0-9a-f]{3,8}$/i.test(effect))return effect;
  const colors={gold:"#e9b949",fire:"#f45b35",ice:"#65c9f2",neon:"#c06cff",rainbow:"#e879a9",emerald:"#36c98b",violet:"#a879ed",crimson:"#e43d5d",ocean:"#159fc1",aurora:"#61d7bd",silver:"#b9c5d6",toxic:"#91c936",sunset:"#f07865"};
  if(colors[effect])return colors[effect];
  const value=String(item?.effect_value||item?.name||item?.id||"market");
  let hash=0;for(let i=0;i<value.length;i++)hash=(hash*31+value.charCodeAt(i))>>>0;
  return "hsl("+(hash%360)+" 78% 62%)";
}
function nicknameColorPreview(value,caption="Так будет выглядеть ник"){
  return '<div class="daily-name-preview nickname-color-preview"><span style="color:'+safeNicknameColor(value)+'">Игрок</span><small>'+esc(caption)+'</small></div>';
}
function cleanItemText(value,fallback=""){
  const text=String(value||"").trim();
  if(text.includes("<")&&text.includes(">"))return fallback;
  return text.slice(0,500);
}
function safeImageUrl(value){
  const url=String(value||"").trim();
  return (url.startsWith("https://")||url.startsWith("http://")||/^data:image/i.test(url))?esc(url):"";
}
function cleanEffectValue(value,fallback=""){
  const effect=String(value||"").trim();
  if(effect.includes("<")&&effect.includes(">"))return fallback;
  return effect.slice(0,120);
}
function itemArtwork(item){
  const image=safeImageUrl(item.image_url);
  return image?'<img src="'+image+'" alt="'+esc(cleanItemText(item.name,"Предмет"))+'" loading="lazy" decoding="async" fetchpriority="low">':"";
}
function itemEffectPreview(item,caption="Так будет выглядеть предмет"){
  const type=item.type,effect=cleanEffectValue(item.effect_value,"");
  if(type==="nickname_color"){
    if(["gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"].includes(effect))return '<div class="daily-name-preview item-demo-preview"><span '+nicknameColorStyle("", "default",effect)+'>TOKYONIX</span><small>'+esc(caption)+' · эффект ника</small></div>';
    return nicknameColorPreview(effect,caption);
  }
  if(type==="nickname_font")return '<div class="daily-name-preview item-demo-preview"><span style="font-family:'+safeNicknameFont(effect)+'">TOKYONIX</span><small>'+esc(caption)+' · шрифт ника</small></div>';
  if(type==="nickname_effect")return '<div class="daily-name-preview item-demo-preview"><span '+nicknameColorStyle("", "default",effect)+'>TOKYONIX</span><small>'+esc(caption)+' · эффект ника</small></div>';
  if(type==="decoration")return '<div class="daily-name-preview item-demo-preview"><span class="effect-avatar decoration-demo">'+(safeImageUrl(item.image_url)?'<img src="'+safeImageUrl(item.image_url)+'" alt="">':esc(effect||"👑"))+'</span><span>Игрок</span><small>'+esc(caption)+' · украшение аватара</small></div>';
  if(type==="prefix")return '<div class="daily-name-preview item-demo-preview">'+prefixBadge(effect||"👑",item.description)+'<span>Игрок</span><small>'+esc(caption)+'</small></div>';
  if(type==="frame")return '<div class="daily-name-preview item-demo-preview"><span class="effect-avatar frame-demo" style="--frame-color:'+safeNicknameColor(effect)+'">T</span><span>Игрок</span><small>'+esc(caption)+' · рамка профиля</small></div>';
  if(type==="avatar")return '<div class="daily-name-preview item-demo-preview"><span class="effect-avatar">'+(safeImageUrl(item.image_url)?'<img src="'+safeImageUrl(item.image_url)+'" alt="">':esc(effect||"👤"))+'</span><span>Игрок</span><small>'+esc(caption)+' · аватар профиля</small></div>';
  const image=safeImageUrl(item.image_url);
  const icon=image?'<span class="effect-avatar effect-item-image"><img src="'+image+'" alt=""></span>':'<span class="effect-avatar">🎁</span>';
  return '<div class="daily-name-preview item-demo-preview">'+icon+'<span>'+esc(cleanItemText(item.name,"Предмет"))+'</span><small>'+esc(caption)+'</small></div>';
}
function safeNicknameFont(value){
  const fonts={default:"Inter,system-ui,-apple-system,Segoe UI,sans-serif",serif:"Georgia,serif",rounded:"Trebuchet MS,Arial,sans-serif",mono:"Courier New,monospace",display:"Impact,Haettenschweiler,sans-serif"};
  return fonts[String(value||"default")]||fonts.default;
}
function nicknameColorStyle(value,font,effect){
  const styles=[];const gradients={
    gold:"linear-gradient(90deg,#fff0ad,#d99a2b,#fff4c9)",
    fire:"linear-gradient(90deg,#ffe08a,#ff6b35,#b51f3b)",
    ice:"linear-gradient(90deg,#e7fbff,#6ed8ff,#b9a2ff)",
    neon:"linear-gradient(90deg,#72fff0,#b56cff,#ff75c8)",
    rainbow:"linear-gradient(90deg,#ff595e,#ffca3a,#8ac926,#1982c4,#6a4c93,#ff595e)",
    emerald:"linear-gradient(90deg,#c7f9cc,#38b000,#006400)",
    violet:"linear-gradient(90deg,#f0abfc,#a855f7,#581c87)",
    crimson:"linear-gradient(90deg,#fecdd3,#e11d48,#881337)",
    ocean:"linear-gradient(90deg,#a5f3fc,#0891b2,#1e3a8a)",
    aurora:"linear-gradient(90deg,#86efac,#22d3ee,#a78bfa,#f0abfc)",
    silver:"linear-gradient(90deg,#ffffff,#94a3b8,#e2e8f0)",
    toxic:"linear-gradient(90deg,#d9f99d,#84cc16,#166534)",
    sunset:"linear-gradient(90deg,#fde68a,#fb7185,#7c3aed)"
  };
  if(effect&&gradients[effect]){styles.push("background-image:"+gradients[effect],"background-clip:text","-webkit-background-clip:text","color:transparent");if(effect==="rainbow")styles.push("background-size:200% 100%","animation:nickname-rainbow 3s linear infinite");}
  else if(value)styles.push("color:"+safeNicknameColor(value));
  if(font)styles.push("font-family:"+safeNicknameFont(font));
  return styles.length?'style="'+styles.join(";")+'"':"";
}
function decorationMarkup(player){
  if(!player)return "";const image=safeImageUrl(player.decoration_image_url),effect=cleanEffectValue(player.decoration_value,"👑");
  if(!image&&!effect)return "";
  return '<span class="avatar-decoration">'+(image?'<img src="'+image+'" alt="">':esc(effect))+'</span>';
}
let soundEnabled=true,soundVolume=.35,audioContext=null;
function playUiSound(kind="click"){
  if(!soundEnabled||soundVolume<=0)return;
  try{
    const C=window.AudioContext||window.webkitAudioContext;if(!C)return;
    audioContext=audioContext||new C();if(audioContext.state==="suspended")audioContext.resume();
    const s={click:[620,.045,"sine"],tab:[460,.065,"triangle"],success:[880,.12,"sine"],equip:[740,.09,"triangle"],error:[190,.14,"sawtooth"]}[kind]||[620,.045,"sine"];
    const o=audioContext.createOscillator(),g=audioContext.createGain(),t=audioContext.currentTime;o.type=s[2];o.frequency.setValueAtTime(s[0],t);
    if(kind==="success")o.frequency.exponentialRampToValueAtTime(1180,t+.11);
    g.gain.setValueAtTime(Math.max(.0001,soundVolume*.13),t);g.gain.exponentialRampToValueAtTime(.0001,t+s[1]);
    o.connect(g);g.connect(audioContext.destination);o.start(t);o.stop(t+s[1]+.01);
  }catch{}
}
function saveSoundSettings(){try{localStorage.setItem("tokyonix-sound-enabled",soundEnabled?"1":"0");localStorage.setItem("tokyonix-sound-volume",String(soundVolume));}catch{}}
function initSoundSettings(){
  try{const e=localStorage.getItem("tokyonix-sound-enabled");if(e!==null)soundEnabled=e==="1";const v=Number(localStorage.getItem("tokyonix-sound-volume"));if(Number.isFinite(v)&&v>=0&&v<=1)soundVolume=v;}catch{}
  const t=$("soundEnabled"),v=$("soundVolume");if(t){t.checked=soundEnabled;t.addEventListener("change",()=>{soundEnabled=t.checked;saveSoundSettings();if(soundEnabled)playUiSound("success");});}
  if(v){const out=$("soundVolumeValue");const sync=()=>{v.value=String(Math.round(soundVolume*100));if(out)out.textContent=v.value+"%";};sync();v.addEventListener("input",()=>{soundVolume=Number(v.value)/100;sync();saveSoundSettings();});}
}
function initMotionSettings(){
  const toggle=$("reduceMotionEnabled");
  if(toggle){
    toggle.checked=userReducedMotion;
    toggle.addEventListener("change",()=>{
      userReducedMotion=toggle.checked;
      document.documentElement.classList.toggle("reduce-motion",userReducedMotion);
      try{localStorage.setItem("tokyonix-reduce-motion",userReducedMotion?"1":"0");}catch{}
    });
  }
}

function initRadioSystem(){
  const audio=$("radioAudio"),genres=$("radioGenres"),volume=$("radioVolume");
  if(!audio||!genres)return;
  radioAudio=audio;
  try{
    const v=Number(localStorage.getItem("tokyonix-radio-volume"));
    if(Number.isFinite(v)&&v>=0&&v<=1)radioVolume=v;
    const g=localStorage.getItem("tokyonix-radio-genre");
    if(g==="uptempo"||g==="hardcore")radioGenre="hardcore";else if(RADIO_GENRES.some(x=>x.id===g))radioGenre=g;
    const saved=JSON.parse(localStorage.getItem("tokyonix-radio-station")||"null");
    if(saved&&saved.url&&saved.url.startsWith("https://")){
      radioCurrentStation=saved;
      audio.src=saved.url;
      $("radioPlayer").hidden=false;
      $("radioNowPlaying").textContent=saved.name||"Радиостанция";
      $("radioStatus").textContent="Готово к воспроизведению";
    }
  }catch{}
  audio.volume=radioVolume;
  if(volume){const out=$("radioVolumeValue");const sync=()=>{volume.value=String(Math.round(radioVolume*100));if(out)out.textContent=volume.value+"%";};sync();volume.addEventListener("input",()=>{radioVolume=Number(volume.value)/100;audio.volume=radioVolume;sync();try{localStorage.setItem("tokyonix-radio-volume",String(radioVolume));}catch{}});}
  genres.querySelectorAll("[data-radio-genre]").forEach(b=>b.classList.toggle("active",b.dataset.radioGenre===radioGenre));
  genres.addEventListener("click",event=>{
    const b=event.target.closest("[data-radio-genre]");if(!b)return;
    radioGenre=b.dataset.radioGenre;
    try{localStorage.setItem("tokyonix-radio-genre",radioGenre);}catch{}
    genres.querySelectorAll("[data-radio-genre]").forEach(x=>x.classList.toggle("active",x===b));
    loadRadioStations(radioGenre);
  });
  const genreSearch=$("radioGenreSearch"),genreSearchBtn=$("radioGenreSearchBtn");
  const runGenreSearch=()=>{const query=String(genreSearch?.value||"").trim();if(query.length<2){$("radioStations").innerHTML='<p class="muted">Введи название жанра (минимум 2 символа).</p>';return;}radioSearchMode=true;loadRadioStations("custom",query);};
  genreSearchBtn?.addEventListener("click",runGenreSearch);
  genreSearch?.addEventListener("keydown",event=>{if(event.key==="Enter"){event.preventDefault();runGenreSearch();}});
  genres.addEventListener("click",event=>{if(event.target.closest("[data-radio-genre]")){radioSearchMode=false;radioSearchQuery="";if(genreSearch)genreSearch.value="";}});
  $("radioStations").addEventListener("click",event=>{
    const more=event.target.closest("[data-radio-show-more]");
    if(more){radioShowAllStations=!radioShowAllStations;renderRadioStations();return;}
    const b=event.target.closest("[data-radio-station]");if(!b)return;
    const station=radioStationCache.get(b.dataset.radioStation);if(station)selectRadioStation(station);
  });
  $("radioPlay").addEventListener("click",async()=>{
    if(!radioCurrentStation||!audio.src){$("radioStatus").textContent="Сначала выбери станцию.";return;}
    if(!audio.paused){audio.pause();return;}
    try{await audio.play();}catch{$("radioStatus").textContent="Не удалось запустить поток. Попробуй другую станцию.";}
  });
  $("radioStop").addEventListener("click",()=>{audio.pause();try{audio.currentTime=0;}catch{}$("radioStatus").textContent="Остановлено";});
  audio.addEventListener("playing",()=>{$("radioPlayer").classList.add("is-playing");$("radioPlay").textContent="Ⅱ";$("radioStatus").textContent="ЭФИР · ВОСПРОИЗВОДИТСЯ";});
  audio.addEventListener("pause",()=>{$("radioPlayer").classList.remove("is-playing");$("radioPlay").textContent="▶";if(radioCurrentStation)$("radioStatus").textContent="Пауза";});
  audio.addEventListener("waiting",()=>{$("radioStatus").textContent="Подключаем эфир…";});
  audio.addEventListener("error",()=>{$("radioPlayer").classList.remove("is-playing");$("radioPlay").textContent="▶";$("radioStatus").textContent="Поток недоступен. Выбери другую станцию.";});
  document.addEventListener("click",event=>{if(event.target.closest('[data-tab="settings"],#openSettings'))ensureRadioStations();});
}
const RADIO_GENRES=[
  {id:"hardcore",searchTags:[],searchNames:["Happy Hardcore","HardbestFM Hardcore","Hardcore Power Radio","Technolovers Hardcore","Sunshine Love Hardcore"],allowedNames:["Happy Hardcore","HardbestFM Hardcore","Hardcore Power Radio","Technolovers Hardcore","Sunshine Love Hardcore"],matchTags:[],relatedTags:[]},
  {id:"jumpstyle",searchTags:[],searchNames:["Radio Record Hardstyle","I Love Hardstyle","Kronehit Hardstyle","Real Hardstyle Radio","Technolovers Hardstyle"],allowedNames:["Radio Record Hardstyle","I Love Hardstyle","Kronehit Hardstyle","Real Hardstyle Radio","Technolovers Hardstyle"],matchTags:[],relatedTags:[]},
  {id:"phonk",searchTags:["phonk","drift phonk","house phonk"],searchNames:["phonk","drift phonk"],matchTags:["phonk","drift phonk","house phonk"],relatedTags:["drift","house"],excludeNames:["cliamp","ncs phonk"],preferTags:["aggressive","hard"]}
];
let radioAudio=null,radioVolume=.65,radioGenre="hardcore",radioCurrentStation=null,radioStationCache=new Map(),radioLoadedGenre="",radioLoadToken=0,radioShowAllStations=false,radioSearchQuery="",radioSearchMode=false;
function normalizeRadioWords(value){
  const normalized=String(value||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/drum\s*(?:and|&)\s*bass|\bdnb\b/g,"drumandbass");
  return normalized.replace(/&/g," and ").replace(/[^a-z0-9]+/g," ").trim().split(/\s+/).filter(Boolean);
}
function getRadioTagWords(station){
  return new Set(String(station.tags||"").split(",").flatMap(tag=>normalizeRadioWords(tag)));
}
function isRadioStationPlayable(station){
  if(!station||!station.stationuuid||typeof station.url_resolved!=="string")return false;
  if(!station.url_resolved.startsWith("https://")||Number(station.lastcheckok)!==1)return false;
  if(Number(station.bitrate)>0&&Number(station.bitrate)<32)return false;
  return true;
}
function ensureRadioStations(){if(!radioLoadedGenre||!radioStationCache.size)loadRadioStations(radioGenre);}
async function loadRadioStations(genre,customQuery=""){
  const host=$("radioStations");if(!host)return;
  const query=String(customQuery||"").trim().toLowerCase();
  const cacheKey=query?"search:"+query:genre;
  if(radioLoadedGenre===cacheKey&&radioStationCache.size){radioSearchMode=!!query;radioSearchQuery=query;renderRadioStations();return;}
  const token=++radioLoadToken,config=RADIO_GENRES.find(x=>x.id===genre)||RADIO_GENRES[0];
  const searchTags=query?normalizeRadioWords(query):config.searchTags;
  const searchNames=query?[query]:config.searchNames;
  radioShowAllStations=false;radioSearchMode=!!query;radioSearchQuery=query;
  host.innerHTML='<p class="muted radio-loading">Подбираем станции по названию и жанровым тегам…</p>';
  radioStationCache=new Map();
  const servers=["https://de1.api.radio-browser.info/json","https://nl1.api.radio-browser.info/json","https://all.api.radio-browser.info/json"];
  let stations=[],lastError=null,loadedAny=false;
  for(const base of servers){
    try{
      const requests=[
        ...[...new Set(searchTags)].map(async tag=>{
          const params=new URLSearchParams({tag,tagExact:"true",hidebroken:"true",limit:"30",order:"clickcount",reverse:"true"});
          const response=await fetch(base+"/stations/search?"+params.toString(),{headers:{Accept:"application/json"},signal:AbortSignal.timeout(8000)});
          if(!response.ok)throw new Error("Каталог временно недоступен");
          const data=await response.json();return Array.isArray(data)?data:[];
        }),
        ...[...new Set(searchNames||[])].map(async name=>{
          const params=new URLSearchParams({name,hidebroken:"true",limit:"100",order:"clickcount",reverse:"true"});
          const response=await fetch(base+"/stations/search?"+params.toString(),{headers:{Accept:"application/json"},signal:AbortSignal.timeout(8000)});
          if(!response.ok)throw new Error("Каталог временно недоступен");
          const data=await response.json();return Array.isArray(data)?data:[];
        })
      ];
      const batches=await Promise.all(requests);
      stations=batches.flat();loadedAny=true;break;
    }catch(error){lastError=error;}
  }
  if(token!==radioLoadToken)return;
  const unique=[...new Map(stations.filter(s=>s&&s.stationuuid).map(s=>[String(s.stationuuid),s])).values()];
  const queryWords=normalizeRadioWords(query);
  const phraseMatch=(source,phrase)=>{
    const hay=normalizeRadioWords(source).join(" ");
    const needle=normalizeRadioWords(phrase).join(" ");
    return !!needle&&(" "+hay+" ").includes(" "+needle+" ");
  };
  const genreScore=station=>{
    const stationName=String(station.name||"");
    if((config.excludeNames||[]).some(term=>phraseMatch(stationName,term)))return 0;
    if(config.allowedNames)return config.allowedNames.some(term=>phraseMatch(stationName,term))?150:0;
    const tagList=String(station.tags||"").split(",").map(x=>x.trim()).filter(Boolean);
    const tagText=tagList.join(" ");
    const name=String(station.name||"");
    const direct=(config.matchTags||[]).reduce((best,tag)=>{
      if(tagList.some(x=>normalizeRadioWords(x).join(" ")===normalizeRadioWords(tag).join(" ")))return Math.max(best,150);
      if(phraseMatch(tagText,tag))return Math.max(best,115);
      if(phraseMatch(name,tag))return Math.max(best,100);
      return best;
    },0);
    const related=(config.relatedTags||[]).reduce((best,tag)=>{
      if(tagList.some(x=>normalizeRadioWords(x).join(" ")===normalizeRadioWords(tag).join(" ")))return Math.max(best,65);
      if(phraseMatch(tagText,tag))return Math.max(best,55);
      if(phraseMatch(name,tag))return Math.max(best,45);
      return best;
    },0);
    const chillOnly=/(^|,| )(chill|chillout|lofi|lo-fi|ambient)(,| |$)/i.test(tagText);
    if(chillOnly&&direct<100)return 0;
    return Math.max(direct,related);
  };
  const playable=unique.filter(station=>{
    if(!isRadioStationPlayable(station))return false;
    if(!query&&(config.excludeNames||[]).some(term=>phraseMatch(String(station.name||""),term)))return false;
    if(query){
      const combined=normalizeRadioWords(String(station.name||"")+" "+String(station.tags||"")).join(" ");
      return queryWords.length>0&&queryWords.every(word=>(" "+combined+" ").includes(" "+word+" "));
    }
    return genreScore(station)>0;
  }).sort((a,b)=>{
    const score=station=>genreScore(station)*100000+Number(station.clickcount||0);
    return score(b)-score(a);
  });
  if(!loadedAny)stations=[];
  playable.slice(0,6).forEach(station=>radioStationCache.set(String(station.stationuuid),station));
  radioLoadedGenre=cacheKey;
  if(!playable.length){
    host.innerHTML=query?'<p class="muted">Точных совпадений пока нет. Попробуй более короткое название жанра.</p>':'<p class="muted">Пока не нашли проверенные HTTPS-станции для этой категории. Попробуй позже.</p>';
    if(lastError)host.innerHTML+='<small class="radio-source-note">Каталог радиостанций сейчас не отвечает.</small>';
    return;
  }
  renderRadioStations();
}
function renderRadioStations(){
  const host=$("radioStations");if(!host)return;
  const rows=[...radioStationCache.values()];
  const visible=radioShowAllStations?rows:rows.slice(0,3);
  const stationMarkup=visible.map(s=>{
    const name=cleanItemText(s.name,"Radio station");
    const tags=cleanItemText((s.tags||"").split(",").slice(0,3).join(" · "),"Прямой эфир");
    const meta=[s.country,tags,s.bitrate?Number(s.bitrate)+" kbps":""].filter(Boolean).join(" · ");
    const active=radioCurrentStation&&radioCurrentStation.id===String(s.stationuuid);
    return '<button type="button" class="radio-station'+(active?' selected':'')+'" data-radio-station="'+esc(s.stationuuid)+'"><span class="radio-station-icon">'+(active?'♫':'▶')+'</span><span class="radio-station-copy"><b>'+esc(name)+'</b><small>'+esc(meta||"Онлайн-радио")+'</small></span><span class="radio-station-action">'+(active?'ВЫБРАНО':'СЛУШАТЬ')+'</span></button>';
  }).join("");
  const moreMarkup=rows.length>3?'<button type="button" class="radio-show-more" data-radio-show-more>'+(radioShowAllStations?'Скрыть':'Показать ещё ('+(rows.length-3)+')')+'</button>':"";
  host.innerHTML=stationMarkup+moreMarkup;
}
async function checkRadioTrack(stationId){
  const info=$("radioTrackInfo");if(!info)return;
  info.textContent="Проверяем текущий трек…";
  try{
    const data=await api("/api/radio/track",{stationuuid:stationId});
    if(!radioCurrentStation||radioCurrentStation.id!==stationId)return;
    if(data.status==="ok"){
      const artist=data.artist?data.artist+" — ":"";
      const genre=data.genre?(" · жанр: "+({uptempo:"Uptempo",hardcore:"Hardcore",jumpstyle:"Jumpstyle / Hardstyle",phonk:"Phonk"}[data.genre]||data.genre)):" · жанр не подтверждён";
      info.textContent="♫ "+artist+data.title+genre;
      info.title=(data.tags||[]).join(", ");
    }else{
      info.textContent=data.message||"Текущий трек недоступен для проверки.";
      info.title="";
    }
  }catch{
    if(radioCurrentStation&&radioCurrentStation.id===stationId)info.textContent="Проверка трека временно недоступна.";
  }
}
async function selectRadioStation(station){
  const audio=radioAudio;if(!audio)return;
  const item={id:String(station.stationuuid),name:cleanItemText(station.name,"Radio station"),url:station.url_resolved,genre:radioSearchMode?radioSearchQuery:radioGenre};
  if(!item.url||!item.url.startsWith("https://")){$("radioStatus").textContent="Эта станция не поддерживает защищённый поток.";return;}
  radioCurrentStation=item;
  $("radioPlayer").hidden=false;
  $("radioNowPlaying").textContent=item.name;
  $("radioStatus").textContent="Подключаем эфир…";
  $("radioTrackInfo").textContent="Проверяем текущий трек…";
  try{localStorage.setItem("tokyonix-radio-station",JSON.stringify(item));}catch{}
  audio.pause();audio.src=item.url;audio.load();audio.volume=radioVolume;
  renderRadioStations();
  try{await audio.play();}catch{$("radioStatus").textContent="Нажми ▶, чтобы начать воспроизведение.";}
  checkRadioTrack(item.id);
}
document.addEventListener("click",event=>{const b=event.target.closest("button");if(!b||b.disabled||b.id==="soundEnabled")return;playUiSound(b.classList.contains("nav-item")?"tab":"click");});
/* GLOBAL MOTION SYSTEM — smooth interactions and live content updates */
(function initGlobalMotion(){
  const reduced=()=>userReducedMotion||window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches===true;
  const animatedLists=new Set([
    "#inventoryList","#leaderList","#activityList","#transactionList",
    "#auctionItems","#tradeOffers","#dailyTaskList","#globalChatMessages",
    "#admPlayerList","#admDeletedList","#admMarketList",
    "#admPromoList","#admGameList","#admPlayerTxList"
  ]);
  if(!("MutationObserver" in window)||reduced())return;
  const observer=new MutationObserver(records=>{
    if(reduced())return;
    for(const record of records){
      const host=record.target;
      if(!host.matches?.([...animatedLists].join(",")))continue;
      // Bulk list renders can add dozens of rows at once. Animate only a
      // small leading batch to avoid bursts of simultaneous Web Animations.
      let animated=0;
      for(const node of record.addedNodes){
        if(animated>=8)break;
        if(node.nodeType!==1||node.dataset.motionReady==="1")continue;
        node.dataset.motionReady="1";
        animated++;
        node.animate?.(
          [{opacity:0,transform:"translate3d(0,6px,0)"},{opacity:1,transform:"translate3d(0,0,0)"}],
          {duration:260,easing:"cubic-bezier(.22,1,.36,1)"}
        );
      }
    }
  });
  for(const selector of animatedLists){
    document.querySelectorAll(selector).forEach(el=>observer.observe(el,{childList:true}));
  }
})();


const APP_CACHE_VERSION=9;
const APP_CACHE_ELEMENT_IDS=["gold","level","playerid","greeting","profileDisplayName","profilePublicId","profileAvatar","profileGold","profileLevel","profileTaskTitles","profileXp","profileVip","statGames","statWins","statWagered","statNet","statLosses","statWinRate","statBiggestWin","dailyTaskList","leaderList","recordLabel","marketItems","inventoryList","dailyItem","dailyLeaders","activityList","globalChatMessages"];
function appCacheKey(){const id=tg?.initDataUnsafe?.user?.id;return id?"tokyonix-app-cache-v"+APP_CACHE_VERSION+":"+String(id):"";}
function saveAppCacheNow(){const key=appCacheKey();if(!key)return;try{const elements={};for(const id of APP_CACHE_ELEMENT_IDS){const el=$(id);if(el)elements[id]={html:el.innerHTML,className:el.className,style:el.getAttribute("style")};}localStorage.setItem(key,JSON.stringify({version:APP_CACHE_VERSION,savedAt:Date.now(),elements,marketItemsCache,recordType,activityCategory}));}catch{}}
let appCacheSaveScheduled=false;
function saveAppCache(){
  if(appCacheSaveScheduled)return;
  appCacheSaveScheduled=true;
  const flush=()=>{appCacheSaveScheduled=false;saveAppCacheNow();};
  if("requestIdleCallback" in window)window.requestIdleCallback(flush,{timeout:1200});
  else window.setTimeout(flush,180);
}
window.addEventListener("pagehide",()=>{appCacheSaveScheduled=false;saveAppCacheNow();},{once:true});
function restoreAppCache(){const key=appCacheKey();if(!key)return false;try{const s=JSON.parse(localStorage.getItem(key)||"null");if(!s||s.version!==APP_CACHE_VERSION||!s.elements||Date.now()-Number(s.savedAt||0)>7*24*60*60*1000)return false;for(const [id,v] of Object.entries(s.elements)){const el=$(id);if(!el||!v)continue;if(typeof v.html==="string")el.innerHTML=v.html;if(typeof v.className==="string")el.className=v.className;if(v.style===null)el.removeAttribute("style");else if(typeof v.style==="string")el.setAttribute("style",v.style);}if(Array.isArray(s.marketItemsCache))marketItemsCache=s.marketItemsCache;if(typeof s.recordType==="string")recordType=s.recordType;if(typeof s.activityCategory==="string")activityCategory=s.activityCategory;$("status").textContent="Показываю сохранённые данные · обновляю…";return true;}catch{return false;}}
const API_CACHE_DB="tokyonix-local-data-v1";
const API_CACHE_STORE="responses";
const API_CACHE_MAX_AGE=7*24*60*60*1000;
const API_CACHE_PATHS=new Set([
  "/api/profile/stats","/api/activity","/api/inventory","/api/progress",
  "/api/leaderboard","/api/player/profile","/api/market"
]);
const apiCacheRefreshBypass=new Set();
const apiRefreshInFlight=new Map();
const API_MUTATION_PATHS=new Set([
  "/api/progress/claim","/api/market/buy","/api/inventory/equip",
  "/api/slots/play","/api/crash/bet","/api/crash/cashout","/api/games/play",
  "/api/daily/claim","/api/promo/redeem","/api/account/delete",
  "/api/admin/player/update","/api/admin/settings","/api/admin/games",
  "/api/admin/market","/api/admin/broadcast","/api/admin/player/inventory/manage",
  "/api/admin/player/admin-role","/api/admin/account/reset","/api/admin/promos",
  "/api/admin/account/restore","/api/admin/player/moderation-ban",
  "/api/admin/player/mute","/api/admin/player/warning","/api/avatar/upload"
]);
function apiRequestMutates(path,payload={}){
  if(path==="/api/auction")return ["create","bid"].includes(payload.action);
  if(path==="/api/trades")return ["create","accept","reject","cancel"].includes(payload.action);
  if(path==="/api/chat")return payload.action==="send";
  return API_MUTATION_PATHS.has(path);
}
let apiCacheDbPromise=null;
function apiCacheAccount(){return String(tg?.initDataUnsafe?.user?.id||"");}
function apiCacheKey(path,payload){
  const clean={};Object.keys(payload||{}).sort().forEach(k=>{if(k!=="initData")clean[k]=payload[k];});
  return apiCacheAccount()+"|"+path+"|"+JSON.stringify(clean);
}
function openApiCache(){
  if(!("indexedDB" in window))return Promise.resolve(null);
  if(apiCacheDbPromise)return apiCacheDbPromise;
  apiCacheDbPromise=new Promise(resolve=>{
    try{
      const request=indexedDB.open(API_CACHE_DB,1);
      request.onupgradeneeded=()=>{const db=request.result;if(!db.objectStoreNames.contains(API_CACHE_STORE))db.createObjectStore(API_CACHE_STORE,{keyPath:"key"});};
      request.onsuccess=()=>resolve(request.result);
      request.onerror=()=>resolve(null);
      request.onblocked=()=>resolve(null);
    }catch{resolve(null);}
  });
  return apiCacheDbPromise;
}
async function readApiCache(key){
  const db=await openApiCache();if(!db)return null;
  return new Promise(resolve=>{try{const request=db.transaction(API_CACHE_STORE,"readonly").objectStore(API_CACHE_STORE).get(key);request.onsuccess=()=>resolve(request.result||null);request.onerror=()=>resolve(null);}catch{resolve(null);}});
}
async function writeApiCache(key,data){
  const db=await openApiCache();if(!db)return;
  await new Promise(resolve=>{try{const tx=db.transaction(API_CACHE_STORE,"readwrite");tx.objectStore(API_CACHE_STORE).put({key,data,savedAt:Date.now()});tx.oncomplete=tx.onerror=tx.onabort=()=>resolve();}catch{resolve();}});
}
async function clearApiCacheForAccount(){
  const account=apiCacheAccount(),db=await openApiCache();if(!account||!db)return;
  await new Promise(resolve=>{try{const store=db.transaction(API_CACHE_STORE,"readwrite").objectStore(API_CACHE_STORE),request=store.openCursor();request.onsuccess=()=>{const cursor=request.result;if(!cursor)return;if(String(cursor.key).startsWith(account+"|"))cursor.delete();cursor.continue();};request.onerror=()=>resolve();const tx=store.transaction;tx.oncomplete=tx.onerror=tx.onabort=()=>resolve();}catch{resolve();}});
}
async function requestApiNetwork(path,payload){
  const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({initData,...payload})});
  const data=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(data.detail||"Ошибка запроса");
  return data;
}
async function api(path,payload={}){
  const cacheable=API_CACHE_PATHS.has(path)&&!!apiCacheAccount();
  const bypass=apiCacheRefreshBypass.delete(path);
  const key=cacheable?apiCacheKey(path,payload):"";
  const cached=cacheable&&!bypass?await readApiCache(key):null;
  if(cached&&cached.data&&Date.now()-Number(cached.savedAt||0)<=API_CACHE_MAX_AGE){
    if(!apiRefreshInFlight.has(key)){
      const refresh=requestApiNetwork(path,payload).then(async fresh=>{
        const changed=JSON.stringify(fresh)!==JSON.stringify(cached.data);
        await writeApiCache(key,fresh);
        if(changed)window.dispatchEvent(new CustomEvent("tokyonix:api-cache-updated",{detail:{path,payload}}));
      }).catch(()=>{}).finally(()=>apiRefreshInFlight.delete(key));
      apiRefreshInFlight.set(key,refresh);
    }
    return cached.data;
  }
  try{
    const data=await requestApiNetwork(path,payload);
    if(cacheable)await writeApiCache(key,data);
    else if(apiRequestMutates(path,payload))void clearApiCacheForAccount();
    return data;
  }catch(error){
    if(cached?.data)return cached.data;
    throw error;
  }
}
function showBalance(n) { try { currentGoldBalance=BigInt(String(n).replace(/^G/,"")); } catch { currentGoldBalance=0n; } $("gold").textContent = fmt(n); saveAppCache(); }
function renderLevelProgress(xpValue, levelValue) {
  const xp=Math.max(0,Number(xpValue)||0), level=Math.min(250,Math.max(1,Number(levelValue)||1));
  const fill=$("levelProgressFill"), progressText=$("levelProgressText"), nextText=$("levelNextText"), rewardText=$("levelNextReward");
  if(!fill||!progressText||!nextText||!rewardText)return;
  if(level>=250){
    fill.style.width="100%";progressText.textContent="МАКСИМУМ";nextText.textContent="Ты достиг максимального уровня";rewardText.textContent="250 / 250";
    return;
  }
  const inLevel=xp%100, remaining=100-inLevel, nextLevel=level+1;
  fill.style.width=inLevel+"%";progressText.textContent=inLevel+" / 100 XP";
  nextText.textContent="До "+nextLevel+" уровня: "+fmt(remaining)+" XP";
  rewardText.textContent="Награда: "+fmt(nextLevel*100)+" GOLD";
}
function showLevelRewards(rewards) {
  const el=$("levelRewardNotice");if(!el)return;
  if(!Array.isArray(rewards)||!rewards.length)return;
  const total=rewards.reduce((sum,item)=>sum+Number(item.amount||0),0);
  const levels=rewards.map(item=>"ур. "+item.level).join(", ");
  el.textContent="🎉 Новый уровень: "+levels+" · получено +"+fmt(total)+" GOLD";
  el.classList.add("visible");
}
let lastAppliedPlayerLevel=null;
function applyPlayerData(player) {
  if (!player) return;
  if (player.telegram_id != null) currentPlayerId = String(player.telegram_id); else if (player.id != null) currentPlayerId = String(player.id);
  if (player.gold != null) showBalance(player.gold);
  const nextLevel=Math.min(250,Math.max(1,Number(player.level??1)||1));
  const levelChanged=lastAppliedPlayerLevel!==null&&lastAppliedPlayerLevel!==nextLevel;
  lastAppliedPlayerLevel=nextLevel;
  if($("profileGold"))$("profileGold").textContent=fmt(player.gold??0);
  if($("profileLevel"))$("profileLevel").textContent=fmt(nextLevel);
  if ($("level")) $("level").textContent = fmt(nextLevel);
  renderLevelProgress(player.xp ?? 0, nextLevel);
  if(levelChanged){
    ["level","profileLevel","levelProgressFill"].forEach(id=>{
      const el=$(id);if(!el)return;
      el.classList.remove("level-admin-updated");
      void el.offsetWidth;
      el.classList.add("level-admin-updated");
      window.setTimeout(()=>el.classList.remove("level-admin-updated"),950);
    });
  }
  if ($("profileXp")) $("profileXp").textContent = fmt(player.xp ?? 0);
  currentPlayerVip=!!player.vip;
  if ($("profileVip")) $("profileVip").textContent = player.vip ? "АКТИВЕН · ×2 НАГРАДА · −50% РЫНОК" : "НЕТ";
  if($("dailyClaim"))$("dailyClaim").textContent=player.vip?"💎 VIP · ПОЛУЧИТЬ ×2 ЕЖЕДНЕВНУЮ НАГРАДУ":"🎁 ПОЛУЧИТЬ ЕЖЕДНЕВНЫЕ 1 000 GOLD";
  if($("dailyStatus"))$("dailyStatus").textContent=player.vip?"VIP удваивает ежедневную награду и даёт скидку 50% на рынок.":"Каждый день доступна награда +1 000 GOLD и +5 XP.";
  saveAppCache();
}
async function loadProfileFeatures() {
  try {
    const data=await api("/api/profile/stats");
    applyPlayerData(data.player);
    $("statGames").textContent=fmt(data.stats.games);
    if($("profileDisplayName"))$("profileDisplayName").innerHTML=prefixBadge(data.player.prefix,data.player.prefix_description)+'<span>'+esc(data.player.first_name||data.player.username||"Игрок")+'</span>';
    if($("profilePublicId"))$("profilePublicId").textContent="Игрок #"+data.player.id;
    if($("profileTaskTitles")){
      const titles=data.player.task_titles||[];
      $("profileTaskTitles").innerHTML=titles.map(title=>'<span class="profile-task-title">'+esc(title)+'</span>').join("")||'<span class="muted">Пока нет особых титулов.</span>';
    }
    if($("profileAvatar")){
      const avatarUrl=safeImageUrl(data.player.avatar);
      if(avatarUrl)$("profileAvatar").innerHTML='<img src="'+avatarUrl+'" alt="Аватар">';else $("profileAvatar").textContent=data.player.avatar||((data.player.first_name||"T").slice(0,1).toUpperCase());
      $("profileAvatar").style.borderColor=data.player.frame||"var(--season-line)";
      $("profileAvatar").style.setProperty("--frame-color",data.player.frame||"var(--season-line)");
      $("profileAvatar").classList.toggle("has-cosmetic-frame",!!data.player.frame);
      $("profileAvatar").style.color=data.player.nickname_color||"var(--season-ink)";$("profileAvatar").insertAdjacentHTML("beforeend",decorationMarkup(data.player));
      if($("profileDisplayName")){$("profileDisplayName").style.color=data.player.nickname_color||"inherit";$("profileDisplayName").style.fontFamily=safeNicknameFont(data.player.nickname_font);const name=$("profileDisplayName").querySelector("span");if(name)name.setAttribute("style",nicknameColorStyle(data.player.nickname_color,data.player.nickname_font,data.player.nickname_effect));}
    }
    $("statWins").textContent=fmt(data.stats.wins);
    $("statWagered").textContent=fmt(data.stats.wagered)+" G";
    $("statNet").textContent=(BigInt(data.stats.net)>0n?"+":"")+fmt(data.stats.net)+" G";
    $("statNet").className=BigInt(data.stats.net)>=0n?"positive":"negative";
    if($("statLosses"))$("statLosses").textContent=fmt(data.stats.losses);
    if($("statWinRate"))$("statWinRate").textContent=data.stats.win_rate+"%";
    if($("statBiggestWin"))$("statBiggestWin").textContent=fmt(data.stats.biggest_win)+" G";
    saveAppCache();
  } catch(e) { $("statGames").textContent="—"; }
}

let taskPeriod="daily";
let taskGroupsCache=null;
let taskProgressRequest=null;
function renderTaskPeriod(){
  if(!taskGroupsCache)return;
  const items=taskGroupsCache[taskPeriod]||[];
  const rendered=items.map(item=>{
    const pct=Math.min(100,Math.floor(Number(item.progress)/Math.max(1,Number(item.target))*100));
    const rewardParts=[];
    if(Number(item.reward_gold)>0)rewardParts.push("+"+fmt(item.reward_gold)+" GOLD");
    if(Number(item.reward_xp)>0)rewardParts.push("+"+fmt(item.reward_xp)+" XP");
    const rewardLabel=rewardParts.join(" · ")||"Без награды";
    const special=item.special_reward?'<small class="task-special-reward">✦ Особая награда: '+esc(item.special_reward)+'</small>':"";
    const action=item.claimed?'<span class="claimed-tag">Выполнено</span>':item.completed?'<button class="claim-reward" data-reward="'+esc(item.id)+'">Получить награду</button>':'<span class="progress-count">'+fmt(item.progress)+' / '+fmt(item.target)+'</span>';
    return '<div class="progress-card"><div class="progress-top"><div><b>'+esc(item.title)+'</b><small>'+esc(item.description)+'</small>'+special+'</div><strong>'+rewardLabel+'</strong></div><div class="progress-track"><i style="width:'+pct+'%"></i></div><div class="progress-bottom">'+action+'</div></div>';
  }).join("");
  $("dailyTaskList").innerHTML=rendered||'<p class="muted">Заданий в этой категории пока нет.</p>';
  $("taskPeriodLabel").textContent=taskPeriod==="daily"?"Обновляется каждый день":taskPeriod==="weekly"?"Обновляется каждый понедельник":"Выполняются один раз навсегда";
}
async function loadProgress(force=false){
  if(taskGroupsCache&&!force){renderTaskPeriod();return taskGroupsCache;}
  if(taskProgressRequest)return taskProgressRequest;
  taskProgressRequest=(async()=>{
    try{
      const data=await api("/api/progress");
      taskGroupsCache={daily:data.daily_tasks||[],weekly:data.weekly_tasks||[],permanent:data.permanent_tasks||[]};
      renderTaskPeriod();
      saveAppCache();
      return taskGroupsCache;
    }catch(e){
      $("dailyTaskList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';
      return null;
    }finally{taskProgressRequest=null;}
  })();
  return taskProgressRequest;
}
document.querySelectorAll("[data-task-period]").forEach(button=>button.addEventListener("click",()=>{
  taskPeriod=button.dataset.taskPeriod;
  document.querySelectorAll("[data-task-period]").forEach(b=>b.classList.toggle("active",b===button));
  renderTaskPeriod();
}));
document.addEventListener("click",async event=>{
  const button=event.target.closest(".claim-reward");
  if(!button||button.disabled)return;
  button.disabled=true;
  button.textContent="Начисляем…";
  try{
    const result=await api("/api/progress/claim",{id:button.dataset.reward});
    showBalance(result.balance);
    showLevelRewards(result.level_rewards);
    if(result.special_reward)alert("Особая награда получена: "+result.special_reward);
    taskGroupsCache=null;
    await loadProgress(true);
    void Promise.allSettled([loadProfileFeatures(),loadTransactions(),loadLeaders()]);
  }catch(e){button.textContent=e.message;button.disabled=false;}
});
let recordType="gold";
async function loadLeaders(type=recordType) {
  recordType=type;
  try {
    const data=await api("/api/leaderboard",{record_type:type});
    $("recordLabel").textContent="Рейтинг: "+data.record_label;
    $("leaderList").innerHTML=data.players.map((p,i)=>'<div class="history-row player-link-row"><span class="leader-name-wrap"><span class="leader-name-line"><button type="button" class="leader-name-link" data-player-id="'+p.id+'" '+nicknameColorStyle(p.nickname_color,p.nickname_font,p.nickname_effect)+'>'+(i+1)+'. '+esc(p.first_name||p.username||"Игрок")+'</button>'+prefixBadge(p.prefix,p.prefix_description)+'</span><small>Игрок #'+p.id+' · Уровень '+p.level+'</small></span><strong>'+fmt(p.value)+(type==="gold"||type==="biggest_win"?" GOLD":"")+'</strong></div>').join("")||'<p class="muted">Пока нет игроков.</p>';
    document.querySelectorAll("[data-record-type]").forEach(b=>b.classList.toggle("active",b.dataset.recordType===type));
    saveAppCache();
  } catch(e) { $("leaderList").innerHTML='<p class="muted">'+esc(e.message)+'</p>'; }
}
async function openPlayerProfile(playerId) {
  $("publicPlayerProfile").innerHTML='<p class="muted">Загружаем профиль игрока…</p>';
  setScreen("player-profile");
  try {
    const data=await api("/api/player/profile",{player_id:Number(playerId)});
    const p=data.player, s=data.stats, date=new Date(p.created_at).toLocaleDateString("ru-RU");
    currentTradeTargetPlayerId=Number(p.id);
    const publicAvatar=(safeImageUrl(p.avatar)?'<span class="public-player-avatar-media"><img src="'+safeImageUrl(p.avatar)+'" alt="Аватар"></span>':esc(p.avatar||((p.first_name||"И").slice(0,1).toUpperCase())))+decorationMarkup(p);
    let own={items:[]}, ownInventoryLoaded=true;
    try { own=await api("/api/inventory"); } catch(e) { ownInventoryLoaded=false; }
    const ownTradable=(own.items||[]).filter(x=>x.trade_available);
    const requestedItems=data.tradable_items||[];
    const ownOptions=ownTradable.map(x=>'<option value="'+x.id+'">'+esc(cleanItemText(x.name,"Предмет"))+' · '+esc(x.rarity)+'</option>').join("");
    const requestedOptions=requestedItems.map(x=>'<option value="'+x.id+'">'+esc(cleanItemText(x.name,"Предмет"))+' · '+esc(x.rarity)+'</option>').join("");
    const canStartTrade=requestedItems.length>0&&ownTradable.length>0;
    const tradeMessage=!ownInventoryLoaded?"Не удалось загрузить твой инвентарь. Попробуй позже.":!requestedItems.length?"У игрока пока нет предметов, доступных для обмена.":"У тебя пока нет предметов, доступных для обмена.";
    const tradePanel=data.can_trade?'<div class="profile-trade-panel"><button type="button" class="spin" id="openProfileTrade" '+(canStartTrade?'':'disabled')+'>🤝 Предложить обмен</button>'+(canStartTrade?'<div id="profileTradeForm" hidden><p class="muted">Выбери предмет, который отдаёшь, и предмет игрока, который хочешь получить.</p><label>Твой предмет<select id="profileTradeOffered"><option value="">Выбери свой предмет</option>'+ownOptions+'</select></label><label>Предмет игрока<select id="profileTradeRequested"><option value="">Выбери предмет игрока</option>'+requestedOptions+'</select></label><button type="button" class="small-action" id="sendProfileTrade">Отправить предложение</button></div>':'<p class="muted">'+tradeMessage+'</p>')+'</div>':'';
    $("publicPlayerProfile").dataset.playerId=String(p.id);
    $("publicPlayerProfile").innerHTML='<div class="public-player-head"><div class="public-player-avatar'+(p.frame?' has-cosmetic-frame':'')+'" style="--frame-color:'+esc(p.frame||"var(--season-line)")+';border:2px solid '+esc(p.frame||"var(--season-line)")+';color:'+esc(p.nickname_color||"var(--season-ink)")+'">'+publicAvatar+'</div><div><h2 class="profile-name-line" '+nicknameColorStyle(p.nickname_color,p.nickname_font,p.nickname_effect)+'>'+prefixBadge(p.prefix,p.prefix_description)+'<span>'+esc(p.first_name||p.username||"Игрок")+'</span></h2><p class="muted">Игрок #'+p.id+(p.username?' · @'+esc(p.username):'')+'</p><span class="player-level">Уровень '+fmt(p.level)+' · '+(p.vip?'💎 VIP':'Обычный аккаунт')+'</span></div></div><div class="stats-grid public-player-stats"><div><small>Сыграно игр</small><b>'+fmt(s.games)+'</b></div><div><small>Побед</small><b>'+fmt(s.wins)+'</b></div><div><small>Поражений</small><b>'+fmt(s.losses)+'</b></div><div><small>Винрейт</small><b>'+s.win_rate+'%</b></div><div><small>Опыт XP</small><b>'+fmt(p.xp)+'</b></div><div><small>Всего поставлено</small><b>'+fmt(s.wagered)+' G</b></div><div><small>Общий результат</small><b class="'+(BigInt(s.net)>=0n?'positive':'negative')+'">'+(BigInt(s.net)>0n?'+':'')+fmt(s.net)+' G</b></div><div><small>Крупнейший выигрыш</small><b>'+fmt(s.biggest_win)+' G</b></div></div>'+(Array.isArray(p.task_titles)&&p.task_titles.length?'<div class="profile-titles">'+p.task_titles.map(t=>'<span class="profile-task-title">'+esc(t)+'</span>').join("")+'</div>':'')+'<p class="muted public-joined">В TOKYONIX с '+date+'</p>'+tradePanel;
  } catch(e) { $("publicPlayerProfile").innerHTML='<p class="muted">'+esc(e.message)+'</p>'; }
}

let marketItemsCache=[];
let marketFilter="all";
const MARKET_BATCH_SIZE=5;
let marketRenderedCount=0;
let marketFilteredItems=[];
let marketLastRenderedSignature="";
let marketLoadPromise=null;
let marketPreviewObserver=null;
let marketItemById=new Map();
function observeMarketPreviews(host){
  const slots=host.querySelectorAll("[data-market-preview]");
  if(!slots.length)return;
  if(!("IntersectionObserver" in window)){
    slots.forEach(slot=>{const item=marketItemById.get(String(slot.dataset.marketPreview));if(item)slot.innerHTML=itemEffectPreview(item,"Пример эффекта после покупки");slot.removeAttribute("data-market-preview");});
    return;
  }
  if(!marketPreviewObserver){
    marketPreviewObserver=new IntersectionObserver(entries=>{
      for(const entry of entries){
        if(!entry.isIntersecting)continue;
        const slot=entry.target,item=marketItemById.get(String(slot.dataset.marketPreview));
        if(item)slot.innerHTML=itemEffectPreview(item,"Пример эффекта после покупки");
        slot.removeAttribute("data-market-preview");
        marketPreviewObserver.unobserve(slot);
      }
    },{root:null,rootMargin:"180px 0px",threshold:0});
  }
  slots.forEach(slot=>marketPreviewObserver.observe(slot));
}
function marketItemMarkup(item){
  const owned=item.owned;
  const starOnly=Number(item.price_gold)===0&&Number(item.price_stars)>0;
  const noPrice=Number(item.price_gold)===0&&Number(item.price_stars)===0;
  const basePrice=BigInt(String(item.price_gold||0));
  const shownPrice=currentPlayerVip&&basePrice>0n?(basePrice/2n>0n?basePrice/2n:1n):basePrice;
  const priceLabel=currentPlayerVip&&basePrice>0n?'<s>'+fmt(basePrice.toString())+'</s> <b>'+fmt(shownPrice.toString())+' GOLD · VIP −50%</b>':(Number(item.price_gold)>0?fmt(item.price_gold)+' GOLD':'');
  const action=owned?'<button class="small-action" disabled>Уже куплено</button>':starOnly?'<button class="small-action" disabled>⭐ Оплата скоро</button>':noPrice?'<button class="small-action" disabled>Нет цены</button>':'<button class="spin market-buy" data-buy-item="'+item.id+'">КУПИТЬ · '+fmt(shownPrice.toString())+' G</button>';
  const kinds={frame:"Рамка",nickname_color:"Цвет ника / эффект",prefix:"Префикс",collectible:"Предмет"};
  const artwork=safeImageUrl(item.image_url)?'<div class="market-item-preview">'+itemArtwork(item)+'</div>':"";
  const preview='<div class="market-preview-slot" data-market-preview="'+item.id+'"></div>';
  return '<article class="market-item" style="--market-accent:'+marketAccent(item)+'">'+artwork+'<div class="market-item-info"><span class="rarity-label">'+esc(cleanItemText(item.rarity,"Обычный"))+' · '+esc(kinds[item.type]||"Предмет")+'</span><b>'+esc(cleanItemText(item.name,"Предмет"))+'</b><p>'+esc(cleanItemText(item.description,""))+'</p>'+preview+'<div class="market-price">'+priceLabel+(Number(item.price_stars)>0?' · '+item.price_stars+' ⭐':'')+'</div>'+action+'</div></article>';
}
function appendMarketBatch(){
  const host=$("marketItems");
  if(!host)return;
  if(marketRenderedCount===0)marketRenderedCount=host.querySelectorAll(".market-item").length;
  host.querySelector("[data-market-more]")?.remove();
  const next=marketFilteredItems.slice(marketRenderedCount,marketRenderedCount+MARKET_BATCH_SIZE);
  if(next.length)host.insertAdjacentHTML("beforeend",next.map(marketItemMarkup).join(""));
  marketRenderedCount+=next.length;
  observeMarketPreviews(host);
  const remaining=marketFilteredItems.length-marketRenderedCount;
  if(remaining>0)host.insertAdjacentHTML("beforeend",'<button type="button" class="small-action market-more" data-market-more>Показать ещё · '+remaining+'</button>');
}
function renderMarketItems(){
  marketFilteredItems=marketItemsCache.filter(item=>marketFilter==="all"||item.type===marketFilter);
  marketRenderedCount=0;
  marketPreviewObserver?.disconnect();
  marketPreviewObserver=null;
  marketItemById=new Map(marketItemsCache.map(item=>[String(item.id),item]));
  $("marketItems").innerHTML="";
  if(!marketFilteredItems.length){$("marketItems").innerHTML='<p class="muted">В этой категории пока нет предметов.</p>';return;}
  appendMarketBatch();
}
async function loadMarket(){
  if(marketLoadPromise)return marketLoadPromise;
  marketLoadPromise=(async()=>{
    try{
      const d=await api("/api/market");
      const items=Array.isArray(d.items)?d.items:[];
      const signature=JSON.stringify(items);
      marketItemsCache=items;
      if(signature!==marketLastRenderedSignature){
        marketLastRenderedSignature=signature;
        renderMarketItems();
      }
      saveAppCache();
    }catch(e){$("marketItems").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
  })();
  try{return await marketLoadPromise;}finally{marketLoadPromise=null;}
}
async function loadInventory(){
  try{
    const d=await api("/api/inventory");
    const kinds={frame:"Рамка",nickname_color:"Цвет ника / эффект",prefix:"Префикс",collectible:"Предмет"};
    const auctionSelect=$("auctionItemSelect");
    const auctionItems=d.items.filter(x=>x.auction_available);
    auctionSelect.innerHTML='<option value="">'+(auctionItems.length?'Выбери предмет из инвентаря':'Нет доступных предметов для аукциона')+'</option>'+auctionItems.map(x=>'<option value="'+x.id+'">'+esc(cleanItemText(x.name,"Предмет"))+' · '+esc(x.rarity)+'</option>').join("");
    $("inventoryList").innerHTML=d.items.map(item=>{
      const equipable=["avatar","frame","nickname_color","nickname_font","nickname_effect","prefix","decoration"].includes(item.type);
      const artwork=item.type==="nickname_color"?"":'<div class="inventory-thumb inventory-artwork">'+itemArtwork(item)+'</div>';
      return '<div class="inventory-item">'+artwork+'<div class="inventory-item-info"><b>'+esc(cleanItemText(item.name,"Предмет"))+'</b><small>ID '+item.id+' · '+esc(item.rarity)+' · '+esc(kinds[item.type]||"Предмет")+'</small>'+itemEffectPreview(item,"Предпросмотр эффекта предмета")+'</div>'+(item.equipped?'<span class="claimed-tag">Надето</span>':equipable?'<button class="small-action inventory-equip" data-equip-item="'+item.id+'">Применить</button>':'<span class="muted">В инвентаре</span>')+'</div>';
    }).join("")||'<p class="muted">Инвентарь пока пуст. Загляни на рынок!</p>';
    saveAppCache();
  }catch(e){$("inventoryList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
async function buyMarketItem(id,button){
  const original=button.textContent;
  button.disabled=true;button.textContent="Покупаем…";
  try{
    const result=await api("/api/market/buy",{item_id:Number(id)});
    playUiSound("success");showBalance(result.balance);button.textContent="Куплено ✓";
    void Promise.allSettled([loadMarket(),loadInventory(),loadTransactions(),loadProfileFeatures()]);
  }catch(e){button.textContent=e.message;button.disabled=false;}
}
async function equipInventoryItem(id,button){
  button.disabled=true;button.textContent="Применяем…";
  try{
    const result=await api("/api/inventory/equip",{item_id:Number(id)});
    playUiSound("equip");button.textContent=result.message;
    void Promise.allSettled([loadInventory(),loadProfileFeatures()]);
  }catch(e){button.textContent=e.message;button.disabled=false;}
}

let activityCategory="all";
async function loadActivity(){
  try{
    const d=await api("/api/activity",{category:activityCategory,date_from:$("activityFrom").value,date_to:$("activityTo").value});
    $("activityList").innerHTML=d.items.map(x=>'<div class="history-row"><div><b>'+esc(x.description)+'</b><small>'+new Date(x.created_at).toLocaleString("ru-RU")+'</small></div><strong class="'+(Number(x.amount)>=0?"positive":"negative")+'">'+(Number(x.amount)>0?"+":"")+fmt(x.amount)+' G</strong></div>').join("")||'<p class="muted">За выбранный период операций нет.</p>';
    saveAppCache();
  }catch(e){$("activityList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
async function loadTransactions(){return loadActivity();}
async function loadDailyShowcase(){
  try{
    const d=await api("/api/daily-showcase");
    if(d.item){
      const p=d.item, owned=!!p.owned;
      const buyAction=owned?'<span class="claimed-tag">Уже в инвентаре</span>':Number(p.price_gold)>0?'<button class="spin" data-daily-buy="'+p.id+'">КУПИТЬ · '+fmt(p.price_gold)+' G</button>':Number(p.price_stars)>0?'<button class="small-action" disabled>⭐ Оплата скоро</button>':'<button class="small-action" disabled>Нет цены</button>';
      const demo=itemEffectPreview(p,"Пример эффекта после покупки");
      $("dailyItem").innerHTML='<article class="market-item">'+(safeImageUrl(p.image_url)?'<div class="market-item-preview">'+itemArtwork(p)+'</div>':"")+'<div class="market-item-info"><span class="rarity-label">'+esc(cleanItemText(p.rarity,"Обычный"))+' · ПРЕДМЕТ ДНЯ</span><b>'+esc(cleanItemText(p.name,"Предмет дня"))+'</b><p>'+esc(cleanItemText(p.description,""))+'</p>'+demo+'<div class="market-price">'+fmt(p.price_gold)+' GOLD'+(p.price_stars?' · '+p.price_stars+' ⭐':'')+'</div>'+buyAction+'</div></article>';
    }else $("dailyItem").innerHTML='<p class="muted">Предмет дня пока не выбран.</p>';
    $("dailyLeaders").innerHTML=d.leaders.map((p,i)=>'<div class="history-row player-link-row"><span class="leader-name-wrap"><span class="leader-name-line"><button type="button" class="leader-name-link" data-player-id="'+p.id+'" '+nicknameColorStyle(p.nickname_color,p.nickname_font,p.nickname_effect)+'>'+["🥇","🥈","🥉"][i]+' '+esc(p.name)+'</button>'+prefixBadge(p.prefix,p.prefix_description)+'</span><small>Игрок #'+p.id+'</small></span><strong class="'+(Number(p.net)>=0?"positive":"negative")+'">'+(Number(p.net)>0?"+":"")+fmt(p.net)+' G</strong></div>').join("")||'<p class="muted">Сегодня пока нет сыгранных игр.</p>';
    const tick=()=>{const now=new Date(),next=new Date(now);next.setUTCHours(24,0,0,0);const ms=next-now;$("dailyCountdown").textContent='До обновления: '+String(Math.floor(ms/3600000)).padStart(2,"0")+':'+String(Math.floor(ms%3600000/60000)).padStart(2,"0")+':'+String(Math.floor(ms%60000/1000)).padStart(2,"0");};
    tick();if(window.dailyTimer)clearInterval(window.dailyTimer);window.dailyTimer=setInterval(tick,1000);
    saveAppCache();
  }catch(e){$("dailyItem").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
function setBusy(value) { busy=value; $("spin").disabled=value || !initData; $("gamePlay").disabled=value || !initData; $("spin").textContent=value ? "⏳ ВРАЩАЕМ…" : "🎰 КРУТИТЬ"; }
function requestId() { return crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}-${Math.random()}`; }

async function loadHistory(){return loadActivity();}
const launchSplashStarted=performance.now();
function hideLaunchSplash(){
  const splash=$("launchSplash");
  if(!splash||splash.dataset.closing==="1")return;
  splash.dataset.closing="1";
  const wait=Math.max(0,1050-(performance.now()-launchSplashStarted));
  window.setTimeout(()=>{
    splash.classList.add("is-leaving");
    window.setTimeout(()=>splash.remove(),850);
  },wait);
}


function showAppLockScreen(){
  const lock=$("appLockScreen"),shell=document.querySelector(".app-shell");
  if(lock)lock.hidden=false;
  if(shell)shell.hidden=true;
  $("launchSplash")?.remove();
}
async function checkAppLockStatus(){
  if(!initData)return;
  try{const state=await requestApiNetwork("/api/app-status",{});if(state.locked)showAppLockScreen();}
  catch{}
}

async function boot() {
  if (!tg) { $("status").textContent="Открой приложение через Telegram, чтобы войти в аккаунт."; return; }
  tg.ready(); tg.expand(); initData=tg.initData;
  window.setInterval(checkAppLockStatus,12000);
  restoreAppCache();
  setBusy(true);
  try {
    const data=await api("/api/login"); const p=data.player;
    $("adminEntry").hidden=false;
    $("adminEntry").textContent=data.is_admin?"🛡️ ОТКРЫТЬ АДМИН-ПАНЕЛЬ":"🛡️ АДМИН-ПАНЕЛЬ · ДОСТУП ВЛАДЕЛЬЦА";
    if(data.account_deleted){$("status").textContent="Этот аккаунт удалён. Восстановить его может только владелец.";return;}
    if(data.banned){$("status").textContent="Аккаунт заблокирован."; $("banReasonText").textContent=data.ban_reason||"Причина не указана администрацией."; $("banUntilText").textContent=data.ban_until?"Блокировка действует до "+new Date(data.ban_until).toLocaleString("ru-RU"):"Блокировка бессрочная."; $("banOverlay").hidden=false; document.querySelectorAll(".nav-item").forEach(x=>x.disabled=true); return;}
    $("greeting").textContent=`Привет, ${p.first_name}!`;
    $("status").textContent="Профиль подключён · удачи за игровыми столами!";
    applyPlayerData(p); $("playerid").textContent=`Игрок #${p.id}`;
    // Warm up the shared Crash round while the rest of the app loads, so opening
    // the game can immediately paint a real round instead of starting from zero.
    api("/api/crash/state").then(data=>{
      crashPrefetchedState=data;
      if(selectedGame==="crash"&&!crashCurrentState)renderCrashState(data);
    }).catch(()=>{});
    setBusy(false);
    // Keep startup light: only load data visible on the home screen.
    // Other sections fetch their data when the player opens them.
    await Promise.all([loadProfileFeatures(),loadDailyShowcase()]);
    saveAppCache();
  } catch(e) {
    if(String(e.message||"").startsWith("APP_LOCKED:"))showAppLockScreen();
    else $("status").textContent=e.message;
  }
  finally { if(!$("appLockScreen")?.hidden) $("launchSplash")?.remove(); else hideLaunchSplash(); }
}
const CRASH_GROWTH_RATE = 0.12;
let crashAnchor = null;
let crashAnimationFrame = null;
let crashLastMultiplierText = "";
let crashLastCashoutText = "";
function drawCrashFrame(now=performance.now()) {
  if(selectedGame!=="crash"||!crashCurrentState)return;
  const data=crashCurrentState;
  const stage=$("crashStage");
  const multiplierEl=$("crashMultiplier");
  const statusEl=$("crashRoundStatus");
  if(data.status==="running"&&crashAnchor){
    const elapsed=Math.max(0,crashAnchor.elapsed+(now-crashAnchor.receivedAt)/1000);
    const multiplier=Math.exp(elapsed*CRASH_GROWTH_RATE);
    const shown= "x"+multiplier.toFixed(2);
    if(shown!==crashLastMultiplierText){multiplierEl.textContent=shown;crashLastMultiplierText=shown;}
    // A continuously easing horizontal travel prevents the rocket from freezing
    // at the chart edge during longer rounds. Vertical movement follows the same
    // exponential multiplier formula as the server.
    const x=8+302*(1-Math.exp(-elapsed/10));
    const growthShape=Math.pow(Math.max(0,Math.log(multiplier)),1.12);
    const y=Math.max(15,130-Math.min(110,growthShape*16));
    const span=Math.max(0,x-8);
    const controlX1=8+span*.28;
    const controlX2=8+span*.72;
    const controlY2=Math.min(130,y+Math.max(5,(130-y)*.34));
    const path="M8 130 C"+controlX1+" 130 "+controlX2+" "+controlY2+" "+x+" "+y;
    $("crashLine").setAttribute("d",path);
    $("crashArea").setAttribute("d",path+" L"+x+" 136 L8 136 Z");
    $("crashRocket").setAttribute("cx",x);
    $("crashRocket").setAttribute("cy",y);
    const wager=data.bet;
    if(wager&&wager.status==="pending"){
      const cashoutText="💰 ЗАБРАТЬ "+fmt(Math.floor(Number(wager.amount)*multiplier))+" GOLD";
      if(cashoutText!==crashLastCashoutText){$("crashCashout").textContent=cashoutText;crashLastCashoutText=cashoutText;}
    }
    statusEl.textContent="РАУНД ИДЁТ · ЗАБИРАЙ ВОВРЕМЯ";
  } else if(data.status==="betting"&&crashAnchor){
    const remaining=Math.max(0,crashAnchor.bettingRemaining-(now-crashAnchor.receivedAt)/1000);
    statusEl.textContent=remaining>0?"СТАВКИ ОТКРЫТЫ · "+remaining.toFixed(1)+" сек":"СТАРТ РАУНДА…";
    multiplierEl.textContent="x1.00";
    $("crashLine").setAttribute("d","M8 130 L8 130");
    $("crashArea").setAttribute("d","M8 130 L8 130 L8 136 Z");
    $("crashRocket").setAttribute("cx",8);
    $("crashRocket").setAttribute("cy",130);
  } else if(data.status==="crashed"){
    const label="КРАШ x"+Number(data.crash_at||1).toFixed(2);
    if(multiplierEl.textContent!==label)multiplierEl.textContent=label;
    statusEl.textContent="РАУНД ЗАВЕРШЁН";
  }
  // Crash chart animation is gameplay feedback and stays smooth even when decorative motion is disabled.
  if(data.status!=="crashed") crashAnimationFrame=requestAnimationFrame(drawCrashFrame);
  else crashAnimationFrame=null;
}
function startCrashAnimation(){
  if(crashAnimationFrame===null)crashAnimationFrame=requestAnimationFrame(drawCrashFrame);
}

// Stop visual work while the Mini App is in the background. This pauses CSS/WAAPI
// effects together and suspends the live chart RAF; both resume when the app returns.
let pausedAppAnimations=[];
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){
    pausedAppAnimations=document.getAnimations().filter(animation=>animation.playState==="running");
    pausedAppAnimations.forEach(animation=>{try{animation.pause();}catch{}});
    if(crashAnimationFrame!==null){
      cancelAnimationFrame(crashAnimationFrame);
      crashAnimationFrame=null;
    }
    if(crashPollTimer){window.clearInterval(crashPollTimer);crashPollTimer=null;}
    return;
  }
  pausedAppAnimations.forEach(animation=>{
    try{if(animation.playState==="paused")animation.play();}catch{}
  });
  pausedAppAnimations=[];
  if(selectedGame==="crash"){
    startCrashAnimation();
    if(!crashPollTimer){refreshCrashState();crashPollTimer=window.setInterval(refreshCrashState,500);}
  }
});
function renderCrashState(data) {
  const now=performance.now();
  const sameRound=crashCurrentState&&String(crashCurrentState.round_id)===String(data.round_id)&&crashCurrentState.status===data.status;
  if(sameRound&&crashAnchor){
    // Poll responses arrive every 500 ms; never rewind the live graph to an older server sample.
    const shownElapsed=crashAnchor.elapsed+(now-crashAnchor.receivedAt)/1000;
    const shownBetting=crashAnchor.bettingRemaining-(now-crashAnchor.receivedAt)/1000;
    crashAnchor={
      receivedAt:now,
      elapsed:data.status==="running"?Math.max(shownElapsed,Number(data.elapsed||0)):Number(data.elapsed||0),
      bettingRemaining:data.status==="betting"?Math.min(shownBetting,Number(data.betting_remaining||0)):Number(data.betting_remaining||0)
    };
  }else{
    crashAnchor={
      receivedAt:now,
      elapsed:Number(data.elapsed||0),
      bettingRemaining:Number(data.betting_remaining||0)
    };
  }
  crashCurrentState=data;
  showBalance(data.balance);
  const stage=$("crashStage");
  const crashed=data.status==="crashed";
  stage.classList.toggle("crash-ended",crashed);
  $("crashRoundId").textContent="Раунд #"+data.round_id;
  const wager=data.bet;
  $("crashBetInfo").textContent=wager?(wager.status==="pending"?"Твоя ставка: "+fmt(wager.amount)+" GOLD":wager.status==="cashed_out"?"Получено "+fmt(wager.payout)+" GOLD · вывод x"+Number(wager.cashout_multiplier).toFixed(2):"Ставка проиграла · −"+fmt(wager.amount)+" GOLD"):"Ты ещё не поставил";
  $("crashBet").hidden=!(data.status==="betting"&&!wager);
  $("crashBet").disabled=crashActionBusy;
  $("crashBet").textContent="🚀 ПОСТАВИТЬ СТАВКУ";
  $("crashCashout").hidden=!(data.status==="running"&&wager&&wager.status==="pending");
  $("crashCashout").disabled=false;
  $("crashCashout").classList.remove("cashout-pending");
  $("crashCashout").textContent="💰 ЗАБРАТЬ ВЫИГРЫШ";
  crashLastCashoutText="";
  if(data.status==="betting") $("crashNote").textContent=wager?"Ставка принята":"Успей поставить до начала раунда.";
  else if(data.status==="running"&&wager?.status==="pending") $("crashNote").textContent="Кнопка вывода работает сразу. Множитель на экране анимируется плавно, результат подтверждает сервер.";
  else if(wager?.status==="cashed_out") $("crashNote").textContent="";
  else if(wager?.status==="lost") $("crashNote").textContent="Краш! Ставка этого раунда проиграла.";
  else if(data.status==="running") $("crashNote").textContent="Раунд уже идёт. Следующий раунд скоро откроет приём ставок.";
  else $("crashNote").textContent="Новый раунд скоро начнётся. Результат уже зафиксирован сервером.";
  startCrashAnimation();
}
async function refreshCrashState() {
  if(!initData||selectedGame!=="crash"||crashPolling||crashActionBusy)return;
  crashPolling=true;
  const version=crashStateVersion;
  try {
    const data=await api("/api/crash/state");
    // Never let an older poll overwrite a bet/cashout that was just pressed.
    if(version===crashStateVersion&&!crashActionBusy)renderCrashState(data);
  } catch(e) {
    if(version===crashStateVersion&&!crashActionBusy)$("crashNote").textContent=e.message;
  } finally { crashPolling=false; }
}
function setGameChoice(choice){
  const select=$("choice");
  if(!select)return;
  const value=String(choice);
  if(value&&!Array.from(select.options).some(option=>option.value===value)){
    const option=document.createElement("option");
    option.value=value;
    option.textContent=/^\d+$/.test(value)?"Число "+value:"";
    select.appendChild(option);
  }
  select.value=value;
  $("gameChoiceControls").querySelectorAll("[data-game-choice]").forEach(button=>{
    button.classList.toggle("active",button.dataset.gameChoice===String(choice));
  });
  updateGameOddsPreview();
}
function updateGameOddsPreview(){
  const output=$("gameOddsPreview");
  if(!output)return;
  const bet=Math.max(0,Math.floor(Number($("gameBetAmount")?.value)||0));
  const choice=$("choice")?.value||"";
  let multiplier=0,label="";
  if(selectedGame==="roulette"){
    if(!choice){output.innerHTML='<small>Введи число от 0 до 36 или выбери цвет.</small>';return;}
    multiplier=choice==="red"||choice==="black"?2:choice==="green"?14:36;
    label=choice==="red"?"Красное":choice==="black"?"Чёрное":choice==="green"?"Зелёное":"Число "+choice;
  }else if(selectedGame==="dice"){
    multiplier=2;label=choice==="low"?"Выпадет 1–3":"Выпадет 4–6";
  }else if(selectedGame==="coin"){
    multiplier=2;label=choice==="heads"?"Орёл":"Решка";
  }else if(selectedGame==="blackjack"){
    output.innerHTML='<div class="game-odds-row"><span>Обычная победа · x2</span><b>'+fmt(bet*2)+' GOLD</b></div><div class="game-odds-row"><span>Натуральный 21 · x2.5</span><b>'+fmt(Math.floor(bet*2.5))+' GOLD</b></div><div class="game-odds-row"><span>Ничья · x1</span><b>'+fmt(bet)+' GOLD</b></div><small>Выплата включает возврат поставленной ставки. Коэффициент зависит от результата раздачи.</small>';
    return;
  }else{output.textContent="";return;}
  const payout=bet*multiplier;
  output.innerHTML='<div class="game-odds-row"><span>Выбор: '+esc(label)+'</span><b>Коэффициент x'+multiplier+'</b></div><div class="game-odds-row"><span>Возможная выплата</span><b>'+fmt(payout)+' GOLD</b></div><small>Выплата включает возврат поставленной ставки.</small>';
}
function selectGame(game,open=true) {
  document.querySelectorAll(".game-card").forEach(b=>b.classList.toggle("active",b.dataset.game===game));
  const slotPanel=$("slotPanel"),gamePanel=document.querySelector(".game-panel");
  if(game==="slots"){
    selectedGame="slots";gamePanelOpen=open;
    slotPanel.hidden=!open;gamePanel.hidden=true;
    return;
  }
  selectedGame=game;gamePanelOpen=open;
  slotPanel.hidden=true;gamePanel.hidden=!open;
  $("gameTitle").textContent=({roulette:"🎡 РУЛЕТКА",blackjack:"🃏 BLACKJACK",dice:"🎲 DICE",coin:"🪙 COIN FLIP",crash:"📈 CRASH"})[game];
  $("choice").innerHTML=({
    roulette:'<option value="7">Число 7</option><option value="red">Красное</option><option value="black">Чёрное</option><option value="green">Зелёное</option>',
    blackjack:'<option value="stand">Автоигра</option>',
    crash:'',
    dice:'<option value="low">1–3</option><option value="high">4–6</option>',
    coin:'<option value="heads">Орёл</option><option value="tails">Решка</option>'
  })[game];
  const controls=$("gameChoiceControls");
  $("gameChoiceLabel").textContent=game==="blackjack"?"РЕЖИМ ИГРЫ":"ТВОЙ ВЫБОР";
  if(game==="roulette"){
    controls.innerHTML='<div class="game-choice-row"><label for="rouletteNumberChoice">ПОСТАВИТЬ НА ЧИСЛО · 0–36</label><input id="rouletteNumberChoice" type="number" min="0" max="36" step="1" value="7" inputmode="numeric"></div><div class="game-choice-caption">Или выбери цвет</div><div class="game-choice-buttons"><button type="button" data-game-choice="red">🔴 Красное · x2</button><button type="button" data-game-choice="black">⚫ Чёрное · x2</button><button type="button" data-game-choice="green">🟢 Зелёное · x14</button></div>';
    $("rouletteNumberChoice").addEventListener("input",event=>{
      const raw=event.target.value;
      if(raw===""){ $("choice").value=""; updateGameOddsPreview(); return; }
      const value=Number(raw);
      if(Number.isInteger(value)&&value>=0&&value<=36)setGameChoice(String(value));
      else{$("choice").value="";updateGameOddsPreview();}
    });
    setGameChoice("7");
  }else if(game==="dice"){
    controls.innerHTML='<div class="game-choice-buttons"><button type="button" data-game-choice="low">1–3 · x2</button><button type="button" data-game-choice="high">4–6 · x2</button></div>';
    setGameChoice("low");
  }else if(game==="coin"){
    controls.innerHTML='<div class="game-choice-buttons"><button type="button" data-game-choice="heads">🪙 Орёл · x2</button><button type="button" data-game-choice="tails">🪙 Решка · x2</button></div>';
    setGameChoice("heads");
  }else{
    controls.innerHTML='<div class="game-auto-choice"><b>Автоматическая раздача</b><span>Игрок и дилер получают карты. Добор до 17 выполняется автоматически.</span></div>';
    setGameChoice("stand");
  }
  controls.querySelectorAll("[data-game-choice]").forEach(button=>button.addEventListener("click",()=>{
    if(game==="roulette"){
      const numberInput=$("rouletteNumberChoice");
      if(numberInput)numberInput.value="";
    }
    setGameChoice(button.dataset.gameChoice);
  }));
  const isCrash=game==="crash";
  $("gameBetBox").hidden=isCrash;
  $("gameChoiceLabel").hidden=isCrash;
  controls.hidden=isCrash;
  $("gameOddsPreview").hidden=isCrash;
  $("gamePlay").hidden=isCrash;
  $("crashGame").hidden=!isCrash;
  $("gameVisual").hidden=isCrash;
  $("blackjackStage").hidden=game!=="blackjack";
  $("rouletteStage").hidden=game!=="roulette";
  $("diceStage").hidden=game!=="dice";
  $("coinStage").hidden=game!=="coin";
  $("gameHint").textContent=({roulette:"Введи число от 0 до 36 или выбери цвет. Коэффициент показывается до ставки.",blackjack:"Авто-блэкджек: победа x2, натуральный 21 x2.5, ничья — возврат ставки.",dice:"Выбери диапазон броска шестигранного кубика.",coin:"Выбери сторону монеты.",crash:"Общие серверные раунды: сделай ставку до старта и забери выигрыш вручную, пока множитель растёт."})[game];
  $("gameResult").textContent=isCrash?"Crash работает в режиме общих раундов.":"Укажи сумму и выбор, затем нажми «Играть».";
  updateGameOddsPreview();
  if(isCrash) {
    if(crashPrefetchedState){
      renderCrashState(crashPrefetchedState);
      crashPrefetchedState=null;
    } else if(crashCurrentState) {
      renderCrashState(crashCurrentState);
    }
    refreshCrashState();
    if(!crashPollTimer) crashPollTimer=window.setInterval(refreshCrashState,500);
  } else {
    if(crashPollTimer){window.clearInterval(crashPollTimer);crashPollTimer=null;}
    if(crashAnimationFrame!==null){cancelAnimationFrame(crashAnimationFrame);crashAnimationFrame=null;}
  }
}
$("spin").addEventListener("click", async () => {
  if (busy || !initData) return;
  const bet=Math.floor(Number($("bet").value));
  if (!Number.isSafeInteger(bet)||bet<10||bet>1000000000){$("result").textContent="Ставка должна быть от 10 до 1 000 000 000 GOLD";return;}
  setBusy(true);$("result").textContent="Барабаны вращаются…";startSlotsAnimation();
  const started=performance.now();
  try {
    const data=await api("/api/slots/play",{bet,requestId:requestId()});
    showBalance(data.balance);
    await finishSlotsAnimation(data.symbols,started,Number(data.multiplier||0)>0);
    $("result").textContent=data.multiplier?`🎉 ПОБЕДА! x${data.multiplier} · Получишь +${fmt(data.payout)} GOLD`:`В этот раз без выигрыша · −${fmt(bet)} GOLD`;
    await Promise.all([loadHistory(),loadProgress(),loadProfileFeatures(),loadDailyShowcase(),loadLeaders()]);
    showLevelRewards(data.level_rewards);
  } catch(e){$("result").textContent=e.message;$("reels").classList.remove("spinning");}
  finally{$("reels").classList.remove("spinning");setBusy(false);}
});
$("crashBet").addEventListener("click",async()=>{
  if(crashActionBusy||!initData||!crashCurrentState)return;
  const bet=Math.floor(Number($("crashBetAmount").value));
  if(!Number.isSafeInteger(bet)||bet<1||bet>1000000000){$("crashNote").textContent="Укажи ставку от 1 до 1 000 000 000 GOLD";return;}
  const request= requestId();
  const previousBalance=BigInt(String(crashCurrentState.balance??"0").replace(/^G/,""));
  const optimisticBalance=(previousBalance>BigInt(bet)?previousBalance-BigInt(bet):0n).toString();
  crashActionBusy=true;
  crashStateVersion++;
  $("crashBet").disabled=true;
  // Instant optimistic confirmation. A failed server validation rolls the display
  // back to the authoritative state; background polling is paused until then.
  crashCurrentState={...crashCurrentState,balance:optimisticBalance,bet:{status:"pending",amount:bet,payout:0,net:0,cashout_multiplier:null}};
  showBalance(crashCurrentState.balance);
  renderCrashState(crashCurrentState);
  $("crashNote").textContent="Ставка принята";
  try {
    const data=await api("/api/crash/bet",{bet,requestId:request});
    showBalance(data.balance);
    crashCurrentState={...crashCurrentState,round_id:data.round_id,balance:data.balance,bet:{...crashCurrentState.bet,amount:data.bet||bet}};
    $("crashNote").textContent="Ставка принята";
    renderCrashState(crashCurrentState);
    $("crashNote").textContent="Ставка принята";
  } catch(e) {
    $("crashNote").textContent=e.message;
    crashCurrentState=null;
  } finally {
    crashActionBusy=false;
    if(!crashCurrentState)refreshCrashState();
    $("crashBet").disabled=false;
    if(crashCurrentState) {
      $("crashBet").disabled=!(crashCurrentState.status==="betting"&&!crashCurrentState.bet);
      $("crashCashout").disabled=false;
    }
  }
});
$("crashCashout").addEventListener("click",async()=>{
  if(crashActionBusy||!initData||!crashCurrentState)return;
  const clickedAt=performance.now();
  const clickElapsed=Math.max(0,Number(crashAnchor?.elapsed||0)+(clickedAt-Number(crashAnchor?.receivedAt||clickedAt))/1000);
  const roundId=crashCurrentState.round_id;
  const wager=crashCurrentState.bet;
  if(!wager||wager.status!=="pending")return;
  crashActionBusy=true;
  crashStateVersion++;
  // Acknowledge the physical tap immediately; do not make the player tap again
  // while the server is confirming the cashout.
  const cashoutButton=$("crashCashout");
  const clickMultiplier=Math.exp(clickElapsed*CRASH_GROWTH_RATE);
  cashoutButton.disabled=true;
  cashoutButton.classList.add("cashout-pending");
  cashoutButton.textContent="✓ ЗАБРАЛ · x"+clickMultiplier.toFixed(2);
  $("crashBetInfo").textContent="Вывод на x"+clickMultiplier.toFixed(2)+" · подтверждаю выплату…";
  $("crashNote").textContent="Моментально показываю момент нажатия · жду подтверждение сервера…";
  try {
    const data=await api("/api/crash/cashout",{roundId,clickElapsed});
    showBalance(data.balance);
    crashCurrentState={...crashCurrentState,balance:data.balance,bet:{...wager,status:"cashed_out",payout:data.payout,net:data.net,cashout_multiplier:data.multiplier}};
    renderCrashState(crashCurrentState);
    $("crashNote").textContent="";
    $("crashBetInfo").textContent="Выигрыш +"+fmt(data.net)+" GOLD · забрал на x"+Number(data.multiplier).toFixed(2);
    // Non-critical panels refresh in the background; they never block the game controls.
    Promise.all([loadHistory(),loadProgress(),loadProfileFeatures(),loadDailyShowcase(),loadLeaders()]).catch(()=>{});
  } catch(e) {
    $("crashNote").textContent=e.message;
    crashCurrentState=null;
  } finally {
    crashActionBusy=false;
    if(!crashCurrentState)refreshCrashState();
    if(crashCurrentState) {
      $("crashBet").disabled=!(crashCurrentState.status==="betting"&&!crashCurrentState.bet);
      $("crashCashout").disabled=false;
    }
  }
});

// Animated game presentation. All final values come exclusively from the server response.
const GAME_MOTION_REDUCED=()=>userReducedMotion||window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches===true;
const GAME_DICE_FACES=["",1,2,3,4,5,6];
function diceResultRotation(v){return ({1:"rotateX(0deg) rotateY(0deg)",2:"rotateX(-90deg) rotateY(0deg)",3:"rotateX(0deg) rotateY(-90deg)",4:"rotateX(0deg) rotateY(90deg)",5:"rotateX(90deg) rotateY(0deg)",6:"rotateX(0deg) rotateY(180deg)"})[v]||"rotateX(0deg) rotateY(0deg)";}
function slotSymbolMarkup(v){const s=String(v??"");return /^7(?:️⃣)?$/u.test(s)?'<span class="slot-cell"><b class="slot-seven" aria-label="7">7</b></span>':'<span class="slot-cell">'+esc(s)+'</span>';}
const GAME_RED_NUMBERS=new Set([1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36]);
function gameWait(ms){return new Promise(resolve=>setTimeout(resolve,GAME_MOTION_REDUCED()?0:ms));}
function runElementAnimation(el,frames,options){
  if(!el)return Promise.resolve();
  if(GAME_MOTION_REDUCED()){el.style.transform=frames.at(-1)?.transform||"";return Promise.resolve();}
  const animation=el.animate(frames,options);
  return animation.finished.catch(()=>{});
}
function startGameAnimation(game){
  const started=performance.now();
  if(game==="roulette"){
    const ring=$("rouletteNumberRing");
    ring.innerHTML=Array.from({length:37},(_,n)=>{
      const angle=n*360/37;
      return `<span class="roulette-number" style="transform:translate(-50%,-50%) rotate(${angle}deg) translateY(-91px) rotate(-${angle}deg)">${n}</span>`;
    }).join("");
    $("rouletteNumber").textContent="?";$("rouletteColor").textContent="КРУТИМСЯ";
    $("rouletteWheel").style.background="conic-gradient("+Array.from({length:37},(_,n)=>{const color=n===0?"#187b50":GAME_RED_NUMBERS.has(n)?"#b32d42":"#17151c";const start=n*360/37,end=(n+1)*360/37;return color+" "+start+"deg "+end+"deg";}).join(",")+")";
    $("rouletteStage").classList.remove("has-result");$("rouletteStage").removeAttribute("data-color");
    $("rouletteStage").classList.add("is-spinning");
    $("rouletteWheel").style.transform="rotate(0deg)";
    $("rouletteBall").style.opacity="1";
  }else if(game==="blackjack"){
    $("blackjackStage").classList.remove("has-result");
    $("dealerCards").innerHTML="";$("playerCards").innerHTML="";
    $("dealerTotal").textContent="";$("playerTotal").textContent="";
    $("blackjackStage").classList.add("is-dealing");
  }else if(game==="dice"){
    $("diceFaceLabel").textContent="КУБИК БРОСАЕТСЯ";
    $("diceStage").classList.remove("has-result");$("diceStage").classList.add("is-rolling");$("diceCube").style.transform="";
  }else if(game==="coin"){
    $("coinSideLabel").textContent="МОНЕТА В ВОЗДУХЕ";
    $("coinStage").classList.remove("has-result");
    $("coin3d").classList.remove("coin-final-heads","coin-final-tails");
    $("coin3d").style.transform="rotateY(0deg)";
    $("coinStage").classList.add("is-flipping");
  }
  return started;
}
async function revealBlackjackHand(hostId,cards,suitOffset){
  const host=$(hostId),suits=["♠","♥","♦","♣"];
  for(let i=0;i<cards.length;i++){
    const rank=String(cards[i]??"—");
    const suit=suits[(i+suitOffset)%suits.length];
    const card=document.createElement("div");
    card.className="blackjack-card";
    card.innerHTML='<span class="card-rank">◆</span><span class="card-suit">✦</span>';
    host.appendChild(card);
    await gameWait(135);
    card.classList.add("revealing");
    await gameWait(170);
    card.classList.toggle("red-card",suit==="♥"||suit==="♦");
    card.innerHTML='<span class="card-rank">'+esc(rank)+'</span><span class="card-suit">'+suit+'</span>';
    card.classList.add("revealed");
  }
}
async function finishGameAnimation(game,result,started){
  const elapsed=performance.now()-started;
  if(game==="blackjack"){
    await gameWait(Math.max(0,350-elapsed));
    await revealBlackjackHand("dealerCards",result.dealer||[],1);
    $("dealerTotal").textContent=String(result.dealer_total??"");
    await gameWait(260);
    await revealBlackjackHand("playerCards",result.player||[],0);
    $("playerTotal").textContent=String(result.player_total??"");
    $("blackjackStage").classList.remove("is-dealing");
    $("blackjackStage").classList.add("has-result");
  }else if(game==="roulette"){
    const number=Number(result.number);
    const color=result.color==="red"?"КРАСНОЕ":result.color==="black"?"ЧЁРНОЕ":"ЗЕЛЁНОЕ";
    // Keep the wheel moving until the server result is ready, then continue from
    // its exact visible angle instead of restarting the animation at zero.
    await gameWait(Math.max(0,900-elapsed));
    const wheel=$("rouletteWheel");
    const computed=getComputedStyle(wheel).transform;
    let currentAngle=0;
    const matrix=computed&&computed!=="none"?computed.match(/^matrix\(([^)]+)\)$/):null;
    if(matrix){
      const parts=matrix[1].split(",").map(Number);
      currentAngle=Math.atan2(parts[1],parts[0])*180/Math.PI;
    }
    currentAngle=((currentAngle%360)+360)%360;
    const finalRotation=360*5-(number*360/37);
    const targetModulo=((finalRotation%360)+360)%360;
    const delta=(targetModulo-currentAngle+360)%360;
    const targetAngle=currentAngle+delta+360*4;
    // Match the constant idle-wheel speed at the handoff, then decelerate smoothly.
    $("rouletteStage").classList.remove("is-spinning");
    wheel.style.transform=`rotate(${currentAngle}deg)`;
    await runElementAnimation(wheel,
      [{transform:`rotate(${currentAngle}deg)`},{transform:`rotate(${targetAngle}deg)`}],
      {duration:4200,easing:"cubic-bezier(.33,.33,.7,1)"});
    wheel.style.transform=`rotate(${targetAngle}deg)`;
    $("rouletteBall").style.opacity="0";
    $("rouletteStage").classList.add("has-result");
    $("rouletteNumber").textContent=String(number);$("rouletteColor").textContent=color;
    $("rouletteStage").dataset.color=result.color;
  }else if(game==="dice"){
    await gameWait(Math.max(0,1250-elapsed));
    const roll=Number(result.roll);
    const cube=$("diceCube");
    const currentPose=getComputedStyle(cube).transform;
    const matrix=currentPose&&currentPose!=="none"?currentPose.match(/^matrix3d\(([^)]+)\)$/):null;
    let angleX=0,angleY=0;
    if(matrix){
      const m=matrix[1].split(",").map(Number);
      angleX=Math.atan2(m[6],m[5])*180/Math.PI;
      angleY=Math.atan2(m[8],m[0])*180/Math.PI;
    }
    $("diceStage").classList.remove("is-rolling");
    cube.style.transform=currentPose&&currentPose!=="none"?currentPose:"rotateX(0deg) rotateY(0deg)";
    const finalPose=diceResultRotation(roll);
    await runElementAnimation(cube,[
      {transform:cube.style.transform},
      {transform:`rotateX(${angleX+720}deg) rotateY(${angleY+1080}deg)`},
      {transform:finalPose}
    ],{duration:1450,easing:"cubic-bezier(.18,.72,.2,1)"});
    cube.style.transform=finalPose;
    $("diceFaceLabel").textContent=`ВЫПАЛО ${roll}`;
    $("diceStage").classList.add("has-result");
  }else if(game==="coin"){
    await gameWait(Math.max(0,1750-elapsed));
    const coin=$("coin3d");
    const currentPose=getComputedStyle(coin).transform;
    let currentAngle=0;
    const matrix=currentPose&&currentPose!=="none"?currentPose.match(/^matrix3d\(([^)]+)\)$/):null;
    if(matrix){
      const m=matrix[1].split(",").map(Number);
      currentAngle=Math.atan2(m[8],m[0])*180/Math.PI;
    }
    const heads=result.side==="heads",targetModulo=heads?0:180;
    const delta=(targetModulo-((currentAngle%360)+360)%360+360)%360;
    const targetAngle=currentAngle+delta+360*3;
    $("coinStage").classList.remove("is-flipping");
    coin.style.transform=currentPose&&currentPose!=="none"?currentPose:"rotateY(0deg)";
    await runElementAnimation(coin,[
      {transform:coin.style.transform},
      {transform:`rotateY(${targetAngle}deg)`}
    ],{duration:1350,easing:"cubic-bezier(.12,.72,.12,1)"});
    coin.style.transform=`rotateY(${targetAngle}deg)`;
    coin.classList.add(heads?"coin-final-heads":"coin-final-tails");
    $("coinSideLabel").textContent=heads?"ОРЁЛ":"РЕШКА";
    $("coinStage").classList.add("has-result");
  }
}
const SLOT_SYMBOLS=["🍒","🍋","🍇","🔔","💎","7️⃣"];
function readSlotTranslateY(element){
  const value=getComputedStyle(element).transform;
  if(!value||value==="none")return 0;
  const match=value.match(/^matrix\(([^)]+)\)$/);
  if(match){const parts=match[1].split(",").map(Number);return Number.isFinite(parts[5])?parts[5]:0;}
  const matrix3d=value.match(/^matrix3d\(([^)]+)\)$/);
  if(matrix3d){const parts=matrix3d[1].split(",").map(Number);return Number.isFinite(parts[13])?parts[13]:0;}
  return 0;
}
function startSlotsAnimation(){
  const reels=$("reels");
  reels.classList.remove("slot-reveal","slot-win");
  reels.classList.add("spinning");
  const windows=Array.from({length:3},(_,index)=>{
    const sequence=Array.from({length:10},()=>SLOT_SYMBOLS[Math.floor(Math.random()*SLOT_SYMBOLS.length)]);
    const strip=document.createElement("div");
    strip.className="slot-reel-strip";
    strip.style.setProperty("--reel-index",String(index));
    strip._slotSequence=sequence;
    strip.innerHTML=[...sequence,...sequence].map(slotSymbolMarkup).join("");
    const windowEl=document.createElement("div");
    windowEl.className="slot-reel-window";
    windowEl.appendChild(strip);
    return windowEl;
  });
  reels.replaceChildren(...windows);
}
async function finishSlotsAnimation(symbols,started,isWin=false){
  await gameWait(Math.max(0,900-(performance.now()-started)));
  const reels=$("reels");
  const items=Array.isArray(symbols)?symbols.slice(0,3):[];
  while(items.length<3)items.push("❔");
  const strips=[...reels.querySelectorAll(".slot-reel-strip")];
  const starts=strips.map(strip=>{
    const y=readSlotTranslateY(strip);
    strip.style.animation="none";
    strip.style.transform="translate3d(0,"+y+"px,0)";
    return y;
  });
  reels.classList.remove("spinning","slot-reveal","slot-win");
  const animations=strips.map((strip,index)=>{
    const sequence=Array.isArray(strip._slotSequence)?strip._slotSequence.slice(0,10):Array.from({length:10},()=>SLOT_SYMBOLS[Math.floor(Math.random()*SLOT_SYMBOLS.length)]);
    // Keep the repeated first symbol as a seamless bridge, then reveal the server result.
    const rows=[...sequence,sequence[0]||"🍒",String(items[index])];
    strip.innerHTML=rows.map(slotSymbolMarkup).join("");
    const from=starts[index];
    const to=-1034;
    strip.style.transform="translate3d(0,"+from+"px,0)";
    const distance=Math.max(0,to-from);
    const duration=Math.max(650,Math.min(1150,1150*distance/1034));
    return runElementAnimation(strip,[
      {transform:"translate3d(0,"+from+"px,0)"},
      {transform:"translate3d(0,"+to+"px,0)"}
    ],{duration,delay:index*145,easing:"cubic-bezier(.12,.78,.18,1)"}).then(()=>{
      strip.style.transform="translate3d(0,"+to+"px,0)";
    });
  });
  await Promise.all(animations);
  reels.classList.add("slot-reveal");
  if(isWin)reels.classList.add("slot-win");
  await gameWait(isWin?1450:650);
  reels.classList.remove("slot-reveal","slot-win");
}

$("gamePlay").addEventListener("click",async()=>{
  if(busy||!initData)return;
  const bet=Math.floor(Number($("gameBetAmount").value));
  if(!Number.isSafeInteger(bet)||bet<10||bet>1000000000){$("gameResult").textContent="Ставка должна быть от 10 до 1 000 000 000 GOLD";return;}
  const choice=$("choice").value;
  if(!choice){$("gameResult").textContent=selectedGame==="roulette"?"Введи число от 0 до 36 или выбери цвет.":"Выбери вариант ставки.";return;}
  const game=selectedGame;
  setBusy(true);$("gameResult").textContent=game==="roulette"?"Колесо набирает скорость…":game==="dice"?"Кубик летит…":game==="coin"?"Монета подброшена…":"Раздаём карты…";
  const animationStarted=startGameAnimation(game);
  try{
    const data=await api("/api/games/play",{game,choice,bet,requestId:requestId()});
    showBalance(data.balance);
    const r=data.result;
    await finishGameAnimation(game,r,animationStarted);
    let detail=r.label;
    if(game==="blackjack")detail=`Твои карты: ${r.player.join(" ")} (${r.player_total}) · Дилер: ${r.dealer.join(" ")} (${r.dealer_total})`;
    $("gameResult").textContent=data.net>0?`🎉 Победа! ${detail} · получишь +${fmt(data.payout)} GOLD`:data.net===0?`🤝 Ничья! ${detail} · возврат ${fmt(data.payout)} GOLD`:`Не повезло. ${detail} · −${fmt(bet)} GOLD`;
    await Promise.all([loadHistory(),loadProgress(),loadProfileFeatures(),loadDailyShowcase(),loadLeaders()]);
    showLevelRewards(data.level_rewards);
  }catch(e){
    $("gameResult").textContent=e.message;
    $("rouletteStage").classList.remove("is-spinning");$("diceStage").classList.remove("is-rolling");$("coinStage").classList.remove("is-flipping");
  }finally{setBusy(false);}
});
$("gameCatalog").addEventListener("click",event=>{const card=event.target.closest("[data-game]");if(card)selectGame(card.dataset.game,true);});
document.querySelectorAll(".bet-adjust").forEach(b=>b.addEventListener("click",()=>{const input=$(b.dataset.target||"bet");const min=Number(input.min||10);input.value=Math.max(min,Math.min(Number(input.max||1000000000),Math.floor(Number(input.value)||min)+Number(b.dataset.delta)));if(input.id==="gameBetAmount")updateGameOddsPreview();}));
document.querySelectorAll("[data-max-target]").forEach(button=>button.addEventListener("click",()=>{const input=$(button.dataset.maxTarget);if(input){input.value=currentGoldBalance.toString();if(input.id==="gameBetAmount")updateGameOddsPreview();}}));
document.querySelectorAll("[data-bet]").forEach(b=>b.addEventListener("click",()=>{$("bet").value=b.dataset.bet;}));
$("bet").addEventListener("change",()=>{$("bet").value=Math.max(10,Math.min(1000000000,Math.floor(Number($("bet").value)||10)));});
$("gameBetAmount").addEventListener("input",updateGameOddsPreview);
$("gameBetAmount").addEventListener("change",()=>{$("gameBetAmount").value=Math.max(10,Math.min(1000000000,Math.floor(Number($("gameBetAmount").value)||10)));updateGameOddsPreview();});
document.querySelectorAll("[data-game-bet]").forEach(button=>button.addEventListener("click",()=>{$("gameBetAmount").value=button.dataset.gameBet;updateGameOddsPreview();}));
selectGame("roulette",false);boot();
let activeScreen = "";
let screenTransitionToken=0;
let screenMotionDirection=1;
const screenElements=[...document.querySelectorAll("[data-screen]")];
const screenNavButtons=[...document.querySelectorAll(".nav-item")];
function clearScreenAnimation(el){
  el.getAnimations?.().forEach(animation=>animation.cancel());
  el.style.removeProperty("opacity");
  el.style.removeProperty("filter");
  el.style.removeProperty("transform");
  el.style.removeProperty("will-change");
}
function setScreen(screen) {
  if(!screen)return;
  const target=screenElements.filter(el=>el.dataset.screen===screen);
  if(!target.length)return;
  const token=++screenTransitionToken;
  const reduced=userReducedMotion;
  const sameScreen=activeScreen===screen;
  const direction=screenMotionDirection;
  screenMotionDirection=1;

  // Cancel previous screen motion to prevent stacked effects on rapid taps/swipes.
  screenElements.forEach(clearScreenAnimation);
  const outgoing=screenElements.filter(el=>!el.hidden&&!target.includes(el));

  if(screen==="games"){
    const slotPanel=$("slotPanel"),gamePanel=document.querySelector(".game-panel");
    if(!gamePanelOpen){slotPanel.hidden=true;gamePanel.hidden=true;}
    else if(selectedGame==="slots"){slotPanel.hidden=false;gamePanel.hidden=true;}
    else{slotPanel.hidden=true;gamePanel.hidden=false;}
  }

  const navScreen=screen==="player-profile"?"players":screen;
  screenNavButtons.forEach(el=>el.classList.toggle("active",el.dataset.tab===navScreen));

  if(reduced||sameScreen){
    screenElements.forEach(el=>{el.hidden=!target.includes(el);});
  }else{
    target.forEach(el=>{el.hidden=false;});
    outgoing.forEach(el=>{
      el.style.willChange="transform, opacity, filter";
      const animation=el.animate(
        [{opacity:1,filter:"blur(0px)",transform:"translate3d(0,0,0) scale(1)"},
         {opacity:0,filter:"blur(10px)",transform:"translate3d("+(-direction*24)+"px,0,0) scale(.985)"}],
        {duration:185,easing:"cubic-bezier(.4,0,1,1)",fill:"forwards"}
      );
      animation.finished.then(()=>{
        if(token!==screenTransitionToken)return;
        el.hidden=true;
        clearScreenAnimation(el);
      }).catch(()=>{});
    });
    const duration=450;
    target.forEach((el,index)=>{
      el.style.willChange="transform, opacity, filter";
      const animation=el.animate(
        [{opacity:0,filter:"blur(13px)",transform:"translate3d("+(direction*42)+"px,0,0) scale(.975)"},
         {opacity:1,filter:"blur(0px)",transform:"translate3d(0,0,0) scale(1)"}],
        {duration,delay:Math.min(index*26,104),easing:"cubic-bezier(.16,1,.3,1)",fill:"both"}
      );
      animation.finished.then(()=>{
        if(token!==screenTransitionToken)return;
        clearScreenAnimation(el);
      }).catch(()=>{});
    });
  }

  activeScreen=screen;
  document.body.classList.toggle("profile-scroll-mode",screen==="profile"||screen==="player-profile");
  if(!sameScreen)window.scrollTo({top:0,behavior:"instant"});
  if(screen==="profile"||screen==="home"){
    apiCacheRefreshBypass.add("/api/profile/stats");
    void loadProfileFeatures();
  }
}
document.addEventListener("tokyonix:api-cache-updated",event=>{
  const path=event.detail?.path;
  const refreshers={
    "/api/profile/stats":()=>{if(activeScreen==="profile"||activeScreen==="home"){apiCacheRefreshBypass.add("/api/profile/stats");loadProfileFeatures();}},
    "/api/activity":()=>{if(activeScreen==="activity"||activeScreen==="settings")loadActivity();},
    "/api/inventory":()=>{if(activeScreen==="profile"||activeScreen==="settings"||activeScreen==="market")loadInventory();},
    "/api/progress":()=>{if(activeScreen==="tasks"){taskGroupsCache=null;loadProgress(true);}},
    "/api/leaderboard":()=>{if(activeScreen==="players")loadLeaders(recordType);},
    "/api/market":()=>{if(activeScreen==="market")loadMarket();}
  };
  if(!refreshers[path])return;
  apiCacheRefreshBypass.add(path);
  refreshers[path]();
});
document.querySelectorAll(".nav-item").forEach(button=>button.addEventListener("click",()=>{
  const tab=button.dataset.tab;setScreen(tab);
  if(tab==="tasks")loadProgress();
  if(tab==="profile")loadInventory();
  if(tab==="market"){loadMarket();loadAuction();loadTrades();}
  if(tab==="players")loadLeaders();
  if(tab==="chat")loadChat();
  if(tab==="settings")setSettingsTab("general");
  if(tab==="updates"){}
}));

// Horizontal swipe navigation. Vertical scrolling and form controls remain untouched.
(function initSwipeNavigation(){
  const main=document.querySelector(".app-shell main");
  if(!main)return;
  const tabs=screenNavButtons.map(button=>button.dataset.tab);
  const tabButtons=new Map(screenNavButtons.map(button=>[button.dataset.tab,button]));
  const ignoredSwipeTarget="input,textarea,select,button,a,[contenteditable=true],.market-filter-row,.game-tabs,.admin-tabs,.radio-genres,.history-list,.chat-messages";
  let start=null;
  main.addEventListener("touchstart",event=>{
    if(event.touches.length!==1){start=null;return;}
    const target=event.target instanceof Element?event.target:null;
    if(!target||target.closest(ignoredSwipeTarget)){start=null;return;}
    const touch=event.touches[0];
    start={x:touch.clientX,y:touch.clientY,time:performance.now()};
  },{passive:true});
  const clear=()=>{start=null;};
  main.addEventListener("touchcancel",clear,{passive:true});
  main.addEventListener("touchend",event=>{
    if(!start||!event.changedTouches.length)return;
    const touch=event.changedTouches[0];
    const dx=touch.clientX-start.x,dy=touch.clientY-start.y;
    const elapsed=performance.now()-start.time;
    start=null;
    if(elapsed>900||Math.abs(dx)<72||Math.abs(dx)<Math.abs(dy)*1.35)return;
    const current=activeScreen==="player-profile"?"players":activeScreen;
    const index=tabs.indexOf(current);
    if(index<0)return;
    const nextIndex=Math.max(0,Math.min(tabs.length-1,index+(dx<0?1:-1)));
    if(nextIndex===index)return;
    screenMotionDirection=dx<0?1:-1;
    tabButtons.get(tabs[nextIndex])?.click();
  },{passive:true});
})();

$("marketItems").addEventListener("click",event=>{const more=event.target.closest("[data-market-more]");if(more){appendMarketBatch();return;}const b=event.target.closest("[data-buy-item]");if(b)buyMarketItem(b.dataset.buyItem,b);});
$("inventoryList").addEventListener("click",event=>{const b=event.target.closest("[data-equip-item]");if(b)equipInventoryItem(b.dataset.equipItem,b);});
$("refreshInventory").addEventListener("click",loadInventory);
document.querySelectorAll("[data-market-filter]").forEach(b=>b.addEventListener("click",()=>{marketFilter=b.dataset.marketFilter;document.querySelectorAll("[data-market-filter]").forEach(x=>x.classList.toggle("active",x===b));renderMarketItems();}));

$("playerProfileBack").addEventListener("click",()=>setScreen("players"));
document.querySelectorAll(".season-choice").forEach(button=>button.addEventListener("click",()=>{
  const theme=button.dataset.theme;
  if(theme==="default")document.body.removeAttribute("data-season");
  else if(["winter","spring","summer","autumn"].includes(theme))document.body.dataset.season=theme;
  else return;
  document.querySelectorAll(".season-choice").forEach(el=>el.classList.toggle("selected",el===button));
  try{if(theme==="default")localStorage.removeItem("tokyonix-season");else localStorage.setItem("tokyonix-season",theme);}catch{}
}));
try{
  const savedTheme=localStorage.getItem("tokyonix-season");
  if(savedTheme&&["winter","spring","summer","autumn"].includes(savedTheme)){
    document.body.dataset.season=savedTheme;
    document.querySelectorAll(".season-choice").forEach(el=>el.classList.toggle("selected",el.dataset.theme===savedTheme));
  }else{
    document.body.removeAttribute("data-season");
    document.querySelectorAll(".season-choice").forEach(el=>el.classList.toggle("selected",el.dataset.theme==="default"));
  }
}catch{
  document.body.removeAttribute("data-season");
  document.querySelectorAll(".season-choice").forEach(el=>el.classList.toggle("selected",el.dataset.theme==="default"));
}
initSoundSettings();
initMotionSettings();
initRadioSystem();
setScreen("home");


$("dailyClaim").addEventListener("click",async()=>{
  const button=$("dailyClaim");
  button.disabled=true;
  let refreshAfterClaim=false;
  try {
    const d=await api("/api/daily/claim");
    showBalance(d.balance);
    $("dailyStatus").textContent=d.message+(d.claimed?" · +"+fmt(d.amount)+" GOLD":"");
    if(d.claimed){
      if($("profileXp")&&d.xp!=null)$("profileXp").textContent=fmt(d.xp);
      if(d.level!=null){
        if($("profileLevel"))$("profileLevel").textContent=fmt(d.level);
        if($("level"))$("level").textContent=fmt(d.level);
        renderLevelProgress(d.xp??0,d.level);
      }
      showLevelRewards(d.level_rewards);
      refreshAfterClaim=true;
    }
  } catch(e) { $("dailyStatus").textContent=e.message; }
  finally { button.disabled=false; }
  if(refreshAfterClaim){
    void Promise.allSettled([loadProfileFeatures(),loadTransactions(),loadProgress(),loadLeaders()]);
  }
});
$("loadLeaders").addEventListener("click",()=>loadLeaders());
document.querySelectorAll("[data-record-type]").forEach(b=>b.addEventListener("click",()=>loadLeaders(b.dataset.recordType)));
$("refreshActivity").addEventListener("click",loadActivity);
document.querySelectorAll("[data-activity-filter]").forEach(b=>b.addEventListener("click",()=>{activityCategory=b.dataset.activityFilter;document.querySelectorAll("[data-activity-filter]").forEach(x=>x.classList.toggle("active",x===b));loadActivity();}));
// Settings navigation is handled by the shared [data-tab] navigation above.

$("openActivityHistory").addEventListener("click",()=>{setScreen("activity");loadActivity();});
$("activityBack").addEventListener("click",()=>{setScreen("settings");setSettingsTab("account");});
function setSettingsTab(name){
  document.querySelectorAll("[data-settings-tab]").forEach(b=>b.classList.toggle("active",b.dataset.settingsTab===name));
  document.querySelectorAll("[data-settings-panel]").forEach(panel=>panel.hidden=panel.dataset.settingsPanel!==name);
}
document.querySelectorAll("[data-settings-tab]").forEach(button=>button.addEventListener("click",()=>setSettingsTab(button.dataset.settingsTab)));
$("redeemPromo").addEventListener("click",async()=>{const b=$("redeemPromo");b.disabled=true;try{const d=await api("/api/promo/redeem",{code:$("promoCodeInput").value});showBalance(d.balance);$("promoStatus").textContent=d.message+" +"+fmt(d.amount)+" GOLD";$("promoCodeInput").value="";await loadActivity();await loadLeaders();}catch(e){$("promoStatus").textContent=e.message;}finally{b.disabled=false;}});
$("deleteAccount").addEventListener("click",async()=>{if(!confirm("Удалить аккаунт? Баланс и прогресс сохранятся, но вход будет закрыт. Восстановить сможет только владелец."))return;if(!confirm("Подтверди удаление аккаунта ещё раз."))return;try{await api("/api/account/delete");$("status").textContent="Аккаунт удалён. Для восстановления обратись к владельцу.";document.querySelectorAll(".nav-item").forEach(x=>x.disabled=true);}catch(e){alert(e.message);}});
$("dailyItem").addEventListener("click",async event=>{if(event.target.closest("[data-prefix-info]"))return;const b=event.target.closest("[data-daily-buy]");if(!b)return;b.disabled=true;b.textContent="Покупаем…";try{const d=await api("/api/market/buy",{item_id:Number(b.dataset.dailyBuy)});playUiSound("success");showBalance(d.balance);b.textContent="Куплено ✓";void Promise.allSettled([loadMarket(),loadInventory(),loadDailyShowcase(),loadActivity(),loadLeaders()]);}catch(e){b.textContent=e.message;b.disabled=false;}});

$("refreshProgress").addEventListener("click",loadProgress);


// OWNER ADMIN PANEL
function adminMessage(message, bad=false, success=false){
  const el=$("adminMessage"); if(!el)return;
  el.textContent=message; el.classList.toggle("error",bad); el.classList.toggle("success",success);
}
async function openAdminPanel(){
  const entry=$("adminEntry");
  if(entry)entry.disabled=true;
  setScreen("admin");
  adminTab("overview");
  adminMessage("Проверяем права владельца на сервере…");
  try{
    const access=await api("/api/admin/check");
    isOwnerAdmin=!!access.owner;
    const roleRow=$("admAdminRoleRow");if(roleRow)roleRow.hidden=!isOwnerAdmin;
    const resetPlayerButton=$("admResetPlayer");if(resetPlayerButton)resetPlayerButton.hidden=!isOwnerAdmin;
    const resetAllZone=$("admResetAllZone");if(resetAllZone)resetAllZone.hidden=!isOwnerAdmin;
    const ownerTools=$("admOwnerPlayerTools");if(ownerTools)ownerTools.hidden=!isOwnerAdmin;
    document.querySelectorAll("[data-owner-only]").forEach(el=>{el.hidden=!isOwnerAdmin;});
    if(!isOwnerAdmin){
      document.querySelectorAll('[data-admin-section]').forEach(el=>{el.hidden=!["players","player-list"].includes(el.dataset.adminSection);});
      adminTab("player-list");
      adminMessage("Доступ модератора подтверждён. Доступно только управление участниками.",false,true);
      await loadAdminPlayers();
    }else{
      adminTab("overview");
      adminMessage("Доступ владельца подтверждён. Загружаем панель…");
      const results=await Promise.allSettled([loadAdminOverview(),loadAdminPlayers(),loadAdminSettings(),loadAdminGames(),loadAdminMarket(),loadAdminDeleted(),loadAdminPromos()]);
      const failed=results.filter(x=>x.status==="rejected").length;
      adminMessage(failed?"Панель открыта, но часть разделов не загрузилась. Попробуй обновить их позже.":"Панель владельца активна.",failed>0);
    }
  }catch(e){
    let message=e.message||"Не удалось проверить доступ.";
    if(message.includes("ADMIN_TELEGRAM_ID"))message="Render не настроен: добавь в Environment переменную ADMIN_TELEGRAM_ID со своим числовым Telegram ID и перезапусти сервис.";
    else if(message.includes("Роль администратора не найдена"))message="Сервер пока не видит выданную этому аккаунту роль. Попроси владельца снять и повторно выдать права админа, затем полностью перезапусти Mini App.";
    else if(message.includes("Не удалось подтвердить Telegram-профиль"))message="Telegram не передал данные авторизации. Закрой Mini App, заново открой её через бота и повтори вход.";
    adminMessage(message,true);
  }finally{if(entry)entry.disabled=false;}
}
function adminTab(name){
  document.querySelectorAll(".admin-tab").forEach(b=>b.classList.toggle("active",b.dataset.adminTab===name));
  document.querySelectorAll("[data-admin-section]").forEach(s=>s.hidden=s.dataset.adminSection!==name);
}
async function loadAdminOverview(){
  try{
    const d=await api("/api/admin/overview");
    $("admPlayers").textContent=fmt(d.players);$("admActive").textContent=fmt(d.active);
    $("admGames").textContent=fmt(d.games);$("admGold").textContent=fmt(d.gold);
    $("admWagered").textContent=fmt(d.wagered);$("admPayouts").textContent=fmt(d.payouts);
  }catch(e){adminMessage(e.message,true);}
}
async function loadAdminPlayers(reset=true){
  try{
    const query=$("admPlayerQuery").value.trim();
    if(reset){adminPlayerOffset=0;adminPlayersCache={};$("admPlayerList").innerHTML='<p class="muted">Загружаем игроков…</p>';}
    const d=await api("/api/admin/players",{query,offset:adminPlayerOffset,limit:50});
    const rows=d.players.map(p=>{
      adminPlayersCache[String(p.id)]=p;
      adminPlayersCache[String(p.player_id)]=p;
      return '<button type="button" class="admin-player-row" data-admin-player="'+p.id+'"><span><b>'+esc(p.first_name||p.username||"Игрок")+'</b><small>Игрок #'+p.player_id+(p.username?' · @'+esc(p.username):'')+(p.is_admin?' · 🛡️ АДМИН':'')+(p.banned?' · 🚫 БАН':'')+'</small></span><strong>'+(isOwnerAdmin?fmt(p.gold)+' G':'МОДЕРАЦИЯ')+'</strong></button>';
    }).join("");
    if(reset)$("admPlayerList").innerHTML=rows||'<p class="muted">Игроки не найдены.</p>';
    else $("admPlayerList").insertAdjacentHTML("beforeend",rows);
    adminPlayerOffset=Number(d.next_offset||adminPlayerOffset+d.players.length);
    const more=$("admPlayerList").querySelector("[data-admin-player-more]");
    if(more)more.remove();
    if(d.has_more)$("admPlayerList").insertAdjacentHTML("beforeend",'<button class="small-action admin-load-more" data-admin-player-more>ЗАГРУЗИТЬ ЕЩЁ 50</button>');
  }catch(e){if(reset)$("admPlayerList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';else adminMessage(e.message,true);}
}
function selectAdminPlayer(id){
  const p=adminPlayersCache[String(id)];
  if(!p){adminMessage("Не удалось найти данные выбранного игрока. Повтори поиск.",true);return;}
  adminTab("players");
  $("admTargetId").value=p.id;
  $("admSelectedPlayer").textContent=(p.first_name||p.username||"Игрок")+" · Игрок #"+p.player_id+(p.username?" · @"+p.username:"");
  if(isOwnerAdmin){
    $("admGoldInput").value=p.gold;$("admXpInput").value=p.xp;$("admLevelInput").value=p.level;
    $("admBannedInput").checked=p.banned;$("admVipInput").checked=!!p.vip;
    $("admBanReason").value=p.ban_reason||"";
    $("admBanHours").value=p.ban_until?Math.max(1,Math.ceil((new Date(p.ban_until)-Date.now())/3600000)):0;
    $("admWarningCount").value=p.warning_count||0;
    if($("admAdminInput"))$("admAdminInput").checked=!!p.is_admin;
  }else{
    $("admSelectedPlayer").textContent+=" · Предупреждений: "+Number(p.warning_count||0);
  }
  if($("admOwnerPlayerTools"))$("admOwnerPlayerTools").hidden=!isOwnerAdmin;
  if($("admModeratorTools"))$("admModeratorTools").hidden=false;
  $("admPlayerInventory").innerHTML="";
  $("admPlayerTxList").innerHTML="";
}
async function saveAdminPlayer(){
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  const button=$("admSavePlayer"),original=button.textContent;
  button.disabled=true;button.textContent="СОХРАНЯЕМ…";adminMessage("Отправляем изменения на сервер…");
  try{
    const saved=await api("/api/admin/player/update",{target_id:Number(id),gold:$("admGoldInput").value,xp:$("admXpInput").value,level:$("admLevelInput").value,banned:$("admBannedInput").checked,vip:$("admVipInput").checked,ban_reason:$("admBanReason").value,ban_hours:$("admBanHours").value,warning_count:$("admWarningCount").value});
    if(String(id)===currentPlayerId)applyPlayerData(saved.player);
    adminMessage("✓ Изменения успешно применены и сохранены.",false,true);
    void Promise.allSettled([loadAdminPlayers(),loadAdminOverview()]);
  }catch(e){adminMessage(e.message,true);}
  finally{button.disabled=false;button.textContent=original;}
}
async function loadAdminPlayerTransactions(){
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  try{
    const d=await api("/api/admin/player/transactions",{target_id:Number(id)});
    $("admPlayerTxList").innerHTML=d.transactions.map(t=>'<div class="history-row"><div><b>'+esc(t.description)+'</b><small>'+new Date(t.created_at).toLocaleString("ru-RU")+'</small></div><strong class="'+(Number(t.amount)>=0?'positive':'negative')+'">'+(Number(t.amount)>0?'+':'')+fmt(t.amount)+' G</strong></div>').join("")||'<p class="muted">Операций нет.</p>';
  }catch(e){adminMessage(e.message,true);}
}
async function loadAdminSettings(){
  try{
    const d=await api("/api/admin/settings");const s=d.settings;
    $("admDailyReward").value=s.daily_reward||1000;$("admMinBet").value=s.min_bet||10;
    $("admMaxBet").value=s.max_bet||1000000000;$("admStarsRate").value=s.stars_rate||10000;
    renderAdminAppLock(String(s.app_locked||"false").toLowerCase()==="true");
  }catch(e){adminMessage(e.message,true);}
}
function renderAdminAppLock(enabled){
  const button=$("admAppLockToggle"),status=$("admAppLockStatus");
  if(!button||!status)return;
  button.dataset.enabled=enabled?"1":"0";
  button.textContent=enabled?"🔓 ВЫКЛЮЧИТЬ БЛОКИРОВКУ":"🔒 ВКЛЮЧИТЬ БЛОКИРОВКУ";
  button.classList.toggle("danger",!enabled);button.classList.toggle("success",enabled);
  status.textContent=enabled?"Приложение закрыто для всех игроков. Только владелец может открыть его снова.":"Приложение открыто. Игроки могут входить как обычно.";
}
async function toggleAdminAppLock(){
  const button=$("admAppLockToggle"),enabled=button?.dataset.enabled==="1";
  const next=!enabled;
  const prompt=next?"Включить блокировку для всех игроков? Текущие игроки будут закрыты в течение 12 секунд.":"Выключить блокировку и снова открыть приложение всем игрокам?";
  if(!confirm(prompt))return;
  button.disabled=true;
  try{
    const result=await api("/api/admin/app-lock",{save:true,enabled:next});
    renderAdminAppLock(!!result.enabled);
    adminMessage(result.enabled?"Блокировка приложения включена.":"Блокировка приложения выключена.",false,true);
  }catch(e){adminMessage(e.message,true);}
  finally{button.disabled=false;}
}

async function saveAdminSettings(){
  const button=$("admSaveSettings"),original=button.textContent;
  button.disabled=true;button.textContent="СОХРАНЯЕМ…";
  try{
    await api("/api/admin/settings",{save:true,values:{daily_reward:$("admDailyReward").value,min_bet:$("admMinBet").value,max_bet:$("admMaxBet").value,stars_rate:$("admStarsRate").value}});
    adminMessage("Настройки экономики сохранены.",false,true);
  }catch(e){adminMessage(e.message,true);}
  finally{button.disabled=false;button.textContent=original;}
}
async function loadAdminGames(){
  const names={slots:"🎰 Слоты",roulette:"🎡 Рулетка",blackjack:"🃏 Blackjack",dice:"🎲 Dice",coin:"🪙 Coin Flip",crash:"📈 Crash"};
  try{
    const d=await api("/api/admin/games");
    $("admGameList").innerHTML=Object.entries(names).map(([k,v])=>'<label class="admin-game-row"><span>'+v+'</span><input type="checkbox" data-admin-game="'+k+'" '+(d.games[k]?'checked':'')+'></label>').join("");
    document.querySelectorAll("[data-admin-game]").forEach(el=>el.addEventListener("change",async()=>{
      try{await api("/api/admin/games",{save:true,game:el.dataset.adminGame,enabled:el.checked});adminMessage("Статус игры изменён.");}
      catch(e){el.checked=!el.checked;adminMessage(e.message,true);}
    }));
  }catch(e){$("admGameList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
function resetAdminItem(){
  $("admItemId").value="";$("admItemName").value="";$("admItemDescription").value="";
  $("admItemGold").value="0";$("admItemStars").value="0";$("admItemRarity").value="Обычный";$("admItemType").value="collectible";$("admItemEffect").value="";$("admItemImage").value="";$("admItemAuctionable").checked=true;$("admItemTradable").checked=true;$("admItemEnabled").checked=true;
}
function editAdminItem(id){
  const p=adminItemsCache[String(id)];if(!p)return;
  $("admItemId").value=p.id;$("admItemName").value=p.name;$("admItemDescription").value=p.description;
  $("admItemGold").value=p.price_gold;$("admItemStars").value=p.price_stars;$("admItemRarity").value=p.rarity;$("admItemType").value=p.type||"collectible";$("admItemEffect").value=p.effect_value||"";$("admItemImage").value=p.image_url||"";$("admItemAuctionable").checked=!!p.auctionable;$("admItemTradable").checked=!!p.tradable;$("admItemEnabled").checked=p.enabled;
  window.scrollTo({top:0,behavior:"smooth"});
}
async function loadAdminMarket(){
  try{
    const d=await api("/api/admin/market");adminItemsCache={};
    $("admMarketList").innerHTML=d.items.map(p=>{
      adminItemsCache[String(p.id)]=p;
      return '<div class="history-row"><div><b>'+esc(p.name)+'</b><small>'+esc(p.rarity)+' · '+fmt(p.price_gold)+' GOLD · '+p.price_stars+' ⭐ · '+(p.enabled?'доступен':'скрыт')+'</small></div><span class="admin-actions"><button class="small-action" data-item-edit="'+p.id+'">Изменить</button><button class="small-action danger" data-item-delete="'+p.id+'">Удалить</button></span></div>';
    }).join("")||'<p class="muted">Предметов пока нет.</p>';
    document.querySelectorAll("[data-item-edit]").forEach(b=>b.addEventListener("click",()=>editAdminItem(b.dataset.itemEdit)));
    document.querySelectorAll("[data-item-delete]").forEach(b=>b.addEventListener("click",async()=>{
      if(!confirm("Удалить предмет из рынка?"))return;
      try{await api("/api/admin/market",{action:"delete",id:Number(b.dataset.itemDelete)});await loadAdminMarket();adminMessage("Предмет удалён.");}
      catch(e){adminMessage(e.message,true);}
    }));
  }catch(e){$("admMarketList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
async function saveAdminItem(){
  const button=$("admSaveItem"),original=button.textContent;
  button.disabled=true;button.textContent="СОХРАНЯЕМ…";
  try{
    await api("/api/admin/market",{action:"save",id:$("admItemId").value||0,name:$("admItemName").value,description:$("admItemDescription").value,price_gold:$("admItemGold").value,price_stars:$("admItemStars").value,rarity:$("admItemRarity").value,item_type:$("admItemType").value,effect_value:$("admItemEffect").value,image_url:$("admItemImage").value,auctionable:$("admItemAuctionable").checked,tradable:$("admItemTradable").checked,enabled:$("admItemEnabled").checked});
    resetAdminItem();adminMessage("Предмет сохранён.",false,true);
    void loadAdminMarket();
  }catch(e){adminMessage(e.message,true);}
  finally{button.disabled=false;button.textContent=original;}
}
async function sendAdminBroadcast(){
  const message=$("admBroadcastMessage").value.trim();if(!message){$("admBroadcastResult").textContent="Напиши текст объявления.";return;}
  if(!confirm("Отправить это сообщение всем игрокам из базы?"))return;
  $("admSendBroadcast").disabled=true;
  try{
    const d=await api("/api/admin/broadcast",{message});
    $("admBroadcastResult").textContent='Отправлено: '+d.sent+' · Ошибок: '+d.failed+' · Всего: '+d.total;
    $("admBroadcastMessage").value="";
  }catch(e){$("admBroadcastResult").textContent=e.message;}
  finally{$("admSendBroadcast").disabled=false;}
}

$("adminBack").addEventListener("click",()=>setScreen("profile"));
document.querySelectorAll(".admin-tab").forEach(b=>b.addEventListener("click",()=>{adminTab(b.dataset.adminTab);if(b.dataset.adminTab==="player-list")loadAdminPlayers(true);}));
$("admRefreshOverview").addEventListener("click",loadAdminOverview);
$("admPlayerSearch").addEventListener("click",()=>loadAdminPlayers(true));
$("admPlayerQuery").addEventListener("keydown",event=>{if(event.key==="Enter")loadAdminPlayers(true);});
$("admPlayerList").addEventListener("click",event=>{
  const player=event.target.closest("[data-admin-player]");
  if(player){selectAdminPlayer(player.dataset.adminPlayer);return;}
  if(event.target.closest("[data-admin-player-more]"))loadAdminPlayers(false);
});
$("admSavePlayer").addEventListener("click",saveAdminPlayer);
$("admPlayerTransactions").addEventListener("click",loadAdminPlayerTransactions);
$("admViewInventory").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  const host=$("admPlayerInventory");host.innerHTML='<p class="muted">Загружаем инвентарь…</p>';
  try{
    const d=await api("/api/admin/player/inventory",{target_id:Number(id)});
    host.innerHTML='<h4>Инвентарь · '+esc(d.player.name)+' · Игрок #'+d.player.player_id+'</h4>'+d.items.map(item=>'<div class="history-row"><div><b>'+esc(item.name)+'</b><small>'+esc(item.rarity)+' · '+esc(item.type)+' · '+new Date(item.acquired_at).toLocaleString("ru-RU")+'</small></div><span><strong>'+(item.equipped?'НАДЕТО':'В ИНВЕНТАРЕ')+'</strong> <button class="small-action danger" data-admin-remove-item="'+item.id+'">Забрать</button></span></div>').join("")||'<p class="muted">Инвентарь пуст.</p>';
  }catch(e){host.innerHTML='<p class="admin-message error">'+esc(e.message)+'</p>';}
});
$("admPlayerInventory").addEventListener("click",async event=>{
  const button=event.target.closest("[data-admin-remove-item]");if(!button)return;
  const id=$("admTargetId").value;if(!id)return;
  if(!confirm("Забрать этот предмет у игрока?"))return;
  try{await api("/api/admin/player/inventory/manage",{action:"remove",target_id:Number(id),item_id:Number(button.dataset.adminRemoveItem)});adminMessage("Предмет забран.",false,true);$("admViewInventory").click();}
  catch(e){adminMessage(e.message,true);}
});
$("admClearInventory").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  if(!confirm("Полностью очистить инвентарь игрока? Все предметы будут удалены, а оформление профиля сброшено. Баланс и игровой прогресс останутся."))return;
  const phrase=prompt("Для подтверждения введи точно: ОЧИСТИТЬ ИНВЕНТАРЬ "+id);
  if(phrase!=="ОЧИСТИТЬ ИНВЕНТАРЬ "+id){adminMessage("Подтверждение не совпало. Ничего не изменено.",true);return;}
  try{const result=await api("/api/admin/player/inventory/manage",{action:"clear",target_id:Number(id),confirmation:phrase});$("admPlayerInventory").innerHTML="<p class='muted'>Инвентарь пуст.</p>";adminMessage(result.message,false,true);}
  catch(e){adminMessage(e.message,true);}
});
$("admSaveAdminRole").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  if(!isOwnerAdmin){adminMessage("Выдавать права может только владелец.",true);return;}
  const enabled=$("admAdminInput").checked;
  if(!confirm((enabled?"Выдать":"Снять")+" права администратора этому игроку?"))return;
  try{
    await api("/api/admin/player/admin-role",{target_id:Number(id),enabled});
    if(adminPlayersCache[String(id)])adminPlayersCache[String(id)].is_admin=enabled;
    adminMessage(enabled?"Права администратора выданы.":"Права администратора сняты.",false,true);
    await loadAdminPlayers();
  }catch(e){adminMessage(e.message,true);}
});
$("admResetPlayer").addEventListener("click",async()=>{
  if(!isOwnerAdmin){adminMessage("Сброс аккаунтов доступен только владельцу.",true);return;}
  const id=$("admTargetId").value;
  if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  const player=adminPlayersCache[String(id)];
  const label=player?(player.first_name||player.username||("Игрок #"+player.player_id)):"Игрок";
  if(!confirm("Полностью обнулить аккаунт "+label+"? Будут удалены его игровой прогресс, GOLD, предметы и история. Это необратимо."))return;
  const phrase=prompt("Для подтверждения введи точно: ОБНУЛИТЬ АККАУНТ "+id);
  if(phrase!=="ОБНУЛИТЬ АККАУНТ "+id){adminMessage("Подтверждение не совпало. Ничего не изменено.",true);return;}
  try{
    const result=await api("/api/admin/account/reset",{scope:"player",target_id:Number(id),confirmation:phrase});
    adminMessage(result.message,false,true);
    await Promise.all([loadAdminPlayers(),loadAdminOverview()]);
    selectAdminPlayer(id);
    if(String(id)===currentPlayerId){const fresh=await api("/api/profile/stats");applyPlayerData(fresh.player);}
  }catch(e){adminMessage(e.message,true);}
});
$("admResetAll").addEventListener("click",async()=>{
  if(!isOwnerAdmin){adminMessage("Массовый сброс доступен только владельцу.",true);return;}
  const phrase=$("admResetAllConfirm").value.trim();
  if(phrase!=="ОБНУЛИТЬ ВСЕ АККАУНТЫ"){adminMessage("Введи фразу подтверждения без изменений.",true);return;}
  if(!confirm("ВНИМАНИЕ! Обнулить ВСЕ аккаунты? Это удалит весь игровой прогресс каждого игрока и не может быть отменено."))return;
  try{
    const result=await api("/api/admin/account/reset",{scope:"all",confirmation:phrase});
    $("admResetAllConfirm").value="";
    adminPlayersCache={};
    $("admTargetId").value="";
    $("admSelectedPlayer").textContent="Аккаунты обнулены. Выбери игрока из списка.";
    $("admPlayerInventory").innerHTML="";
    $("admPlayerTxList").innerHTML="";
    await Promise.all([loadAdminPlayers(),loadAdminOverview(),loadAdminDeleted()]);
    adminMessage(result.message+" Затронуто аккаунтов: "+fmt(result.accounts)+".",false,true);
    if(currentPlayerId){const fresh=await api("/api/profile/stats");applyPlayerData(fresh.player);}
  }catch(e){adminMessage(e.message,true);}
});
$("admSaveSettings").addEventListener("click",saveAdminSettings);
$("admAppLockToggle").addEventListener("click",toggleAdminAppLock);
$("admSaveItem").addEventListener("click",saveAdminItem);
$("admNewItem").addEventListener("click",resetAdminItem);
$("admSendBroadcast").addEventListener("click",sendAdminBroadcast);


async function loadAdminDeleted(){
  try{
    const d=await api("/api/admin/deleted-accounts");
    $("admDeletedList").innerHTML=d.players.map(p=>'<div class="history-row"><div><b>'+esc(p.first_name||p.username||"Игрок")+'</b><small>Игрок #'+p.player_id+' · Telegram '+p.telegram_id+'</small></div><button class="small-action" data-restore-account="'+p.telegram_id+'">Восстановить</button></div>').join("")||'<p class="muted">Удалённых аккаунтов нет.</p>';
  }catch(e){$("admDeletedList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
async function loadAdminPromos(){
  try{
    const d=await api("/api/admin/promos");
    $("admPromoList").innerHTML=d.promos.map(p=>'<div class="history-row"><div><b>'+esc(p.code)+'</b><small>+'+fmt(p.reward_gold)+' GOLD · '+p.used_count+'/'+(p.max_uses||"∞")+' · '+(p.enabled?"активен":"выключен")+'</small></div><span><button class="small-action" data-promo-edit="'+p.id+'">Изменить</button> <button class="small-action" data-promo-toggle="'+p.id+'">'+(p.enabled?"Выключить":"Включить")+'</button></span></div>').join("")||'<p class="muted">Промокодов пока нет.</p>';
  }catch(e){$("admPromoList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
$("admLoadDeleted").addEventListener("click",loadAdminDeleted);
$("admDeletedList").addEventListener("click",async event=>{const b=event.target.closest("[data-restore-account]");if(!b)return;if(!confirm("Восстановить аккаунт и прежний прогресс?"))return;try{await api("/api/admin/account/restore",{telegram_id:Number(b.dataset.restoreAccount)});await loadAdminDeleted();adminMessage("Аккаунт восстановлен.");}catch(e){adminMessage(e.message,true);}});
$("admSavePromo").addEventListener("click",async()=>{try{await api("/api/admin/promos",{action:"save",id:Number($("admPromoId").value||0),code:$("admPromoCode").value,reward_gold:$("admPromoReward").value,max_uses:$("admPromoLimit").value,enabled:$("admPromoEnabled").value==="true",expires_at:$("admPromoExpiry").value?new Date($("admPromoExpiry").value).toISOString():""});$("admPromoId").value="";$("admPromoEnabled").value="true";$("admPromoCode").value="";$("admPromoReward").value="";$("admPromoLimit").value="";$("admPromoExpiry").value="";$("admSavePromo").textContent="СОЗДАТЬ ПРОМОКОД";await loadAdminPromos();adminMessage("Промокод сохранён.");}catch(e){adminMessage(e.message,true);}});
$("admPromoList").addEventListener("click",async event=>{const b=event.target.closest("[data-promo-toggle]");if(!b)return;try{await api("/api/admin/promos",{action:"toggle",id:Number(b.dataset.promoToggle)});await loadAdminPromos();}catch(e){adminMessage(e.message,true);}});

$("admModerationBan").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  const hours=Number($("admModerationBanHours").value||0);
  if(!confirm("Заблокировать этого игрока?"))return;
  try{const d=await api("/api/admin/player/moderation-ban",{target_id:Number(id),hours,reason:$("admModerationReason").value});adminMessage(d.message,false,true);await loadAdminPlayers();selectAdminPlayer(id);}
  catch(e){adminMessage(e.message,true);}
});
$("admModerationMute").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  const minutes=Number($("admModerationMuteMinutes").value||0);
  try{const d=await api("/api/admin/player/mute",{target_id:Number(id),minutes,reason:$("admModerationReason").value});adminMessage(d.message,false,true);}
  catch(e){adminMessage(e.message,true);}
});
$("admModerationUnmute").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  try{const d=await api("/api/admin/player/mute",{action:"unmute",target_id:Number(id),minutes:0});adminMessage(d.message,false,true);}
  catch(e){adminMessage(e.message,true);}
});
$("admAddWarning").addEventListener("click",async()=>{
  const id=$("admTargetId").value;if(!id){adminMessage("Сначала выбери игрока.",true);return;}
  if(!confirm("Выдать игроку предупреждение? На третьем предупреждении аккаунт будет автоматически заблокирован."))return;
  try{const d=await api("/api/admin/player/warning",{target_id:Number(id)});adminMessage(d.message,d.blocked,!d.blocked);await loadAdminPlayers();selectAdminPlayer(id);}
  catch(e){adminMessage(e.message,true);}
});


async function loadAuction(){
  try{
    await loadInventory();
    const d=await api("/api/auction");
    if(d.balance!=null)showBalance(d.balance);
    $("auctionItems").innerHTML=d.auctions.map(a=>'<div class="history-row"><div><b>'+esc(a.name)+' · '+esc(a.rarity)+'</b><small>Продавец: Игрок #'+a.seller_id+' · Старт '+fmt(a.starting_price)+' G · до '+new Date(a.ends_at).toLocaleString("ru-RU")+'</small><small>Текущая ставка: '+fmt(a.current_bid)+' G</small></div><button class="small-action" data-auction-bid="'+a.id+'">Сделать ставку</button></div>').join("")||'<p class="muted">Активных аукционов нет.</p>';
  }catch(e){$("auctionItems").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
async function loadTrades(){
  try{
    const d=await api("/api/trades");
    $("tradeOffers").innerHTML=d.offers.map(o=>'<div class="history-row"><div><b>'+esc(o.offered_name)+' ⇄ '+esc(o.requested_name)+'</b><small>'+ (o.incoming?'От игрока #'+o.from_player:'Для игрока #'+o.to_player)+' · '+esc(o.status)+'</small></div>'+(o.status==="pending"?(o.incoming?'<button class="small-action" data-trade-accept="'+o.id+'">Принять</button><button class="small-action danger" data-trade-reject="'+o.id+'">Отклонить</button>':'<button class="small-action danger" data-trade-cancel="'+o.id+'">Отменить</button>'):'')+'</div>').join("")||'<p class="muted">Предложений обмена пока нет.</p>';
  }catch(e){$("tradeOffers").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
async function loadChat(){
  try{
    const d=await api("/api/chat");
    const muted=!!d.muted_until;
    $("globalChatInput").disabled=muted;
    $("sendChat").disabled=muted;
    $("globalChatInput").placeholder=muted?"Мут активен до "+new Date(d.muted_until).toLocaleString("ru-RU"):"Напиши сообщение…";
    $("globalChatMessages").innerHTML=d.messages.map(m=>'<div class="chat-message"><div class="chat-player-head"><button class="chat-player-link" data-player-id="'+m.player_id+'">Игрок #'+m.player_id+' ·</button>'+prefixBadge(m.prefix,m.prefix_description)+'<button class="chat-player-link chat-name-link" data-player-id="'+m.player_id+'" '+nicknameColorStyle(m.nickname_color,m.nickname_font,m.nickname_effect)+'>'+esc(m.name)+'</button></div><span>'+esc(m.message)+'</span><small>'+new Date(m.created_at).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"})+'</small></div>').join("")||'<p class="muted">Чат пока пуст — начни общение!</p>';
    $("globalChatMessages").scrollTop=$("globalChatMessages").scrollHeight;
  }catch(e){$("globalChatMessages").innerHTML='<p class="muted">'+esc(e.message)+'</p>';}
}
$("refreshAuction").addEventListener("click",loadAuction);
$("refreshTrades").addEventListener("click",loadTrades);
$("createAuction").addEventListener("click",async()=>{
  const itemId=Number($("auctionItemSelect").value);
  if(!itemId){alert("Сначала выбери доступный предмет из инвентаря.");return;}
  try{await api("/api/auction",{action:"create",item_id:itemId,starting_price:$("auctionStartPrice").value,hours:Number($("auctionHours").value)});$("auctionStartPrice").value="";await Promise.all([loadAuction(),loadInventory()]);alert("Предмет выставлен на аукцион.");}
  catch(e){alert(e.message);}
});
$("auctionItems").addEventListener("click",async event=>{
  const b=event.target.closest("[data-auction-bid]");if(!b)return;
  const bid=prompt("Введи сумму ставки в GOLD:");if(!bid)return;
  try{const d=await api("/api/auction",{action:"bid",listing_id:Number(b.dataset.auctionBid),bid:Number(bid)});showBalance(d.balance||$("gold").textContent.replace(/\s/g,""));await loadAuction();await loadProfileFeatures();await loadLeaders();}
  catch(e){alert(e.message);}
});
$("publicPlayerProfile").addEventListener("click",async event=>{
  const open=event.target.closest("#openProfileTrade");
  if(open){$("profileTradeForm").hidden=false;open.hidden=true;return;}
  const send=event.target.closest("#sendProfileTrade");
  if(!send)return;
  const offered=Number($("profileTradeOffered").value),requested=Number($("profileTradeRequested").value);
  const targetPlayerId=Number($("publicPlayerProfile").dataset.playerId||currentTradeTargetPlayerId||0);
  if(!targetPlayerId||!offered||!requested){alert("Выбери оба предмета для обмена.");return;}
  send.disabled=true;
  try{
    await api("/api/trades",{action:"create",to_player_id:targetPlayerId,offered_item_id:offered,requested_item_id:requested});
    await loadTrades();
    send.textContent="Предложение отправлено";
    alert("Предложение обмена отправлено игроку #"+targetPlayerId+".");
  }catch(e){alert(e.message);send.disabled=false;}
});
$("tradeOffers").addEventListener("click",async event=>{
  const b=event.target.closest("[data-trade-accept],[data-trade-reject],[data-trade-cancel]");if(!b)return;
  const action=b.dataset.tradeAccept?"accept":b.dataset.tradeReject?"reject":"cancel";
  try{await api("/api/trades",{action,offer_id:Number(b.dataset.tradeAccept||b.dataset.tradeReject||b.dataset.tradeCancel)});await Promise.all([loadTrades(),loadInventory()]);}
  catch(e){alert(e.message);}
});
$("refreshChat").addEventListener("click",loadChat);
$("sendChat").addEventListener("click",async()=>{
  const message=$("globalChatInput").value.trim();if(!message)return;
  $("sendChat").disabled=true;
  try{await api("/api/chat",{action:"send",message});$("globalChatInput").value="";await loadChat();}
  catch(e){alert(e.message);}
  finally{$("sendChat").disabled=false;}
});
$("globalChatInput").addEventListener("keydown",event=>{if(event.key==="Enter")$("sendChat").click();});
setInterval(()=>{if(initData&&!document.hidden){if(activeScreen==="chat"){loadChat();}if(activeScreen==="market"){loadAuction();loadTrades();}}},15000);

$("uploadAvatar").addEventListener("click",async()=>{
  const file=$("avatarFile").files?.[0];if(!file){$("avatarStatus").textContent="Сначала выбери изображение.";return;}
  if(file.size>400*1024){$("avatarStatus").textContent="Файл больше 400 КБ.";return;}
  const reader=new FileReader();
  reader.onload=async()=>{try{const d=await api("/api/avatar/upload",{data_url:String(reader.result)});$("avatarStatus").textContent="Аватар обновлён.";await loadProfileFeatures();}catch(e){$("avatarStatus").textContent=e.message;}};
  reader.onerror=()=>{$("avatarStatus").textContent="Не удалось прочитать файл.";};
  reader.readAsDataURL(file);
});

$("admPromoList").addEventListener("click",async event=>{
  const b=event.target.closest("[data-promo-edit]");if(!b)return;
  try{const d=await api("/api/admin/promos");const p=d.promos.find(x=>String(x.id)===b.dataset.promoEdit);if(!p)return;
    $("admPromoId").value=p.id;$("admPromoEnabled").value=String(p.enabled);$("admPromoCode").value=p.code;$("admPromoReward").value=p.reward_gold;$("admPromoLimit").value=p.max_uses;
    $("admPromoExpiry").value=p.expires_at?new Date(p.expires_at).toISOString().slice(0,16):"";$("admSavePromo").textContent="СОХРАНИТЬ ИЗМЕНЕНИЯ";
    document.querySelector('[data-admin-section="promos"]').scrollIntoView({behavior:"smooth"});
  }catch(e){adminMessage(e.message,true);}
});

$("globalChatMessages").addEventListener("click",event=>{if(event.target.closest("[data-prefix-info]"))return;const b=event.target.closest("[data-player-id]");if(b)openPlayerProfile(b.dataset.playerId);});
document.addEventListener("click",event=>{
  const b=event.target.closest("[data-prefix-info]");
  if(!b){document.querySelectorAll(".prefix-description").forEach(x=>x.remove());return;}
  event.preventDefault();event.stopPropagation();
  const old=b.parentElement.querySelector(".prefix-description");
  document.querySelectorAll(".prefix-description").forEach(x=>x.remove());
  if(!old){const note=document.createElement("span");note.className="prefix-description";note.textContent=b.dataset.prefixInfo;b.insertAdjacentElement("afterend",note);}
});


/* Directional scroll blur for the legacy app shell; respects the motion setting. */
(function initScrollMotionBlur(){
  const content=document.querySelector('.app-shell main');
  if(!content || window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  let previousY=window.scrollY;
  let previousTime=performance.now();
  let velocity=0;
  let raf=0;
  let disposed=false;
  const clear=()=>{
    content.style.setProperty('--scroll-blur','0px');
    content.style.setProperty('--scroll-trail','0px');
  };
  const frame=()=>{
    raf=0;
    if(disposed)return;
    if(document.documentElement.classList.contains('reduce-motion')){velocity=0;clear();return;}
    velocity*=.84;
    const speed=Math.abs(velocity);
    content.style.setProperty('--scroll-blur',Math.min(2.4,speed*1.35).toFixed(2)+'px');
    content.style.setProperty('--scroll-trail',(-Math.sign(velocity)*Math.min(8,speed*3.4)).toFixed(2)+'px');
    if(speed>.025)raf=requestAnimationFrame(frame);else clear();
  };
  const onScroll=()=>{
    const now=performance.now();
    const y=window.scrollY||document.scrollingElement?.scrollTop||0;
    const elapsed=Math.max(8,now-previousTime);
    const delta=y-previousY;
    previousY=y;
    previousTime=now;
    if(document.documentElement.classList.contains('reduce-motion')){velocity=0;clear();return;}
    if(Math.abs(delta)>.2){
      velocity=Math.max(-5,Math.min(5,delta/elapsed));
      content.style.setProperty('--scroll-blur',Math.min(2.4,Math.abs(velocity)*1.35).toFixed(2)+'px');
      content.style.setProperty('--scroll-trail',(-Math.sign(velocity)*Math.min(8,Math.abs(velocity)*3.4)).toFixed(2)+'px');
      if(!raf)raf=requestAnimationFrame(frame);
    }
  };
  window.addEventListener('scroll',onScroll,{passive:true});
  window.addEventListener('pagehide',()=>{disposed=true;window.removeEventListener('scroll',onScroll);if(raf)cancelAnimationFrame(raf);clear();},{once:true});
})();
