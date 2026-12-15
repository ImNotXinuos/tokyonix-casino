import { Capacitor } from '@capacitor/core';
import { Browser } from '@capacitor/browser';

const API_BASE_URL = Capacitor.isNativePlatform() ? 'https://tokyonix-casino.onrender.com' : '';
const apiUrl = (path: string) => (path.startsWith('http://') || path.startsWith('https://')) ? path : API_BASE_URL + path;

let nativeAccessToken = '';
try { nativeAccessToken = Capacitor.isNativePlatform() ? '' : (sessionStorage.getItem('tokyonix-web-session') || ''); } catch { /* storage may be unavailable */ }
export function getNativeAccessToken(): string { return nativeAccessToken; }
export function setNativeAccessToken(token: string): void { nativeAccessToken = token; }

export async function startWebTelegramLogin(): Promise<void> {
  const response = await fetch(apiUrl('/api/auth/telegram/start?platform=web'), { credentials: 'same-origin' });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !payload.authorization_url) throw new Error(payload.detail || 'Не удалось начать вход через Telegram.');
  window.location.assign(payload.authorization_url);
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
    body: JSON.stringify({ ticket }), credentials: 'same-origin'
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !payload.accessToken) throw new Error(payload.detail || 'Не удалось завершить вход через Telegram.');
  setNativeAccessToken(payload.accessToken);
  if (!Capacitor.isNativePlatform()) { try { sessionStorage.setItem('tokyonix-web-session', payload.accessToken); } catch { /* session remains in memory */ } }
}

export interface TelegramWebApp {
  initData?: string;
  ready?: () => void;
  expand?: () => void;
}
declare global {
  interface Window { Telegram?: { WebApp?: TelegramWebApp } }
}

export function getTelegramInitData(): string {
  const app = window.Telegram?.WebApp;
  app?.ready?.();
  app?.expand?.();
  return app?.initData || nativeAccessToken;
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
