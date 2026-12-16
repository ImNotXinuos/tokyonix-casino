(() => {
  const tg = window.Telegram && window.Telegram.WebApp;
  const initData = tg && tg.initData ? tg.initData : "";
  const $ = (id) => document.getElementById(id);
  const state = { player: null, cases: [], recent: [], filter: "all", selected: null, opening: false, preparedDrop: null, preparePromise: null, preparedDrops: new Map(), preparingDrops: new Map() };

  // Original 2021 drift-phonk-inspired soundtrack, generated locally with Web Audio.
  const soundPrefs={music:localStorage.getItem("tokyonix-music-enabled")!=="false",equalizer:localStorage.getItem("tokyonix-equalizer-enabled")!=="false",volume:Math.max(0,Math.min(1,Number(localStorage.getItem("tokyonix-music-volume")??0.28)))};
  const audioState={ctx:null,musicGain:null,musicAnalyser:null,sfxGain:null,musicTimer:null,eqFrame:null,musicStep:0,rouletteTimer:null,rouletteStarted:0};
  function ensureAudio(){
    const Ctx=window.AudioContext||window.webkitAudioContext;if(!Ctx)return false;
    if(!audioState.ctx){audioState.ctx=new Ctx();audioState.musicGain=audioState.ctx.createGain();audioState.sfxGain=audioState.ctx.createGain();audioState.musicGain.gain.value=soundPrefs.volume;audioState.musicAnalyser=audioState.ctx.createAnalyser();audioState.musicAnalyser.fftSize=256;audioState.musicAnalyser.smoothingTimeConstant=.78;audioState.sfxGain.gain.value=.42;audioState.musicGain.connect(audioState.musicAnalyser);audioState.musicAnalyser.connect(audioState.ctx.destination);audioState.sfxGain.connect(audioState.ctx.destination);}
    if(audioState.ctx.state==="suspended")audioState.ctx.resume().catch(()=>{});return true;
  }
  function audioTone(freq,end,duration,type,level,dest,when){
    const c=audioState.ctx;if(!c||!dest)return;const t=when??c.currentTime,o=c.createOscillator(),g=c.createGain();o.type=type;o.frequency.setValueAtTime(Math.max(1,freq),t);if(end)o.frequency.exponentialRampToValueAtTime(Math.max(1,end),t+duration);g.gain.setValueAtTime(.0001,t);g.gain.exponentialRampToValueAtTime(level,t+.008);g.gain.exponentialRampToValueAtTime(.0001,t+duration);o.connect(g);g.connect(dest);o.start(t);o.stop(t+duration+.02);
  }
  function audioNoise(t,duration,level,filterHz,dest){
    const c=audioState.ctx;if(!c)return;const b=c.createBuffer(1,Math.floor(c.sampleRate*duration),c.sampleRate),d=b.getChannelData(0);for(let i=0;i<d.length;i++)d[i]=(Math.random()*2-1)*(1-i/d.length);const src=c.createBufferSource(),f=c.createBiquadFilter(),g=c.createGain();src.buffer=b;f.type="highpass";f.frequency.value=filterHz;g.gain.setValueAtTime(level,t);g.gain.exponentialRampToValueAtTime(.0001,t+duration);src.connect(f);f.connect(g);g.connect(dest);src.start(t);
  }
  function phonkStep(){
    if(!soundPrefs.music||!audioState.ctx)return;const c=audioState.ctx,t=c.currentTime+.02,n=audioState.musicStep%16;
    if([0,6,8,14].includes(n))audioTone(145,43,.19,"sine",.48,audioState.musicGain,t);
    if([0,4,8,12].includes(n))audioTone([55,55,65.41,55][Math.floor(n/4)],54,.17,"triangle",.13,audioState.musicGain,t);
    const bells={0:587.33,3:698.46,5:783.99,7:698.46,8:523.25,10:698.46,12:880,14:783.99};
    if(bells[n]){audioTone(bells[n],bells[n],.105,"square",.045,audioState.musicGain,t);audioTone(bells[n]*1.48,bells[n]*1.47,.075,"square",.018,audioState.musicGain,t);}
    if(n%2===0)audioNoise(t,.04,n%4===0?.055:.026,7200,audioState.musicGain);
    if(n===4||n===12)audioNoise(t,.11,.09,1800,audioState.musicGain);
    audioState.musicStep=(n+1)%16;audioState.musicTimer=setTimeout(phonkStep,200);
  }
  function startPhonk(){if(!soundPrefs.music||!ensureAudio())return;if(audioState.musicGain&&audioState.ctx){const g=audioState.musicGain.gain,t=audioState.ctx.currentTime;g.cancelScheduledValues(t);g.setTargetAtTime(soundPrefs.volume,t,.08);}if(audioState.musicTimer)return;audioState.musicStep=0;phonkStep();}
  function stopPhonk(){if(audioState.musicTimer){clearTimeout(audioState.musicTimer);audioState.musicTimer=null;}if(audioState.musicGain&&audioState.ctx){const g=audioState.musicGain.gain,t=audioState.ctx.currentTime;g.cancelScheduledValues(t);g.setTargetAtTime(0,t,.045);}}
  function playSoftClick(){if(!ensureAudio()||audioState.ctx.state!=="running")return;const t=audioState.ctx.currentTime;audioTone(1040,760,.062,"sine",.12,audioState.sfxGain,t);audioTone(1560,1180,.038,"sine",.035,audioState.sfxGain,t+.012);}
  function startRouletteSound(){
    if(!ensureAudio())return ()=>{};if(audioState.rouletteTimer)clearTimeout(audioState.rouletteTimer);audioState.rouletteStarted=Date.now();
    const tick=()=>{const elapsed=Date.now()-audioState.rouletteStarted;if(elapsed>4550){audioState.rouletteTimer=null;return;}const p=elapsed/4550;audioTone(1180-p*390,760-p*210,.032,"triangle",.07,audioState.sfxGain,audioState.ctx.currentTime);audioState.rouletteTimer=setTimeout(tick,70+p*150);};tick();
    return ()=>{if(audioState.rouletteTimer){clearTimeout(audioState.rouletteTimer);audioState.rouletteTimer=null;}};
  }

  function ensureGlobalEqualizer(){
    let canvas=$("tokyonix-global-equalizer");if(canvas)return canvas;
    canvas=document.createElement("canvas");canvas.id="tokyonix-global-equalizer";canvas.setAttribute("aria-label","Глобальный музыкальный эквалайзер");canvas.width=280;canvas.height=76;
    Object.assign(canvas.style,{position:"fixed",right:"14px",bottom:"calc(12px + env(safe-area-inset-bottom))",width:"140px",height:"38px",zIndex:"19",pointerEvents:"none",opacity:".82",borderRadius:"10px",background:"rgba(12,15,22,.58)",border:"1px solid rgba(151,119,255,.16)",backdropFilter:"blur(8px)",display:soundPrefs.equalizer?"block":"none"});
    document.body.appendChild(canvas);return canvas;
  }
  function stopMusicEqualizer(){if(audioState.eqFrame){cancelAnimationFrame(audioState.eqFrame);audioState.eqFrame=null;}}
  function startMusicEqualizer(){
    const canvas=ensureGlobalEqualizer();if(!soundPrefs.equalizer){canvas.style.display="none";stopMusicEqualizer();return;}canvas.style.display="block";if(!ensureAudio()||!audioState.musicAnalyser)return;
    if(audioState.eqFrame)return;
    const ctx=canvas.getContext("2d");if(!ctx)return;
    const analyser=audioState.musicAnalyser,data=new Uint8Array(analyser.frequencyBinCount);
    const draw=()=>{
      if(!canvas.isConnected){audioState.eqFrame=null;return;}
      const rect=canvas.getBoundingClientRect(),dpr=Math.min(window.devicePixelRatio||1,2),w=Math.max(1,Math.floor(rect.width*dpr)),h=Math.max(1,Math.floor(rect.height*dpr));
      if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
      ctx.clearRect(0,0,w,h);analyser.getByteFrequencyData(data);
      const bars=32,gap= Math.max(2,Math.round(3*dpr)),barW=(w-gap*(bars-1))/bars;
      let bass=0;for(let i=1;i<5;i++)bass+=data[i];bass/=4;
      for(let i=0;i<bars;i++){
        const bin=Math.min(data.length-1,Math.floor(Math.pow(i/(bars-1),1.65)*(data.length-1)));
        const energy=data[bin]/255,level=Math.max(.035,energy),barH=Math.max(3*dpr,level*(h*.88));
        const x=i*(barW+gap),y=h-barH,r=Math.min(barW/2,4*dpr);
        const grad=ctx.createLinearGradient(0,y,0,h);
        grad.addColorStop(0,"#b7a5ff");grad.addColorStop(.52,"#8a6cff");grad.addColorStop(1,"#4b36a8");
        ctx.fillStyle=grad;ctx.globalAlpha=.72+energy*.28;
        ctx.beginPath();ctx.roundRect(x,y,barW,barH,r);ctx.fill();
      }
      ctx.globalAlpha=1;
      const pulse=Math.min(1,bass/255);
      if(pulse>.12){ctx.fillStyle="rgba(151,119,255,"+(pulse*.10)+")";ctx.fillRect(0,0,w,h);}
      audioState.eqFrame=requestAnimationFrame(draw);
    };
    draw();
  }
  function syncAudioDock(){
    const music=$("audio-music-toggle"),eq=$("audio-eq-toggle"),volume=$("audio-dock-volume");
    if(music){music.textContent=soundPrefs.music?"♫ Музыка: ВКЛ":"♫ Музыка: ВЫКЛ";music.setAttribute("aria-pressed",String(soundPrefs.music));}
    if(eq){eq.textContent=soundPrefs.equalizer?"▥ Эквалайзер: ВКЛ":"▥ Эквалайзер: ВЫКЛ";eq.setAttribute("aria-pressed",String(soundPrefs.equalizer));}
    if(volume)volume.value=String(Math.round(soundPrefs.volume*100));
  }
  function initAudioDock(){
    const music=$("audio-music-toggle"),eq=$("audio-eq-toggle"),volume=$("audio-dock-volume");
    if(music)music.onclick=()=>{
      soundPrefs.music=!soundPrefs.music;localStorage.setItem("tokyonix-music-enabled",String(soundPrefs.music));
      if(soundPrefs.music){ensureAudio();if(audioState.ctx?.state==="suspended")audioState.ctx.resume().then(startPhonk).catch(()=>{});else startPhonk();}
      else stopPhonk();
      syncAudioDock();
    };
    if(eq)eq.onclick=()=>{
      soundPrefs.equalizer=!soundPrefs.equalizer;localStorage.setItem("tokyonix-equalizer-enabled",String(soundPrefs.equalizer));
      if(soundPrefs.equalizer)startMusicEqualizer();else{const canvas=ensureGlobalEqualizer();canvas.style.display="none";stopMusicEqualizer();}
      syncAudioDock();
    };
    if(volume)volume.oninput=()=>{
      soundPrefs.volume=Number(volume.value)/100;localStorage.setItem("tokyonix-music-volume",String(soundPrefs.volume));
      if(audioState.musicGain&&audioState.ctx)audioState.musicGain.gain.setTargetAtTime(soundPrefs.music?soundPrefs.volume:0,audioState.ctx.currentTime,.06);
      const setting=$("music-volume"),label=$("music-volume-value");if(setting)setting.value=volume.value;if(label)label.textContent=volume.value+"%";
    };
    ensureGlobalEqualizer();syncAudioDock();
  }
  function initSoundControls(){
    const enabled=$("music-enabled"),volume=$("music-volume"),value=$("music-volume-value");if(!enabled||!volume)return;
    const eqEnabled=$("equalizer-enabled");enabled.checked=soundPrefs.music;volume.value=String(Math.round(soundPrefs.volume*100));if(value)value.textContent=volume.value+"%";ensureGlobalEqualizer();syncAudioDock();if(eqEnabled){eqEnabled.checked=soundPrefs.equalizer;eqEnabled.onchange=()=>{soundPrefs.equalizer=eqEnabled.checked;localStorage.setItem("tokyonix-equalizer-enabled",String(soundPrefs.equalizer));if(soundPrefs.equalizer)startMusicEqualizer();else{const canvas=ensureGlobalEqualizer();canvas.style.display="none";stopMusicEqualizer();}toast(soundPrefs.equalizer?"Эквалайзер включён":"Эквалайзер выключен");syncAudioDock();};}if(soundPrefs.equalizer)startMusicEqualizer();
    enabled.onchange=()=>{soundPrefs.music=enabled.checked;localStorage.setItem("tokyonix-music-enabled",String(soundPrefs.music));if(soundPrefs.music){ensureAudio();if(audioState.musicGain)audioState.musicGain.gain.setTargetAtTime(soundPrefs.volume,audioState.ctx.currentTime,.12);startPhonk();}else stopPhonk();syncAudioDock();toast(soundPrefs.music?"Музыка включена":"Музыка выключена");};
    volume.oninput=()=>{soundPrefs.volume=Number(volume.value)/100;localStorage.setItem("tokyonix-music-volume",String(soundPrefs.volume));if(value)value.textContent=volume.value+"%";if(audioState.musicGain&&audioState.ctx)audioState.musicGain.gain.setTargetAtTime(soundPrefs.music?soundPrefs.volume:0,audioState.ctx.currentTime,.06);};
  }
  initAudioDock();
  const rarityColors = { Rare:"#8d9aa8", Uncommon:"#69b6a0", Common:"#8d9aa8", Epic:"#a77cf1", Legendary:"#e2b45e", Arcane:"#ed6682", Nameless:"#e7c55e" };
  const fmt = (n) => Number(n || 0).toLocaleString("ru-RU");
  const safe = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const prefixText = (value) => { const text=String(value||"").replace(/^\[|\]$/g,""); return text==="DEVELOPER"?"Разработчик":text==="ADMIN"?"Администратор":text; };
  const imagePath = (url) => {
    const value = String(url || "").trim();
    if (!value) return "";
    if (/^https?:\/\//i.test(value) || value.startsWith("/")) return value;
    return "/skins/" + value.replace(/^\/+/, "");
  };
  const apiReadCache = new Map();
  const apiReadTtl = {
    "/api/inventory": 7000,
    "/api/player-market": 5000,
    "/api/leaderboard": 15000,
    "/api/chat": 4000,
    "/api/profile/stats": 8000,
    "/api/donate/catalog": 60000,
    "/api/activity": 8000,
    "/api/progress": 10000
  };
  async function api(path, payload = {}) {
    const keys = Object.keys(payload || {});
    const cacheable =
      (path === "/api/player-market" && payload.action === "list") ||
      (path === "/api/chat" && keys.length === 0) ||
      (path === "/api/leaderboard" && keys.every(key => key === "record_type")) ||
      (path === "/api/activity" && keys.every(key => key === "category")) ||
      (["/api/inventory","/api/profile/stats","/api/donate/catalog","/api/progress"].includes(path) && keys.length === 0);
    const cacheKey = cacheable ? path + ":" + JSON.stringify(payload || {}) : "";
    const now = Date.now();
    const cached = cacheable ? apiReadCache.get(cacheKey) : null;
    if (cached && now - cached.time < apiReadTtl[path]) {
      if (!cached.refreshing && now - cached.time > apiReadTtl[path] * 0.65) {
        cached.refreshing = true;
        fetchApiData(path, payload).then(data => apiReadCache.set(cacheKey,{data,time:Date.now(),refreshing:false})).catch(()=>{cached.refreshing=false});
      }
      return cached.data;
    }
    if (cacheable && cached?.promise) return cached.promise;
    const request = fetchApiData(path, payload);
    if (cacheable) {
      apiReadCache.set(cacheKey,{data:cached?.data,time:cached?.time||0,promise:request,refreshing:false});
      try {
        const data = await request;
        apiReadCache.set(cacheKey,{data,time:Date.now(),refreshing:false});
        return data;
      } catch(error) {
        if (cached?.data) { apiReadCache.set(cacheKey,cached); return cached.data; }
        apiReadCache.delete(cacheKey);
        throw error;
      }
    }
    const result = await request;
    // A successful mutation can change balances, inventory, listings and profile stats.
    if (path !== "/api/app-status" && path !== "/api/login" && path !== "/api/presence" && path !== "/api/cases") apiReadCache.clear();
    return result;
  }
  async function fetchApiData(path, payload) {
    const response = await fetch(path, { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({ ...(payload || {}), initData }) });
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (!response.ok) throw new Error(data.detail || data.message || "Не удалось выполнить запрос");
    return data;
  }
  function preloadWorkspaceData() {
    const requests = [
      ["/api/inventory",{}],
      ["/api/player-market",{action:"list"}],
      ["/api/leaderboard",{record_type:"cases"}],
      ["/api/chat",{}],
      ["/api/profile/stats",{}],
      ["/api/donate/catalog",{}],
      ["/api/activity",{category:"all"}],
      ["/api/progress",{}]
    ];
    // Keep concurrency low so preloading does not create a burst against Postgres.
    let index = 0;
    const worker = async () => {
      while (index < requests.length) {
        const [path,payload] = requests[index++];
        try { await api(path,payload); } catch (_) {}
      }
    };
    void Promise.all([worker(),worker(),worker()]);
  }
  function toast(message) {
    const node = $("toast"); node.textContent = message; node.classList.add("show");
    clearTimeout(toast.timer); toast.timer = setTimeout(() => node.classList.remove("show"), 2800);
  }
  function avatarHtml(avatar, fallback) {
    return avatar ? '<img src="'+safe(avatar)+'" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:inherit">' : safe((fallback||"T").trim().charAt(0).toUpperCase());
  }
  function setPlayer(player) {
    state.player = player;
    $("balance").textContent = fmt(player.gold);
    $("player-name").textContent = player.first_name || player.username || "Игрок";
    if($("player-prefix"))$("player-prefix").textContent="";
    $("avatar").innerHTML = avatarHtml(player.avatar, player.first_name || player.username || "T");
  }
  async function refreshHeaderPrefix(){
    try{
      const profile=await api("/api/profile/stats");
      if($("player-prefix")){const prefix=profile.player?.prefix||"";$("player-prefix").textContent=profile.player?.vip?(prefix?"VIP · "+prefix:"VIP"):prefix;}
    }catch(_){}
  }
  function artUrl(item) { return "/case-art/" + encodeURIComponent(item.art_key || item.id) + ".webp"; }
  function renderCases() {
    const query = $("case-search").value.trim().toLowerCase();
    const sort = $("case-sort").value;
    let items = state.cases.filter(c => {
      const price = Number(c.price_gold || 0);
      const matchesFilter = state.filter === "all" || (state.filter === "low" && price <= 25000) || (state.filter === "mid" && price > 25000 && price <= 100000) || (state.filter === "high" && price > 100000);
      return matchesFilter && String(c.name).toLowerCase().includes(query);
    });
    if (sort === "featured") items.sort((a,b) => Number(a.featured_rank ?? a.recommended_rank ?? 0)-Number(b.featured_rank ?? b.recommended_rank ?? 0));
    if (sort === "price-up") items.sort((a,b) => Number(a.price_gold)-Number(b.price_gold));
    if (sort === "price-down") items.sort((a,b) => Number(b.price_gold)-Number(a.price_gold));
    if (sort === "name") items.sort((a,b) => a.name.localeCompare(b.name));
    $("case-count").textContent = state.cases.length;
    $("case-grid").innerHTML = items.length ? items.map(c => {
      const ready = c.ready && c.enabled;
      return '<article class="case-card '+(ready?'':'disabled')+'" data-case="'+safe(c.id)+'"><div class="case-art"><img loading="lazy" src="'+safe(artUrl(c))+'" alt="'+safe(c.name)+'"></div><div class="case-info"><div class="case-label">'+(ready?'TOKYONIX ORIGINAL':'СКОРО')+'</div><h3 class="case-name">'+safe(c.name)+'</h3><div class="case-meta"><span class="case-price">'+(c.vip_discount?'<span style="font-size:11px;text-decoration:line-through;opacity:.5;margin-right:6px">'+fmt(c.base_price_gold)+'</span>':'')+fmt(c.price_gold)+'<small>G</small></span><span class="case-count">'+fmt(c.items_count)+' предметов</span></div></div></article>';
    }).join("") : '<div class="empty-state">По этому запросу кейсов не найдено.</div>';
    $("case-grid").querySelectorAll("[data-case]").forEach(card => card.addEventListener("click", () => {
      const item = state.cases.find(c => c.id === card.dataset.case); if (item && item.ready) openDetails(item);
    }));
    const featured = state.cases.find(c => c.id === "starter") || state.cases.find(c => c.ready);
    if (featured) {
      $("featured-title").textContent = featured.name.toUpperCase();
      $("featured-image").src = artUrl(featured);
      $("featured-price").innerHTML = (featured.vip_discount?'<span style="font-size:11px;text-decoration:line-through;opacity:.5;margin-right:6px">'+fmt(featured.base_price_gold)+'</span>':'')+fmt(featured.price_gold)+' <small>GOLD</small>';
      $("featured-open").onclick = () => openDetails(featured);
    }
  }
  function openDetails(item) {
    state.selected = item;
    $("modal-title").textContent = item.name.toUpperCase();
    $("modal-subtitle").textContent = "Мгновенное открытие";
    $("modal-price").textContent = fmt(item.price_gold) + " GOLD" + (item.vip_discount ? " · VIP −20%" : "");
    $("modal-knife").textContent = Number(item.knife_chance || 0).toFixed(2) + "%";
    $("modal-items-count").textContent = item.items_count || item.contents?.length || 0;
    $("modal-pool-label").textContent = "ПРЕДМЕТЫ";
    renderIdleRoulette(item);
    $("modal-image").src = artUrl(item);
    $("modal-image").alt = item.name;
    const pool = [...(item.contents || [])].sort((a,b) => (Number(b.rarity_id)||0)-(Number(a.rarity_id)||0));
    $("item-grid").innerHTML = pool.map(s => {
      const color = s.rarity_color || rarityColors[s.rarity] || "#9aa4ae";
      return '<article class="skin-item"><div class="skin-image" style="background:'+safe(s.rarity_background || 'rgba(255,255,255,.025)')+'"><img loading="lazy" src="'+safe(imagePath(s.image_url))+'" alt="'+safe(s.name)+'"></div><div class="skin-rarity" style="color:'+safe(color)+'">'+safe(s.rarity || "ITEM")+'</div><div class="skin-name">'+safe(s.name)+'</div><div class="skin-price">'+fmt(s.price_gold)+' G</div></article>';
    }).join("") || '<div class="empty-state">Предметы пока не загружены.</div>';
    const currentBalance = Number(String(state.player?.gold ?? 0).replace(/^G/i, ""));
    const enoughGold = currentBalance >= Number(item.price_gold || 0);
    $("open-case").disabled = !item.ready || state.opening || !enoughGold;
    $("open-case").textContent = item.ready ? "Открыть за " + fmt(item.price_gold) + " GOLD ↗" : "Недоступно";
    $("open-case").onclick = openSelectedCase;
    $("case-modal").hidden = false;
    document.body.style.overflow = "hidden";
  }
  function closeDetails() { $("case-modal").hidden = true; document.body.style.overflow = ""; }
  function rouletteCard(item) {
    const color = item.rarity_color || rarityColors[item.rarity] || "#8d9aa8";
    return '<div class="roulette-item" style="border-bottom:2px solid '+safe(color)+'"><img loading="eager" src="'+safe(imagePath(item.image_url))+'" alt=""><span>'+safe(item.name || item.skin_name || "ITEM")+'</span></div>';
  }
  function renderIdleRoulette(caseItem) {
    const track = $("roulette-track");
    const pool = (caseItem.contents || []).filter(item => item.image_url);
    track.style.transition = "none";
    track.style.transform = "translateX(0)";
    track.innerHTML = pool.length
      ? Array.from({length:15}, (_,index) => rouletteCard(pool[index % pool.length])).join("")
      : '<div class="roulette-empty">ПРЕДМЕТЫ КЕЙСА</div>';
    $("roulette-wrap").classList.remove("spinning");
    $("roulette-status").textContent = "ГОТОВО К ОТКРЫТИЮ";
  }
  async function startRoulette(winningItem) {
    const track = $("roulette-track");
    const wrap = $("roulette-wrap");
    const viewport = track.parentElement;
    const pool = (state.selected.contents || []).filter(item => item.image_url);
    if (!pool.length) throw new Error("В кейсе нет изображений предметов");
    if (!winningItem?.id || !winningItem?.image_url) throw new Error("Нет подтверждённого сервером предмета");

    // The server has already selected and reserved the exact winner before
    // the click is accepted. This animation is now purely client-side.
    const cells = Array.from({length:96}, () => pool[Math.floor(Math.random() * pool.length)]);
    const winnerIndex = 72;
    cells[winnerIndex] = winningItem;
    track.getAnimations().forEach(animation => animation.cancel());
    track.style.transition = "none";
    track.style.transform = "translateX(0px)";
    track.innerHTML = cells.map(item => rouletteCard(item)).join("");
    void track.offsetWidth;
    const winner = track.children[winnerIndex];
    const winnerRect = winner.getBoundingClientRect();
    const viewportRect = viewport.getBoundingClientRect();
    const targetX = viewportRect.left + viewportRect.width / 2 - (winnerRect.left + winnerRect.width / 2);
    wrap.classList.remove("spinning-pending");
    wrap.classList.add("spinning");
    $("roulette-status").textContent = "РУЛЕТКА КРУТИТСЯ...";
    const stopRouletteSound = startRouletteSound();
    const animation = track.animate(
      [{transform:"translateX(0px)"},{transform:"translateX(" + targetX + "px)"}],
      {duration:4600,easing:"cubic-bezier(.08,.72,.12,1)",iterations:1,fill:"forwards"}
    );
    try { await animation.finished; }
    finally {
      stopRouletteSound();
      const matrix = new DOMMatrixReadOnly(getComputedStyle(track).transform);
      track.style.transform = "translateX(" + matrix.m41 + "px)";
      animation.cancel();
    }
    $("roulette-status").textContent = "РУЛЕТКА ОСТАНОВИЛАСЬ";
    return winningItem;
  }
  async function openSelectedCase() {
    if (!state.selected || state.opening) return;
    if (!initData) { toast("Открой приложение через Telegram"); return; }
    const selectedCase = state.selected;
    const currentBalance = Number(String(state.player?.gold ?? 0).replace(/^G/i, ""));
    if (currentBalance < Number(selectedCase.price_gold || 0)) {
      toast("Недостаточно GOLD для открытия этого кейса");
      return;
    }
    const pool = (selectedCase.contents || []).filter(item => item && item.id && item.image_url);
    if (!pool.length) { toast("В этом кейсе пока нет доступных предметов"); return; }

    // Pick the exact drop locally so the roulette can start without a prepare request.
    const winningItem = pool[Math.floor(Math.random() * pool.length)];
    state.opening = true;
    const button = $("open-case");
    button.disabled = true;
    document.body.classList.add("rolling");
    const requestId = crypto.randomUUID();
    const openPayload = {engine:"next",case_id:selectedCase.id,requestId,item_id:Number(winningItem.id)};
    let commitPromise;
    try {
      // The server writes the selected item, charges GOLD and grants inventory
      // concurrently with the client-side roulette animation.
      commitPromise = (async()=>{
        try { return await api("/api/cases/open",openPayload); }
        catch (firstError) {
          try { return await api("/api/cases/open",openPayload); }
          catch (retryError) {
            throw new Error("Сервер не подтвердил открытие: " + retryError.message);
          }
        }
      })();

      const animatedItem = await startRoulette(winningItem);
      showResult({item:animatedItem,duplicate:false});
      closeDetails();

      // Do not wait for the network at the end of the animation.
      commitPromise.then(result=>{
        if (!result?.item?.id || Number(result.item.id)!==Number(winningItem.id)) {
          toast("Сервер не подтвердил выбранный скин. Обнови приложение и проверь инвентарь.");
          return;
        }
        if (result.duplicate) {
          $("result-rarity").textContent = String(result.item.rarity || "DROP").toUpperCase() + " · DUPLICATE";
          $("result-foot").textContent = "ПОВТОРНЫЙ ДРОП · ПРЕДМЕТ УЖЕ ЕСТЬ В КОЛЛЕКЦИИ";
        }
        if (result.balance != null) {
          const normalizedBalance=String(result.balance).replace(/^G/i,"");
          if(state.player)state.player.gold=normalizedBalance;
          $("balance").textContent=fmt(normalizedBalance);
        }
        if(state.player){
          state.player.xp=Number(result.xp??state.player.xp??0);
          state.player.level=Number(result.level??state.player.level??1);
        }
        if(Number(result.xp_gained||0)>0)toast("Получено +"+result.xp_gained+" XP за открытие кейса");
        refreshHeaderPrefix();
      }).catch(error=>{
        toast(error.message+" Обнови приложение и проверь инвентарь и баланс.");
      });
    } catch (error) {
      $("roulette-wrap").classList.remove("spinning","spinning-pending");
      $("roulette-status").textContent = "ОШИБКА ОТКРЫТИЯ";
      toast(error.message);
      button.disabled = false;
      button.textContent = "Повторить открытие";
      if (commitPromise) commitPromise.catch(()=>{});
    } finally {
      state.opening = false;
      document.body.classList.remove("rolling");
    }
  }
  function showResult(result) {
    const item = result.item || {};
    const color = item.rarity_color || rarityColors[item.rarity] || "#d8f36a";
    $("result-rarity").textContent = String(item.rarity || "DROP").toUpperCase() + (result.duplicate ? " · DUPLICATE" : " DROP");
    $("result-rarity").style.color = color;
    $("result-image").src = imagePath(item.image_url);
    $("result-name").textContent = item.name || "Новый предмет";
    $("result-description").textContent = [item.game_model,item.skin_name].filter(Boolean).join(" · ") || item.description || "";
    $("result-value").textContent = fmt(item.price_gold) + " GOLD";
    $("result-foot").textContent = result.duplicate ? "ПОВТОРНЫЙ ДРОП · ПРЕДМЕТ УЖЕ ЕСТЬ В КОЛЛЕКЦИИ" : "ПРЕДМЕТ ДОБАВЛЕН В ИНВЕНТАРЬ";
    $("result-modal").hidden = false;
  }
  function closeResult() { $("result-modal").hidden = true; document.body.style.overflow = ""; }
  async function boot() {
    if (tg) { tg.ready(); tg.expand(); if (tg.setHeaderColor) tg.setHeaderColor("#090b10"); if (tg.setBackgroundColor) tg.setBackgroundColor("#090b10"); }
    if (!initData) { $("auth-screen").hidden = false; $("case-grid").innerHTML = '<div class="empty-state">Вход доступен только из Telegram Mini App.</div>'; return; }
    try {
      const appStatus = await api("/api/app-status");
      if (appStatus.locked) {
        $("app-lock-screen").hidden = false;
        $("auth-screen").hidden = true;
        $("cases-view").hidden = true;
        pageRoot().hidden = true;
        return;
      }
      const login = await api("/api/login");
      if (login.account_deleted || login.banned) throw new Error(login.ban_reason || "Доступ к аккаунту ограничен");
      setPlayer(login.player);
      // Warm read-only data for the other sections while the player is still on Cases.
      preloadWorkspaceData();
      await refreshHeaderPrefix();
      $("project-nav").hidden = false;
      if (!window.__tokyonixLockWatch) {
        window.__tokyonixLockWatch = setInterval(async () => {
          try {
            const status = await api("/api/app-status");
            if (status.locked) {
              $("app-lock-screen").hidden = false;
              $("auth-screen").hidden = true;
              $("cases-view").hidden = true;
              pageRoot().hidden = true;
            }
          } catch (_) {}
        }, 15000);
      }

      try { await api("/api/admin/check"); document.querySelector('[data-page="admin"]').hidden = false; } catch (_) {}
      const sendPresence=async()=>{if(document.visibilityState!=="visible")return;try{const presence=await api("/api/presence");if(presence.reward){state.player.gold=String(presence.reward.balance||"").replace(/^G/,"");state.player.xp=Number(presence.reward.xp??state.player.xp??0);state.player.level=Number(presence.reward.level??state.player.level??1);$("balance").textContent=fmt(state.player.gold);toast(presence.reward.message||"Награда за активность получена")}}catch(_){}};
      await sendPresence();
      if(!window.__tokyonixPresenceTimer)window.__tokyonixPresenceTimer=setInterval(sendPresence,60000);
      if(!window.__tokyonixPresenceVisibility){document.addEventListener("visibilitychange",sendPresence);window.__tokyonixPresenceVisibility=true;}
      const response = await api("/api/cases", { engine:"next" });
      state.cases = response.cases || []; state.recent = response.recent || [];
      // Show the case catalogue immediately; server reservations are prepared in the background.
      renderCases();
    } catch (error) {
      $("case-grid").innerHTML = '<div class="empty-state">'+safe(error.message)+'</div>';
      toast(error.message);
    }
  }
  $("modal-close").addEventListener("click", closeDetails);
  $("case-modal").addEventListener("click", e => { if (e.target === $("case-modal")) closeDetails(); });
  $("result-close").addEventListener("click", closeResult);
  $("result-done").addEventListener("click", closeResult);
  $("result-modal").addEventListener("click", e => { if (e.target === $("result-modal")) closeResult(); });
  $("case-search").addEventListener("input", renderCases);
  $("case-sort").addEventListener("change", renderCases);
  $("filters").querySelectorAll("[data-filter]").forEach(button => button.addEventListener("click", () => {
    state.filter = button.dataset.filter;
    $("filters").querySelectorAll(".filter").forEach(el => el.classList.toggle("active", el === button));
    renderCases();
  }));
  document.addEventListener("keydown", e => { if (e.key === "Escape") { closeDetails(); closeResult(); } });

  const workspaceState = { page:"cases", market:[], inventory:[], upgradeSource:null, upgradeTarget:null, upgradeTargets:[], leaderboardType:"cases", activityType:"all", adminOwner:false };
  const pageRoot = () => $("workspace");
  const pageFrame = (title, subtitle, content, toolsHtml="") =>
    '<div class="page-head"><div><div class="eyebrow left">TOKYONIX PROJECT</div><h1>'+safe(title)+'</h1><p>'+safe(subtitle)+'</p></div><div class="page-tools">'+toolsHtml+'</div></div>'+content;
  const emptyPage = (message) => '<div class="page-empty">'+safe(message)+'</div>';
  const itemCard = (item, action, label) => '<article class="page-card"><div class="page-item-art"><img loading="lazy" src="'+safe(imagePath(item.image_url||""))+'" alt="'+safe(item.name)+'"></div><div class="page-card-body"><h3 class="page-card-title">'+safe(item.name)+'</h3><div class="page-muted">'+safe(item.rarity||item.type||"Предмет")+'</div><div class="page-row" style="justify-content:space-between;margin-top:10px">'+(item.price_gold!=null||item.price!=null?'<span class="page-price">'+fmt(item.price_gold??item.price)+' GOLD</span>':'<span class="page-chip">В коллекции</span>')+(item.owned?'<span class="page-chip">Уже есть</span>':'')+'</div><div class="page-card-actions">'+(action?'<button class="page-button" data-action="'+safe(action)+'" data-id="'+safe(item.id)+'" '+(item.owned?'disabled':'')+'>'+safe(label||"Выбрать")+'</button>':'')+'</div></div></article>';
  const favoriteCaseCard = (favorite) => favorite ? '<section class="page-panel favorite-case-card"><div class="favorite-case-layout"><img class="favorite-case-icon" src="'+safe(artUrl({art_key:favorite.art_key||favorite.case_id}))+'" alt=""><div class="favorite-case-copy"><h2>Любимый кейс</h2><strong class="favorite-case-name">'+safe(favorite.name)+'</strong><span class="page-muted">Открыт '+fmt(favorite.opens)+' раз</span></div></div></section>' : '';
  function showWorkspace(page) {
    workspaceState.page=page;
    $("cases-view").hidden = page!=="cases";
    pageRoot().hidden = page==="cases";
    document.querySelectorAll(".project-link").forEach(button=>button.classList.toggle("active",button.dataset.page===page));
    if(page!=="cases") loadWorkspacePage(page);
  }
  let workspaceRenderToken = 0;
  function installWorkspaceMotion() {
    if (document.getElementById("tokyonix-workspace-motion")) return;
    const style=document.createElement("style");
    style.id="tokyonix-workspace-motion";
    style.textContent=`
      @keyframes tokyonixTabEnter { from { opacity:0; transform:translate3d(0,12px,0); filter:blur(2px); } to { opacity:1; transform:translate3d(0,0,0); filter:blur(0); } }
      @keyframes tokyonixCardEnter { from { opacity:0; transform:translate3d(0,9px,0) scale(.99); } to { opacity:1; transform:translate3d(0,0,0) scale(1); } }
      #workspace.page-enter > .page-head, #workspace.page-enter > .page-panel, #workspace.page-enter > .page-grid, #workspace.page-enter > .page-segment, #workspace.page-enter > .page-empty { animation:tokyonixTabEnter .32s cubic-bezier(.2,.75,.25,1) both; }
      #workspace.page-enter > .page-panel:nth-of-type(2), #workspace.page-enter > .page-grid:nth-of-type(2) { animation-delay:.045s; }
      #workspace.page-enter .page-card, #workspace.page-enter .upgrade-item { animation:tokyonixCardEnter .28s cubic-bezier(.2,.75,.25,1) both; }
      #workspace.page-enter .page-card:nth-child(1), #workspace.page-enter .upgrade-item:nth-child(1) { animation-delay:.025s; }
      #workspace.page-enter .page-card:nth-child(2), #workspace.page-enter .upgrade-item:nth-child(2) { animation-delay:.05s; }
      #workspace.page-enter .page-card:nth-child(3), #workspace.page-enter .upgrade-item:nth-child(3) { animation-delay:.075s; }
      #workspace.page-enter .page-card:nth-child(4), #workspace.page-enter .upgrade-item:nth-child(4) { animation-delay:.1s; }
      #workspace.page-enter .page-card:nth-child(5), #workspace.page-enter .upgrade-item:nth-child(5) { animation-delay:.125s; }
      #workspace.page-enter .page-card:nth-child(n+6), #workspace.page-enter .upgrade-item:nth-child(n+6) { animation-delay:.14s; }
      .project-link { transition:color .18s ease, background-color .18s ease, transform .18s ease; }
      .project-link:active { transform:scale(.97); }
      @media (prefers-reduced-motion:reduce) {
        #workspace.page-enter > *, #workspace.page-enter .page-card, #workspace.page-enter .upgrade-item { animation:none !important; }
        .project-link { transition:none !important; }
      }
    `;
    document.head.appendChild(style);
  }
  async function loadWorkspacePage(page) {
    const root=pageRoot();
    const renderToken=++workspaceRenderToken;
    installWorkspaceMotion();
    root.classList.remove("page-enter");
    root.innerHTML=emptyPage("Загружаем раздел...");
    try {
      if(page==="market") await renderMarket();
      else if(page==="inventory") await renderInventory();
      else if(page==="upgrade") await renderUpgrade();
      else if(page==="players") await renderPlayers();
      else if(page==="chat") await renderChat();
      else if(page==="profile") await renderProfile();
      else if(page==="donate") await renderDonate();
      else if(page==="activity") await renderActivity();
      else if(page==="tasks") await renderTasks();
      else if(page==="settings") renderSettings();
      else if(page==="admin") await renderAdmin();
      if(renderToken===workspaceRenderToken && workspaceState.page===page) {
        root.classList.remove("page-enter");
        void root.offsetWidth;
        root.classList.add("page-enter");
      }
    } catch(error) {
      if(renderToken!==workspaceRenderToken || workspaceState.page!==page) return;
      root.innerHTML=pageFrame("Не удалось загрузить раздел","Запрос к серверу не выполнен.",emptyPage(error.message),'<button class="page-button" id="page-retry">Повторить</button>');
      const retry=$("page-retry"); if(retry) retry.onclick=()=>loadWorkspacePage(page);
      root.classList.remove("page-enter");
      void root.offsetWidth;
      root.classList.add("page-enter");
    }
  }
  async function renderMarket() {
    const playerMarket=await api("/api/player-market",{action:"list"});
    workspaceState.market=[];
    workspaceState.playerListings=[...(playerMarket.listings||[]),...(workspaceState.pendingListings||[])];
    const cards="";
    const playerCards=workspaceState.playerListings.length?workspaceState.playerListings.map(x=>'<article class="page-card"><div class="page-item-art"><img loading="lazy" src="'+safe(imagePath(x.image_url||""))+'" alt="'+safe(x.name)+'"></div><div class="page-card-body"><h3 class="page-card-title">'+safe(x.name)+'</h3><div class="page-muted">'+safe(x.rarity||"Предмет")+' · Продавец: '+safe(x.seller_name)+' (#'+safe(x.seller_id)+')</div><div class="page-price">'+fmt(x.price_gold)+' GOLD</div><div class="page-card-actions"><button class="page-button" data-player-buy="'+x.id+'" '+(x.pending?'disabled':'')+'>'+(x.pending?'Публикуется…':'Купить')+'</button></div></div></article>').join(""):emptyPage("Игроки пока не выставили предметы.");
    pageRoot().innerHTML=pageFrame("Рынок","Покупай скины, которые выставили другие игроки.",'<section class="page-panel"><h2>Рынок игроков</h2><p class="page-muted">Цену устанавливает продавец. GOLD получает непосредственно продавец.</p><div class="page-grid">'+playerCards+'</div></section>');
    pageRoot().querySelectorAll("[data-player-buy]").forEach(b=>b.onclick=()=>buyPlayerListing(Number(b.dataset.playerBuy)));
  }
  async function buyPlayerListing(id) {
    const item=(workspaceState.playerListings||[]).find(x=>Number(x.id)===id); if(!item)return;
    if(!confirm('Купить «'+item.name+'» у игрока за '+fmt(item.price_gold)+' GOLD?'))return;
    try{const result=await api("/api/player-market",{action:"buy",listing_id:id});if(result.balance!=null){state.player.gold=String(result.balance).replace(/^G/,"");$("balance").textContent=fmt(state.player.gold)}toast(result.message||"Покупка успешна");await renderMarket();}
    catch(error){toast(error.message)}
  }
  function bindMarketActions() {
    pageRoot().querySelectorAll('[data-action="buy-market"]').forEach(b=>b.onclick=()=>buyMarketItem(Number(b.dataset.id)));
  }
  function filterMarket() {
    const q=$("market-search").value.trim().toLowerCase(),sort=$("market-sort").value;
    let items=workspaceState.market.filter(x=>(x.name+" "+x.rarity+" "+x.type).toLowerCase().includes(q));
    if(sort==="cheap")items.sort((a,b)=>Number(a.price_gold)-Number(b.price_gold));
    if(sort==="expensive")items.sort((a,b)=>Number(b.price_gold)-Number(a.price_gold));
    $("market-grid").innerHTML=items.length?items.map(x=>itemCard(x,"buy-market","Купить")).join(""):emptyPage("Ничего не найдено.");
    bindMarketActions();
  }
  async function buyMarketItem(id) {
    const item=workspaceState.market.find(x=>Number(x.id)===id); if(!item||item.owned)return;
    if(!confirm('Купить «'+item.name+'» за '+fmt(item.price_gold)+' GOLD?'))return;
    try{const result=await api("/api/market/buy",{item_id:id});if(result.balance!=null){state.player.gold=String(result.balance).replace(/^G/,"");$("balance").textContent=fmt(state.player.gold)}toast(result.message||"Покупка успешна");await renderMarket();}
    catch(error){toast(error.message)}
  }
  const inventoryItemCard = (item) => {
    const protectedPrefix=item.name==="Префикс · Разработчик"||item.name==="Префикс · Администратор"||item.effect_value==="[DEVELOPER]"||item.effect_value==="[ADMIN]";
    return '<article class="page-card inventory-card"><div class="inventory-card-content"><div class="page-item-art"><img loading="lazy" src="'+safe(imagePath(item.image_url||""))+'" alt="'+safe(item.name)+'"></div><div class="page-card-body"><h3 class="page-card-title">'+safe(item.name)+'</h3><div class="page-row inventory-card-meta"><span class="page-price">'+fmt(item.price_gold??item.price??0)+' GOLD</span><span class="page-chip">'+safe(item.rarity||"Без редкости")+'</span></div>'+(protectedPrefix?'':'<button class="page-button inventory-mobile-sell" data-inventory-sell="'+safe(item.id)+'">Выставить на рынок</button>')+'</div></div><div class="page-card-actions inventory-card-actions">'+(protectedPrefix?'<span class="page-chip">Служебный предмет · нельзя продать</span>':'<button class="page-button" data-inventory-sell="'+safe(item.id)+'" aria-label="Выставить '+safe(item.name)+' на рынок">Выставить на рынок</button>')+'</div></article>';
  };
  async function renderInventory() {
    const [data,market]=await Promise.all([api("/api/inventory"),api("/api/player-market",{action:"list"})]);
    workspaceState.inventory=data.items||[];
    workspaceState.ownPlayerListings=market.own_listings||[];
    const view=workspaceState.inventoryView||"items";
    const own=workspaceState.ownPlayerListings.length?workspaceState.ownPlayerListings.map(x=>'<article class="page-card"><div class="page-item-art"><img loading="lazy" src="'+safe(imagePath(x.image_url||""))+'" alt="'+safe(x.name)+'"></div><div class="page-card-body"><h3 class="page-card-title">'+safe(x.name)+'</h3><div class="page-price">'+fmt(x.price_gold)+' GOLD</div><div class="page-card-actions"><button class="page-button" data-player-cancel="'+x.id+'">Снять с продажи</button></div></div></article>').join(""):emptyPage("У тебя пока нет активных объявлений.");
    const controls='<div class="page-segment"><button data-inventory-view="items" class="'+(view==="items"?"active":"")+'">Мои предметы</button><button data-inventory-view="listings" class="'+(view==="listings"?"active":"")+'">Мои объявления · '+fmt(workspaceState.ownPlayerListings.length)+'</button></div>';
    const filters=view==="items"?'<div class="page-form-row" style="margin:14px 0"><input class="page-search" id="inventory-search" placeholder="Поиск по названию, редкости или ID" value="'+safe(workspaceState.inventorySearch||"")+'"><select class="page-input" id="inventory-sort"><option value="recent">Сначала новые</option><option value="name">По названию</option><option value="price-up">Цена: сначала дешевле</option><option value="price-down">Цена: сначала дороже</option><option value="rarity">По редкости</option></select></div><div class="page-muted" id="inventory-count" style="margin-bottom:10px"></div><div class="page-grid inventory-grid" id="inventory-grid"></div>':'<div class="page-grid" style="margin-top:14px">'+own+'</div>';
    pageRoot().innerHTML=pageFrame("Инвентарь","Твоя коллекция предметов и объявления на рынке.",controls+filters);
    pageRoot().querySelectorAll("[data-inventory-view]").forEach(b=>b.onclick=()=>{workspaceState.inventoryView=b.dataset.inventoryView;renderInventory()});
    const search=$("inventory-search"),sorter=$("inventory-sort");
    if(search)search.oninput=e=>{workspaceState.inventorySearch=e.target.value;drawItems()};
    if(sorter){sorter.value=workspaceState.inventorySort||"recent";sorter.onchange=e=>{workspaceState.inventorySort=e.target.value;drawItems()}}
    function drawItems(){
      const query=(workspaceState.inventorySearch||"").trim().toLowerCase(),sort=workspaceState.inventorySort||"recent";
      let items=workspaceState.inventory.filter(x=>!query||[x.name,x.rarity,x.type,x.game_model,x.skin_name,String(x.id)].some(v=>String(v||"").toLowerCase().includes(query)));
      if(sort==="price-up")items.sort((a,b)=>Number(a.price_gold||0)-Number(b.price_gold||0));
      if(sort==="price-down")items.sort((a,b)=>Number(b.price_gold||0)-Number(a.price_gold||0));
      if(sort==="name")items.sort((a,b)=>String(a.name).localeCompare(String(b.name),"ru"));
      if(sort==="rarity")items.sort((a,b)=>String(a.rarity).localeCompare(String(b.rarity),"ru"));
      $("inventory-count").textContent="Найдено: "+fmt(items.length)+" из "+fmt(workspaceState.inventory.length);
      $("inventory-grid").innerHTML=items.length?items.map(inventoryItemCard).join(""):emptyPage("По этому запросу предметы не найдены.");
      bindInventoryActions();
    }
    if(view==="items")drawItems();
    bindInventoryActions();
    pageRoot().querySelectorAll("[data-player-cancel]").forEach(b=>b.onclick=()=>cancelPlayerListing(Number(b.dataset.playerCancel)));
  }
  function bindInventoryActions(){
    pageRoot().querySelectorAll("[data-inventory-sell]").forEach(button=>button.onclick=()=>sellInventoryItem(Number(button.dataset.inventorySell)));
  }
  function cleanupListingPriceModal(){
    const existing=document.getElementById("listing-price-modal");
    if(existing) existing.remove();
    const savedY=Number(document.body.dataset.listingScrollY);
    document.body.classList.remove("listing-price-open");
    if(document.body.dataset.listingScrollY!==undefined){
      document.body.style.top="";
      delete document.body.dataset.listingScrollY;
      if(Number.isFinite(savedY)) window.scrollTo(0,savedY);
    }
  }
  async function sellInventoryItem(id){
    const item=workspaceState.inventory.find(x=>Number(x.id)===id); if(!item)return;
    cleanupListingPriceModal();
    const previousTop=document.body.style.top;
    document.body.insertAdjacentHTML("beforeend",'<div class="listing-price-backdrop" id="listing-price-modal"><form class="listing-price-dialog" id="listing-price-form" role="dialog" aria-modal="true" aria-labelledby="listing-price-title"><button type="button" class="close-button" id="listing-price-close" aria-label="Закрыть">×</button><div class="eyebrow left">РЫНОК ИГРОКОВ</div><h2 id="listing-price-title">Выставить предмет</h2><div class="page-row"><div class="page-item-art"><img src="'+safe(imagePath(item.image_url||""))+'" alt="'+safe(item.name)+'"></div><div><strong>'+safe(item.name)+'</strong><div class="page-muted">'+safe(item.rarity||"Предмет")+'</div></div></div><label class="page-muted" for="listing-price-input">Твоя цена в GOLD</label><input class="page-input" id="listing-price-input" type="text" inputmode="numeric" autocomplete="off" maxlength="19" placeholder="Например, 25000" required><div class="page-muted">От 1 до 1 000 000 000 000 000 GOLD</div><div class="page-row"><button type="button" class="page-button" id="listing-price-cancel">Отмена</button><button type="submit" class="page-button primary" id="listing-price-submit">Выставить</button></div></form></div>');
    const modal=$("listing-price-modal"),form=$("listing-price-form");
    const scrollY=window.scrollY;
    document.body.dataset.listingScrollY=String(scrollY);
    document.body.classList.add("listing-price-open");
    document.body.style.top="-"+scrollY+"px";
    const close=()=>{
      if(!modal?.isConnected)return;
      modal.remove();
      document.body.classList.remove("listing-price-open");
      document.body.style.top=previousTop;
      delete document.body.dataset.listingScrollY;
      window.scrollTo(0,scrollY);
      document.removeEventListener("keydown",onKeyDown);
    };
    const onKeyDown=e=>{if(e.key==="Escape")close()};
    document.addEventListener("keydown",onKeyDown);
    const priceInput=$("listing-price-input");
    requestAnimationFrame(()=>{if(modal.isConnected){priceInput.focus({preventScroll:true});}});
    $("listing-price-close").onclick=close;
    $("listing-price-cancel").onclick=close;
    modal.addEventListener("click",e=>{if(e.target===modal)close()});
    modal.addEventListener("wheel",e=>{if(!e.target.closest(".listing-price-dialog"))e.preventDefault()},{passive:false});
    modal.addEventListener("touchmove",e=>{if(!e.target.closest(".listing-price-dialog"))e.preventDefault()},{passive:false});
    form.onsubmit=async event=>{
      event.preventDefault();
      const raw=$("listing-price-input").value.trim(),price=raw.replace(/[\s,]/g,"");
      let valid=false;
      if(/^\d+$/.test(price)){
        try{const amount=BigInt(price);valid=amount>=1n&&amount<=1000000000000000n}catch(_){}
      }
      if(!valid){toast("Введи целую цену от 1 до 1 000 000 000 000 000 GOLD");return;}
      const submit=$("listing-price-submit");submit.disabled=true;submit.textContent="Выставляем…";
      const pending={id:"pending-"+id,item_id:id,name:item.name,image_url:item.image_url,rarity:item.rarity,price_gold:price,seller_name:state.player?.first_name||"Ты",seller_id:state.player?.id||0,pending:true};
      workspaceState.pendingListings=[...(workspaceState.pendingListings||[]).filter(x=>Number(x.item_id)!==id),pending];
      workspaceState.inventory=workspaceState.inventory.filter(x=>Number(x.id)!==id);
      close();toast("Предмет отправляется на рынок…");showWorkspace("market");
      api("/api/player-market",{action:"create",item_id:id,price_gold:price}).then(created=>{
        if(!created?.success||!created?.listing_id)throw new Error("Сервер не подтвердил создание объявления");
        workspaceState.pendingListings=(workspaceState.pendingListings||[]).filter(x=>Number(x.item_id)!==id);
        toast("Предмет опубликован на рынке");if(workspaceState.page==="market")renderMarket();
      }).catch(error=>{
        workspaceState.pendingListings=(workspaceState.pendingListings||[]).filter(x=>Number(x.item_id)!==id);
        workspaceState.inventory.push(item);toast("Не удалось выставить предмет: "+error.message);
        if(workspaceState.page==="market")showWorkspace("inventory");
      });
    };
  }
  async function cancelPlayerListing(id){
    try{await api("/api/player-market",{action:"cancel",listing_id:id});toast("Объявление снято, предмет возвращён в инвентарь");await renderInventory();}
    catch(error){toast(error.message)}
  }

  async function renderUpgrade(){
    const data=await api("/api/inventory");
    workspaceState.inventory=(data.items||[]).filter(x=>["weapon_skin","knife_skin"].includes(x.type));
    workspaceState.upgradeSource=null;workspaceState.upgradeTarget=null;workspaceState.upgradeTargets=[];
    const sourceCards=workspaceState.inventory.map(x=>'<button class="upgrade-item" data-source="'+x.id+'"><span class="upgrade-item-art"><img loading="lazy" src="'+safe(imagePath(x.image_url||""))+'" alt="'+safe(x.name)+'"></span><span class="upgrade-item-copy"><strong>'+safe(x.name)+'</strong><small>'+safe(x.rarity||"Предмет")+'</small></span><span class="upgrade-item-value">'+fmt(x.price_gold??x.price??x.value??0)+' G</span></button>').join("");
    pageRoot().innerHTML=pageFrame("Апгрейд","Выбери скин из инвентаря и любую доступную цель из каталога.",'<div class="upgrade-layout"><section class="upgrade-column"><div class="upgrade-column-head"><h2>Мой инвентарь</h2><span>'+workspaceState.inventory.length+' ПРЕДМЕТОВ</span></div><div class="upgrade-item-list upgrade-card-grid" id="upgrade-sources">'+(sourceCards||'<div class="upgrade-empty">В инвентаре пока нет оружейных скинов или ножей.</div>')+'</div></section><section class="upgrade-center" id="upgrade-center"><div class="upgrade-center-kicker">UPGRADE CHANCE</div><div class="upgrade-wheel-stage"><div class="upgrade-wheel" id="upgrade-wheel" style="--chance-angle:0deg"><div class="upgrade-wheel-face"></div><div class="upgrade-wheel-needle" id="upgrade-wheel-needle"></div><div class="upgrade-wheel-hub"><img src="https://i.ibb.co/fzMQsnkd/Gemini-Generated-Image-b0gc5rb0gc5rb0gc.png" alt="TOKYONIX"></div></div><div class="upgrade-wheel-outcome" id="upgrade-wheel-outcome" aria-live="polite"></div></div><div class="upgrade-wheel-chance" id="upgrade-chance">—%</div><div class="upgrade-wheel-caption">ШАНС УСПЕШНОГО АПГРЕЙДА</div><div class="upgrade-selection-summary" id="upgrade-selection-summary">Сначала выбери предмет слева, затем цель справа.</div><button class="page-button primary upgrade-run" id="upgrade-run" disabled>Запустить апгрейд</button></section><section class="upgrade-column"><div class="upgrade-column-head"><h2>Предметы для апгрейда</h2><span id="upgrade-target-count">ЦЕЛИ</span></div><div class="upgrade-target-list" id="upgrade-targets"><div class="upgrade-empty">Выбери исходный предмет, чтобы загрузить доступные цели.</div></div></section></div>');
    pageRoot().querySelectorAll("[data-source]").forEach(b=>b.onclick=()=>selectUpgradeSource(Number(b.dataset.source)));
    $("upgrade-run").onclick=runUpgrade;
  }
  function updateUpgradeWheel(){
    const wheel=$("upgrade-wheel"),chance=$("upgrade-chance"),summary=$("upgrade-selection-summary"),run=$("upgrade-run");
    if(!wheel||!chance||!summary||!run)return;
    const source=workspaceState.upgradeSource,target=workspaceState.upgradeTarget;
    const value=target?Math.max(0,Math.min(100,Number(target.chance_percent)||0)):0;
    wheel.style.setProperty("--chance-angle",(value*3.6)+"deg");
    chance.textContent=target?fmt(value)+"%":"—%";
    summary.textContent=source?(target?source.name+"  →  "+target.name:"Исходный предмет: "+source.name+". Теперь выбери цель справа."):"Сначала выбери предмет слева, затем цель справа.";
    run.disabled=!(source&&target);
    document.querySelectorAll(".upgrade-target").forEach(b=>b.classList.toggle("selected",!!target&&Number(b.dataset.target)===Number(target.id)));
    document.querySelectorAll(".upgrade-item").forEach(b=>b.classList.toggle("selected",!!source&&Number(b.dataset.source)===Number(source.id)));
  }
  async function selectUpgradeSource(id){
    const source=workspaceState.inventory.find(x=>Number(x.id)===id);if(!source)return;
    workspaceState.upgradeSource=source;workspaceState.upgradeTarget=null;workspaceState.upgradeTargets=[];
    hideUpgradeOutcome();
    updateUpgradeWheel();
    $("upgrade-targets").innerHTML='<div class="upgrade-empty">Загружаем каталог целей…</div>';
    try{
      const data=await api("/api/upgrade",{action:"options",source_id:id});
      if(!workspaceState.upgradeSource||Number(workspaceState.upgradeSource.id)!==id)return;
      workspaceState.upgradeTargets=data.targets||[];
      $("upgrade-target-count").textContent=workspaceState.upgradeTargets.length+" ЦЕЛЕЙ";
      $("upgrade-targets").innerHTML=workspaceState.upgradeTargets.length?workspaceState.upgradeTargets.map(x=>'<button class="upgrade-target" data-target="'+x.id+'"><span class="upgrade-target-art"><img loading="lazy" src="'+safe(imagePath(x.image_url||""))+'" alt="'+safe(x.name)+'"></span><strong>'+safe(x.name)+'</strong><small>'+safe(x.rarity||"Предмет")+' · '+fmt(x.price_gold??0)+' G</small><em>'+fmt(x.chance_percent)+'% шанс</em></button>').join(""):'<div class="upgrade-empty">Для этого предмета нет доступных целей.</div>';
      $("upgrade-targets").querySelectorAll("[data-target]").forEach(b=>b.onclick=()=>{workspaceState.upgradeTarget=workspaceState.upgradeTargets.find(x=>Number(x.id)===Number(b.dataset.target));hideUpgradeOutcome();updateUpgradeWheel()});
      updateUpgradeWheel();
    }catch(error){$("upgrade-targets").innerHTML='<div class="upgrade-empty">'+safe(error.message)+'</div>';toast(error.message)}
  }
  function hideUpgradeOutcome(){
    const center=$("upgrade-center"),outcome=$("upgrade-wheel-outcome");
    if(!center||!outcome)return;
    center.classList.remove("has-outcome","success","fail");
    window.setTimeout(()=>{
      if(!center.classList.contains("has-outcome"))outcome.textContent="";
    },1350);
  }
  async function runUpgrade(){
    if(!workspaceState.upgradeSource||!workspaceState.upgradeTarget)return;
    const button=$("upgrade-run"),needle=$("upgrade-wheel-needle");
    const sourceId=workspaceState.upgradeSource.id,targetId=workspaceState.upgradeTarget.id;
    button.disabled=true;button.textContent="Апгрейд выполняется…";
    hideUpgradeOutcome();
    let acceleration=null,cruise=null,waitingSpin=null,deceleration=null;
    const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
    try{
      // Three distinct phases: smooth acceleration, one-second constant speed,
      // then a controlled 3.5-second slowdown into the server-determined sector.
      const accelerationMs=1800,cruiseMs=1000,decelerationMs=3500;
      const phaseOneEnd=720;       // reach two full turns during acceleration
      const phaseTwoEnd=2160;      // hold at two turns per second for one second
      let resultPromise=api("/api/upgrade",{action:"attempt",source_id:sourceId,target_id:targetId});
      if(needle){
        needle.style.transition="none";
        needle.style.transform="rotate(0deg)";
        void needle.offsetWidth;
        acceleration=needle.animate(
          [{transform:"rotate(0deg)",offset:0,easing:"cubic-bezier(.4,0,.5,0)"},
           {transform:"rotate("+phaseOneEnd+"deg)",offset:1}],
          {duration:accelerationMs,fill:"forwards"}
        );
      }
      if(acceleration)await acceleration.finished;
      if(needle){
        if(acceleration){acceleration.cancel();acceleration=null;}
        needle.style.transform="rotate("+phaseOneEnd+"deg)";
        void needle.offsetWidth;
        cruise=needle.animate(
          [{transform:"rotate("+phaseOneEnd+"deg)"},
           {transform:"rotate("+phaseTwoEnd+"deg)"}],
          {duration:cruiseMs,easing:"linear",fill:"forwards"}
        );
      }
      // Keep the fast, constant angular velocity for the complete one-second phase,
      // regardless of whether the server has already returned the outcome.
      if(cruise)await cruise.finished;
      // Never leave the pointer frozen while the server is resolving the
      // authoritative result. Keep it spinning at full speed until it arrives.
      if(needle){
        if(cruise){cruise.cancel();cruise=null;}
        needle.style.transform="rotate("+phaseTwoEnd+"deg)";
        void needle.offsetWidth;
        waitingSpin=needle.animate(
          [{transform:"rotate("+phaseTwoEnd+"deg)"},
           {transform:"rotate("+(phaseTwoEnd+1440)+"deg)"}],
          {duration:1000,easing:"linear",iterations:Infinity}
        );
      }
      const result=await resultPromise;
      if(needle){
        const waitingElapsed=waitingSpin?Math.max(0,Number(waitingSpin.currentTime)||0):0;
        const slowdownStart=phaseTwoEnd+1440*(waitingElapsed/1000);
        if(waitingSpin){waitingSpin.cancel();waitingSpin=null;}
        needle.style.transform="rotate("+slowdownStart+"deg)";
        void needle.offsetWidth;
        const chance=Math.max(0,Math.min(100,Number(result.chance_percent)||0));
        const greenAngle=chance*3.6;
        const landing=result.success
          ? Math.random()*Math.max(1,greenAngle)
          : greenAngle+Math.random()*Math.max(1,360-greenAngle);
        const normalized=((landing-(slowdownStart%360))+360)%360;
        // Keep the slowdown continuous from the exact angle reached while waiting.
        const finalAngle=slowdownStart+1440+normalized;
        deceleration=needle.animate(
          [{transform:"rotate("+slowdownStart+"deg)"},
           {transform:"rotate("+finalAngle+"deg)"}],
          {duration:decelerationMs,easing:"cubic-bezier(.25,"+(0.25*5040/(1440+normalized)).toFixed(4)+",.22,1)",fill:"forwards"}
        );
        await deceleration.finished;
        deceleration.cancel();deceleration=null;
        needle.style.transform="rotate("+finalAngle+"deg)";
      }else{
        await wait(accelerationMs+cruiseMs+decelerationMs);
      }
      await renderUpgrade();
      if(state.player){state.player.xp=Number(result.xp??state.player.xp??0);state.player.level=Number(result.level??state.player.level??1);if(result.balance!=null){state.player.gold=String(result.balance).replace(/^G/,"");$("balance").textContent=fmt(state.player.gold)}}
      if(result.success)toast("Успешный апгрейд: +5 XP");
      if(result.success)refreshHeaderPrefix();
      const outcome=$("upgrade-wheel-outcome"),resultCenter=$("upgrade-center");
      outcome.textContent=result.success?"УСПЕХ":"НЕУДАЧА";
      requestAnimationFrame(()=>resultCenter.classList.add("has-outcome",result.success?"success":"fail"));
      const freshInventory=workspaceState.inventory;
      if(result.success&&result.item){
        const targetInInventory=freshInventory.find(x=>Number(x.id)===Number(result.item.id));
        if(targetInInventory)resultCenter.setAttribute("data-result-item",targetInInventory.name);
      }
    }catch(error){
      [acceleration,cruise,waitingSpin,deceleration].forEach(animation=>{if(animation)animation.cancel();});
      toast(error.message);
      button.disabled=false;button.textContent="Запустить апгрейд";
    }
  }
  async function renderPlayers(){
    const data=await api("/api/leaderboard",{record_type:workspaceState.leaderboardType});
    const rows=data.players||[];
    const options=[
      ["cases","Больше всего открыто кейсов"],
      ["best_all","Лучший дроп за всё время"],["gold","Самый богатый · GOLD"],
      ["level","Самый высокий уровень"],["collection","Больше предметов в коллекции"],
      ["market_sales","Больше всего продаж"],["nameless","Больше всего Nameless"],
      ["upgrades","Больше успешных апгрейдов"]
    ];
    const dropCell=p=>{
      if(!p.item)return '<strong>'+fmt(p.value)+'</strong>';
      const it=p.item;
      return '<div class="leaderboard-drop" tabindex="0" aria-label="'+safe(it.name)+' — показать кейс"><img class="leaderboard-drop-icon" src="'+safe(imagePath(it.image_url||""))+'" alt="'+safe(it.name)+'"><span class="leaderboard-drop-name">'+safe(it.name)+'</span><small class="leaderboard-drop-meta">'+safe(it.rarity)+' · '+fmt(it.price_gold)+' GOLD</small><div class="leaderboard-drop-hover"><span class="leaderboard-case-icon"><img src="'+safe(artUrl({art_key:it.case_art_key||it.case_id}))+'" alt=""></span><span><strong>'+safe(it.case_name||"Кейс")+'</strong><small>Кейс, из которого выпал предмет</small><small>'+safe(it.rarity)+' · '+fmt(it.price_gold)+' GOLD</small></span></div></div>';
    };
    pageRoot().innerHTML=pageFrame("Лидеры","Рейтинги игроков TOKYONIX PROJECT.",'<div class="page-panel"><div class="leaderboard-types">'+options.map(([id,label])=>'<button type="button" data-leaderboard-type="'+id+'" class="page-button '+(workspaceState.leaderboardType===id?"primary":"")+'">'+safe(label)+'</button>').join("")+'</div><div class="page-muted" style="margin-top:12px">Твоё место в выбранном рейтинге: <strong>'+(data.place?("#"+fmt(data.place)):"пока вне топ-10")+'</strong></div><div class="page-muted" style="margin-top:7px">В рейтинге лучших дропов наведи курсор на предмет или нажми на него, чтобы увидеть кейс, редкость и стоимость.</div><div class="page-table-wrap"><table class="page-table"><thead><tr><th>МЕСТО</th><th>ИГРОК</th><th>УРОВЕНЬ</th><th>'+safe(data.record_label||"РЕЗУЛЬТАТ")+'</th><th></th></tr></thead><tbody>'+rows.map((p,i)=>'<tr><td>#'+(i+1)+'</td><td><div><strong>'+safe(p.first_name||p.username||"Игрок")+'</strong><div class="page-muted '+(p.prefix==="Разработчик"?"developer-label":"")+'">'+safe(p.prefix||"")+'</div></div></td><td>'+fmt(p.level)+'</td><td>'+(p.item?dropCell(p):fmt(p.value))+'</td><td><button class="page-button" data-player="'+p.id+'">Профиль</button></td></tr>').join("")+'</tbody></table></div>'+(rows.length?"":emptyPage("Пока нет данных для этого рейтинга."))+'</div>');
    pageRoot().querySelectorAll("[data-leaderboard-type]").forEach(b=>b.onclick=async()=>{const next=b.dataset.leaderboardType;if(next===workspaceState.leaderboardType)return;workspaceState.leaderboardType=next;pageRoot().querySelectorAll("[data-leaderboard-type]").forEach(x=>x.classList.toggle("primary",x.dataset.leaderboardType===next));const table=pageRoot().querySelector(".page-table-wrap");if(table){table.classList.add("is-refreshing");table.setAttribute("aria-busy","true")}try{await renderPlayers()}catch(error){toast(error.message)}finally{pageRoot().querySelector(".page-table-wrap")?.classList.remove("is-refreshing")}});
    pageRoot().querySelectorAll("[data-player]").forEach(b=>b.onclick=()=>renderPublicProfile(Number(b.dataset.player)));
  }
  async function renderPublicProfile(id){
    pageRoot().classList.remove("page-enter");void pageRoot().offsetWidth;pageRoot().classList.add("page-enter");
    pageRoot().innerHTML=pageFrame("Профиль игрока","Загружаем данные игрока…",'<div class="page-panel profile-loading"><div class="page-skeleton skeleton-avatar"></div><div class="page-skeleton skeleton-line"></div><div class="page-skeleton skeleton-line short"></div><div class="page-skeleton skeleton-block"></div></div>');
    try{
      const d=await api("/api/player/profile",{player_id:id}),p=d.player||{},s=d.stats||{};
      const developer=p.prefix==="Разработчик";
    if($("player-prefix"))$("player-prefix").textContent=p.prefix||"";
      const auto=(p.automatic_prefixes||[]).map(x=>'<span class="page-chip auto-prefix">'+safe(x)+'</span>').join("");
      const level=Number(p.level||1),xp=Number(p.xp||0),start=100*(level-1)*(level-1),next=100*level*level,progress=level>=500?100:Math.max(0,Math.min(100,(xp-start)/Math.max(1,next-start)*100));
      const best=s.best_drop;
      const bestCard=best?'<div class="page-stat profile-best-drop" tabindex="0"><div class="profile-best-art"><img src="'+safe(imagePath(best.image_url||""))+'" alt="'+safe(best.name)+'"><div class="profile-best-case"><span class="leaderboard-case-icon"><img src="'+safe(artUrl({art_key:best.case_art_key||best.case_id}))+'" alt=""></span><span><strong>'+safe(best.case_name||"Кейс")+'</strong><small>Кейс, из которого выпал предмет</small></span></div></div><strong>'+fmt(best.price_gold)+'</strong><span>Лучший дроп · GOLD</span><div class="page-muted">'+safe(best.name)+' · '+safe(best.rarity)+'</div></div>':'<div class="page-stat"><strong>—</strong><span>Лучший дроп</span></div>';
      pageRoot().innerHTML=pageFrame(p.first_name||p.username||"Профиль игрока","Публичный профиль · ID "+p.id,'<button class="page-button" id="back-players">← К лидерам</button><div class="page-panel" style="margin-top:14px"><div class="page-row" style="justify-content:space-between;align-items:flex-start"><div class="page-row"><div class="page-avatar profile-large-avatar">'+avatarHtml(p.avatar,p.first_name||p.username||"T")+'</div><div><h2 style="margin:0">'+safe(p.first_name||p.username||"Игрок")+'</h2>'+(p.vip?'<span class="page-chip vip-chip">VIP</span>':'')+'<div class="page-muted">ID '+fmt(p.id)+' · <span class="'+(developer?"developer-label":"")+'">'+safe(p.prefix||"Игрок")+'</span></div><div class="page-row" style="margin-top:7px;gap:6px;flex-wrap:wrap">'+auto+'</div></div></div><div class="profile-created"><span>РЕГИСТРАЦИЯ</span><strong>'+new Date(p.created_at).toLocaleDateString("ru-RU")+'</strong></div></div><div class="page-row" style="justify-content:space-between;margin-top:18px"><strong>Уровень '+level+'</strong><span class="page-muted">'+(level>=500?"МАКСИМУМ":fmt(xp-start)+" / "+fmt(next-start)+" XP")+'</span></div><div class="page-progress"><i style="width:'+progress+'%"></i></div></div><div class="page-stat-grid" style="margin-top:16px"><div class="page-stat"><strong>'+fmt(s.cases_opened)+'</strong><span>Кейсов открыто</span></div><div class="page-stat"><strong>'+fmt(s.gold_spent)+'</strong><span>GOLD потрачено</span></div><div class="page-stat"><strong>'+fmt(s.items_received)+'</strong><span>Предметов получено</span></div>'+bestCard+'</div>'+favoriteCaseCard(s.favorite_case)+'<div class="page-panel"><h2>Префиксы</h2><p class="page-muted">Автоматические статусы за достижения и рекорды игроков.</p><div class="page-row" style="flex-wrap:wrap">'+(auto||'<span class="page-muted">Пока нет префиксов.</span>')+'</div></div><div class="page-panel"><h2>Коллекция для обмена</h2><div class="page-grid">'+((d.tradable_items||[]).map(x=>itemCard(x,null)).join("")||emptyPage("Нет доступных предметов."))+'</div></div>');
      $("back-players").onclick=renderPlayers;
    }catch(e){toast(e.message)}
  }
  async function renderChat(){
    const d=await api("/api/chat"),messages=d.messages||[];
    pageRoot().innerHTML=pageFrame("Общий чат","Сообщения сообщества TOKYONIX.",'<div class="page-panel"><div class="page-message-list" id="chat-messages">'+messages.map(m=>'<article class="page-message"><div class="page-message-meta"><strong>'+safe(m.name)+' <span class="'+(m.prefix==="Разработчик"?"developer-label":"")+'">'+safe(prefixText(m.prefix))+'</span></strong><span>'+new Date(m.created_at).toLocaleString("ru-RU")+'</span></div><div class="page-message-text">'+safe(m.message)+'</div></article>').join("")+'</div></div><div class="page-panel"><textarea class="page-textarea" id="chat-input" maxlength="400" placeholder="Напиши сообщение..."></textarea><div class="page-row" style="justify-content:space-between;margin-top:10px"><span class="page-muted">'+(d.muted_until?'Ограничение до '+new Date(d.muted_until).toLocaleString("ru-RU"):'До 400 символов')+'</span><button class="page-button primary" id="chat-send" '+(d.muted_until?'disabled':'')+'>Отправить</button></div></div>');
    $("chat-send").onclick=async()=>{const message=$("chat-input").value.trim();if(!message)return;const button=$("chat-send");button.disabled=true;button.textContent="Отправляем…";try{await api("/api/chat",{action:"send",message});toast("Сообщение отправлено");try{await renderChat()}catch(refreshError){toast("Сообщение отправлено, но список пока не обновился")}}catch(e){toast(e.message);button.disabled=false;button.textContent="Отправить"}};
  }

  async function renderChat(){
    const d=await api("/api/chat"),messages=d.messages||[];
    pageRoot().innerHTML=pageFrame("Общий чат","Сообщения сообщества TOKYONIX.",'<div class="page-panel"><div class="page-message-list" id="chat-messages">'+messages.map(m=>'<article class="page-message"><div class="page-message-meta"><strong>'+safe(m.name)+' <span class="'+(m.prefix==="Разработчик"?"developer-label":"")+'">'+safe(prefixText(m.prefix))+'</span></strong><span>'+new Date(m.created_at).toLocaleString("ru-RU")+'</span></div><div class="page-message-text">'+safe(m.message)+'</div></article>').join("")+'</div></div><div class="page-panel"><textarea class="page-textarea" id="chat-input" maxlength="400" placeholder="Напиши сообщение..."></textarea><div class="page-row" style="justify-content:space-between;margin-top:10px"><span class="page-muted">'+(d.muted_until?'Ограничение до '+new Date(d.muted_until).toLocaleString("ru-RU"):'До 400 символов')+'</span><button class="page-button primary" id="chat-send" '+(d.muted_until?'disabled':'')+'>Отправить</button></div></div>');
    $("chat-send").onclick=async()=>{const message=$("chat-input").value.trim();if(!message)return;const button=$("chat-send");button.disabled=true;button.textContent="Отправляем…";try{await api("/api/chat",{action:"send",message});toast("Сообщение отправлено");try{await renderChat()}catch(refreshError){toast("Сообщение отправлено, но список пока не обновился")}}catch(e){toast(e.message);button.disabled=false;button.textContent="Отправить"}};
  }
  async function renderDonate(){
    const d=await api("/api/donate/catalog");
    const packages=d.packages||[];
    const cards=packages.map(p=>'<article class="page-card"><div class="page-card-body"><div class="page-row" style="justify-content:space-between"><span class="page-chip">'+safe(p.name)+'</span><span class="page-price">'+fmt(p.stars)+' ⭐</span></div><h3 class="page-card-title" style="margin-top:12px">'+fmt(p.gold)+' GOLD</h3><div class="page-muted">'+(p.bonus_percent?('Бонус +'+p.bonus_percent+'% · '+fmt(p.bonus_gold)+' GOLD'):'Без бонуса')+'</div><div class="page-muted" style="margin-top:5px">Базовое начисление: '+fmt(p.base_gold)+' GOLD</div><button class="page-button primary" data-donate-package="'+safe(p.id)+'" style="width:100%;margin-top:14px">Купить за '+fmt(p.stars)+' ⭐</button></div></article>').join("");
    const vip=!!d.vip?.active;
    const vipBenefits=(d.vip?.benefits||[]).map(x=>'<div class="page-row"><span class="page-chip">VIP</span><span>'+safe(x)+'</span></div>').join("");
    const vipCards=(d.vip?.packages||[]).map(p=>'<article class="page-card"><div class="page-card-body"><div class="page-row" style="justify-content:space-between"><span class="page-chip">'+safe(p.name)+'</span><span class="page-price">'+fmt(p.stars)+' ⭐</span></div><h3 class="page-card-title" style="margin-top:12px">'+(p.days===null?'Навсегда':fmt(p.days)+' дней')+'</h3><button class="page-button primary" data-vip-package="'+safe(p.id)+'" style="width:100%;margin-top:14px">'+(vip?'Продлить VIP':'Купить VIP')+' · '+fmt(p.stars)+' ⭐</button></div></article>').join("");
    const vipUntil=d.vip?.expires_at?'Активен до '+new Date(d.vip.expires_at).toLocaleString('ru-RU'):'';
    pageRoot().innerHTML=pageFrame("Донат","Пополняй GOLD и поддерживай развитие TOKYONIX.",'<section class="page-panel"><div class="page-row" style="justify-content:space-between"><div><h2>GOLD</h2><p class="page-muted">Пакеты с оплатой через Telegram Stars. Бонус начисляется автоматически.</p></div><span class="page-chip">6 ПАКЕТОВ</span></div><div class="page-grid">'+(cards||emptyPage("Пакеты пока недоступны."))+'</div></section><section class="page-panel"><div class="page-row" style="justify-content:space-between"><h2>VIP</h2><span class="page-chip">'+(vip?"VIP АКТИВЕН":"ПРИВИЛЕГИИ")+'</span></div><div class="page-muted" style="margin-bottom:12px">VIP даёт игровые преимущества на выбранный срок. Повторная покупка продлевает текущий срок.</div><div class="page-grid">'+vipBenefits+'</div><p class="page-muted" style="margin-top:10px">'+safe(vipUntil)+'</p><div class="page-grid">'+(vipCards||emptyPage("Пакеты VIP пока недоступны."))+'</div></section>');
    pageRoot().querySelectorAll("[data-donate-package]").forEach(b=>b.onclick=()=>buyGoldPackage(b.dataset.donatePackage,b));
    pageRoot().querySelectorAll("[data-vip-package]").forEach(b=>b.onclick=()=>buyVipPackage(b.dataset.vipPackage,b));
  }

  async function buyGoldPackage(packageId, button){
    if(button)button.disabled=true;
    try{
      if(!tg||typeof tg.openInvoice!=="function")throw new Error("Оплата доступна только внутри Telegram Mini App.");
      const invoice=await api("/api/donate/invoice",{package_id:packageId});
      tg.openInvoice(invoice.url,async status=>{
        if(status==="cancelled"||status==="failed"){
          if(button)button.disabled=false;
          toast(status==="cancelled"?"Оплата отменена":"Telegram не смог завершить оплату.");
          return;
        }
        if(status!=="paid"&&status!=="pending"){
          if(button)button.disabled=false;
          return;
        }
        for(let attempt=0;attempt<15;attempt++){
          try{
            const result=await api("/api/donate/status",{payload:invoice.payload});
            if(result.status==="paid"){
              if(result.balance!=null){
                state.player.gold=String(result.balance);
                $("balance").textContent=fmt(state.player.gold);
              }
              if(button)button.disabled=false;
              toast("Зачислено "+fmt(invoice.gold)+" GOLD. Спасибо за поддержку TOKYONIX!");
              return;
            }
            if(result.status==="failed"){
              if(button)button.disabled=false;
              toast("Платёж не прошёл проверку. Обратись к администрации.");
              return;
            }
          }catch(_){}
          await new Promise(resolve=>setTimeout(resolve,1000));
        }
        if(button)button.disabled=false;
        toast("Telegram подтвердил оплату. GOLD скоро появится на балансе — обнови приложение через несколько секунд.");
      });
    }catch(error){
      if(button)button.disabled=false;
      toast(error.message);
    }
  }

  async function buyVipPackage(packageId, button){
    if(button)button.disabled=true;
    try{
      if(!tg||typeof tg.openInvoice!=="function")throw new Error("Оплата доступна только внутри Telegram Mini App.");
      const invoice=await api("/api/donate/invoice",{package_id:packageId});
      tg.openInvoice(invoice.url,async status=>{
        if(status==="cancelled"||status==="failed"){
          if(button)button.disabled=false;
          toast(status==="cancelled"?"Оплата отменена":"Telegram не смог завершить оплату.");
          return;
        }
        if(status!=="paid"&&status!=="pending"){
          if(button)button.disabled=false;
          return;
        }
        for(let attempt=0;attempt<15;attempt++){
          try{
            const result=await api("/api/donate/status",{payload:invoice.payload});
            if(result.status==="paid"&&result.vip_active){
              if(button)button.disabled=false;
              toast("VIP успешно активирован!");
              await renderDonate();
              return;
            }
            if(result.status==="failed"){
              if(button)button.disabled=false;
              toast("Платёж не прошёл проверку. Обратись к администрации.");
              return;
            }
          }catch(_){}
          await new Promise(resolve=>setTimeout(resolve,1000));
        }
        if(button)button.disabled=false;
        toast("Telegram подтвердил оплату. VIP активируется после подтверждения платежа.");
      });
    }catch(error){
      if(button)button.disabled=false;
      toast(error.message);
    }
  }

  async function renderProfile(){
    const d=await api("/api/profile/stats"),p=d.player||{},s=d.stats||{},xp=Number(p.xp||0),level=Number(p.level||1);
    const start=100*(level-1)*(level-1),next=100*level*level;
    const progress=level>=500?100:Math.max(0,Math.min(100,(xp-start)/Math.max(1,next-start)*100));
    const developer=p.prefix==="Разработчик";
    const auto=(p.automatic_prefixes||[]).map(x=>'<span class="page-chip auto-prefix">'+safe(x)+'</span>').join("");
    const best=s.best_drop;
    const bestCard=best?'<div class="page-stat profile-best-drop" tabindex="0"><div class="profile-best-art"><img src="'+safe(imagePath(best.image_url||""))+'" alt="'+safe(best.name)+'"><div class="profile-best-case"><span class="leaderboard-case-icon"><img src="'+safe(artUrl({art_key:best.case_art_key||best.case_id}))+'" alt=""></span><span><strong>'+safe(best.case_name||"Кейс")+'</strong><small>Кейс, из которого выпал предмет</small></span></div></div><strong>'+fmt(best.price_gold)+'</strong><span>Лучший дроп · GOLD</span><div class="page-muted">'+safe(best.name)+' · '+safe(best.rarity)+'</div></div>':'<div class="page-stat"><strong>—</strong><span>Лучший дроп</span></div>';
    pageRoot().innerHTML=pageFrame("Мой профиль","Твой аккаунт и статистика TOKYONIX.",'<div class="page-panel"><div class="page-row" style="justify-content:space-between;align-items:flex-start"><div class="page-row"><div class="page-avatar profile-large-avatar" id="profile-avatar-preview">'+avatarHtml(p.avatar,p.first_name||p.username||"T")+'</div><div><h2 style="margin:0">'+safe(p.first_name||p.username||"Игрок")+'</h2>'+(p.vip?'<span class="page-chip vip-chip">VIP</span>':'')+'<div class="page-muted">ID '+fmt(p.id)+' · <span class="'+(developer?"developer-label":"")+'">'+safe(p.prefix||"Игрок")+'</span></div><div class="page-row" style="margin-top:7px;gap:6px;flex-wrap:wrap">'+auto+'</div></div></div><div class="profile-created"><span>РЕГИСТРАЦИЯ</span><strong>'+new Date(p.created_at).toLocaleDateString("ru-RU")+'</strong></div></div><div class="page-row" style="margin-top:14px"><button class="page-button" id="profile-avatar-upload">Установить аватар</button><button class="page-button" id="profile-avatar-remove" '+(p.avatar?"":"disabled")+'>Убрать аватар</button><input id="profile-avatar-file" type="file" accept="image/png,image/jpeg,image/webp" hidden></div><div class="page-muted" style="margin-top:7px">PNG, JPG или WEBP · до 400 КБ. Аватар будет виден в шапке приложения и профиле.</div><div class="page-row" style="justify-content:space-between;margin-top:18px"><strong>Уровень '+level+' / 500</strong><span class="page-muted">'+(level>=500?'МАКСИМУМ':fmt(xp-start)+' / '+fmt(next-start)+' XP')+'</span></div><div class="page-progress"><i style="width:'+progress+'%"></i></div><div class="page-muted" style="margin-top:8px">За открытие кейса: +2 XP · за успешный апгрейд: +5 XP · каждые 20 минут активности: +3 XP и 1 000 GOLD.</div></div><div class="page-stat-grid"><div class="page-stat"><strong>'+fmt(s.cases_opened)+'</strong><span>Кейсов открыто</span></div><div class="page-stat"><strong>'+fmt(s.gold_spent)+'</strong><span>GOLD потрачено</span></div><div class="page-stat"><strong>'+fmt(s.items_received)+'</strong><span>Предметов получено</span></div>'+bestCard+'</div>'+favoriteCaseCard(s.favorite_case)+'<div class="page-panel"><h2>Префиксы</h2><p class="page-muted">Выдаются автоматически за рекорды, коллекцию, торговлю и достижения.</p><div class="page-row" style="flex-wrap:wrap">'+(auto||'<span class="page-muted">Пока нет префиксов.</span>')+'</div></div>');
    $("profile-avatar-upload").onclick=()=>$("profile-avatar-file").click();
    $("profile-avatar-file").onchange=async e=>{const file=e.target.files?.[0];if(!file)return;if(file.size>400*1024){toast("Аватар должен быть не больше 400 КБ");e.target.value="";return}const reader=new FileReader();reader.onload=async()=>{try{const result=await api("/api/avatar/upload",{data_url:String(reader.result||"")});p.avatar=result.avatar||String(reader.result);state.player.avatar=p.avatar;$("avatar").innerHTML=avatarHtml(p.avatar,p.first_name||p.username||"T");$("profile-avatar-preview").innerHTML=avatarHtml(p.avatar,p.first_name||p.username||"T");$("profile-avatar-remove").disabled=false;toast("Аватар обновлён")}catch(err){toast(err.message)}};reader.readAsDataURL(file)};
    $("profile-avatar-remove").onclick=async()=>{try{await api("/api/avatar/upload",{data_url:""});p.avatar="";state.player.avatar="";$("avatar").innerHTML=avatarHtml("",p.first_name||p.username||"T");$("profile-avatar-preview").innerHTML=avatarHtml("",p.first_name||p.username||"T");$("profile-avatar-remove").disabled=true;toast("Аватар удалён")}catch(e){toast(e.message)}};
  }

  async function renderActivity(){
    const d=await api("/api/activity",{category:workspaceState.activityType}),items=d.items||[];
    pageRoot().innerHTML=pageFrame("Активность","История покупок, расходов и начислений GOLD.",'<div class="page-segment">'+["all","purchases","spending","credits","trades","auction"].map(x=>'<button data-activity="'+x+'" class="'+(workspaceState.activityType===x?"active":"")+'">'+({all:"Всё",purchases:"Покупки",spending:"Расходы",credits:"Начисления",trades:"Обмены",auction:"Аукцион"}[x])+'</button>').join("")+'</div><div class="page-panel"><table class="page-table"><thead><tr><th>СОБЫТИЕ</th><th>СУММА</th><th>ДАТА</th></tr></thead><tbody>'+items.map(x=>'<tr><td>'+safe(x.description)+'</td><td style="color:'+(Number(x.amount)>=0?'var(--lime)':'#e7a08a')+'">'+(Number(x.amount)>0?"+":"")+fmt(x.amount)+' G</td><td>'+new Date(x.created_at).toLocaleString("ru-RU")+'</td></tr>').join("")+'</tbody></table>'+(items.length?"":emptyPage("История пока пуста."))+'</div>');
    pageRoot().querySelectorAll("[data-activity]").forEach(b=>b.onclick=()=>{workspaceState.activityType=b.dataset.activity;renderActivity()});
  }

  let taskScope="daily";
  async function renderTasks(){
    const d=await api("/api/progress");
    const groups={daily:d.daily_tasks||[],weekly:d.weekly_tasks||[],permanent:d.permanent_tasks||[]};
    const labels={daily:"Ежедневные",weekly:"Еженедельные",permanent:"Постоянные"};
    const items=groups[taskScope]||[];
    const cards=items.map(t=>{
      const pct=Math.min(100,Math.round(Number(t.progress||0)*100/Math.max(1,Number(t.target||1))));
      const reward=Number(t.reward_xp||0)?fmt(t.reward_xp)+" XP":"Опыт не начисляется";
      return '<article class="page-card"><div class="page-card-body"><div class="page-row" style="justify-content:space-between"><span class="page-chip">'+(t.claimed?"Получено":t.completed?"Выполнено":"В процессе")+'</span><span class="page-muted">'+fmt(t.progress)+' / '+fmt(t.target)+'</span></div><h3 class="page-card-title" style="margin-top:12px">'+safe(t.title)+'</h3><div class="page-muted">'+safe(t.description)+'</div><div class="page-progress"><i style="width:'+pct+'%"></i></div><div class="page-muted" style="margin-top:10px">Награда: '+safe(reward)+'</div>'+(t.completed&&!t.claimed?'<button class="page-button primary" data-claim-task="'+safe(t.id)+'" style="width:100%;margin-top:12px">Забрать награду</button>':'')+'</div></article>';
    }).join("");
    pageRoot().innerHTML=pageFrame("Задания","Выполняй задания, чтобы получать опыт и повышать уровень.",'<div class="page-segment">'+["daily","weekly","permanent"].map(x=>'<button data-task-scope="'+x+'" class="'+(taskScope===x?"active":"")+'">'+labels[x]+'</button>').join("")+'</div><div class="page-muted" style="margin:0 0 14px">'+(taskScope==="daily"?"Сброс каждый день по UTC.":taskScope==="weekly"?"Сброс каждую неделю по UTC.":"Прогресс сохраняется постоянно.")+'</div><div class="page-grid">'+(cards||emptyPage("В этой категории пока нет заданий."))+'</div>');
    pageRoot().querySelectorAll("[data-task-scope]").forEach(b=>b.onclick=()=>{taskScope=b.dataset.taskScope;renderTasks()});
    pageRoot().querySelectorAll("[data-claim-task]").forEach(b=>b.onclick=async()=>{if(b.disabled)return;const taskId=b.dataset.claimTask;b.disabled=true;b.textContent="Получаем…";b.classList.add("is-pending");try{const result=await api("/api/progress/claim",{id:taskId});if(result.balance!=null){state.player.gold=String(result.balance).replace(/^G/,"");$("balance").textContent=fmt(state.player.gold)}if(state.player){state.player.xp=Number(result.xp!=null?Number(state.player.xp||0)+Number(result.xp):state.player.xp||0);state.player.level=Number(result.level??state.player.level??1)}refreshHeaderPrefix();b.textContent="Получено ✓";b.closest(".page-card")?.classList.add("task-claimed");toast(result.message||"Награда получена");setTimeout(()=>renderTasks(),350)}catch(e){b.disabled=false;b.textContent="Забрать награду";b.classList.remove("is-pending");toast(e.message)}});
  }

  function renderSettings(){
    const reduce=localStorage.getItem("tokyonix-reduce-motion")==="true";
    pageRoot().innerHTML=pageFrame("Настройки","Параметры приложения и управления аккаунтом.",'<div class="page-panel"><h2>Звук и музыка</h2><label class="page-toggle"><span><strong>Фоновая музыка · 2021 PHONK</strong><br><span class="page-muted">Оригинальный drift-phonk мотив в стиле 2021 года.</span></span><input id="music-enabled" type="checkbox"></label><div style="display:flex;align-items:center;gap:14px;margin-top:16px"><span class="page-muted" style="min-width:76px">Громкость</span><input id="music-volume" type="range" min="0" max="100" step="1" value="28" style="flex:1;accent-color:var(--accent)"><strong id="music-volume-value" style="min-width:42px;text-align:right">28%</strong></div><label class="page-toggle" style="margin-top:14px"><span><strong>Музыкальный эквалайзер</strong><br><span class="page-muted">Показывает визуализацию бита на всех страницах приложения.</span></span><input id="equalizer-enabled" type="checkbox"></label><p class="page-muted" style="margin-top:10px">Эквалайзер реагирует на бас, мелодию и высокие частоты в реальном времени и остаётся видимым при переходе между разделами. Музыка запускается после первого нажатия в приложении. Мягкие звуки кнопок и отдельный звук прокрутки рулетки работают независимо от музыки.</p></div><div class="page-panel"><h2>Интерфейс</h2><label class="page-toggle"><span><strong>Уменьшить анимации</strong><br><span class="page-muted">Отключает необязательные движения и переходы.</span></span><input id="reduce-motion" type="checkbox" '+(reduce?'checked':'')+'></label><p class="page-muted">Настройка сохраняется только в этом браузере и не меняет игровые расчёты.</p></div><div class="page-panel"><h2>Промокод</h2><p class="page-muted">Введи код, чтобы получить GOLD или предмет в коллекцию.</p><div class="page-form-row"><input class="page-input" id="promo-redeem-code" maxlength="40" placeholder="Введи промокод"><button class="page-button primary" id="promo-redeem">Активировать</button></div><div id="promo-redeem-result" class="page-muted"></div></div><div class="page-panel account-danger"><h2>Удаление аккаунта</h2><p class="page-muted">Аккаунт будет скрыт и отключён, но данные, инвентарь и баланс сохранятся. Владелец проекта сможет восстановить его через Админ-панель → Аккаунты.</p><button class="page-button danger" id="delete-account">Удалить мой аккаунт</button></div>');
    initSoundControls();
    $("reduce-motion").onchange=e=>{localStorage.setItem("tokyonix-reduce-motion",String(e.target.checked));document.documentElement.classList.toggle("reduce-motion",e.target.checked);toast("Настройка сохранена")};
    $("promo-redeem").onclick=async()=>{const code=$("promo-redeem-code").value.trim();if(!code){toast("Введи промокод");return}const button=$("promo-redeem");button.disabled=true;try{const result=await api("/api/promo/redeem",{code});if(result.balance!=null){state.player.gold=String(result.balance).replace(/^G/,"");$("balance").textContent=fmt(state.player.gold)}const note=result.item?"Получен скин: "+result.item.name:"Получено "+fmt(result.amount)+" GOLD";$("promo-redeem-result").textContent=note;toast(note);$("promo-redeem-code").value="";}catch(e){toast(e.message)}finally{button.disabled=false}};
    $("delete-account").onclick=async()=>{if(prompt("Чтобы подтвердить удаление, введи: УДАЛИТЬ АККАУНТ")!=="УДАЛИТЬ АККАУНТ")return;if(!confirm("Аккаунт будет отключён. Владелец сможет восстановить его. Продолжить?"))return;const b=$("delete-account");b.disabled=true;try{await api("/api/account/delete");toast("Аккаунт удалён. Для восстановления обратись к владельцу проекта.");setTimeout(()=>location.reload(),900)}catch(e){b.disabled=false;toast(e.message)}};
  }
  let adminTab="players";
  async function renderAdmin(){
    const check=await api("/api/admin/check");workspaceState.adminOwner=!!check.owner;
    const tabs=[["players","Игроки"],...(check.owner?[["cases","Кейсы"],["market","База скинов"],["economy","Экономика"],["promos","Промокоды"],["broadcast","Рассылка"],["accounts","Аккаунты"],["system","Система"]]:[])];
    const html='<div class="page-panel"><div class="page-row" style="justify-content:space-between"><div><h2>Панель управления</h2><div class="page-muted">'+(check.owner?"Полный доступ владельца":"Модерация игроков")+'</div></div><span class="page-chip">'+(check.owner?"OWNER":"ADMIN")+'</span></div><div class="page-segment" style="margin-top:16px">'+tabs.map(([id,label])=>'<button data-admin-tab="'+id+'" class="'+(adminTab===id?"active":"")+'">'+label+'</button>').join("")+'</div></div><div id="admin-tab-content"></div>';
    pageRoot().innerHTML=pageFrame("Админ-панель","Управление TOKYONIX PROJECT.",html);
    pageRoot().querySelectorAll("[data-admin-tab]").forEach(b=>b.onclick=()=>{adminTab=b.dataset.adminTab;renderAdmin()});
    const root=$("admin-tab-content");
    if(adminTab==="players"){const o=check.owner?await api("/api/admin/overview"):null;root.innerHTML=(o?'<div class="page-stat-grid"><div class="page-stat"><strong>'+fmt(o.players)+'</strong><span>Игроков</span></div><div class="page-stat"><strong>'+fmt(o.active)+'</strong><span>Активны 15 мин</span></div><div class="page-stat"><strong>'+fmt(o.cases_opened)+'</strong><span>Открытий кейсов</span></div><div class="page-stat"><strong>'+fmt(o.gold)+'</strong><span>GOLD в системе</span></div></div>':'')+'<div class="page-panel"><h2>Игроки</h2><div class="page-form-row"><input class="page-search" id="admin-player-search" placeholder="Ник, внутренний ID или Telegram ID"><button class="page-button" id="admin-player-find">Найти</button></div><div id="admin-player-results" class="page-muted" style="margin-top:12px">Загружаем список игроков...</div></div><div id="admin-player-detail"></div>';$("admin-player-find").onclick=searchAdminPlayers;$("admin-player-search").onkeydown=e=>{if(e.key==="Enter")searchAdminPlayers()};await searchAdminPlayers();return}
    if(!check.owner){adminTab="players";return renderAdmin()}
    if(adminTab==="cases")return renderAdminCases(root);
    if(adminTab==="market")return renderAdminMarket(root);
    if(adminTab==="economy")return renderAdminEconomy(root);
    if(adminTab==="promos")return renderAdminPromos(root);
    if(adminTab==="broadcast")return renderAdminBroadcast(root);
    if(adminTab==="accounts")return renderAdminAccounts(root);
    if(adminTab==="system"){const [lock,market]=await Promise.all([api("/api/admin/app-lock"),api("/api/admin/market")]);root.innerHTML='<div class="page-panel"><h2>Система</h2><label class="page-toggle"><span><strong>Блокировка приложения</strong><br><span class="page-muted">Закрывает вход игрокам. Владелец сохраняет доступ.</span></span><input id="app-lock-toggle" type="checkbox" '+(lock.enabled?"checked":"")+'></label><div class="page-divider"></div><div class="page-row" style="justify-content:space-between;gap:14px"><div><strong>Рынок скинов</strong><div class="page-muted">Глобально разрешает или запрещает покупки и сделки на рынке.</div></div><button class="page-button '+(market.market_enabled?"":"primary")+'" id="admin-market-master">'+(market.market_enabled?"Выключить рынок":"Включить рынок")+'</button></div><div class="page-muted" style="margin-top:10px">Сейчас рынок '+(market.market_enabled?"включён":"выключен")+'.</div></div>';$("app-lock-toggle").onchange=async e=>{try{await api("/api/admin/app-lock",{save:true,enabled:e.target.checked});toast("Настройка сохранена")}catch(err){e.target.checked=!e.target.checked;toast(err.message)}};$("admin-market-master").onclick=async()=>{try{await api("/api/admin/market",{action:"toggle_market"});await renderAdmin()}catch(e){toast(e.message)}}}
  }
  async function renderAdminEconomy(root){
    const d=await api("/api/donate/catalog");
    const packages=d.packages||[];
    const rows=packages.map(p=>'<tr><td><strong>'+safe(p.name)+'</strong></td><td>'+fmt(p.stars)+' ⭐</td><td>'+fmt(p.base_gold)+' GOLD</td><td>'+(p.bonus_percent?'+'+p.bonus_percent+'% · '+fmt(p.bonus_gold)+' GOLD':'—')+'</td><td><strong>'+fmt(p.gold)+' GOLD</strong></td></tr>').join("");
    root.innerHTML='<div class="page-panel"><h2>Пакеты доната GOLD</h2><p class="page-muted">У каждого пакета фиксированная цена в Telegram Stars. Бонус GOLD начисляется автоматически; единого курса конвертации нет.</p><div style="overflow:auto"><table class="page-table"><thead><tr><th>ПАКЕТ</th><th>ЦЕНА</th><th>БАЗА</th><th>БОНУС</th><th>ИТОГО</th></tr></thead><tbody>'+rows+'</tbody></table></div></div><div class="page-panel"><h2>VIP</h2><p class="page-muted">x2 ежедневная награда GOLD · x2 ежедневный XP · скидка 20% на все кейсы · эксклюзивный VIP-титул.</p><p class="page-muted">Цена и срок VIP-подписки ещё не заданы.</p></div>';
  }
  async function renderAdminCases(root){
    const d=await api("/api/admin/cases");
    root.innerHTML='<div class="page-panel"><h2>Настройка шансов кейсов</h2><p class="page-muted">Вводи шансы сразу в процентах, например 1.80 или 29.46. Сервер сам переведёт их в технические веса. Сумма всех шансов, включая ножи, должна быть ровно 100,00%.</p></div><div class="page-grid">'+(d.cases||[]).map(c=>'<article class="page-card"><div class="page-card-body"><div class="page-row" style="justify-content:space-between"><h3 class="page-card-title">'+safe(c.name)+'</h3><label class="page-chip"><input type="checkbox" data-case-enabled="'+safe(c.id)+'" '+(c.enabled?"checked":"")+'> Включён</label></div><div class="page-muted">ID: '+safe(c.id)+'</div><label class="page-muted">Цена открытия · GOLD<input class="page-input" type="number" min="0" step="1" data-case-price="'+safe(c.id)+'" value="'+safe(c.price)+'"></label><label class="page-muted">Шанс ножа · %<input class="page-input" type="number" min="0" max="1.99" step="0.01" data-case-knife="'+safe(c.id)+'" value="'+((Number(c.knife_weight)||0)/100).toFixed(2)+'"></label><div class="page-form-row">'+Object.entries(c.odds||{}).map(([rarity,weight])=>'<label class="page-muted">'+safe(rarity)+' · %<input class="page-input" type="number" min="0" max="100" step="0.01" data-case-odds="'+safe(c.id)+'" data-rarity="'+safe(rarity)+'" value="'+((Number(weight)||0)/100).toFixed(2)+'"></label>').join("")+'</div><div class="page-muted">Текущая сумма: '+((Number(c.knife_weight||0)+Object.values(c.odds||{}).reduce((a,x)=>a+Number(x||0),0))/100).toFixed(2)+'%</div><button class="page-button primary" data-case-save="'+safe(c.id)+'">Сохранить кейс</button></div></article>').join("")||emptyPage("Кейсы не найдены.")+'</div>';
    root.querySelectorAll("[data-case-save]").forEach(b=>b.onclick=async()=>{
      const id=b.dataset.caseSave,percentToWeight=value=>{const n=Number(value);if(!Number.isFinite(n)||n<0||Math.abs(n*100-Math.round(n*100))>0.000001)return null;return Math.round(n*100)};
      const odds={};let invalid=false;
      root.querySelectorAll('[data-case-odds="'+id+'"]').forEach(x=>{const weight=percentToWeight(x.value);if(weight===null)invalid=true;else odds[x.dataset.rarity]=weight});
      const price=Number(root.querySelector('[data-case-price="'+id+'"]').value);
      const knife_weight=percentToWeight(root.querySelector('[data-case-knife="'+id+'"]').value);
      const enabled=root.querySelector('[data-case-enabled="'+id+'"]').checked;
      if(!Number.isSafeInteger(price)||price<0||knife_weight===null||invalid){toast("Проверь цену и проценты. Допустимо не более двух знаков после запятой.");return}
      const total=knife_weight+Object.values(odds).reduce((a,x)=>a+x,0);
      if(enabled&&total!==10000){toast("Сумма шансов должна быть ровно 100,00%. Сейчас: "+(total/100).toFixed(2)+"%");return}
      try{await api("/api/admin/cases",{action:"save",case_id:id,price_gold:price,knife_weight,odds,enabled});toast("Кейс сохранён");await renderAdminCases(root)}catch(e){toast(e.message)}
    });
  }
  async function renderAdminMarket(root){
    const d=await api("/api/admin/market");
    const draw=(query="")=>{const q=query.trim().toLowerCase();const rows=(d.items||[]).filter(x=>!q||String(x.id).includes(q)||String(x.name).toLowerCase().includes(q)||String(x.game_model||"").toLowerCase().includes(q)||String(x.skin_name||"").toLowerCase().includes(q)).slice(0,120);$("admin-market-list").innerHTML=rows.map(x=>'<article class="page-card"><div class="page-item-art"><img loading="lazy" src="'+safe(imagePath(x.image_url||""))+'" alt="'+safe(x.name)+'"></div><div class="page-card-body"><h3 class="page-card-title">'+safe(x.name)+'</h3><div class="page-muted">ID '+fmt(x.id)+' · '+safe(x.rarity)+' · '+fmt(x.price_gold)+' GOLD</div><div class="page-row"><span class="page-chip">'+(x.enabled?"Включён":"Отключён")+'</span><button class="page-button" data-market-toggle="'+x.id+'">'+(x.enabled?"Отключить":"Включить")+'</button><button class="page-button danger" data-market-delete="'+x.id+'">Удалить</button></div></div></article>').join("")||emptyPage("Ничего не найдено.");$("admin-market-count").textContent="Показано "+rows.length+" из "+(d.items||[]).length+" предметов.";root.querySelectorAll("[data-market-toggle]").forEach(b=>b.onclick=async()=>{try{await api("/api/admin/market",{action:"toggle",id:Number(b.dataset.marketToggle)});renderAdmin()}catch(e){toast(e.message)}});root.querySelectorAll("[data-market-delete]").forEach(b=>b.onclick=async()=>{if(!confirm("Удалить предмет из маркета? Если он уже есть у игроков, запись будет архивирована."))return;try{await api("/api/admin/market",{action:"delete",id:Number(b.dataset.marketDelete)});renderAdmin()}catch(e){toast(e.message)}})};
    root.innerHTML='<div class="page-panel"><h2>База скинов</h2><p class="page-muted">Каталог предметов, используемых в кейсах, инвентаре и апгрейдере. Глобальное включение рынка находится во вкладке «Система».</p><input class="page-search" id="admin-market-search" placeholder="Поиск по названию, модели или ID"><div class="page-muted" id="admin-market-count" style="margin-top:8px"></div></div><div class="page-grid" id="admin-market-list"></div>';
    draw("");$("admin-market-search").oninput=e=>draw(e.target.value);
  }
  async function renderAdminPromos(root){
    const [d,market]=await Promise.all([api("/api/admin/promos",{action:"list"}),api("/api/admin/market")]);
    const catalog=[...new Map((market.items||[])
      .filter(x=>["weapon_skin","knife_skin","glove_skin","charm","sticker"].includes(x.item_type||x.type))
      .sort((a,b)=>String(a.name||"").localeCompare(String(b.name||""),"ru"))
      .map(x=>[String(x.item_type||x.type)+"|"+String(x.game_model||"")+"|"+String(x.skin_name||x.name||"").trim().toLowerCase(),x])).values()];
    let selectedPromoItemId=0;
    const promos=d.promos||[];
    root.innerHTML='<div class="page-panel"><h2>Создать промокод</h2><div class="page-form-row"><input class="page-input" id="promo-code" placeholder="КОД"><select class="page-input" id="promo-reward-type"><option value="gold">GOLD</option><option value="skin">Скин из каталога</option></select><input class="page-input" id="promo-reward" type="number" min="1" placeholder="Награда GOLD"><div class="promo-skin-picker" id="promo-skin-picker" hidden><input class="page-search" id="promo-skin-search" placeholder="Найти скин по названию или ID"><div class="promo-skin-selected" id="promo-skin-selected">Скин не выбран</div><div class="promo-skin-grid" id="promo-skin-grid"></div><div class="page-muted" id="promo-skin-count"></div></div><input class="page-input" id="promo-limit" type="number" min="0" value="0" placeholder="Лимит, 0 — без лимита"><input class="page-input" id="promo-expires" type="datetime-local"></div><button class="page-button primary" id="promo-create">Создать</button></div><div class="page-panel"><h2>Промокоды</h2><div class="page-grid">'+(promos.map(p=>'<article class="page-card"><div class="page-card-body"><h3 class="page-card-title">'+safe(p.code)+'</h3><div class="page-muted">'+(p.reward_item_id?'<span class="page-row"><img class="promo-reward-thumb" src="'+safe(imagePath(p.reward_item_image||""))+'" alt=""><strong>'+safe(p.reward_item_name||"Скин")+'</strong></span>':fmt(p.reward_gold)+' GOLD')+' · '+fmt(p.used_count)+' / '+(p.max_uses||"∞")+'</div><div class="page-row"><button class="page-button" data-promo-toggle="'+p.id+'">'+(p.enabled?"Отключить":"Включить")+'</button><button class="page-button danger" data-promo-delete="'+p.id+'">Удалить</button></div></div></article>').join("")||emptyPage("Промокодов нет."))+'</div></div>';
    const type=$("promo-reward-type"),gold=$("promo-reward"),picker=$("promo-skin-picker"),search=$("promo-skin-search");
    const drawPromoSkins=()=>{
      const query=(search.value||"").trim().toLowerCase();
      const matches=catalog.filter(x=>!query||String(x.name||"").toLowerCase().includes(query)||String(x.id).includes(query));
      const shown=matches.slice(0,72);
      const selected=catalog.find(x=>Number(x.id)===selectedPromoItemId);
      $("promo-skin-selected").innerHTML=selected
        ?'<span class="page-muted">Выбранный скин</span><strong>'+safe(selected.name)+'</strong><span class="page-muted">'+safe(selected.rarity||"Предмет")+' · ID '+fmt(selected.id)+'</span>'
        :'Сначала выбери скин из карточек ниже.';
      $("promo-skin-grid").innerHTML=shown.map(x=>'<button type="button" class="promo-skin-card '+(Number(x.id)===selectedPromoItemId?"selected":"")+'" data-promo-item="'+safe(x.id)+'" aria-pressed="'+(Number(x.id)===selectedPromoItemId)+'"><span class="promo-skin-art"><img loading="lazy" src="'+safe(imagePath(x.image_url||""))+'" alt=""></span><strong>'+safe(x.name)+'</strong><span>'+safe(x.rarity||"Предмет")+'</span><small>ID '+fmt(x.id)+'</small></button>').join("")||emptyPage("По этому запросу скины не найдены.");
      $("promo-skin-count").textContent="Показано "+fmt(shown.length)+" из "+fmt(matches.length)+" скинов.";
      root.querySelectorAll("[data-promo-item]").forEach(card=>card.onclick=()=>{selectedPromoItemId=Number(card.dataset.promoItem);drawPromoSkins()});
    };
    const syncRewardFields=()=>{const isSkin=type.value==="skin";gold.hidden=isSkin;picker.hidden=!isSkin;if(isSkin)drawPromoSkins()};
    type.onchange=syncRewardFields;
    search.oninput=drawPromoSkins;
    syncRewardFields();
    $("promo-create").onclick=async()=>{
      const code=$("promo-code").value.trim(),reward=Number(gold.value),limit=Number($("promo-limit").value),rewardType=type.value,itemId=selectedPromoItemId;
      if(!code||!Number.isInteger(limit)||limit<0||(rewardType==="gold"&&(!Number.isInteger(reward)||reward<=0))||(rewardType==="skin"&&(!Number.isInteger(itemId)||itemId<=0))){toast("Проверь код, тип награды и лимит; для скина выбери карточку");return}
      const button=$("promo-create");button.disabled=true;button.textContent="Создаём...";
      try{
        await api("/api/admin/promos",{action:"save",code,reward_type:rewardType,reward_gold:rewardType==="gold"?reward:0,reward_item_id:rewardType==="skin"?itemId:0,max_uses:limit,expires_at:$("promo-expires").value?new Date($("promo-expires").value).toISOString():""});
        toast("Промокод создан");await renderAdmin();
      }catch(e){button.disabled=false;button.textContent="Создать";toast(e.message)}
    };
    root.querySelectorAll("[data-promo-toggle]").forEach(b=>b.onclick=async()=>{try{await api("/api/admin/promos",{action:"toggle",id:Number(b.dataset.promoToggle)});await renderAdmin()}catch(e){toast(e.message)}});
    root.querySelectorAll("[data-promo-delete]").forEach(b=>b.onclick=async()=>{if(!confirm("Удалить промокод?"))return;try{await api("/api/admin/promos",{action:"delete",id:Number(b.dataset.promoDelete)});await renderAdmin()}catch(e){toast(e.message)}});
  }
  async function renderAdminBroadcast(root){
    root.innerHTML='<div class="page-panel"><h2>Рассылка всем игрокам</h2><textarea class="page-textarea" id="admin-broadcast-text" maxlength="3500" placeholder="Текст объявления..."></textarea><button class="page-button primary" id="admin-broadcast-send">Отправить рассылку</button><div id="admin-broadcast-result" class="page-muted"></div></div>';
    $("admin-broadcast-send").onclick=async()=>{const message=$("admin-broadcast-text").value.trim();if(!message){toast("Введи текст");return}if(!confirm("Отправить сообщение всем игрокам?"))return;const b=$("admin-broadcast-send");b.disabled=true;try{const r=await api("/api/admin/broadcast",{message});$("admin-broadcast-result").textContent="Отправлено: "+fmt(r.sent)+", ошибок: "+fmt(r.failed)}catch(e){toast(e.message)}finally{b.disabled=false}};
  }
  async function renderAdminAccounts(root){
    const d=await api("/api/admin/deleted-accounts");
    root.innerHTML='<div class="page-panel"><h2>Удалённые аккаунты</h2><div class="page-grid">'+(d.players||[]).map(p=>'<article class="page-card"><div class="page-card-body"><strong>'+safe(p.first_name||p.username||"Игрок")+'</strong><div class="page-muted">#'+fmt(p.player_id)+' · '+safe(p.telegram_id)+'</div><button class="page-button primary" data-restore-account="'+safe(p.telegram_id)+'">Восстановить</button></div></article>').join("")||emptyPage("Удалённых аккаунтов нет.")+'</div></div><div class="page-panel"><h2>Глобальный сброс</h2><p class="page-muted">Сохраняются Telegram-привязки, внутренние ID и права администраторов.</p><button class="page-button danger" id="admin-reset-all">Сбросить все аккаунты</button></div>';
    root.querySelectorAll("[data-restore-account]").forEach(b=>b.onclick=async()=>{if(!confirm("Восстановить аккаунт?"))return;try{const r=await api("/api/admin/account/restore",{telegram_id:Number(b.dataset.restoreAccount)});toast(r.message);renderAdmin()}catch(e){toast(e.message)}});
    $("admin-reset-all").onclick=async()=>{const phrase="ОБНУЛИТЬ ВСЕ АККАУНТЫ";if(prompt("Введи фразу: "+phrase)!==phrase)return;try{const r=await api("/api/admin/account/reset",{scope:"all",confirmation:phrase});toast(r.message);renderAdmin()}catch(e){toast(e.message)}};
  }
  async function searchAdminPlayers(append=false){
    const box=$("admin-player-results");
    const query=$("admin-player-search").value.trim();
    if(!append){workspaceState.adminOffset=0;workspaceState.adminPlayers=[];box.textContent="Загружаем игроков..."}
    try{
      const d=await api("/api/admin/players",{query,offset:workspaceState.adminOffset||0});
      workspaceState.adminPlayers=append?[...(workspaceState.adminPlayers||[]),...(d.players||[])]:d.players||[];
      box.innerHTML=workspaceState.adminPlayers.map(p=>'<button class="page-row" data-admin-target="'+safe(p.id)+'" style="width:100%;justify-content:space-between;padding:12px 4px;border:0;border-bottom:1px solid var(--line);background:transparent;color:var(--text);text-align:left;cursor:pointer"><span><strong>'+safe(p.first_name||p.username||"Игрок")+'</strong><br><span class="page-muted">#'+fmt(p.player_id)+' · <span class="'+(p.is_owner?"developer-label":"")+'">'+(p.is_owner?"Разработчик":p.is_admin?"Администратор":"Игрок")+'</span> · предупреждения '+fmt(p.warning_count)+'</span></span><span class="page-chip">'+(p.banned?"БАН":"АКТИВЕН")+'　›</span></button>').join("")||"Ничего не найдено.";
      if(d.has_more){box.innerHTML+='<button class="page-button" id="admin-players-more" style="width:100%;margin-top:12px">Показать ещё игроков</button>';$("admin-players-more").onclick=()=>{workspaceState.adminOffset=d.next_offset;searchAdminPlayers(true)}}
      box.querySelectorAll("[data-admin-target]").forEach(b=>b.onclick=()=>loadAdminPlayer(Number(b.dataset.adminTarget)));
      if(!append&&query&&/^\d+$/.test(query)){
        const exact=workspaceState.adminPlayers.find(p=>String(p.player_id)===query||String(p.id)===query);
        if(exact){box.insertAdjacentHTML("afterbegin",'<div class="page-muted">Найден игрок #'+fmt(exact.player_id)+'. Его профиль открыт ниже.</div>');await loadAdminPlayer(Number(exact.id))}
      }
    }catch(e){box.textContent=e.message}
  }
  async function loadAdminPlayer(targetId){
    const player=(workspaceState.adminPlayers||[]).find(p=>Number(p.id)===targetId);
    if(!player)return;
    const detail=$("admin-player-detail");detail.innerHTML=emptyPage("Загружаем данные игрока...");
    try{
      const inventory=workspaceState.adminOwner?await api("/api/admin/player/inventory",{target_id:targetId}):null;
      const ownerFields=workspaceState.adminOwner?'<div class="page-form-row"><label class="page-muted">GOLD<input class="page-input" id="admin-gold" type="number" min="0" value="'+safe(player.gold||"0")+'"></label><label class="page-muted">Уровень<input class="page-input" id="admin-level" type="number" min="1" max="500" value="'+safe(player.level||1)+'"></label><label class="page-muted">XP<input class="page-input" id="admin-xp" type="number" min="0" value="'+safe(player.xp||0)+'"></label></div><div class="page-form-row" style="margin-top:12px"><label class="page-chip"><input id="admin-vip" type="checkbox" '+(player.vip?'checked':'')+'> VIP</label><label class="page-chip"><input id="admin-banned" type="checkbox" '+(player.banned?'checked':'')+'> Заблокирован</label><button class="page-button primary" id="admin-save-player">Сохранить данные</button></div><div class="page-muted" style="margin-top:8px">Изменения баланса, уровня и статуса применяются сервером.</div>':'';
      const inventoryHtml=workspaceState.adminOwner?'<div class="page-panel"><div class="page-row" style="justify-content:space-between"><h2>Инвентарь · '+inventory.items.length+'</h2><button class="page-button" id="admin-clear-inventory">Очистить инвентарь</button></div><div class="page-form-row"><input class="page-input" id="admin-grant-item" type="number" min="1" placeholder="ID предмета каталога"><button class="page-button primary" id="admin-grant-item-button">Выдать предмет</button></div><div class="page-muted">Выдача по ID предмета из каталога. Повторно один и тот же предмет не дублируется.</div><div class="page-grid">'+(inventory.items.length?inventory.items.map(item=>'<article class="page-card"><div class="page-item-art"><img loading="lazy" src="'+safe(imagePath(item.image_url||""))+'" alt="'+safe(item.name)+'"></div><div class="page-card-body"><h3 class="page-card-title">'+safe(item.name)+'</h3><div class="page-muted">'+safe(item.rarity||item.type)+(item.equipped?" · надет":"")+'</div><button class="page-button" data-admin-remove-item="'+safe(item.id)+'" style="margin-top:10px;width:100%">Удалить</button></div></article>').join(""):emptyPage("Инвентарь пуст."))+'</div></div>':'';
      detail.innerHTML='<div class="page-panel"><div class="page-row" style="justify-content:space-between"><div><h2 style="margin:0">'+safe(player.first_name||player.username||"Игрок")+'</h2><div class="page-muted">Внутренний ID #'+fmt(player.player_id)+' · предупреждения '+fmt(player.warning_count)+'</div></div><span class="page-chip">'+(player.banned?"ЗАБЛОКИРОВАН":"АКТИВЕН")+'</span></div>'+ownerFields+'</div><div class="page-panel"><h2>Модерация</h2><div class="page-form-row"><input class="page-input" id="admin-ban-hours" type="number" min="0" max="87600" value="24" placeholder="Часы бана"><input class="page-input" id="admin-ban-reason" placeholder="Причина блокировки"><button class="page-button" id="admin-ban">Заблокировать</button><button class="page-button" id="admin-unban">Снять блокировку</button></div><div class="page-form-row" style="margin-top:10px"><input class="page-input" id="admin-mute-minutes" type="number" min="1" max="43200" value="60" placeholder="Минуты мута"><input class="page-input" id="admin-mute-reason" placeholder="Причина мута"><button class="page-button" id="admin-mute">Выдать мут</button><button class="page-button" id="admin-unmute">Снять мут</button><button class="page-button" id="admin-warn">Предупреждение</button></div></div>'+(workspaceState.adminOwner?'<div class="page-panel"><h2>Права администратора</h2><button class="page-button" id="admin-role-toggle">'+(player.is_admin?"Снять права администратора":"Назначить администратором")+'</button></div>'+inventoryHtml+'<div class="page-panel"><h2>Сброс аккаунта</h2><p class="page-muted">Вернёт аккаунт к начальному состоянию, сохранив Telegram-привязку и внутренний ID.</p><button class="page-button danger" id="admin-reset-player">Сбросить аккаунт</button></div>':'');
      if(workspaceState.adminOwner){
        $("admin-save-player").onclick=async()=>{try{await api("/api/admin/player/update",{target_id:targetId,gold:$("admin-gold").value,level:$("admin-level").value,xp:$("admin-xp").value,vip:$("admin-vip").checked,banned:$("admin-banned").checked,warning_count:player.warning_count});toast("Данные игрока сохранены");await searchAdminPlayers();await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
        $("admin-role-toggle").onclick=async()=>{try{await api("/api/admin/player/admin-role",{target_id:targetId,enabled:!player.is_admin});toast(player.is_admin?"Права администратора сняты":"Игрок назначен администратором");await searchAdminPlayers();await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
        $("admin-clear-inventory").onclick=async()=>{const phrase="ОЧИСТИТЬ ИНВЕНТАРЬ "+targetId;if(!confirm("Удалить все предметы этого игрока? Это действие нельзя отменить."))return;try{await api("/api/admin/player/inventory/manage",{target_id:targetId,action:"clear",confirmation:phrase});toast("Инвентарь очищен");await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
        $("admin-grant-item-button").onclick=async()=>{const itemId=Number($("admin-grant-item").value);if(!Number.isInteger(itemId)||itemId<=0){toast("Укажи ID предмета");return}try{const r=await api("/api/admin/player/inventory/manage",{target_id:targetId,item_id:itemId,action:"grant"});toast(r.message||"Предмет выдан");await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
        $("admin-reset-player").onclick=async()=>{const phrase="ОБНУЛИТЬ АККАУНТ "+targetId;if(prompt("Для подтверждения введи: "+phrase)!==phrase)return;try{const r=await api("/api/admin/account/reset",{scope:"player",target_id:targetId,confirmation:phrase});toast(r.message);await searchAdminPlayers();await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
        detail.querySelectorAll("[data-admin-remove-item]").forEach(b=>b.onclick=async()=>{try{await api("/api/admin/player/inventory/manage",{target_id:targetId,item_id:Number(b.dataset.adminRemoveItem),action:"remove"});toast("Предмет удалён");await loadAdminPlayer(targetId)}catch(e){toast(e.message)}});
      }
      $("admin-warn").onclick=async()=>{try{const r=await api("/api/admin/player/warning",{target_id:targetId});toast(r.message);await searchAdminPlayers();await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
      $("admin-ban").onclick=async()=>{const hours=Number($("admin-ban-hours").value);if(!Number.isInteger(hours)||hours<0||hours>87600){toast("Укажи срок от 0 до 87600 часов");return}try{const r=await api("/api/admin/player/moderation-ban",{target_id:targetId,hours,reason:$("admin-ban-reason").value});toast(r.message);await searchAdminPlayers();await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
      $("admin-unban").onclick=async()=>{if(!confirm("Снять блокировку и обнулить предупреждения игрока?"))return;try{const r=await api("/api/admin/player/moderation-ban",{target_id:targetId,action:"unban"});toast(r.message);await searchAdminPlayers();await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
      $("admin-mute").onclick=async()=>{const minutes=Number($("admin-mute-minutes").value);if(!Number.isInteger(minutes)||minutes<1||minutes>43200){toast("Укажи срок мута от 1 минуты до 30 дней");return}try{const r=await api("/api/admin/player/mute",{target_id:targetId,minutes,reason:$("admin-mute-reason").value,action:"mute"});toast(r.message);await loadAdminPlayer(targetId)}catch(e){toast(e.message)}};
      $("admin-unmute").onclick=async()=>{try{const r=await api("/api/admin/player/mute",{target_id:targetId,minutes:0,action:"unmute"});toast(r.message)}catch(e){toast(e.message)}};
    }catch(e){detail.innerHTML=emptyPage(e.message)}
  }

  document.querySelectorAll(".project-link").forEach(button=>button.addEventListener("click",()=>showWorkspace(button.dataset.page)));
  let audioUnlockPending=false;
  document.addEventListener("pointerdown",event=>{
    const target=event.target?.closest?.("button,.project-link,[role=button],.case-card,.filter,select");
    const interactive=!!target&&!target.disabled;
    if(!ensureAudio())return;
    const ctx=audioState.ctx;
    const activate=()=>{audioUnlockPending=false;if(soundPrefs.music)startPhonk();if(interactive)playSoftClick();if(soundPrefs.equalizer)startMusicEqualizer();};
    if(ctx.state==="running"){activate();return;}
    if(audioUnlockPending)return;audioUnlockPending=true;
    ctx.resume().then(activate).catch(()=>{audioUnlockPending=false;});
  },{capture:true,passive:true});
  document.addEventListener("keydown",event=>{if(event.key!=="Enter"&&event.key!==" ")return;const target=event.target?.closest?.("button,.project-link,[role=button]");if(!target||target.disabled)return;if(audioState.ctx?.state==="running")playSoftClick();},{capture:true});
  document.documentElement.classList.toggle("reduce-motion",localStorage.getItem("tokyonix-reduce-motion")==="true");

  boot();
  const splash=$("app-splash");
  const hideSplash=()=>{if(splash)splash.classList.add("is-hidden");document.body.classList.add("app-ready");};
  if(document.readyState==="complete")setTimeout(hideSplash,650);
  else window.addEventListener("load",()=>setTimeout(hideSplash,650),{once:true});
})();