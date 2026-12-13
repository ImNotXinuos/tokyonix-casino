import { useCallback, useEffect, useState } from 'react';
import { gsap } from 'gsap';
import MotionStage from './MotionStage';
import ScrollMotionBlur from './ScrollMotionBlur';
import { getTelegramInitData, postApi, type LoginResponse, type ProfileResponse, type Transaction } from './api';

const screens = ['Главная', 'Игры', 'Профиль', 'Рынок'] as const;
type Screen = typeof screens[number];
type LoadState = 'loading' | 'ready' | 'locked' | 'error';

const formatGold = (value: string | number) => new Intl.NumberFormat('ru-RU').format(Number(value || 0));
const formatDate = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
};

export default function App() {
  const [screen, setScreen] = useState<Screen>('Главная');
  const [blur, setBlur] = useState(true);
  const [particles, setParticles] = useState(true);
  const [fps, setFps] = useState(0);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [error, setError] = useState('');
  const [account, setAccount] = useState<LoginResponse | null>(null);
  const [profile, setProfile] = useState<ProfileResponse | null>(null);
  const [transactions, setTransactions] = useState<Transaction[]>([]);

  const loadAccount = useCallback(async () => {
    setLoadState('loading');
    setError('');
    const initData = getTelegramInitData();
    if (!initData) {
      setLoadState('error');
      setError('Не удалось получить данные Telegram. Открой TOKYONIX NEXT через кнопку бота в Telegram.');
      return;
    }
    try {
      const status = await postApi<{ locked: boolean }>('/api/app-status', initData);
      if (status.locked) {
        setLoadState('locked');
        return;
      }
      const login = await postApi<LoginResponse>('/api/login', initData);
      if (login.account_deleted) throw new Error('Этот аккаунт удалён. Для восстановления обратись к владельцу проекта.');
      if (login.banned) throw new Error(login.ban_reason || 'Доступ к аккаунту ограничен администрацией.');
      setAccount(login);
      const [profileData, historyData] = await Promise.all([
        postApi<ProfileResponse>('/api/profile/stats', initData),
        postApi<{ transactions: Transaction[] }>('/api/transactions', initData)
      ]);
      setProfile(profileData);
      setTransactions(historyData.transactions || []);
      setLoadState('ready');
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Не удалось загрузить аккаунт.';
      if (message.includes('APP_LOCKED')) setLoadState('locked');
      else {
        setError(message);
        setLoadState('error');
      }
    }
  }, []);

  useEffect(() => { void loadAccount(); }, [loadAccount]);
  useEffect(() => {
    let frames = 0, last = performance.now(), raf = 0;
    const tick = (now: number) => {
      frames++;
      if (now - last >= 1000) { setFps(Math.round(frames * 1000 / (now - last))); frames = 0; last = now; }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);
  useEffect(() => {
    gsap.fromTo('.screen-content', { opacity: 0, y: 12 }, { opacity: 1, y: 0, duration: .42, ease: 'power3.out' });
  }, [screen, loadState]);

  const player = profile?.player || account?.player;
  const stats = profile?.stats;
  const recent = transactions.slice(0, 6);

  return <main className="app-shell">
    <ScrollMotionBlur enabled={blur} />
    <MotionStage enabled={blur && particles} />
    <header className="topbar">
      <div className="brand"><span className="brand-mark">T</span><div><b>TOKYONIX</b><small>PROJECT · NEXT ENGINE</small></div></div>
      <div className="fps"><i />{fps} FPS</div>
    </header>

    <section className={blur ? 'screen-content scroll-blur-enabled' : 'screen-content'}>
      <div className="eyebrow">TOKYONIX PROJECT · TELEGRAM MINI APP</div>
      {loadState === 'loading' && <div className="state-card"><span className="loader-orb">✦</span><b>Подключаем аккаунт</b><p>Проверяем доступ и загружаем данные с сервера…</p></div>}
      {loadState === 'locked' && <div className="state-card locked-state"><span className="loader-orb">✦</span><b>Приложение временно закрыто</b><p>Владелец TOKYONIX PROJECT включил режим блокировки. Попробуй зайти позже.</p></div>}
      {loadState === 'error' && <div className="state-card"><b>Не удалось открыть аккаунт</b><p>{error}</p><button className="primary-action" onClick={() => void loadAccount()}>Повторить подключение</button></div>}

      {loadState === 'ready' && <>
        <h1>{screen === 'Главная' ? <>Новая скорость.<br /><span>Твой TOKYONIX.</span></> : <>{screen}.<br /><span>Твой TOKYONIX.</span></>}</h1>
        {screen === 'Главная' && <>
          <p className="lead">Добро пожаловать в TOKYONIX PROJECT. Данные аккаунта загружаются напрямую с действующего сервера.</p>
          <div className="balance-card"><div><small>ТВОЙ БАЛАНС</small><strong>{formatGold(player?.gold || 0)} <em>GOLD</em></strong><span className="account-subline">Уровень {player?.level ?? 1} · {player?.vip ? 'VIP-статус' : 'Обычный аккаунт'}</span></div><div className="balance-orb">✦</div><span className="card-caption">LIVE ACCOUNT DATA</span></div>
          <div className="section-title"><span>Твой аккаунт</span><small>SERVER CONNECTED</small></div>
          <div className="quick-grid">
            <button className="quick-card" onClick={() => setScreen('Профиль')}><span>◈</span><b>Профиль</b><small>Статистика и операции</small></button>
            <button className="quick-card" onClick={() => setScreen('Игры')}><span>♧</span><b>Игры</b><small>Игровой раздел</small></button>
            <button className="quick-card" onClick={() => setScreen('Рынок')}><span>◇</span><b>Рынок</b><small>Предметы и коллекция</small></button>
          </div>
          <div className="section-title"><span>Движок интерфейса</span><small>VISUAL SETTINGS</small></div>
          <div className="lab-grid">
            <button className={blur ? 'lab-card selected' : 'lab-card'} onClick={() => setBlur(v => !v)}><span className="lab-icon">◈</span><b>Motion Blur</b><small>{blur ? 'Включено' : 'Выключено'}</small></button>
            <button className={particles ? 'lab-card selected' : 'lab-card'} onClick={() => setParticles(v => !v)}><span className="lab-icon">✧</span><b>GPU-сцена</b><small>{particles ? 'Анимация включена' : 'Анимация выключена'}</small></button>
          </div>
        </>}

        {screen === 'Профиль' && player && <>
          <p className="lead">Профиль загружен из действующей базы TOKYONIX. Изменения баланса и прогресса остаются в старой экономике.</p>
          <div className="profile-card">
            <div className="profile-avatar">{player.avatar ? <img src={player.avatar} alt="" /> : '✦'}</div>
            <div className="profile-identity"><b>{player.first_name || player.username || 'Игрок'}</b><small>ID игрока: {player.id}</small><span>{player.prefix || (player.vip ? 'VIP' : 'Игрок')}</span></div>
            <div className="profile-level">LVL <b>{player.level}</b></div>
            <div className="profile-balance"><small>БАЛАНС</small><strong>{formatGold(player.gold)} <em>GOLD</em></strong></div>
            <div className="profile-meta"><span>Опыт: {formatGold(player.xp)}</span><span>{player.vip ? 'VIP активен' : 'VIP не активен'}</span></div>
            {player.prefix_description && <p className="profile-description">{player.prefix_description}</p>}
            {player.task_titles?.length > 0 && <div className="title-chips">{player.task_titles.map(title => <span key={title}>{title}</span>)}</div>}
          </div>
          <div className="section-title"><span>Игровая статистика</span><small>ALL TIME</small></div>
          <div className="stats-grid">
            <div><small>Игр сыграно</small><b>{formatGold(stats?.games || 0)}</b></div>
            <div><small>Победы</small><b>{formatGold(stats?.wins || 0)}</b></div>
            <div><small>Поражения</small><b>{formatGold(stats?.losses || 0)}</b></div>
            <div><small>Процент побед</small><b>{stats?.win_rate ?? 0}%</b></div>
            <div><small>Всего поставлено</small><b>{formatGold(stats?.wagered || 0)} G</b></div>
            <div><small>Крупнейший выигрыш</small><b>{formatGold(stats?.biggest_win || 0)} G</b></div>
          </div>
          <div className="section-title"><span>История операций</span><small>ПОСЛЕДНИЕ 6</small></div>
          {recent.length ? <div className="transaction-list">{recent.map((item, index) => <article className="transaction-row" key={item.created_at + index}><div><b>{item.description || item.kind}</b><small>{formatDate(item.created_at)}</small></div><strong className={Number(item.amount) >= 0 ? 'positive' : 'negative'}>{Number(item.amount) > 0 ? '+' : ''}{formatGold(item.amount)} G</strong></article>)}</div> : <div className="empty-card">Операций пока нет.</div>}
        </>}

        {screen === 'Игры' && <div className="state-card"><b>Игровой раздел переносится</b><p>Следующий этап — подключение игр к существующим игровым API и серверному расчёту ставок. Никаких тестовых списаний здесь не будет.</p></div>}
        {screen === 'Рынок' && <div className="state-card"><b>Рынок переносится</b><p>Подключим реальные предметы, инвентарь, цены и покупки из действующей базы. Пока покупки в NEXT отключены.</p></div>}

        <div className="section-title"><span>Разделы TOKYONIX</span><small>НАВИГАЦИЯ</small></div>
        <nav className="bottom-nav">{screens.map(item => <button key={item} className={screen === item ? 'active' : ''} onClick={() => setScreen(item)}>{item}</button>)}</nav>
        <div className="notice"><b>Перенос выполняется поэтапно.</b> Старый клиент остаётся доступен через /start. Новый интерфейс использует реальные данные аккаунта, а не демонстрационный баланс.</div>
      </>}
    </section>
    <footer>REACT · PIXIJS · GSAP · LIVE BACKEND</footer>
  </main>;
}
