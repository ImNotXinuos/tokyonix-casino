import { Capacitor } from '@capacitor/core';
import { Browser } from '@capacitor/browser';

const API_BASE_URL = Capacitor.isNativePlatform() ? 'https://tokyonix-casino.onrender.com' : '';
const apiUrl = (path: string) => (path.startsWith('http://') || path.startsWith('https://')) ? path : API_BASE_URL + path;

let nativeAccessToken = '';
export function getNativeAccessToken(): string { return nativeAccessToken; }
export function setNativeAccessToken(token: string): void { nativeAccessToken = token; }

let telegramLoginSdkPromise: Promise<void> | null = null;

export function loadTelegramLoginSdk(): Promise<void> {
  if (window.Telegram?.Login?.auth) return Promise.resolve();
  if (!telegramLoginSdkPromise) {
    telegramLoginSdkPromise = new Promise<void>((resolve, reject) => {
      const existing = document.querySelector<HTMLScriptElement>('script[data-telegram-login-sdk]');
      const script = existing || document.createElement('script');
      const onLoad = () => window.Telegram?.Login?.auth
        ? resolve()
        : reject(new Error('Telegram Login SDK загружен некорректно.'));
      const onError = () => reject(new Error('Не удалось загрузить официальный Telegram Login SDK.'));
      script.addEventListener('load', onLoad, { once: true });
      script.addEventListener('error', onError, { once: true });
      if (!existing) {
        script.src = 'https://oauth.telegram.org/js/telegram-login.js';
        script.async = true;
        script.dataset.telegramLoginSdk = 'true';
        document.head.appendChild(script);
      } else if (window.Telegram?.Login?.auth) {
        resolve();
      }
    }).catch(error => {
      telegramLoginSdkPromise = null;
      throw error;
    });
  }
  return telegramLoginSdkPromise;
}

