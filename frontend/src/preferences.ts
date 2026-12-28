import { useCallback, useEffect, useState } from 'react';

export type Theme = 'light' | 'dark' | 'system';
export type ApprovalMode = 'ask' | 'auto';

export interface Settings {
  uiScale: number;
  chatTextSize: number;
  glass: 'none' | 'tint' | 'frost';
  windowLayout: 'standard' | 'minimize-to-tray';
  approvalMode: ApprovalMode;
  defaultModel: string;
  workdir: string;
  showToolCalls: 'compact' | 'expanded';
  notifications: boolean;
  reducedMotion: 'system' | 'on' | 'off';
}

export interface Profile {
  id: string;
  name: string;
  description: string;
  model: string;
  approvalMode: ApprovalMode;
  soul: string;
  isDefault: boolean;
  createdAt: string;
}

export interface CronJob {
  id: string;
  title: string;
  prompt: string;
  schedule: string;
  enabled: boolean;
  deliver: 'none' | 'session' | 'channel';
  model: string;
  lastRunAt?: string;
  lastStatus?: 'succeeded' | 'failed' | 'running';
  createdAt: string;
}

export type ChannelPlatform = 'webchat' | 'telegram' | 'discord' | 'slack' | 'whatsapp';

export interface Channel {
  id: string;
  platform: ChannelPlatform;
  name: string;
  enabled: boolean;
  allowlist: string;
  pairingCode?: string;
  lastMessageAt?: string;
}

export interface Webhook {
  id: string;
  name: string;
  path: string;
  secret: string;
  events: string[];
  enabled: boolean;
  lastStatus?: number;
  lastAt?: string;
}

export interface LogEntry {
  id: string;
  at: string;
  level: 'info' | 'warn' | 'error';
  source: string;
  message: string;
}

export interface Preferences {
  theme: Theme;
  pins: string[];
  settings: Settings;
  profiles: Profile[];
  cronJobs: CronJob[];
  channels: Channel[];
  webhooks: Webhook[];
  logs: LogEntry[];
  activeProfileId: string | null;
  hud: boolean;
}

const storeKey = 'agentic.workspace.v1';
const themeKey = 'agentic.theme';
const pinsKey = 'agentic.pins';
const changeEvent = 'agentic.preferences';

export const defaultSettings: Settings = {
  uiScale: 100,
  chatTextSize: 110,
  glass: 'tint',
  windowLayout: 'standard',
  approvalMode: 'ask',
  defaultModel: '',
  workdir: '',
  showToolCalls: 'compact',
  notifications: true,
  reducedMotion: 'system',
};

const defaultProfile: Profile = {
  id: 'default',
  name: 'Default',
  description: '默认工作配置',
  model: '',
  approvalMode: 'ask',
  soul: '# SOUL.md\n\n你是一个可靠、直接、尊重边界的智能体。',
  isDefault: true,
  createdAt: '2026-01-01T00:00:00.000Z',
};

const defaultChannels: Channel[] = [
  {
    id: 'webchat',
    platform: 'webchat',
    name: '本地工作台',
    enabled: true,
    allowlist: '*',
  },
  {
    id: 'telegram',
    platform: 'telegram',
    name: 'Telegram',
    enabled: false,
    allowlist: '',
  },
  {
    id: 'discord',
    platform: 'discord',
    name: 'Discord',
    enabled: false,
    allowlist: '',
  },
  {
    id: 'slack',
    platform: 'slack',
    name: 'Slack',
    enabled: false,
    allowlist: '',
  },
];

export function initialPreferences(): Preferences {
  return {
    theme: readTheme(),
    pins: readPins(),
    settings: { ...defaultSettings },
    profiles: [{ ...defaultProfile }],
    cronJobs: [],
    channels: defaultChannels.map((channel) => ({ ...channel })),
    webhooks: [],
    logs: [],
    activeProfileId: 'default',
    hud: false,
  };
}

