const tg = window.Telegram?.WebApp;
const $ = (id) => document.getElementById(id);
let initData = "";
let busy = false;
let selectedGame = "roulette";
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
const fmt = n => { try { return BigInt(String(n)).toLocaleString("ru-RU"); } catch { return "0"; } };

async function api(path, payload = {}) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({initData, ...payload})});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || "Ошибка запроса");
  return data;
}
function showBalance(n) { $("gold").textContent = fmt(n); }
async function loadProfileFeatures() {
  try {
    const data=await api("/api/profile/stats");
    $("statGames").textContent=fmt(data.stats.games);
    $("statWins").textContent=fmt(data.stats.wins);
    $("statWagered").textContent=fmt(data.stats.wagered)+" G";
    $("statNet").textContent=(BigInt(data.stats.net)>0n?"+":"")+fmt(data.stats.net)+" G";
    $("statNet").className=BigInt(data.stats.net)>=0n?"positive":"negative";
  } catch(e) { $("statGames").textContent="—"; }
}

async function loadProgress() {
  try {
    const data=await api("/api/progress");
    const render=items=>items.map(item=>{
      const pct=Math.min(100,Math.floor(item.progress/item.target*100));
      const action=item.claimed?'<span class="claimed-tag">Получено</span>':item.completed?'<button class="claim-reward" data-reward="'+esc(item.id)+'">Забрать +'+fmt(item.reward)+' G</button>':'<span class="progress-count">'+fmt(item.progress)+' / '+fmt(item.target)+'</span>';
      return '<div class="progress-card"><div class="progress-top"><div><b>'+esc(item.title)+'</b><small>'+esc(item.description)+'</small></div><strong>+'+fmt(item.reward)+' GOLD</strong></div><div class="progress-track"><i style="width:'+pct+'%"></i></div><div class="progress-bottom">'+action+'</div></div>';
    }).join("");
    $("taskList").innerHTML=render(data.tasks)||'<p class="muted">Заданий пока нет.</p>';
    $("achievementList").innerHTML=render(data.achievements)||'<p class="muted">Достижений пока нет.</p>';
    document.querySelectorAll(".claim-reward").forEach(button=>button.addEventListener("click",async()=>{
      button.disabled=true;
      try{const result=await api("/api/progress/claim",{id:button.dataset.reward});showBalance(result.balance);await loadProgress();await loadProfileFeatures();await loadTransactions();}
      catch(e){button.textContent=e.message;button.disabled=false;}
    }));
  } catch(e) {
    $("taskList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';
    $("achievementList").innerHTML='<p class="muted">'+esc(e.message)+'</p>';
  }
}
async function loadLeaders() {
  try {
    const data=await api("/api/leaderboard");
    $("leaderList").innerHTML=data.players.map((p,i)=>'<div class="history-row"><div><b>'+(i+1)+'. '+esc(p.first_name||p.username||"Игрок")+'</b><small>Уровень '+p.level+'</small></div><strong>'+fmt(p.gold)+' GOLD</strong></div>').join("")||'<p class="muted">Пока нет игроков.</p>';
  } catch(e) { $("leaderList").innerHTML='<p class="muted">'+e.message+'</p>'; }
}
async function loadTransactions() {
  try {
    const data=await api("/api/transactions");
    $("transactionList").innerHTML=data.transactions.map(t=>'<div class="history-row"><div><b>'+t.description+'</b><small>'+new Date(t.created_at).toLocaleString("ru-RU")+'</small></div><strong class="'+(t.amount>=0?"positive":"negative")+'">'+(t.amount>0?"+":"")+fmt(t.amount)+' G</strong></div>').join("")||'<p class="muted">Операций пока нет.</p>';
  } catch(e) { $("transactionList").innerHTML='<p class="muted">'+e.message+'</p>'; }
}
function setBusy(value) { busy=value; $("spin").disabled=value || !initData; $("gamePlay").disabled=value || !initData; $("spin").textContent=value ? "⏳ ВРАЩАЕМ…" : "🎰 КРУТИТЬ"; }
function requestId() { return crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}-${Math.random()}`; }

async function loadHistory() {
  try {
    const [slots, games] = await Promise.all([api("/api/slots/history"), api("/api/games/history")]);
    const rows = [
      ...slots.games.map(g=>({name:"🎰 Слоты",bet:g.bet,net:g.net,label:g.symbols.join(" ")})),
      ...games.games.map(g=>({name:({roulette:"🎡 Рулетка",blackjack:"🃏 Blackjack",dice:"🎲 Dice",coin:"🪙 Coin Flip"})[g.game]||g.game,bet:g.bet,net:g.net,label:g.result.label}))
    ].slice(0,20);
    const box=$("historyList");
    if(!rows.length){box.innerHTML='<p class="muted">История появится после первой игры.</p>';return;}
    box.innerHTML=rows.map(g=>`<div class="history-row"><div><b>${g.label}</b><small>${g.name} · ставка ${fmt(g.bet)} GOLD</small></div><strong class="${g.net>0?'positive':'negative'}">${g.net>0?'+':''}${fmt(g.net)} GOLD</strong></div>`).join("");
  } catch(e) { $("historyList").innerHTML=`<p class="muted">${e.message}</p>`; }
}
async function boot() {
  if (!tg) { $("status").textContent="Открой приложение через Telegram, чтобы войти в аккаунт."; return; }
  tg.ready(); tg.expand(); initData=tg.initData;
  try {
    const data=await api("/api/login"); const p=data.player;
    $("greeting").textContent=`Привет, ${p.first_name}!`;
    $("status").textContent="Профиль подключён · удачи за игровыми столами!";
    showBalance(p.gold); $("level").textContent=p.level; $("playerid").textContent=`ID: ${p.id}`;
    setBusy(false); await Promise.all([loadHistory(),loadProfileFeatures(),loadLeaders(),loadProgress()]);
  } catch(e) { $("status").textContent=e.message; }
}
function selectGame(game) {
  selectedGame=game;
  document.querySelectorAll(".game-tab").forEach(b=>b.classList.toggle("active",b.dataset.game===game));
  $("gameTitle").textContent=({roulette:"🎡 РУЛЕТКА",blackjack:"🃏 BLACKJACK",dice:"🎲 DICE",coin:"🪙 COIN FLIP"})[game];
  $("choice").innerHTML = ({
    roulette:'<option value="red">Красное · x2</option><option value="black">Чёрное · x2</option><option value="green">Зелёное · x14</option><option value="0">Число 0 · x36</option><option value="7">Число 7 · x36</option><option value="17">Число 17 · x36</option><option value="29">Число 29 · x36</option>',
    blackjack:'<option value="stand">Раздать карты · автоигра</option>',
    dice:'<option value="low">1–3 · x2</option><option value="high">4–6 · x2</option>',
    coin:'<option value="heads">Орёл · x2</option><option value="tails">Решка · x2</option>'
  })[game];
  $("gameHint").textContent=({roulette:"Европейская рулетка: выбери цвет или число. Выплата включает ставку.",blackjack:"Авто-блэкджек: игрок и дилер получают карты; добор автоматически до 17.",dice:"Угадай диапазон броска шестигранного кубика.",coin:"Угадай сторону монеты."})[game];
  $("gameResult").textContent="Выбери ставку и нажми «Играть».";
}
$("spin").addEventListener("click", async () => {
  if (busy || !initData) return;
  const bet=Math.floor(Number($("bet").value));
  if (!Number.isSafeInteger(bet)||bet<10||bet>1000000000){$("result").textContent="Ставка должна быть от 10 до 1 000 000 000 GOLD";return;}
  setBusy(true);$("result").textContent="Барабаны вращаются…";$("reels").classList.add("spinning");
  try {
    const data=await api("/api/slots/play",{bet,requestId:requestId()});
    $("reels").innerHTML=data.symbols.map(s=>`<div>${s}</div>`).join("");showBalance(data.balance);
    $("result").textContent=data.multiplier?`🎉 ПОБЕДА! x${data.multiplier} · Выплата +${fmt(data.payout)} GOLD`:`В этот раз без выигрыша · −${fmt(bet)} GOLD`;
    await Promise.all([loadHistory(),loadProgress(),loadProfileFeatures()]);
  } catch(e){$("result").textContent=e.message;}
  finally{$("reels").classList.remove("spinning");setBusy(false);}
});
$("gamePlay").addEventListener("click",async()=>{
  if(busy||!initData)return;
  const bet=Math.floor(Number($("bet").value));
  if(!Number.isSafeInteger(bet)||bet<10||bet>1000000000){$("gameResult").textContent="Ставка должна быть от 10 до 1 000 000 000 GOLD";return;}
  setBusy(true);$("gameResult").textContent="Играем…";
  try{
    const data=await api("/api/games/play",{game:selectedGame,choice:$("choice").value,bet,requestId:requestId()});
    showBalance(data.balance);
    const r=data.result;
    let detail=r.label;
    if(selectedGame==="blackjack")detail=`Твои карты: ${r.player.join(" ")} (${r.player_total}) · Дилер: ${r.dealer.join(" ")} (${r.dealer_total})`;
    $("gameResult").textContent=data.net>0?`🎉 Победа! ${detail} · +${fmt(data.net)} GOLD`:data.net===0?`🤝 Ничья! ${detail} · ставка возвращена`:`Не повезло. ${detail} · −${fmt(bet)} GOLD`;
    await Promise.all([loadHistory(),loadProgress(),loadProfileFeatures()]);
  }catch(e){$("gameResult").textContent=e.message;}
  finally{setBusy(false);}
});
document.querySelectorAll(".game-tab").forEach(b=>b.addEventListener("click",()=>selectGame(b.dataset.game)));
document.querySelectorAll(".bet-adjust").forEach(b=>b.addEventListener("click",()=>{$("bet").value=Math.max(10,Math.min(1000000000,Math.floor(Number($("bet").value)||10)+Number(b.dataset.delta)));}));
document.querySelectorAll("[data-bet]").forEach(b=>b.addEventListener("click",()=>{$("bet").value=b.dataset.bet;}));
$("bet").addEventListener("change",()=>{$("bet").value=Math.max(10,Math.min(1000000000,Math.floor(Number($("bet").value)||10)));});
selectGame("roulette");boot();
let activeScreen = "home";
let screenSwitching = false;
function setScreen(screen) {
  if (!screen || screen === activeScreen || screenSwitching) return;
  screenSwitching = true;
  const current = [...document.querySelectorAll("[data-screen]:not([hidden])")];
  const next = [...document.querySelectorAll("[data-screen]")].filter(el=>el.dataset.screen===screen);
  document.querySelectorAll(".nav-item").forEach(el=>el.classList.toggle("active",el.dataset.tab===screen));
  const finish = () => {
    current.forEach(el=>{el.hidden=true;el.classList.remove("screen-exit");});
    next.forEach(el=>{el.hidden=false;el.classList.remove("screen-enter");void el.offsetWidth;el.classList.add("screen-enter");});
    activeScreen=screen;
    window.scrollTo({top:0,behavior:"smooth"});
    window.setTimeout(()=>{next.forEach(el=>el.classList.remove("screen-enter"));screenSwitching=false;},240);
  };
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { finish(); return; }
  current.forEach(el=>el.classList.add("screen-exit"));
  window.setTimeout(finish,110);
}
document.querySelectorAll(".nav-item").forEach(button=>button.addEventListener("click",()=>setScreen(button.dataset.tab)));
document.querySelectorAll(".season-choice").forEach(button=>button.addEventListener("click",()=>{
  const theme=button.dataset.theme;
  document.body.dataset.season=theme;
  document.querySelectorAll(".season-choice").forEach(el=>el.classList.toggle("selected",el===button));
  try{localStorage.setItem("tokyonix-season",theme);}catch{}
}));
try{
  const savedTheme=localStorage.getItem("tokyonix-season");
  if(savedTheme&&["winter","spring","summer","autumn"].includes(savedTheme)){
    document.body.dataset.season=savedTheme;
    document.querySelectorAll(".season-choice").forEach(el=>el.classList.toggle("selected",el.dataset.theme===savedTheme));
  }
}catch{}
setScreen("home");


$("dailyClaim").addEventListener("click",async()=>{
  $("dailyClaim").disabled=true;
  try {
    const d=await api("/api/daily/claim");
    showBalance(d.balance);
    $("dailyStatus").textContent=d.message+(d.claimed?" · +"+fmt(d.amount)+" GOLD":"");
    await loadProfileFeatures(); await loadTransactions(); await loadProgress();
  } catch(e) { $("dailyStatus").textContent=e.message; }
  finally { $("dailyClaim").disabled=false; }
});
$("loadLeaders").addEventListener("click",loadLeaders);
$("loadTransactions").addEventListener("click",loadTransactions);
$("refreshProgress").addEventListener("click",loadProgress);
