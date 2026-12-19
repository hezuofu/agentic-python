import { Lock, Menu, MessageSquare, PanelRight } from 'lucide-react';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { localSessionToken } from './api';
import { AgentsPage, ConnectorsPage, MemoryPage, SkillsPage } from './components/Capabilities';
import { Conversation } from './components/Conversation';
import { Inspector } from './components/Inspector';
import { Sidebar, navigation, type Route } from './components/Sidebar';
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

export function App() {
  const [store] = useState(() => new WorkspaceStore());
  const state = useSyncExternalStore(store.subscribe, store.snapshot);
  const [token, setToken] = useState('');
  const [route, setRoute] = useState<Route>(currentRoute);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(() => window.innerWidth >= 1080);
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
    <div className="shell" data-sidebar={sidebarOpen ? 'open' : 'closed'}>
      {state.ready && (
        <>
          <Sidebar
            state={state}
            store={store}
            route={route}
            onClose={() => setSidebarOpen(false)}
            onNewChat={newChat}
            onSelectSession={showChat}
          />
          {sidebarOpen && (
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
          {state.ready ? (
            <button
              type="button"
              className="icon-btn mobile-menu"
              title="打开侧边栏"
              aria-label="打开侧边栏"
              onClick={() => setSidebarOpen(true)}
            >
              <Menu />
              <span className="mobile-menu-label">菜单</span>
            </button>
          ) : (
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
                type="button"
                className="icon-btn"
                title="详情"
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

        {state.ready && (
          <nav className="page-tabs" aria-label="页面切换">
            {navigation.map(({ id, label, icon: Icon }) => (
              <a
                key={id}
                href={`#/${id}`}
                className="page-tab"
                aria-current={route === id ? 'page' : undefined}
              >
                <Icon aria-hidden="true" />
                <span>{label}</span>
                {id === 'tasks' && awaiting > 0 && <span className="side-badge">{awaiting}</span>}
              </a>
            ))}
          </nav>
        )}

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
              {showDetails && <Inspector state={state} store={store} />}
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
          <p className="muted">输入工作区访问令牌，开始使用你的智能体工作台。</p>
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
