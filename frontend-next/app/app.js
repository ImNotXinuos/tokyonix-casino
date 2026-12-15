(() => {
  const tg = window.Telegram && window.Telegram.WebApp;
  const initData = tg && tg.initData ? tg.initData : "";
  const $ = (id) => document.getElementById(id);
  const state = { player: null, cases: [], recent: [], filter: "all", selected: null, opening: false, preparedDrop: null, preparePromise: null };
  const rarityColors = { Rare:"#8d9aa8", Uncommon:"#69b6a0", Common:"#8d9aa8", Epic:"#a77cf1", Legendary:"#e2b45e", Arcane:"#ed6682", Nameless:"#e7c55e" };
  const fmt = (n) => Number(n || 0).toLocaleString("ru-RU");
  const safe = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const imagePath = (url) => {
    const value = String(url || "");
    return value.startsWith("/skins/") ? value : "/skins/" + value.replace(/^\/+/, "");
  };
  async function api(path, payload = {}) {
    const response = await fetch(path, { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({ ...payload, initData }) });
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (!response.ok) throw new Error(data.detail || data.message || "Не удалось выполнить запрос");
    return data;
  }
  function toast(message) {
    const node = $("toast"); node.textContent = message; node.classList.add("show");
    clearTimeout(toast.timer); toast.timer = setTimeout(() => node.classList.remove("show"), 2800);
  }
  function setPlayer(player) {
    state.player = player;
    $("balance").textContent = fmt(player.gold);
    $("player-name").textContent = player.first_name || player.username || "Игрок";
    $("avatar").textContent = (player.first_name || player.username || "T").trim().charAt(0).toUpperCase();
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
    if (sort === "price-up") items.sort((a,b) => Number(a.price_gold)-Number(b.price_gold));
    if (sort === "price-down") items.sort((a,b) => Number(b.price_gold)-Number(a.price_gold));
    if (sort === "name") items.sort((a,b) => a.name.localeCompare(b.name));
    $("case-count").textContent = state.cases.length;
    $("case-grid").innerHTML = items.length ? items.map(c => {
      const ready = c.ready && c.enabled;
      return '<article class="case-card '+(ready?'':'disabled')+'" data-case="'+safe(c.id)+'"><div class="case-art"><img loading="lazy" src="'+safe(artUrl(c))+'" alt="'+safe(c.name)+'"></div><div class="case-info"><div class="case-label">'+(ready?'TOKYONIX ORIGINAL':'СКОРО')+'</div><h3 class="case-name">'+safe(c.name)+'</h3><div class="case-meta"><span class="case-price">'+fmt(c.price_gold)+'<small>G</small></span><span class="case-count">'+fmt(c.items_count)+' предметов</span></div></div></article>';
    }).join("") : '<div class="empty-state">По этому запросу кейсов не найдено.</div>';
    $("case-grid").querySelectorAll("[data-case]").forEach(card => card.addEventListener("click", () => {
      const item = state.cases.find(c => c.id === card.dataset.case); if (item && item.ready) openDetails(item);
    }));
    const featured = state.cases.find(c => c.id === "starter") || state.cases.find(c => c.ready);
    if (featured) {
      $("featured-title").textContent = featured.name.toUpperCase();
      $("featured-image").src = artUrl(featured);
      $("featured-price").innerHTML = fmt(featured.price_gold)+' <small>GOLD</small>';
      $("featured-open").onclick = () => openDetails(featured);
    }
  }
  function openDetails(item) {
    state.selected = item;
    $("modal-title").textContent = item.name.toUpperCase();
    $("modal-subtitle").textContent = (item.items_count || 0) + " предметов внутри · серверный шанс выпадения";
    $("modal-price").textContent = fmt(item.price_gold) + " GOLD";
    $("modal-knife").textContent = Number(item.knife_chance || 0).toFixed(2) + "%";
    $("modal-items-count").textContent = item.items_count || item.contents?.length || 0;
    $("modal-pool-label").textContent = (item.contents?.length || 0) + " ITEMS";
    renderIdleRoulette(item);
    $("modal-image").src = artUrl(item);
    $("modal-image").alt = item.name;
    const pool = [...(item.contents || [])].sort((a,b) => (Number(b.rarity_id)||0)-(Number(a.rarity_id)||0));
    $("item-grid").innerHTML = pool.map(s => {
      const color = s.rarity_color || rarityColors[s.rarity] || "#9aa4ae";
      return '<article class="skin-item"><div class="skin-image" style="background:'+safe(s.rarity_background || 'rgba(255,255,255,.025)')+'"><img loading="lazy" src="'+safe(imagePath(s.image_url))+'" alt="'+safe(s.name)+'"></div><div class="skin-rarity" style="color:'+safe(color)+'">'+safe(s.rarity || "ITEM")+'</div><div class="skin-name">'+safe(s.name)+'</div><div class="skin-price">'+fmt(s.price_gold)+' G</div></article>';
    }).join("") || '<div class="empty-state">Предметы пока не загружены.</div>';
    state.preparedDrop = null;
    $("open-case").disabled = !item.ready || state.opening;
    $("open-case").textContent = item.ready ? "Открыть за " + fmt(item.price_gold) + " GOLD ↗" : "Недоступно";
    $("open-case").onclick = openSelectedCase;
    $("case-modal").hidden = false;
    document.body.style.overflow = "hidden";
    if (item.ready) prepareSelectedCase(item);
  }
  async function prepareSelectedCase(item) {
    state.preparedDrop = null;
    const button = $("open-case");
    // Prepare the result silently in the background. The player only sees "Открыть".
    const task = api("/api/cases/prepare", {engine:"next",case_id:item.id});
    state.preparePromise = task;
    try {
      const prepared = await task;
      if (state.selected?.id !== item.id || $("case-modal").hidden) return;
      if (!prepared.reservationId || !prepared.item?.id || !prepared.item?.image_url) throw new Error("Сервер не подготовил предмет для рулетки");
      state.preparedDrop = prepared;
      button.disabled = false;
      button.onclick = openSelectedCase;
      button.textContent = "Открыть за " + fmt(item.price_gold) + " GOLD ↗";
    } catch (error) {
      state.prepareError = error;
      if (state.selected?.id === item.id && !$("case-modal").hidden) {
        button.disabled = false;
        button.onclick = openSelectedCase;
      }
    } finally { if (state.preparePromise === task) state.preparePromise = null; }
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
  async function startRoulette(winningItemPromise) {
    const track = $("roulette-track");
    const wrap = $("roulette-wrap");
    const viewport = track.parentElement;
    const pool = (state.selected.contents || []).filter(item => item.image_url);
    if (!pool.length) throw new Error("В кейсе нет изображений предметов");

    // Start the 4.2s animation synchronously on click. The reserved server
    // winner is inserted into the center slot as soon as preparation resolves.
    const cells = Array.from({length:96}, () => pool[Math.floor(Math.random() * pool.length)]);
    track.getAnimations().forEach(animation => animation.cancel());
    track.style.transition = "none";
    track.style.transform = "translateX(0px)";
    track.innerHTML = cells.map(item => rouletteCard(item)).join("");
    void track.offsetWidth;

    const winnerIndex = 72;
    const winner = track.children[winnerIndex];
    const winnerRect = winner.getBoundingClientRect();
    const viewportRect = viewport.getBoundingClientRect();
    const targetX = viewportRect.left + viewportRect.width / 2
      - (winnerRect.left + winnerRect.width / 2);

    wrap.classList.add("spinning");
    $("roulette-status").textContent = "РУЛЕТКА КРУТИТСЯ...";
    const animation = track.animate(
      [{transform:"translateX(0px)"},{transform:"translateX(" + targetX + "px)"}],
      {duration:4200,easing:"cubic-bezier(.10,.72,.10,1)",iterations:1,fill:"forwards"}
    );

    const winnerReady = Promise.resolve(winningItemPromise).then(winningItem => {
      if (!winningItem || !winningItem.id || !winningItem.image_url) throw new Error("Не получен настоящий предмет для рулетки");
      cells[winnerIndex] = winningItem;
      const currentWinner = track.children[winnerIndex];
      const replacement = document.createElement("div");
      replacement.innerHTML = rouletteCard(winningItem);
      currentWinner.replaceWith(replacement.firstElementChild);
      return winningItem;
    });

    try {
      await Promise.all([animation.finished, winnerReady]);
    } finally {
      const matrix = new DOMMatrixReadOnly(getComputedStyle(track).transform);
      track.style.transform = "translateX(" + matrix.m41 + "px)";
      animation.cancel();
      wrap.classList.remove("spinning");
    }
    $("roulette-status").textContent = "РУЛЕТКА ОСТАНОВИЛАСЬ";
  }
  async function openSelectedCase() {
    if (!state.selected || state.opening) return;
    
    if (!initData) { toast("Открой приложение через Telegram"); return; }
    state.opening = true;
    const button = $("open-case"); button.disabled = true;
    document.body.classList.add("rolling");
    const requestId = crypto.randomUUID();
    try {
      // Never wait for case preparation before starting the roulette.
      // If the silent background reservation is still pending, the animation
      // starts now and the real reserved item is inserted into its center slot
      // as soon as the server responds.
      let preparationPromise;
      if (state.preparedDrop) {
        preparationPromise = Promise.resolve(state.preparedDrop);
      } else {
        if (!state.preparePromise) prepareSelectedCase(state.selected);
        preparationPromise = state.preparePromise || Promise.reject(state.prepareError || new Error("Не удалось подготовить открытие кейса."));
      }
      const winningItemPromise = preparationPromise.then(prepared => {
        if (!prepared?.reservationId || !prepared.item?.id || !prepared.item?.image_url) {
          throw state.prepareError || new Error("Не удалось открыть кейс. Попробуй ещё раз.");
        }
        return prepared.item;
      });
      const spinPromise = startRoulette(winningItemPromise);
      const resultPromise = preparationPromise.then(prepared =>
        api("/api/cases/open", { engine:"next", case_id:state.selected.id, requestId, reservationId:prepared.reservationId })
      );
      const [resultState, spinState] = await Promise.allSettled([resultPromise, spinPromise]);
      if (spinState.status === "rejected") throw spinState.reason;
      if (resultState.status === "rejected") throw resultState.reason;
      const result = resultState.value;
      if (!result.item) throw new Error("Сервер не вернул результат открытия");
      if (Number(result.item.id) !== Number(prepared.item.id)) throw new Error("Несовпадение результата открытия. Обратись к администратору.");
      if (result.balance != null) {
        const rawBalance = String(result.balance);
        const normalizedBalance = rawBalance.charAt(0).toUpperCase() === "G" ? rawBalance.slice(1) : rawBalance;
        if (state.player) state.player.gold = normalizedBalance;
        $("balance").textContent = fmt(normalizedBalance);
      }
      closeDetails();
      showResult(result);
      state.preparedDrop = null;
    } catch (error) {
      $("roulette-wrap").classList.remove("spinning");
      $("roulette-status").textContent = "ОШИБКА ОТКРЫТИЯ";
      toast(error.message);
      state.preparedDrop = null;
      button.disabled = false; button.textContent = "Открыть за " + fmt(state.selected?.price_gold) + " GOLD ↗";
      if (state.selected) prepareSelectedCase(state.selected);
    } finally {
      state.opening = false; document.body.classList.remove("rolling");
      if (!$("case-modal").hidden) { button.disabled = false; button.onclick = openSelectedCase; button.textContent = "Открыть за " + fmt(state.selected.price_gold) + " GOLD ↗"; }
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
    $("result-foot").textContent = result.duplicate ? "ПОВТОРНЫЙ ПРЕДМЕТ · КОМПЕНСАЦИЯ " + fmt(result.compensation) + " GOLD" : "ПРЕДМЕТ ДОБАВЛЕН В ИНВЕНТАРЬ";
    $("result-modal").hidden = false;
  }
  function closeResult() { $("result-modal").hidden = true; document.body.style.overflow = ""; }
  async function boot() {
    if (tg) { tg.ready(); tg.expand(); if (tg.setHeaderColor) tg.setHeaderColor("#090b10"); if (tg.setBackgroundColor) tg.setBackgroundColor("#090b10"); }
    if (!initData) { $("auth-screen").hidden = false; $("case-grid").innerHTML = '<div class="empty-state">Вход доступен только из Telegram Mini App.</div>'; return; }
    try {
      const login = await api("/api/login");
      if (login.account_deleted || login.banned) throw new Error(login.ban_reason || "Доступ к аккаунту ограничен");
      setPlayer(login.player);
      const response = await api("/api/cases", { engine:"next" });
      state.cases = response.cases || []; state.recent = response.recent || [];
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
  boot();
})();