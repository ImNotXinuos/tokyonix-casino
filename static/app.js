const tg = window.Telegram?.WebApp;
const $ = (id) => document.getElementById(id);

async function boot() {
  if (!tg) {
    $("status").textContent = "Открой приложение через Telegram, чтобы войти в аккаунт.";
    $("notice").textContent = "Предпросмотр интерфейса. Для входа нужен запуск через кнопку Telegram-бота.";
    return;
  }
  tg.ready();
  tg.expand();
  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({initData: tg.initData})
    });
    if (!response.ok) throw new Error("Не удалось подтвердить Telegram-профиль");
    const data = await response.json();
    const p = data.player;
    $("greeting").textContent = `Привет, ${p.first_name}!`;
    $("status").textContent = "Telegram-профиль успешно подключён";
    $("gold").textContent = Number(p.gold).toLocaleString("ru-RU");
    $("level").textContent = p.level;
    $("playerid").textContent = `ID: ${p.id}`;
    $("avatar").textContent = (p.first_name || "?").slice(0,1).toUpperCase();
  } catch (e) {
    $("status").textContent = e.message;
  }
}
boot();