export function readPreferences(): Preferences {
  try {
    const legacyWorkdir = localStorage.getItem('agentic.workdir');
    const settingsDefaults = {
      ...defaultSettings,
      workdir: legacyWorkdir && workdir(legacyWorkdir) ? legacyWorkdir : '',
    };
    const raw = localStorage.getItem(storeKey);
    if (!raw) return { ...initialPreferences(), settings: settingsDefaults };
    const parsed = parsePreferences(JSON.parse(raw));
    const settings = { ...settingsDefaults, ...parsed.settings };
    const profiles =
      Array.isArray(parsed.profiles) && parsed.profiles.length
        ? parsed.profiles
        : [{ ...defaultProfile }];
    return {
      theme: parsed.theme === 'dark' || parsed.theme === 'system' ? parsed.theme : 'light',
      pins: Array.isArray(parsed.pins)
        ? parsed.pins.filter((item): item is string => typeof item === 'string')
        : [],
      settings,
      profiles,
      cronJobs: Array.isArray(parsed.cronJobs) ? parsed.cronJobs : [],
      channels: Array.isArray(parsed.channels)
        ? parsed.channels
        : defaultChannels.map((c) => ({ ...c })),
      webhooks: Array.isArray(parsed.webhooks) ? parsed.webhooks : [],
      logs: Array.isArray(parsed.logs) ? parsed.logs.slice(0, 200) : [],
      activeProfileId:
        typeof parsed.activeProfileId === 'string'
          ? parsed.activeProfileId
          : (profiles[0]?.id ?? null),
      hud: Boolean(parsed.hud),
    };
  } catch {
    return initialPreferences();
  }
}

type Check = (value: unknown) => boolean;
const text: Check = (value) => typeof value === 'string';
const bool: Check = (value) => typeof value === 'boolean';
const number: Check = (value) => typeof value === 'number' && Number.isFinite(value);
const oneOf =
  (...values: string[]): Check =>
  (value) =>
    text(value) && values.includes(value as string);
const optional =
  (check: Check): Check =>
  (value) =>
    value === undefined || check(value);
const arrayOf =
  (check: Check): Check =>
  (value) =>
    Array.isArray(value) && value.every(check);
const range =
  (min: number, max: number): Check =>
  (value) =>
    typeof value === 'number' && value >= min && value <= max;
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value);
const objectOf =
  (fields: Record<string, Check>): Check =>
  (value) =>
    record(value) && Object.entries(fields).every(([key, check]) => check(value[key]));
const approval = oneOf('ask', 'auto');
const model = (value: unknown) => typeof value === 'string' && value.length <= 200;
const workdir = (value: unknown) =>
  typeof value === 'string' &&
  value.length <= 1024 &&
  !Array.from(value).some((char) => char.charCodeAt(0) < 32);
const settingChecks: Record<keyof Settings, Check> = {
  uiScale: range(90, 120),
  chatTextSize: range(90, 130),
  glass: oneOf('none', 'tint', 'frost'),
  windowLayout: oneOf('standard', 'minimize-to-tray'),
  approvalMode: approval,
  defaultModel: model,
  workdir,
  showToolCalls: oneOf('compact', 'expanded'),
  notifications: bool,
  reducedMotion: oneOf('system', 'on', 'off'),
};
const profile = objectOf({
  id: text,
  name: text,
  description: text,
  model,
  approvalMode: approval,
  soul: text,
  isDefault: bool,
  createdAt: text,
});
const checks: Omit<Record<keyof Preferences, Check>, 'settings'> = {
  theme: oneOf('light', 'dark', 'system'),
  pins: arrayOf(text),
  profiles: (value) =>
    Array.isArray(value) &&
    value.length > 0 &&
    value.every(profile) &&
    new Set(value.map((item) => item.id)).size === value.length &&
    value.filter((item) => item.isDefault).length === 1,
  cronJobs: arrayOf(
    objectOf({
      id: text,
      title: text,
      prompt: text,
      schedule: text,
      enabled: bool,
      deliver: oneOf('none', 'session', 'channel'),
      model,
      lastRunAt: optional(text),
      lastStatus: optional(oneOf('succeeded', 'failed', 'running')),
      createdAt: text,
    }),
  ),
  channels: arrayOf(
    objectOf({
      id: text,
      platform: oneOf('webchat', 'telegram', 'discord', 'slack', 'whatsapp'),
      name: text,
      enabled: bool,
      allowlist: text,
      pairingCode: optional(text),
      lastMessageAt: optional(text),
    }),
  ),
  webhooks: arrayOf(
    objectOf({
      id: text,
      name: text,
      path: text,
      secret: text,
      events: arrayOf(text),
      enabled: bool,
      lastStatus: optional(number),
      lastAt: optional(text),
    }),
  ),
  logs: arrayOf(
    objectOf({
      id: text,
      at: text,
      level: oneOf('info', 'warn', 'error'),
      source: text,
      message: text,
    }),
  ),
  activeProfileId: (value) => value === null || text(value),
  hud: bool,
};

