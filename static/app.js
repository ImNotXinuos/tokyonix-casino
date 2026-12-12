const tg = window.Telegram?.WebApp;
const $ = (id) => document.getElementById(id);
let initData = "";
let busy = false;
const fmt = n => {
  try { return BigInt(String(n)).toLocaleString("ru-RU"); }
  catch { return "0"; }
};

async function api(path, payload = {}) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({initData, ...payload})});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || "Ошибка запроса");
  return data;
}
function showBalance(n) { $("gold").textContent = fmt(n); }
function setBusy(value) { busy=value; $("spin").disabled=value || !initData; $("spin").textContent=value ? "⏳ ВРАЩАЕМ…" : "🎰 КРУТИТЬ"; }

async function loadHistory() {
  try {
    const data = await api("/api/slots/history");
    const box = $("historyList");
    if (!data.games.length) { box.innerHTML='<p class="muted">История появится после первой игры.</p>'; return; }
    box.innerHTML = data.games.map(g => `<div class="history-row"><div><b>${g.symbols.join(" ")}</b><small>Ставка ${fmt(g.bet)} GOLD · ${g.multiplier ? `x${g.multiplier}` : "Без комбинации"}</small></div><strong class="${g.net>0?'positive':'negative'}">${g.net>0?'+':''}${fmt(g.net)} GOLD</strong></div>`).join("");
  } catch(e) { $("historyList").innerHTML=`<p class="muted">${e.message}</p>`; }
}

async function boot() {
  if (!tg) { $("status").textContent="Открой приложение через Telegram, чтобы войти в аккаунт."; return; }
  tg.ready(); tg.expand(); initData=tg.initData;
  try {
    const data=await api("/api/login"); const p=data.player;
    $("greeting").textContent=`Привет, ${p.first_name}!`;
    $("status").textContent="Профиль подключён · удачи за барабанами!";
    showBalance(p.gold); $("level").textContent=p.level; $("playerid").textContent=`ID: ${p.id}`;
    $("avatar").textContent=(p.first_name||"?").slice(0,1).toUpperCase();
    setBusy(false); await loadHistory();
  } catch(e) { $("status").textContent=e.message; }
}

$("spin").addEventListener("click", async () => {
  if (busy || !initData) return;
  const bet=Math.floor(Number($("bet").value));
  if (!Number.isSafeInteger(bet) || bet<10 || bet>1000000000) { $("result").textContent="Ставка должна быть от 10 до 1 000 000 000 GOLD"; return; }
  setBusy(true); $("result").textContent="Барабаны вращаются…";
  const reels=$("reels"); reels.classList.add("spinning");
  const requestId=(crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}-${Math.random()}`);
  try {
    const data=await api("/api/slots/play", {bet, requestId});
    reels.innerHTML=data.symbols.map(s=>`<div>${s}</div>`).join("");
    showBalance(data.balance);
    if (data.multiplier) $("result").innerHTML=`🎉 ПОБЕДА! <b>x${data.multiplier}</b> · Выплата <b>+${fmt(data.payout)} GOLD</b>`;
    else $("result").textContent=`В этот раз без выигрыша · −${fmt(bet)} GOLD`;
    await loadHistory();
  } catch(e) { $("result").textContent=e.message; }
  finally { reels.classList.remove("spinning"); setBusy(false); }
});

document.querySelectorAll(".bet-adjust").forEach(b=>b.addEventListener("click",()=>{const v=Math.max(10,Math.min(1000000000,Math.floor(Number($("bet").value)||10)+Number(b.dataset.delta)));$("bet").value=v;}));
document.querySelectorAll("[data-bet]").forEach(b=>b.addEventListener("click",()=>{$("bet").value=b.dataset.bet;}));
$("bet").addEventListener("change",()=>{$("bet").value=Math.max(10,Math.min(1000000000,Math.floor(Number($("bet").value)||10)));});
boot();
