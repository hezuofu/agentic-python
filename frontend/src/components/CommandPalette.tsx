import {
  Command,
  Download,
  FileJson,
  Keyboard,
  MessageSquare,
  Monitor,
  Moon,
  PanelRight,
  Pin,
  Plus,
  Search,
  Sun,
  type LucideIcon,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Theme } from '../preferences';
import type { Route } from '../routes';
import type { WorkspaceStore } from '../workspaceStore';
import { navigation } from './Sidebar';

interface CommandItem {
  id: string;
  group: string;
  label: string;
  sub?: string;
  shortcut?: string;
  icon: LucideIcon;
  run: () => void;
}

export function CommandPalette({
  open,
  state,
  theme,
  pinned,
  showDetails,
  onClose,
  onNewChat,
  onNavigate,
  onOpenSession,
  onToggleTheme,
  onToggleDetails,
  onExport,
  onFind,
  onShortcuts,
}: {
  open: boolean;
  state: ReturnType<WorkspaceStore['snapshot']>;
  theme: Theme;
  pinned: string[];
  showDetails: boolean;
  onClose: () => void;
  onNewChat: () => void;
  onNavigate: (route: Route) => void;
  onOpenSession: (id: string) => void;
  onToggleTheme: () => void;
  onToggleDetails: () => void;
  onExport: (format: 'md' | 'json') => void;
  onFind: () => void;
  onShortcuts: () => void;
}) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActive(0);
      input.current?.focus();
    }
  }, [open]);

  const items = useMemo<CommandItem[]>(() => {
    const actions: CommandItem[] = [
      {
        id: 'new-chat',
        group: '操作',
        label: '新建对话',
        shortcut: 'Ctrl ⇧ N',
        icon: Plus,
        run: onNewChat,
      },
      {
        id: 'toggle-theme',
        group: '操作',
        label:
          theme === 'light'
            ? '切换到深色主题'
            : theme === 'dark'
              ? '切换到跟随系统'
              : '切换到浅色主题',
        icon: theme === 'light' ? Moon : theme === 'dark' ? Monitor : Sun,
        run: onToggleTheme,
      },
      {
        id: 'shortcuts',
        group: '操作',
        label: '键盘快捷键',
        shortcut: '?',
        icon: Keyboard,
        run: () => {
          onShortcuts();
          onClose();
        },
      },
    ];
    if (state.ready && state.history) {
      actions.push({
        id: 'toggle-details',
        group: '操作',
        label: showDetails ? '关闭运行详情' : '打开运行详情',
        shortcut: 'Ctrl J',
        icon: PanelRight,
        run: onToggleDetails,
      });
      actions.push(
        {
          id: 'session-find',
          group: '操作',
          label: '在对话中查找',
          shortcut: 'Ctrl F',
          icon: Search,
          run: onFind,
        },
        {
          id: 'export-markdown',
          group: '操作',
          label: '导出当前对话（Markdown）',
          icon: Download,
          run: () => {
            onExport('md');
            onClose();
          },
        },
        {
          id: 'export-json',
          group: '操作',
          label: '导出当前对话（JSON）',
          icon: FileJson,
          run: () => {
            onExport('json');
            onClose();
          },
        },
      );
    }

    const nav: CommandItem[] = state.ready
      ? navigation.map(({ id, label, icon }) => ({
          id: `nav-${id}`,
          group: '导航',
          label,
          icon,
          run: () => onNavigate(id),
        }))
      : [];

    const sessions: CommandItem[] = state.ready
      ? state.sessions.slice(0, 12).map(({ id, title }) => ({
          id: `session-${id}`,
          group: '会话',
          label: title,
          sub: pinned.includes(id) ? '已置顶' : undefined,
          icon: pinned.includes(id) ? Pin : MessageSquare,
          run: () => onOpenSession(id),
        }))
      : [];

    return [...actions, ...nav, ...sessions];
  }, [
    state.ready,
    state.history,
    state.sessions,
    theme,
    pinned,
    showDetails,
    onNewChat,
    onNavigate,
    onOpenSession,
    onToggleTheme,
    onToggleDetails,
    onExport,
    onFind,
    onShortcuts,
    onClose,
  ]);

  const needle = query.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      needle
        ? items.filter((item) =>
            [item.label, item.sub, item.shortcut].some((text) =>
              text?.toLowerCase().includes(needle),
            ),
          )
        : items,
    [items, needle],
  );
  const current = Math.min(active, Math.max(0, filtered.length - 1));

  if (!open) return null;

  const execute = (item: CommandItem | undefined) => {
    if (!item) return;
    onClose();
    item.run();
  };

  const groups: { name: string; items: CommandItem[] }[] = [];
  for (const item of filtered) {
    let group = groups.find((entry) => entry.name === item.group);
    if (!group) {
      group = { name: item.group, items: [] };
      groups.push(group);
    }
    group.items.push(item);
  }

  return (
    <div
      className="command-overlay"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="command-panel"
        role="dialog"
        aria-label="命令面板"
        aria-modal="true"
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            onClose();
          } else if (event.key === 'ArrowDown') {
            event.preventDefault();
            setActive((index) => (filtered.length ? (index + 1) % filtered.length : 0));
          } else if (event.key === 'ArrowUp') {
            event.preventDefault();
            setActive((index) =>
              filtered.length ? (index - 1 + filtered.length) % filtered.length : 0,
            );
          } else if (event.key === 'Enter') {
            event.preventDefault();
            execute(filtered[current]);
          }
        }}
      >
        <div className="command-search">
          <Command aria-hidden="true" />
          <input
            ref={input}
            type="text"
            aria-label="搜索命令"
            placeholder="输入命令、页面或会话…"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
          />
        </div>
        <ul className="command-list" role="listbox" aria-label="命令列表">
          {!filtered.length && <li className="command-empty">没有匹配的命令</li>}
          {groups.map((group) => (
            <li key={group.name}>
              <div className="command-group">{group.name}</div>
              <ul className="command-items">
                {group.items.map((item) => {
                  const index = filtered.indexOf(item);
                  const Icon = item.icon;
                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        className="command-item"
                        role="option"
                        aria-selected={index === current}
                        data-active={index === current ? 'true' : undefined}
                        onClick={() => execute(item)}
                      >
                        <Icon aria-hidden="true" />
                        <span className="command-title">{item.label}</span>
                        {item.sub && <span className="command-sub">{item.sub}</span>}
                        {item.shortcut && <kbd className="command-shortcut">{item.shortcut}</kbd>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </li>
          ))}
        </ul>
        <div className="command-foot">
          <span>↑↓ 选择</span>
          <span>↵ 执行</span>
          <span>Esc 关闭</span>
        </div>
      </div>
    </div>
  );
}
