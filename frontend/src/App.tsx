import {
  Check,
  ChevronDown,
  Download,
  FileJson,
  FolderOpen,
  Lock,
  MessageSquare,
  PanelRight,
  Pencil,
  Plus,
} from 'lucide-react';
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import { localSessionToken } from './api';
import { ConfirmDialog, type ConfirmRequest } from './components/ConfirmDialog';
import { Conversation } from './components/Conversation';
import { Inspector } from './components/Inspector';
import { Sidebar } from './components/Sidebar';
import { StatusBar } from './components/StatusBar';
import { Toasts, type ToastItem } from './components/Toast';
import type { Json } from './contracts';
import { applyTheme, makeId, usePreferences } from './preferences';
import { currentRoute, isOverlayRoute, pageTitles, type Route } from './routes';
import { downloadText, safeFilename, sessionJson, sessionMarkdown } from './transcript';
import { WorkspaceStore, type PendingAttachment } from './workspaceStore';

// Secondary screens are split into their own chunks so the first paint only
// ships the chat shell.
const AgentsPage = lazy(() =>
  import('./components/Capabilities').then((module) => ({ default: module.AgentsPage })),
);
const MemoryPage = lazy(() =>
  import('./components/Capabilities').then((module) => ({ default: module.MemoryPage })),
);
const CommandPalette = lazy(() =>
  import('./components/CommandPalette').then((module) => ({ default: module.CommandPalette })),
);
const ExtensionsPage = lazy(() =>
  import('./components/Extensions').then((module) => ({ default: module.ExtensionsPage })),
);
const ShortcutsSheet = lazy(() =>
  import('./components/ShortcutsSheet').then((module) => ({ default: module.ShortcutsSheet })),
);
const KnowledgePage = lazy(() =>
  import('./components/pages/KnowledgePage').then((module) => ({
    default: module.KnowledgePage,
  })),
);
const SchedulePage = lazy(() =>
  import('./components/pages/SchedulePage').then((module) => ({ default: module.SchedulePage })),
);
const SettingsPage = lazy(() =>
  import('./components/pages/SettingsPage').then((module) => ({ default: module.SettingsPage })),
);

function categoryPayloads(
  prefs: ReturnType<typeof usePreferences>[0],
): Record<string, Record<string, Json>> {
  return {
    general: {
      approvalMode: prefs.settings.approvalMode,
      defaultModel: prefs.settings.defaultModel,
      workdir: prefs.settings.workdir,
      showToolCalls: prefs.settings.showToolCalls,
      notifications: prefs.settings.notifications,
      windowLayout: prefs.settings.windowLayout,
    },
    appearance: {
      theme: prefs.theme,
      uiScale: prefs.settings.uiScale,
      chatTextSize: prefs.settings.chatTextSize,
      glass: prefs.settings.glass,
      reducedMotion: prefs.settings.reducedMotion,
      hud: prefs.hud,
    },
    profiles: {
      profiles: prefs.profiles as unknown as Json,
      activeProfileId: prefs.activeProfileId,
    },
    shortcuts: { pins: prefs.pins as unknown as Json },
  };
}

const sidebarBreakpoint = window.matchMedia('(max-width: 1024px)');
const narrowSidebar = () => sidebarBreakpoint.matches;
function subscribeSidebar(listener: () => void) {
  sidebarBreakpoint.addEventListener('change', listener);
  return () => sidebarBreakpoint.removeEventListener('change', listener);
}

