import {
  Activity,
  Archive,
  FolderOpen,
  LayoutList,
  Lock,
  MessageSquare,
  PanelLeft,
  PanelRight,
  Plus,
  Search,
  SquarePen,
} from 'lucide-react';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { Conversation } from './components/Conversation';
import { Inspector } from './components/Inspector';
import { TaskPage } from './components/TaskPage';
import { WorkspaceStore } from './workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;
type Route = 'sessions' | 'tasks' | 'artifacts';
const navigation = [
  { id: 'sessions', label: 'Chats', icon: MessageSquare },
  { id: 'tasks', label: 'Tasks', icon: LayoutList },
  { id: 'artifacts', label: 'Artifacts', icon: Archive },
] as const;

function currentRoute(): Route {
  const hash = location.hash.slice(2);
  return hash === 'tasks' || hash === 'artifacts' ? hash : 'sessions';
}

function CreateItem({
  label,
  disabled,
  onCreate,
}: {
  label: string;
  disabled: boolean;
  onCreate: (title: string) => Promise<boolean>;
}) {
  const [title, setTitle] = useState('');
  return (
    <form
      className="create-item"
      onSubmit={(event) => {
        event.preventDefault();
        if (title.trim())
          void onCreate(title.trim()).then((saved) => {
            if (saved) setTitle('');
          });
      }}
    >
      <input
        aria-label={`${label} title`}
        placeholder={`New ${label.toLowerCase()}`}
        value={title}
        onChange={(event) => setTitle(event.target.value)}
        required
        maxLength={200}
        disabled={disabled}
      />
      <button
        className="icon-button"
        title={`Add ${label.toLowerCase()}`}
        aria-label={`Add ${label.toLowerCase()}`}
        disabled={disabled || !title.trim()}
      >
        <Plus />
      </button>
    </form>
  );
}

