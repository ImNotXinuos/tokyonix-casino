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
  return app?.initData || '';
}

export async function postApi<T>(path: string, initData: string, extra: Record<string, unknown> = {}): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initData, ...extra }),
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
