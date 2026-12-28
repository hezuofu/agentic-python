import { Activity, Bot, Clock, Command, Monitor, Moon, Sun } from 'lucide-react';
import type { Preferences, Theme } from '../preferences';
import type { Route } from '../routes';
import type { WorkspaceStore } from '../workspaceStore';

export function StatusBar({
  state,
  prefs,
  theme,
  onToggleTheme,
  onOpenCommand,
  onNavigate,
  onToggleHud,
}: {
  state: ReturnType<WorkspaceStore['snapshot']>;
  prefs: Preferences;
  theme: Theme;
  onToggleTheme: () => void;
  onOpenCommand: () => void;
  onNavigate: (route: Route) => void;
  onToggleHud: () => void;
}) {
  const awaiting = state.tasks.filter(({ status }) => status === 'paused').length;
  const active = state.tasks.filter(({ status }) =>
    ['queued', 'running', 'paused'].includes(status),
  ).length;
  const model = state.model ?? state.models.find((item) => item.default)?.name;
  const dotState = !state.ready
    ? 'locked'
    : awaiting > 0 || state.run?.approval
      ? 'waiting'
      : state.busy
        ? 'busy'
        : 'ready';

  return (
    <footer className="statusbar" aria-label="状态栏">
      <span className="statusbar-item">
        <span className="statusbar-dot" data-state={dotState} aria-hidden="true" />
        {state.ready ? 'Gateway ready' : '未连接'}
      </span>
      {state.ready && (
        <>
          <span className="statusbar-item statusbar-hide-sm">
            <Bot aria-hidden="true" />
            Agents {state.agents.length}
          </span>
          {active > 0 && (
            <button
              type="button"
              className="statusbar-item statusbar-link"
              onClick={() => onNavigate('tasks')}
            >
              <Clock aria-hidden="true" />
              任务 {active}
              {awaiting > 0 ? ` · ${awaiting} 待审批` : ''}
            </button>
          )}
          {state.models.length > 0 && (
            <span className="statusbar-item statusbar-hide-sm">{model}</span>
          )}
        </>
      )}
      <span className="statusbar-right">
        {state.history && <span className="statusbar-item">v{state.version ?? 1}</span>}
        <span className="statusbar-item statusbar-hide-md">agentic 1.0</span>
        <button
          type="button"
          className="statusbar-button"
          aria-label="切换 HUD"
          aria-pressed={prefs.hud}
          title="切换 HUD"
          onClick={onToggleHud}
        >
          <Activity aria-hidden="true" />
        </button>
        <button
          type="button"
          className="statusbar-button"
          aria-label="打开命令面板"
          title="打开命令面板"
          onClick={onOpenCommand}
        >
          <Command aria-hidden="true" /> K
        </button>
        <button
          type="button"
          className="statusbar-button"
          aria-label="切换主题"
          title={
            theme === 'light'
              ? '切换到深色主题'
              : theme === 'dark'
                ? '切换到跟随系统'
                : '切换到浅色主题'
          }
          onClick={onToggleTheme}
        >
          {theme === 'light' ? (
            <Sun aria-hidden="true" />
          ) : theme === 'dark' ? (
            <Moon aria-hidden="true" />
          ) : (
            <Monitor aria-hidden="true" />
          )}
        </button>
      </span>
    </footer>
  );
}