function Library({
  state,
  store,
  onSelect,
}: {
  state: State;
  store: WorkspaceStore;
  onSelect: () => void;
}) {
  const [query, setQuery] = useState('');
  const sessions = state.sessions.filter(({ title }) =>
    title.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const select = (id: string) =>
    void store
      .action(() => store.openSession(id))
      .then((opened) => {
        if (opened) onSelect();
      });
  return (
    <nav className="library" aria-label="Chat history">
      <section className="session-library">
        <h2>
          <MessageSquare /> Recent chats <span className="count">{state.sessions.length}</span>
        </h2>
        <div className="search-field">
          <Search aria-hidden="true" />
          <input
            type="search"
            placeholder="Search chats"
            aria-label="Filter session titles"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <ul className="session-list">
          {sessions.map(({ id, title }) => (
            <li key={id}>
              <button
                disabled={state.busy}
                aria-current={state.history?.id === id}
                onClick={() => select(id)}
              >
                <MessageSquare />
                <span>{title}</span>
              </button>
            </li>
          ))}
        </ul>
        {!sessions.length && (
          <p className="muted empty-library">
            {query.trim() ? 'No matching chats' : 'No chats yet'}
          </p>
        )}
      </section>
      <details className="project-settings">
        <summary>
          <FolderOpen /> Projects
        </summary>
        <section>
          <select
            aria-label="Project"
            value={state.projectId ?? ''}
            disabled={state.busy || !state.projects.length}
            onChange={(event) => void store.action(() => store.openProject(event.target.value))}
          >
            {!state.projects.length && <option value="">No projects</option>}
            {state.projects.map(({ id, title }) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </select>
          <CreateItem
            label="Project"
            disabled={state.busy}
            onCreate={(title) => store.action(() => store.createProject(title))}
          />
          {state.projectId && (
            <CreateItem
              label="Session"
              disabled={state.busy}
              onCreate={(title) =>
                store
                  .action(() => store.createSession(title))
                  .then((created) => {
                    if (created) onSelect();
                    return created;
                  })
              }
            />
          )}
        </section>
      </details>
    </nav>
  );
}

export function App() {
  const [store] = useState(() => new WorkspaceStore());
  const state = useSyncExternalStore(store.subscribe, store.snapshot);
  const [token, setToken] = useState('');
  const [route, setRoute] = useState(currentRoute);
  const [panel, setPanel] = useState<'library' | 'inspector'>();
  const [authOpen, setAuthOpen] = useState(false);
  const [chatKey, setChatKey] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const pending = useRef<{ text: string; mode: 'execute' | 'plan_only' | 'background' }>(undefined);
  const approvalCount = state.tasks.filter(({ status }) => status === 'paused').length;

  useEffect(() => {
    const sync = () => {
      setRoute(currentRoute());
      setPanel(undefined);
    };
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);

  useEffect(() => {
    if (state.ready && state.task && currentRoute() !== 'tasks' && !state.busy) {
      void store.action(() => store.returnToSession());
    }
  }, [route, state.ready, state.task, state.busy, store]);

  useEffect(() => {
    const node = dialog.current;
    if (authOpen && node && !node.open) node.showModal();
    else if (!authOpen && node?.open) node.close();
  }, [authOpen]);

  const showChat = () => {
    setRoute('sessions');
    setPanel(undefined);
    if (location.hash !== '#/sessions') history.replaceState(null, '', '#/sessions');
  };
  const newChat = () => {
    void store.action(async () => {
      await store.openSession();
      setChatKey((key) => key + 1);
      showChat();
      history.replaceState(null, '', location.pathname + location.search);
    });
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
      } else if (store.snapshot().history) showChat();
    });
  };

  return (
    <div className="app-shell">
      <header className="app-header">
        <a className="brand" href="#/sessions" aria-label="Agentic chats">
          <span className="brand-mark">
            <Activity aria-hidden="true" />
          </span>
          <span>Agentic</span>
        </a>
        {state.ready ? (
          <>
            <nav aria-label="Application" className="app-nav">
              <button
                className="new-chat-button"
                aria-label="New chat"
                disabled={state.busy}
                onClick={newChat}
              >
                <SquarePen />
                <span>New chat</span>
              </button>
              {navigation.map(({ id, label, icon: Icon }) => (
                <a key={id} href={`#/${id}`} aria-current={route === id ? 'page' : undefined}>
                  <Icon aria-hidden="true" />
                  <span>{label}</span>
                  {id === 'tasks' && approvalCount > 0 && (
                    <span className="nav-count" aria-label={`${approvalCount} awaiting approval`}>
                      {approvalCount}
                    </span>
                  )}
                </a>
              ))}
            </nav>
            <button
              className="icon-button lock-button"
              aria-label="Lock Agentic"
              title="Lock Agentic"
              onClick={() => store.lock()}
            >
              <Lock />
            </button>
          </>
        ) : (
          <button className="connect-button" onClick={() => setAuthOpen(true)}>
            <Lock /> Connect
          </button>
        )}
      </header>
      {state.notice && !authOpen && (
        <p className="app-notice" role="status">
          {state.notice}
        </p>
      )}
      <dialog
        className="auth-dialog"
        ref={dialog}
        onClose={() => {
          pending.current = undefined;
          setAuthOpen(false);
        }}
      >
        <form
          className="access-form"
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
          <span className="access-icon">
            <Lock aria-hidden="true" />
          </span>
          <h1>Unlock Agentic</h1>
          <label htmlFor="token">Access token</label>
          <input
            type="password"
            autoComplete="off"
            id="token"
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
          <div className="actions">
            <button type="button" onClick={() => setAuthOpen(false)}>
              Cancel
            </button>
            <button className="primary" disabled={state.busy || !token.trim()}>
              {state.busy ? 'Connecting...' : 'Connect'}
            </button>
          </div>
        </form>
      </dialog>
      {state.ready && route === 'tasks' ? (
        <TaskPage state={state} store={store} />
      ) : (
        <>
          {state.ready && (
            <div className="mobile-panels">
              <button
                aria-pressed={panel === 'library'}
                onClick={() => setPanel(panel === 'library' ? undefined : 'library')}
              >
                <PanelLeft /> Library
              </button>
              {route === 'sessions' && (state.history || state.run) && (
                <button
                  aria-pressed={panel === 'inspector'}
                  onClick={() => setPanel(panel === 'inspector' ? undefined : 'inspector')}
                >
                  <PanelRight /> Details
                </button>
              )}
            </div>
          )}
          <main
            className={`application-content ${!state.ready ? 'guest-chat' : route === 'artifacts' ? 'artifact-layout' : `session-layout${state.history || state.run ? '' : ' fresh-chat'}`}`}
            data-panel={panel}
          >
            {state.ready && (
              <Library
                state={state}
                store={store}
                onSelect={() => {
                  setPanel(undefined);
                  if (route === 'sessions') showChat();
                }}
              />
            )}
            {(!state.ready || route === 'sessions') && (
              <Conversation
                key={`${chatKey}:${state.history?.id ?? 'new'}`}
                state={state}
                store={store}
                onSend={send}
              />
            )}
            {state.ready && (route === 'artifacts' || state.history || state.run) && (
              <Inspector state={state} store={store} artifactPage={route === 'artifacts'} />
            )}
          </main>
        </>
      )}
    </div>
  );
}