export async function createTelegramWidgetNonce(): Promise<{ client_id: number; nonce: string }> {
  const response = await fetch(apiUrl('/api/auth/telegram/widget/start'), {
    method: 'POST', credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось подготовить вход через Telegram.');
  return payload as { client_id: number; nonce: string };
}

export async function completeTelegramWidgetLogin(idToken: string): Promise<{ ticket: string }> {
  const response = await fetch(apiUrl('/api/auth/telegram/widget/complete'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id_token: idToken }),
    credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось подтвердить вход через Telegram.');
  return payload as { ticket: string };
}

export function openTelegramLoginPopup(
  clientId: number,
  nonce: string,
  callback: (result: TelegramLoginResult) => void
): void {
  const sdk = window.Telegram?.Login;
  if (!sdk?.auth) throw new Error('Официальный Telegram Login SDK ещё не загружен.');
  sdk.auth({ client_id: clientId, scope: ['profile'], nonce }, callback);
}

export async function startWebTelegramLogin(): Promise<void> {
  // Navigate directly to the backend endpoint. It creates the OIDC state and
  // responds with an HTTP 302 to Telegram, avoiding a fetch-then-navigate hop.
  window.location.assign(apiUrl('/api/auth/telegram/start?platform=web&redirect=true'));
}


export interface TelegramPhoneLoginStartResponse { login_id:string; bot_url:string; expires_in:number; }
export async function startTelegramPhoneLogin():Promise<TelegramPhoneLoginStartResponse>{
  const response=await fetch(apiUrl('/api/auth/telegram/phone/start'),{method:'POST',credentials:'same-origin'});
  const payload=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(payload.detail||'Не удалось создать запрос входа через телефон.');
  return payload as TelegramPhoneLoginStartResponse;
}
export async function getTelegramPhoneLoginStatus(loginId:string):Promise<{status:string;ticket?:string}>{
  const response=await fetch(apiUrl('/api/auth/telegram/phone/'+encodeURIComponent(loginId)),{credentials:'same-origin'});
  const payload=await response.json().catch(()=>({}));
  if(!response.ok)throw new Error(payload.detail||'Не удалось проверить подтверждение входа.');
  return payload;
}

export interface TelegramQrStartResponse {
  login_id: string;
  qr_data_url: string;
  expires_at: string;
}
export interface TelegramQrStatusResponse {
  status: 'pending' | 'password_required' | 'authorized' | 'expired' | 'error';
  ticket?: string;
}
export async function createTelegramQrLogin(): Promise<TelegramQrStartResponse> {
  const response = await fetch(apiUrl('/api/auth/telegram/qr/start'), {
    method: 'POST', credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось создать QR-код Telegram.');
  return payload as TelegramQrStartResponse;
}
export async function getTelegramQrLoginStatus(loginId: string): Promise<TelegramQrStatusResponse> {
  const response = await fetch(apiUrl('/api/auth/telegram/qr/' + encodeURIComponent(loginId)), {
    credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось проверить вход Telegram.');
  return payload as TelegramQrStatusResponse;
}
export async function refreshTelegramQrLogin(loginId: string): Promise<{qr_data_url:string;expires_at:string}> {
  const response = await fetch(apiUrl('/api/auth/telegram/qr/' + encodeURIComponent(loginId) + '/refresh'), {
    method: 'POST', credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось обновить QR-код.');
  return payload;
}
export async function submitTelegramQrPassword(loginId: string, password: string): Promise<TelegramQrStatusResponse> {
  const response = await fetch(apiUrl('/api/auth/telegram/qr/' + encodeURIComponent(loginId) + '/password'), {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({password}), credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось подтвердить пароль Telegram.');
  return payload as TelegramQrStatusResponse;
}

export async function startNativeTelegramLogin(): Promise<void> {
  const response = await fetch(apiUrl('/api/auth/telegram/start'), { credentials: 'same-origin' });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !payload.authorization_url) throw new Error(payload.detail || 'Не удалось начать вход через Telegram.');
  await Browser.open({ url: payload.authorization_url });
}

export async function redeemNativeTelegramTicket(ticket: string): Promise<void> {
  const response = await fetch(apiUrl('/api/auth/telegram/exchange'), {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ticket, platform: Capacitor.isNativePlatform() ? 'native' : 'web' }), credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || 'Не удалось завершить вход через Telegram.');
  if (Capacitor.isNativePlatform()) {
    if (!payload.accessToken) throw new Error('Telegram не вернул токен приложения.');
    setNativeAccessToken(payload.accessToken);
  }
}

export interface TelegramWebApp {
  initData?: string;
  ready?: () => void;
  expand?: () => void;
}
export interface TelegramLoginResult {
  id_token?: string;
  error?: string;
  user?: unknown;
}
type TelegramLoginSdk = {
  auth: (
    options: { client_id: number; scope: Array<'profile' | 'phone' | 'write'>; nonce: string; lang?: string },
    callback: (result: TelegramLoginResult) => void
  ) => void;
};
declare global {
  interface Window { Telegram?: { WebApp?: TelegramWebApp; Login?: TelegramLoginSdk } }
}

export function getTelegramInitData(): string {
  const app = window.Telegram?.WebApp;
  app?.ready?.();
  app?.expand?.();
  return app?.initData || nativeAccessToken || (Capacitor.isNativePlatform() ? '' : 'cookie-session');
}

export async function postApi<T>(path: string, initData: string, extra: Record<string, unknown> = {}): Promise<T> {
  const response = await fetch(apiUrl(path), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initData, ...(nativeAccessToken ? { accessToken: nativeAccessToken } : {}), ...extra }),
    credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof payload.detail === 'string' ? payload.detail : 'Ошибка сервера (' + response.status + ')';
    throw new Error(message);
  }
  return payload as T;
}

export interface LoginResponse {
  player: {
    id: number;
    username: string | null;
    first_name: string;
    gold: string;
    xp: number;
    level: number;
    vip: boolean;
  };
  is_admin: boolean;
  account_deleted: boolean;
  banned: boolean;
  ban_reason: string;
  ban_until: string | null;
}

export interface ProfileResponse {
  player: {
    id: number;
    username: string | null;
    first_name: string;
    gold: string;
    xp: number;
    level: number;
    vip: boolean;
    avatar: string | null;
    frame: string | null;
    nickname_color: string | null;
    nickname_font: string | null;
    nickname_effect: string | null;
    decoration_value: string;
    decoration_image_url: string;
    prefix: string;
    prefix_description: string;
    task_titles: string[];
    unlocked_titles: string[];
    created_at: string;
  };
  stats: {
    games: number;
    wins: number;
    losses: number;
    win_rate: number;
    biggest_win: string;
    wagered: string;
    net: string;
  };
}

export interface Transaction {
  kind: string;
  amount: number;
  balance: string;
  description: string;
  created_at: string;
}