function validatedFields(value: unknown, schema: Record<string, Check>, label: string) {
  if (!record(value)) throw new Error(label);
  const result: Record<string, unknown> = {};
  for (const [key, check] of Object.entries(schema)) {
    if (!Object.prototype.hasOwnProperty.call(value, key)) continue;
    if (!check(value[key])) throw new Error(`${label}.${key}`);
    result[key] = value[key];
  }
  return result;
}

type PreferencesPatch = Partial<Omit<Preferences, 'settings'>> & { settings?: Partial<Settings> };

export function parsePreferences(value: unknown): PreferencesPatch {
  const result = validatedFields(value, checks, 'preferences');
  if (record(value) && Object.prototype.hasOwnProperty.call(value, 'settings')) {
    result.settings = validatedFields(value.settings, settingChecks, 'settings');
  }
  return result as PreferencesPatch;
}

export function savePreferences(prefs: Preferences): void {
  try {
    localStorage.setItem(storeKey, JSON.stringify(prefs));
    localStorage.setItem(themeKey, prefs.theme);
    localStorage.setItem(pinsKey, JSON.stringify(prefs.pins));
  } catch {
    // Storage may be unavailable in private browsing; in-memory state still works.
  }
  window.dispatchEvent(new CustomEvent(changeEvent));
}

export function makeId(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

export function appendLog(
  prefs: Preferences,
  source: string,
  message: string,
  level: LogEntry['level'] = 'info',
): LogEntry[] {
  return [
    { id: makeId('log'), at: new Date().toISOString(), level, source, message },
    ...prefs.logs,
  ].slice(0, 200);
}

export function usePreferences() {
  const [prefs, setPrefs] = useState<Preferences>(readPreferences);

  useEffect(() => {
    const sync = () => setPrefs(readPreferences());
    window.addEventListener(changeEvent, sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener(changeEvent, sync);
      window.removeEventListener('storage', sync);
    };
  }, []);

  const update = useCallback((mutate: (current: Preferences) => Preferences) => {
    setPrefs((current) => {
      const next = mutate(current);
      savePreferences(next);
      return next;
    });
  }, []);

  return [prefs, update] as const;
}

export function resolveTheme(theme: Theme): 'light' | 'dark' {
  if (theme !== 'system') return theme;
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = resolveTheme(theme);
  document.documentElement.dataset.themePreference = theme;
  try {
    localStorage.setItem(themeKey, theme);
  } catch {
    // Ignore storage failures.
  }
}

export function readTheme(): Theme {
  try {
    const raw = localStorage.getItem(storeKey);
    if (raw) {
      const parsed = JSON.parse(raw) as { theme?: unknown };
      if (parsed.theme === 'dark' || parsed.theme === 'light' || parsed.theme === 'system')
        return parsed.theme;
    }
    const stored = localStorage.getItem(themeKey);
    return stored === 'dark' || stored === 'system' ? stored : 'light';
  } catch {
    return 'light';
  }
}

export function readPins(): string[] {
  try {
    const raw = localStorage.getItem(storeKey);
    if (raw) {
      const parsed = JSON.parse(raw) as { pins?: unknown };
      if (Array.isArray(parsed.pins)) {
        return parsed.pins.filter((id): id is string => typeof id === 'string');
      }
    }
    const legacy = localStorage.getItem(pinsKey);
    const parsed: unknown = legacy ? JSON.parse(legacy) : [];
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

export function savePins(ids: string[]): void {
  updateLegacy(pinsKey, JSON.stringify(ids));
}

function updateLegacy(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Ignore storage failures.
  }
}
