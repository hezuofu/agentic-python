import { Lock, MessageSquare, PanelRight } from 'lucide-react';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { localSessionToken } from './api';
import { AgentsPage, ConnectorsPage, MemoryPage, SkillsPage } from './components/Capabilities';
import { Conversation } from './components/Conversation';
import { Inspector } from './components/Inspector';
import { Sidebar, type Route } from './components/Sidebar';
import { TaskPage } from './components/TaskPage';
import { WorkspaceStore } from './workspaceStore';

const routes: Route[] = [
  'sessions',
  'tasks',
  'artifacts',
  'memory',
  'skills',
  'connectors',
  'agents',
];
const pageTitles: Record<Route, string> = {
  sessions: '对话',
  tasks: '后台任务',
  artifacts: '产物',
  memory: '记忆',
  skills: '技能',
  connectors: '连接器',
  agents: '多智能体',
};

function currentRoute(): Route {
  const hash = location.hash.slice(2);
  return routes.includes(hash as Route) ? (hash as Route) : 'sessions';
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
  const [token, setToken] = useState('');
  const [route, setRoute] = useState<Route>(currentRoute);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [desktopCollapsed, setDesktopCollapsed] = useState(false);
  const narrow = useSyncExternalStore(subscribeSidebar, narrowSidebar);
  const collapsed = narrow ? !sidebarOpen : desktopCollapsed;
  const drawerOpen = narrow && sidebarOpen && state.ready;
  const [detailsOpen, setDetailsOpen] = useState(false);
  const detailsButton = useRef<HTMLButtonElement>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [chatKey, setChatKey] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const autoConnect = useRef(false);
  const pending = useRef<{ text: string; mode: 'execute' | 'plan_only' | 'background' }>(undefined);
  const awaiting = state.tasks.filter(({ status }) => status === 'paused').length;
  const thread = Boolean(state.history || state.run);
  const showDetails = detailsOpen && state.ready && route === 'sessions' && thread;

  useEffect(() => {
    if (autoConnect.current) return;
    autoConnect.current = true;
    void (async () => {
      if (store.snapshot().ready || sessionStorage.getItem('agentic.locked') === '1') return;
      const saved = localStorage.getItem('agentic.token')?.trim();
      const first = saved || (await localSessionToken());
      if (!first) return;
      let ok = await store.action(() => store.unlock(first, Boolean(location.hash)));
      if (!ok && saved) {
        localStorage.removeItem('agentic.token');
        const fallback = await localSessionToken();
        if (fallback) ok = await store.action(() => store.unlock(fallback, Boolean(location.hash)));
      }
    })();
  }, [store]);

  useEffect(() => {
    const sync = () => {
      setRoute(currentRoute());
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

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        if (store.snapshot().ready) newChat();
      }
    };
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  });

  const showChat = () => {
    setRoute('sessions');
    setSidebarOpen(false);
    if (location.hash !== '#/sessions') history.replaceState(null, '', '#/sessions');
  };
  const newChat = () => {
    if (!store.snapshot().ready) return;
    void store.openSession();
    setChatKey((key) => key + 1);
    showChat();
  };
  const send = async (text: string, mode: 'execute' | 'plan_only' | 'background') => {
    if (!store.snapshot().ready) {
      pending.current = { text, mode };
      setAuthOpen(true);
      return false;
    }
    return store.action(async () => {
      await store.sendMessage(text, mode);
      if (mode === 'background' && store.snapshot().task) {
        setRoute('tasks');
        location.hash = '/tasks';
      } else if (store.snapshot().history) {
        showChat();
      }
    });
  };

  return (
    <div className="shell" data-sidebar={drawerOpen ? 'open' : collapsed ? 'rail' : 'wide'}>
      {state.ready && (
        <>
          <Sidebar
            state={state}
            store={store}
            route={route}
            collapsed={collapsed}
            onToggle={() => {
              if (narrow) setSidebarOpen(!sidebarOpen);
              else setDesktopCollapsed(!desktopCollapsed);
            }}
            onNavigate={() => setSidebarOpen(false)}
            onNewChat={newChat}
            onSelectSession={showChat}
          />
          {drawerOpen && (
            <button
              type="button"
              className="side-backdrop"
              aria-label="关闭侧边栏"
              onClick={() => setSidebarOpen(false)}
            />
          )}
        </>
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
          <h1 className="topbar-title">{titleFor(route, state)}</h1>
          <div className="topbar-actions">
            {state.ready && route === 'sessions' && thread && (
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
              <button
                type="button"
                className="primary connect-button"
                onClick={() => setAuthOpen(true)}
              >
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
          {!state.ready ? (
            <Conversation state={state} store={store} onSend={send} />
          ) : route === 'sessions' ? (
            <>
              <Conversation
                key={`${chatKey}:${state.history?.id ?? 'new'}`}
                state={state}
                store={store}
                onSend={send}
              />
              {showDetails && (
                <Inspector
                  key={state.history?.id}
                  state={state}
                  store={store}
                  onClose={() => {
                    setDetailsOpen(false);
                    detailsButton.current?.focus();
                  }}
                />
              )}
            </>
          ) : route === 'tasks' ? (
            <TaskPage state={state} store={store} awaiting={awaiting} />
          ) : route === 'artifacts' ? (
            <Inspector state={state} store={store} artifactPage />
          ) : route === 'memory' ? (
            <MemoryPage state={state} store={store} />
          ) : route === 'skills' ? (
            <SkillsPage state={state} store={store} />
          ) : route === 'connectors' ? (
            <ConnectorsPage state={state} store={store} />
          ) : (
            <AgentsPage state={state} store={store} />
          )}
        </div>
      </div>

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
