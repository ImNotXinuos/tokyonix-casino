import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  createTelegramQrLogin,
  getTelegramQrLoginStatus,
  refreshTelegramQrLogin,
  submitTelegramQrPassword,
  loadTelegramLoginSdk,
  createTelegramWidgetNonce,
  completeTelegramWidgetLogin,
  openTelegramLoginPopup,
  redeemNativeTelegramTicket,
  startTelegramPhoneLogin,
  getTelegramPhoneLoginStatus,
} from './api';

type LoginState = 'idle' | 'starting' | 'pending' | 'password_required' | 'expired' | 'error' | 'authorized';

export default function TelegramLoginPanel({ onAuthenticated }: { onAuthenticated: () => void }) {
  const [state, setState] = useState<LoginState>('idle');
  const [loginId, setLoginId] = useState('');
  const [qr, setQr] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [widgetClientId, setWidgetClientId] = useState(0);
  const [widgetNonce, setWidgetNonce] = useState('');
  const [widgetReady, setWidgetReady] = useState(false);
  const [phoneLoginId, setPhoneLoginId] = useState('');
  const [phoneLoginUrl, setPhoneLoginUrl] = useState('');
  const [phoneLoginStatus, setPhoneLoginStatus] = useState('');
  const onAuthenticatedRef = useRef(onAuthenticated);
  onAuthenticatedRef.current = onAuthenticated;

  useEffect(() => {
    let active = true;
    Promise.all([loadTelegramLoginSdk(), createTelegramWidgetNonce()])
      .then(([, auth]) => {
        if (!active) return;
        setWidgetClientId(auth.client_id);
        setWidgetNonce(auth.nonce);
        setWidgetReady(true);
      })
      .catch(error => {
        if (active) setMessage(error instanceof Error ? error.message : 'Не удалось подготовить вход через Telegram.');
      });
    return () => { active = false; };
  }, []);

  const renewWidgetNonce = async () => {
    try {
      const auth = await createTelegramWidgetNonce();
      setWidgetClientId(auth.client_id);
      setWidgetNonce(auth.nonce);
      setWidgetReady(true);
    } catch (error) {
      setWidgetReady(false);
      setMessage(error instanceof Error ? error.message : 'Не удалось обновить вход Telegram.');
    }
  };

  const startQr = async () => {
    setBusy(true);
    setMessage('');
    setState('starting');
    setPassword('');
    try {
      const result = await createTelegramQrLogin();
      setLoginId(result.login_id);
      setQr(result.qr_data_url);
      setState('pending');
    } catch (error) {
      setState('error');
      setMessage(error instanceof Error ? error.message : 'Не удалось создать QR-код.');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!loginId || state !== 'pending') return;
    let active = true;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const result = await getTelegramQrLoginStatus(loginId);
        if (!active) return;
        if (result.status === 'authorized' && result.ticket) {
          setState('authorized');
          await redeemNativeTelegramTicket(result.ticket);
          if (active) onAuthenticatedRef.current();
          return;
        }
        if (result.status === 'password_required') {
          setState('password_required');
          setMessage('На аккаунте включена двухэтапная проверка Telegram.');
          return;
        }
        if (result.status === 'expired') {
          setState('expired');
          setMessage('Срок действия QR-кода истёк.');
          return;
        }
        if (result.status === 'error') {
          setState('error');
          setMessage('Telegram не завершил вход. Создай новый QR-код.');
          return;
        }
      } catch (error) {
        if (active) {
          setState('error');
          setMessage(error instanceof Error ? error.message : 'Не удалось проверить статус входа.');
        }
        return;
      }
      if (active) timer = window.setTimeout(poll, 1200);
    };
    void poll();
    return () => {
      active = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [loginId, state]);

  const refreshQr = async () => {
    if (!loginId) return startQr();
    setBusy(true);
    setMessage('');
    try {
      const result = await refreshTelegramQrLogin(loginId);
      setQr(result.qr_data_url);
      setState('pending');
    } catch {
      await startQr();
    } finally {
      setBusy(false);
    }
  };

  const submitPassword = async (event: FormEvent) => {
    event.preventDefault();
    if (!loginId || !password || busy) return;
    setBusy(true);
    setMessage('');
    try {
      const result = await submitTelegramQrPassword(loginId, password);
      setPassword('');
      if (result.ticket) {
        setState('authorized');
        await redeemNativeTelegramTicket(result.ticket);
        onAuthenticatedRef.current();
      } else {
        setState(result.status);
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Пароль не подошёл. Попробуй ещё раз.');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if(!phoneLoginId)return;
    let active=true;let timer:number|undefined;
    const poll=async()=>{
      try{
        const result=await getTelegramPhoneLoginStatus(phoneLoginId);
        if(!active)return;
        if(result.status==='authorized'&&result.ticket){
          setPhoneLoginStatus('Вход подтверждён. Завершаем авторизацию…');
          await redeemNativeTelegramTicket(result.ticket);
          if(active)onAuthenticatedRef.current();
          return;
        }
        if(result.status==='rejected'){setPhoneLoginStatus('Запрос отклонён в Telegram. Создай новую попытку.');return;}
        if(result.status==='expired'){setPhoneLoginStatus('Срок действия ссылки истёк. Создай новую попытку.');return;}
        timer=window.setTimeout(poll,1400);
      }catch(error){if(active)setPhoneLoginStatus(error instanceof Error?error.message:'Не удалось проверить вход.');}
    };
    void poll();
    return()=>{active=false;if(timer!==undefined)window.clearTimeout(timer);};
  },[phoneLoginId]);

  const startPhoneLogin=async()=>{
    setBusy(true);setMessage('');setPhoneLoginStatus('Создаём защищённый запрос…');setPhoneLoginId('');setPhoneLoginUrl('');
    try{
      const result=await startTelegramPhoneLogin();
      setPhoneLoginId(result.login_id);setPhoneLoginUrl(result.bot_url);
      setPhoneLoginStatus('Ссылка готова. Отправь её себе в «Избранное» Telegram на телефоне и открой там.');
    }catch(error){setPhoneLoginStatus(error instanceof Error?error.message:'Не удалось создать вход через телефон.');}
    finally{setBusy(false);}
  };

  const loginWithoutQr = () => {
    if (!widgetReady || !widgetClientId || !widgetNonce) {
      setMessage('Вход через Telegram ещё загружается. Попробуй через несколько секунд.');
      return;
    }
    setBusy(true);
    setMessage('');
    try {
      // Telegram's official SDK opens its auth popup synchronously from this click.
      openTelegramLoginPopup(widgetClientId, widgetNonce, async result => {
        if (result.error || !result.id_token) {
          setMessage(result.error || 'Вход через Telegram отменён или не завершён.');
          setBusy(false);
          void renewWidgetNonce();
          return;
        }
        try {
          const issued = await completeTelegramWidgetLogin(result.id_token);
          await redeemNativeTelegramTicket(issued.ticket);
          onAuthenticatedRef.current();
        } catch (error) {
          setMessage(error instanceof Error ? error.message : 'Не удалось завершить вход через Telegram.');
        } finally {
          setBusy(false);
          void renewWidgetNonce();
        }
      });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Не удалось открыть окно Telegram Login.');
      setBusy(false);
      void renewWidgetNonce();
    }
  };

  return (
    <div className="telegram-login-panel">
      <div className="telegram-login-options">
        <button className="primary-action" type="button" disabled={busy || state === 'starting'} onClick={() => void startQr()}>
          {state === 'starting' ? 'Создаём QR-код…' : 'Войти по QR-коду'}
        </button>
        <button className="small-action" type="button" disabled={busy || !widgetReady} onClick={loginWithoutQr}>
          {!widgetReady ? 'Подключаем Telegram…' : 'Войти через Telegram Login'}
        </button>
        <button className="small-action" type="button" disabled={busy} onClick={() => void startPhoneLogin()}>
          Войти с подтверждением на телефоне
        </button>
      </div>
      {phoneLoginUrl && <div className="telegram-qr-card">
        <p>1. Скопируй ссылку и отправь её себе в «Избранное» Telegram.</p>
        <input aria-label="Ссылка подтверждения входа" readOnly value={phoneLoginUrl} onFocus={event=>event.currentTarget.select()} />
        <button className="primary-action" type="button" onClick={()=>{void navigator.clipboard?.writeText(phoneLoginUrl).then(()=>setPhoneLoginStatus('Ссылка скопирована. Отправь её себе в Telegram на телефоне.'));}}>Скопировать ссылку</button>
        <p>2. Открой ссылку на телефоне и нажми «Подтвердить вход на ПК» в боте.</p>
      </div>}
      {phoneLoginStatus && <p className="telegram-login-message" role="status">{phoneLoginStatus}</p>}
      {qr && (state === 'pending' || state === 'password_required' || state === 'expired') && (
        <div className="telegram-qr-card">
          <img className="telegram-qr-image" src={qr} alt="QR-код для входа в Telegram" />
          <p>{state === 'pending' ? 'Открой Telegram на телефоне → Настройки → Устройства → Подключить устройство и отсканируй этот код.' : state === 'password_required' ? 'QR-код принят. Подтверди вход паролем Telegram ниже.' : 'QR-код истёк. Обнови его и попробуй снова.'}</p>
          {(state === 'expired') && <button className="primary-action" type="button" disabled={busy} onClick={() => void refreshQr()}>Обновить QR-код</button>}
        </div>
      )}
      {state === 'password_required' && (
        <form className="telegram-2fa-form" onSubmit={submitPassword}>
          <label htmlFor="telegram-2fa-password">Пароль двухэтапной проверки Telegram</label>
          <input id="telegram-2fa-password" type="password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} placeholder="Пароль Telegram" />
          <button className="primary-action" type="submit" disabled={busy || !password}>{busy ? 'Проверяем…' : 'Подтвердить вход'}</button>
        </form>
      )}
      {message && <p className="telegram-login-message" role="status">{message}</p>}
      {state === 'error' && <button className="small-action" type="button" disabled={busy} onClick={() => void startQr()}>Создать новый QR-код</button>}
    </div>
  );
}