export function App() {
  const [store] = useState(() => new WorkspaceStore());
  const state = useSyncExternalStore(store.subscribe, store.snapshot);
  const [prefs, updatePrefs] = usePreferences();
  const [token, setToken] = useState('');
  const [route, setRoute] = useState<Route>(currentRoute);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [desktopCollapsed, setDesktopCollapsed] = useState(false);
  const [titleMenuOpen, setTitleMenuOpen] = useState(false);
  const titleMenuRef = useRef<HTMLDivElement>(null);
  const titleTrigger = useRef<HTMLButtonElement>(null);
  const narrow = useSyncExternalStore(subscribeSidebar, narrowSidebar);
  const collapsed = narrow ? !sidebarOpen : desktopCollapsed;
  const drawerOpen = narrow && sidebarOpen && state.ready;
  const [detailsOpen, setDetailsOpen] = useState(() => !narrowSidebar());
  const [focusArtifact, setFocusArtifact] = useState<{ id: string; seq: number }>();
  const detailsButton = useRef<HTMLButtonElement>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [findOpen, setFindOpen] = useState(false);
  const [findSeed, setFindSeed] = useState<{
    text: string;
    seq: number;
    message?: number;
  }>();
  const openFind = useCallback(() => setFindOpen(true), []);
  const closeFind = useCallback(() => setFindOpen(false), []);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [confirmRequest, setConfirmRequest] = useState<ConfirmRequest | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [chatKey, setChatKey] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const autoConnect = useRef(false);
  const baseRoute = useRef<Route>('sessions');
  const pending = useRef<{ text: string; mode: 'execute' | 'plan_only' }>(undefined);
  const emptyHome = !state.history && !state.run && !state.draft && !state.task;
  const showDetails = detailsOpen && state.ready && route === 'sessions' && !emptyHome;
  const { defaultModel, approvalMode, workdir } = prefs.settings;
  const profileModel = prefs.profiles.find((profile) => profile.isDefault)?.model;

  const notify = useCallback(
    (message: string, tone: ToastItem['tone'] = 'info') => {
      if (!prefs.settings.notifications && tone === 'info') return;
      setToasts((current) => [...current.slice(-3), { id: makeId('toast'), message, tone }]);
    },
    [prefs.settings.notifications],
  );

  useEffect(() => {
    applyTheme(prefs.theme);
    if (prefs.theme !== 'system') return;
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const sync = () => applyTheme('system');
    media.addEventListener('change', sync);
    return () => media.removeEventListener('change', sync);
  }, [prefs.theme]);

  useEffect(() => {
    document.documentElement.style.setProperty('--ui-scale', String(prefs.settings.uiScale / 100));
    document.documentElement.style.setProperty(
      '--chat-text-scale',
      String(prefs.settings.chatTextSize / 100),
    );
  }, [prefs.settings.uiScale, prefs.settings.chatTextSize]);

  useEffect(() => {
    document.documentElement.dataset.glass = prefs.settings.glass;
    document.documentElement.dataset.windowLayout = prefs.settings.windowLayout;
    document.documentElement.dataset.motion = prefs.settings.reducedMotion;
  }, [prefs.settings.glass, prefs.settings.windowLayout, prefs.settings.reducedMotion]);

  useEffect(() => {
    store.configureChatDefaults({ models: [defaultModel, profileModel], approvalMode, workdir });
  }, [store, defaultModel, profileModel, approvalMode, workdir]);

  const configLoaded = useRef(false);
  const configHydrated = useRef(false);
  const skipConfigSync = useRef(false);
  useEffect(() => {
    if (!state.ready || configLoaded.current) return;
    configLoaded.current = true;
    void (async () => {
      try {
        const api = store.client;
        const [general, appearance, profiles, shortcuts] = await Promise.all([
          api.config('general'),
          api.config('appearance'),
          api.config('profiles'),
          api.config('shortcuts'),
        ]);
        configHydrated.current = true;
        if (!Object.keys({ ...general, ...appearance, ...profiles, ...shortcuts }).length) {
          await Promise.all(
            Object.entries(categoryPayloads(prefs)).map(([category, values]) =>
              api.putConfig(category, values),
            ),
          );
          return;
        }
        skipConfigSync.current = true;
        updatePrefs((current) => ({
          ...current,
          theme:
            appearance.theme === 'dark' || appearance.theme === 'system'
              ? appearance.theme
              : 'light',
          hud: typeof appearance.hud === 'boolean' ? appearance.hud : current.hud,
          pins: Array.isArray(shortcuts.pins) ? (shortcuts.pins as string[]) : current.pins,
          profiles:
            Array.isArray(profiles.profiles) && profiles.profiles.length
              ? (profiles.profiles as unknown as typeof current.profiles)
              : current.profiles,
          activeProfileId:
            typeof profiles.activeProfileId === 'string'
              ? profiles.activeProfileId
              : current.activeProfileId,
          settings: {
            ...current.settings,
            ...(general as Partial<typeof current.settings>),
            ...(appearance as Partial<typeof current.settings>),
          },
        }));
      } catch {
        configHydrated.current = true;
      }
    })();
  }, [state.ready, store, prefs, updatePrefs]);

  useEffect(() => {
    if (!state.ready || !configHydrated.current) return;
    if (skipConfigSync.current) {
      skipConfigSync.current = false;
      return;
    }
    const api = store.client;
    for (const [category, values] of Object.entries(categoryPayloads(prefs))) {
      void api.putConfig(category, values).catch(() => {});
    }
  }, [prefs, state.ready, store]);

  useEffect(() => {
    if (autoConnect.current) return;
    autoConnect.current = true;
    void (async () => {
      if (store.snapshot().ready || sessionStorage.getItem('agentic.locked') === '1') return;
      const saved = localStorage.getItem('agentic.token')?.trim();
      const first = saved || (await localSessionToken());
      if (!first) return;
      const ok = await store.action(() => store.unlock(first, Boolean(location.hash)));
      if (!ok && saved) {
        localStorage.removeItem('agentic.token');
        const fallback = await localSessionToken();
        if (fallback && fallback !== first) {
          await store.action(() => store.unlock(fallback, Boolean(location.hash)));
        }
      }
    })();
  }, [store]);

  useEffect(() => {
    const sync = () => {
      const next = currentRoute();
      setRoute(next);
      if (!isOverlayRoute(next)) baseRoute.current = next;
      setSidebarOpen(false);
    };
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);

  useEffect(() => {
    if (state.ready && state.task && currentRoute() === 'sessions' && !state.busy) {
      void store.action(() => store.returnToSession());
    }
  }, [route, state.ready, state.task, state.busy, store]);

  useEffect(() => {
    const node = dialog.current;
    if (authOpen && node && !node.open) node.showModal();
    else if (!authOpen && node?.open) node.close();
  }, [authOpen]);

  const showChat = useCallback(() => {
    setRoute('sessions');
    baseRoute.current = 'sessions';
    setSidebarOpen(false);
    if (location.hash !== '#/sessions') history.replaceState(null, '', '#/sessions');
  }, []);

  const newChat = useCallback(() => {
    if (!store.snapshot().ready || store.snapshot().busy) return;
    store.startNewChat();
    setChatKey((key) => key + 1);
    showChat();
    setCommandOpen(false);
  }, [store, showChat]);

  const navigate = useCallback((target: Route) => {
    setRoute(target);
    if (!isOverlayRoute(target)) baseRoute.current = target;
    setSidebarOpen(false);
    setTitleMenuOpen(false);
    location.hash = `/${target}`;
  }, []);

  const addKnowledgeFile = useCallback(
    (file: PendingAttachment) => {
      store.queueAttachments([file]);
      navigate('sessions');
    },
    [store, navigate],
  );

  const quoteFile = useCallback(
    (file: PendingAttachment) => {
      addKnowledgeFile(file);
      notify(`已把「${file.name}」加入输入框`, 'success');
    },
    [addKnowledgeFile, notify],
  );

  const closeOverlay = useCallback(() => {
    const back = baseRoute.current;
    setRoute(back);
    history.replaceState(null, '', `#/${back}`);
  }, []);

  const toggleTheme = useCallback(() => {
    updatePrefs((current) => ({
      ...current,
      theme: current.theme === 'light' ? 'dark' : current.theme === 'dark' ? 'system' : 'light',
    }));
  }, [updatePrefs]);

  const exportCurrent = useCallback(
    (format: 'md' | 'json') => {
      const { history: session, artifacts } = store.snapshot();
      if (!session) return;
      if (format === 'md') {
        downloadText(
          `${safeFilename(session.title)}.md`,
          'text/markdown',
          sessionMarkdown(session, artifacts),
        );
      } else {
        downloadText(
          `${safeFilename(session.title)}.json`,
          'application/json',
          sessionJson(session, artifacts),
        );
      }
      notify(format === 'md' ? '已导出 Markdown' : '已导出 JSON', 'success');
    },
    [notify, store],
  );

  const togglePin = useCallback(
    (id: string) => {
      updatePrefs((current) => ({
        ...current,
        pins: current.pins.includes(id)
          ? current.pins.filter((item) => item !== id)
          : [...current.pins, id],
      }));
    },
    [updatePrefs],
  );

  const openSession = useCallback(
    (id: string) => {
      void store
        .action(() => store.openSession(id))
        .then((opened) => {
          if (opened) showChat();
        });
    },
    [store, showChat],
  );

  /**
   * The title menu is a popover, so it must behave like one: dismiss on an
   * outside pointer, close on Escape and hand focus back to its trigger.
   */
  useEffect(() => {
    if (!titleMenuOpen) return;
    const dismiss = (event: PointerEvent) => {
      const root = titleMenuRef.current;
      if (root && !root.contains(event.target as Node)) setTitleMenuOpen(false);
    };
    document.addEventListener('pointerdown', dismiss, true);
    return () => document.removeEventListener('pointerdown', dismiss, true);
  }, [titleMenuOpen]);

  useEffect(() => {
    if (!titleMenuOpen) return;
    const first = titleMenuRef.current?.querySelector<HTMLButtonElement>(
      '[role="menuitem"]:not(:disabled)',
    );
    first?.focus();
  }, [titleMenuOpen]);

  useEffect(() => {
    if (!titleMenuOpen) return;
    if (commandOpen || shortcutsOpen || confirmRequest) setTitleMenuOpen(false);
  }, [commandOpen, shortcutsOpen, confirmRequest, titleMenuOpen]);

  const menuKeys = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const keys = ['ArrowDown', 'ArrowUp', 'Home', 'End'];
    if (!keys.includes(event.key)) return;
    const items = Array.from(
      event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)'),
    );
    if (!items.length) return;
    event.preventDefault();
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    const step = event.key === 'ArrowUp' ? -1 : 1;
    const target =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? items.length - 1
          : current < 0
            ? event.key === 'ArrowUp'
              ? items.length - 1
              : 0
            : (current + step + items.length) % items.length;
    items[target]?.focus();
  };

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (commandOpen) return;
        if (confirmRequest) return;
        if (titleMenuOpen) {
          event.preventDefault();
          setTitleMenuOpen(false);
          titleTrigger.current?.focus();
          return;
        }
        if (shortcutsOpen) {
          event.preventDefault();
          setShortcutsOpen(false);
          return;
        }
        if (isOverlayRoute(route)) {
          event.preventDefault();
          closeOverlay();
        }
        return;
      }
      if (event.key === '?' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        const target = event.target as HTMLElement | null;
        if (target?.closest('input, textarea, select, [contenteditable="true"]')) return;
        event.preventDefault();
        setShortcutsOpen(true);
        return;
      }
      if (confirmRequest || !(event.ctrlKey || event.metaKey)) return;
      const key = event.key.toLowerCase();
      if (key === 'k' && !event.shiftKey) {
        event.preventDefault();
        if (store.snapshot().ready) setCommandOpen((open) => !open);
      } else if (key === 'n' && event.shiftKey) {
        event.preventDefault();
        newChat();
      } else if (key === ',' && !event.shiftKey) {
        event.preventDefault();
        navigate('settings');
      } else if (key === 'j' && !event.shiftKey) {
        event.preventDefault();
        if (state.history) setDetailsOpen((open) => !open);
      } else if (key === 'd' && event.shiftKey) {
        event.preventDefault();
        toggleTheme();
      }
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, [
    commandOpen,
    confirmRequest,
    route,
    closeOverlay,
    updatePrefs,
    store,
    newChat,
    navigate,
    state.history,
    toggleTheme,
    shortcutsOpen,
    titleMenuOpen,
  ]);

  const send = useCallback(
    async (text: string, mode: 'execute' | 'plan_only') => {
      if (!store.snapshot().ready) {
        pending.current = { text, mode };
        setAuthOpen(true);
        return false;
      }
      return store.action(async () => {
        await store.sendMessage(text, mode);
        if (store.snapshot().history) showChat();
      });
    },
    [store, showChat],
  );

  const openArtifact = useCallback((id: string) => {
    setDetailsOpen(true);
    setFocusArtifact({ id, seq: Date.now() });
  }, []);

  const closeInspector = useCallback(() => {
    setDetailsOpen(false);
    window.requestAnimationFrame(() => detailsButton.current?.focus());
  }, []);

  const toggleSidebar = useCallback(() => {
    if (narrow) setSidebarOpen((open) => !open);
    else setDesktopCollapsed((value) => !value);
  }, [narrow]);

  const closeDrawer = useCallback(() => setSidebarOpen(false), []);
  const openConnect = useCallback(() => setAuthOpen(true), []);
  const openCommand = useCallback(() => setCommandOpen(true), []);
  const toggleHud = useCallback(
    () => updatePrefs((current) => ({ ...current, hud: !current.hud })),
    [updatePrefs],
  );
  const sidebarSearch = useCallback((keyword: string, message?: number) => {
    setFindSeed({ text: keyword, seq: Date.now(), message });
    setFindOpen(true);
  }, []);

  const sidebarState = useMemo(
    () => ({
      busy: state.busy,
      history: state.history,
      projectId: state.projectId,
      projects: state.projects,
      sessions: state.sessions,
      tasks: state.tasks,
    }),
    [state.busy, state.history, state.projectId, state.projects, state.sessions, state.tasks],
  );

  const overlayProps = {
    prefs,
    update: updatePrefs,
    store,
    onClose: closeOverlay,
    onNotify: notify,
    onConfirm: setConfirmRequest,
  };

  const renderOverlay = () => {
    switch (route) {
      case 'settings':
        return <SettingsPage {...overlayProps} />;
      default:
        return null;
    }
  };

  return (
    <div className="shell" data-sidebar={drawerOpen ? 'open' : collapsed ? 'rail' : 'wide'}>
      <Sidebar
        state={sidebarState}
        store={store}
        route={route}
        collapsed={collapsed}
        connected={state.ready}
        onToggle={toggleSidebar}
        onNavigate={closeDrawer}
        onNewChat={newChat}
        onSelectSession={showChat}
        onSearchOpen={sidebarSearch}
        pinned={prefs.pins}
        onTogglePin={togglePin}
        onConfirm={setConfirmRequest}
        onConnect={openConnect}
      />
      {drawerOpen && (
        <button
          type="button"
          className="side-backdrop"
          aria-label="关闭侧边栏"
          onClick={closeDrawer}
        />
      )}

      <div className="stage">
        <header className="topbar">
          {!state.ready && (
            <a className="brand guest-brand" href="#/sessions" aria-label="Agentic 首页">
              <span className="brand-mark">
                <MessageSquare aria-hidden="true" />
              </span>
              <span className="brand-name">Agentic</span>
            </a>
          )}
          <div className="title-slot" ref={titleMenuRef}>
            <h1 className="topbar-title">{titleFor(route, state)}</h1>
            {state.ready && route === 'sessions' && state.sessions.length > 0 && (
              <>
                <button
                  ref={titleTrigger}
                  type="button"
                  className="icon-btn icon-xs title-dropdown-trigger"
                  aria-label="会话菜单"
                  aria-haspopup="menu"
                  aria-expanded={titleMenuOpen}
                  onClick={() => setTitleMenuOpen((open) => !open)}
                >
                  <ChevronDown aria-hidden="true" />
                </button>
                {titleMenuOpen && (
                  <div
                    className="title-menu"
                    role="menu"
                    aria-label="会话菜单"
                    onKeyDown={menuKeys}
                  >
                    <button
                      type="button"
                      role="menuitem"
                      className="title-menu-primary"
                      onClick={() => {
                        setTitleMenuOpen(false);
                        newChat();
                      }}
                    >
                      <Plus aria-hidden="true" /> 新建对话
                      <kbd>Ctrl ⇧ N</kbd>
                    </button>
                    {state.history && (
                      <div className="title-menu-group" role="group" aria-label="当前对话">
                        <span className="title-menu-caption" aria-hidden="true">
                          当前对话
                        </span>
                        <button
                          type="button"
                          role="menuitem"
                          disabled={state.busy}
                          onClick={() => {
                            const session = state.history;
                            if (!session) return;
                            setTitleMenuOpen(false);
                            setConfirmRequest({
                              title: '重命名对话',
                              input: { label: '对话标题', value: session.title, maxLength: 200 },
                              confirmLabel: '保存',
                              onConfirm: (title) => store.renameSession(session.id, title),
                            });
                          }}
                        >
                          <Pencil aria-hidden="true" /> 重命名对话
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setTitleMenuOpen(false);
                            exportCurrent('md');
                          }}
                        >
                          <Download aria-hidden="true" /> 导出为 Markdown
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setTitleMenuOpen(false);
                            exportCurrent('json');
                          }}
                        >
                          <FileJson aria-hidden="true" /> 导出为 JSON
                        </button>
                      </div>
                    )}
                    <div
                      className="title-menu-group title-menu-recent"
                      role="group"
                      aria-label="最近对话"
                    >
                      <span className="title-menu-caption" aria-hidden="true">
                        最近对话
                        <span className="title-menu-count">{state.sessions.length}</span>
                      </span>
                      <div className="title-menu-list">
                        {state.sessions.slice(0, 8).map((session) => {
                          const active = state.history?.id === session.id;
                          const project =
                            state.projects.find((item) => item.id === session.project_id)?.title ??
                            '未命名项目';
                          return (
                            <button
                              key={session.id}
                              type="button"
                              role="menuitem"
                              className="title-menu-session"
                              aria-current={active ? 'true' : undefined}
                              onClick={() => {
                                setTitleMenuOpen(false);
                                openSession(session.id);
                              }}
                            >
                              <span className="title-menu-session-body">
                                <span className="title-menu-session-title">{session.title}</span>
                                <small className="title-menu-session-project">
                                  <FolderOpen aria-hidden="true" />
                                  {project}
                                </small>
                              </span>
                              {active && <Check className="title-menu-check" aria-hidden="true" />}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
          <div className="topbar-actions">
            {state.ready && route === 'sessions' && !emptyHome && (
              <>
                <button
                  ref={detailsButton}
                  type="button"
                  className="icon-btn"
                  title={showDetails ? '关闭运行详情' : '打开运行详情'}
                  aria-label="详情"
                  aria-pressed={showDetails}
                  onClick={() => setDetailsOpen((open) => !open)}
                >
                  <PanelRight />
                </button>
              </>
            )}
            {state.ready ? (
              <button
                type="button"
                className="icon-btn"
                title="锁定工作区"
                aria-label="锁定工作区"
                onClick={() => store.lock()}
              >
                <Lock />
              </button>
            ) : (
              <button type="button" className="primary connect-button" onClick={openConnect}>
                <Lock /> 连接
              </button>
            )}
          </div>
        </header>

        {state.notice && !authOpen && (
          <p className="app-notice" role="status">
            {state.notice}
          </p>
        )}

        <div
          className="stage-body"
          data-route={route}
          data-details={showDetails ? 'open' : 'closed'}
        >
          <Suspense
            fallback={
              <div className="page-loading" role="status">
                加载中…
              </div>
            }
          >
            {!state.ready ? (
              <Conversation
                state={state}
                store={store}
                onSend={send}
                findOpen={findOpen}
                onFindOpen={openFind}
                onFindClose={closeFind}
                findSeed={findSeed}
              />
            ) : route === 'sessions' ? (
              <>
                <Conversation
                  key={`${chatKey}:${state.history?.id ?? 'new'}`}
                  state={state}
                  store={store}
                  onSend={send}
                  onOpenArtifact={openArtifact}
                  findOpen={findOpen}
                  onFindOpen={openFind}
                  onFindClose={closeFind}
                  findSeed={findSeed}
                />
                {showDetails && (
                  <Inspector
                    key={state.history?.id}
                    state={state}
                    store={store}
                    focusArtifact={focusArtifact}
                    onNotice={notify}
                    onUseAttachment={quoteFile}
                    onClose={closeInspector}
                  />
                )}
              </>
            ) : route === 'schedules' ? (
              <SchedulePage store={store} onNotify={notify} onConfirm={setConfirmRequest} />
            ) : route === 'knowledge' ? (
              <KnowledgePage
                store={store}
                onNotify={notify}
                onConfirm={setConfirmRequest}
                onAddToChat={addKnowledgeFile}
              />
            ) : route === 'artifacts' ? (
              <Inspector
                state={state}
                store={store}
                artifactPage
                onNotice={notify}
                onUseAttachment={quoteFile}
              />
            ) : route === 'memory' ? (
              <MemoryPage state={state} store={store} />
            ) : route === 'skills' || route === 'connectors' || route === 'plugins' ? (
              <ExtensionsPage
                route={route}
                store={store}
                onNotify={notify}
                onConfirm={setConfirmRequest}
              />
            ) : route === 'agents' ? (
              <AgentsPage state={state} store={store} />
            ) : null}
          </Suspense>
        </div>

        {state.ready && isOverlayRoute(route) && (
          <div className="overlay-layer">
            <Suspense fallback={null}>{renderOverlay()}</Suspense>
          </div>
        )}

        {prefs.hud && state.ready && (
          <div className="hud-badge" aria-label="HUD 状态">
            <span>{pageTitles[route]}</span>
            <span>{state.model ?? 'default'}</span>
            <span>{state.run?.status ?? 'idle'}</span>
          </div>
        )}

        <StatusBar
          state={state}
          prefs={prefs}
          theme={prefs.theme}
          onToggleTheme={toggleTheme}
          onOpenCommand={openCommand}
          onToggleHud={toggleHud}
        />
      </div>

      {commandOpen && (
        <Suspense fallback={null}>
          <CommandPalette
            open
            state={state}
            theme={prefs.theme}
            pinned={prefs.pins}
            showDetails={showDetails}
            onClose={() => setCommandOpen(false)}
            onNewChat={newChat}
            onNavigate={navigate}
            onOpenSession={openSession}
            onToggleTheme={toggleTheme}
            onToggleDetails={() => setDetailsOpen((open) => !open)}
            onExport={exportCurrent}
            onFind={openFind}
            onShortcuts={() => setShortcutsOpen(true)}
          />
        </Suspense>
      )}

      {shortcutsOpen && (
        <Suspense fallback={null}>
          <ShortcutsSheet open onClose={() => setShortcutsOpen(false)} />
        </Suspense>
      )}

      <ConfirmDialog request={confirmRequest} onClose={() => setConfirmRequest(null)} />
      <Toasts
        items={toasts}
        onDismiss={(id) => setToasts((items) => items.filter((item) => item.id !== id))}
      />

      <dialog
        className="auth-dialog"
        ref={dialog}
        onClose={() => {
          pending.current = undefined;
          setAuthOpen(false);
        }}
      >
        <form
          className="auth-card"
          onSubmit={async (event) => {
            event.preventDefault();
            const secret = token.trim();
            setToken('');
            if (!secret) return;
            const queued = pending.current;
            const ready = await store.action(() =>
              store.unlock(secret, Boolean(location.hash) && !queued),
            );
            if (!ready) return;
            setAuthOpen(false);
            if (queued && (await send(queued.text, queued.mode))) setChatKey((key) => key + 1);
          }}
        >
          <span className="auth-logo">
            <MessageSquare aria-hidden="true" />
          </span>
          <h2>解锁 Agentic</h2>
          <label htmlFor="token">访问令牌</label>
          <input
            type="password"
            id="token"
            autoComplete="off"
            value={token}
            required
            disabled={state.busy}
            onChange={(event) => setToken(event.target.value)}
          />
          {state.notice && (
            <p className="auth-error" role="status">
              {state.notice}
            </p>
          )}
          <div className="auth-actions">
            <button type="button" onClick={() => setAuthOpen(false)}>
              取消
            </button>
            <button className="primary" disabled={state.busy || !token.trim()}>
              {state.busy ? '连接中…' : '连接'}
            </button>
          </div>
        </form>
      </dialog>
    </div>
  );
}

function titleFor(route: Route, state: ReturnType<WorkspaceStore['snapshot']>) {
  if (route !== 'sessions') return pageTitles[route];
  if (state.history) return state.history.title;
  return '新对话';
}
