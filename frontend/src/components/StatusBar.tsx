import { Activity, Bot, Command, Monitor, Moon, Sun } from 'lucide-react';
import { memo } from 'react';
import type { Preferences, Theme } from '../preferences';
import type { WorkspaceStore } from '../workspaceStore';

type StatusBarProps = {
  state: ReturnType<WorkspaceStore['snapshot']>;
  prefs: Preferences;
  theme: Theme;
  onToggleTheme: () => void;
  onOpenCommand: () => void;
  onToggleHud: () => void;
};

function statusBarEqual(previous: StatusBarProps, next: StatusBarProps): boolean {
  const a = previous.state;
  const b = next.state;
  return (
    previous.prefs.hud === next.prefs.hud &&
    previous.theme === next.theme &&
    previous.onToggleTheme === next.onToggleTheme &&
    previous.onOpenCommand === next.onOpenCommand &&
    previous.onToggleHud === next.onToggleHud &&
    a.ready === b.ready &&
    a.tasks === b.tasks &&
    a.model === b.model &&
    a.models === b.models &&
    a.agents === b.agents &&
    a.busy === b.busy &&
    a.history === b.history &&
    a.version === b.version &&
    Boolean(a.run?.approval) === Boolean(b.run?.approval)
  );
}

function StatusBarView({
  state,
  prefs,
  theme,
  onToggleTheme,
  onOpenCommand,
  onToggleHud,
}: StatusBarProps) {
  const awaiting = state.tasks.filter(({ status }) => status === 'paused').length;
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

export const StatusBar = memo(StatusBarView, statusBarEqual);
