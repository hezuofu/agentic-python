import {
  Archive,
  Bot,
  Brain,
  Clock,
  FolderOpen,
  Lock,
  MessageSquare,
  PanelLeft,
  Plus,
  Plug,
  Puzzle,
  Search,
  Trash2,
} from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import type { WorkspaceStore } from '../workspaceStore';
import { SessionSearch } from './SessionSearch';

type State = ReturnType<WorkspaceStore['snapshot']>;
export type Route =
  'sessions' | 'tasks' | 'artifacts' | 'memory' | 'skills' | 'connectors' | 'agents';

export const navigation: { id: Route; label: string; icon: typeof Clock }[] = [
  { id: 'sessions', label: '对话', icon: MessageSquare },
  { id: 'tasks', label: '后台任务', icon: Clock },
  { id: 'artifacts', label: '产物', icon: Archive },
  { id: 'memory', label: '记忆', icon: Brain },
  { id: 'skills', label: '技能', icon: Puzzle },
  { id: 'connectors', label: '连接器', icon: Plug },
  { id: 'agents', label: '多智能体', icon: Bot },
];

export function Sidebar({
  state,
  store,
  route,
  onSelectSession,
  collapsed,
  onToggle,
  onNavigate,
  onNewChat,
}: {
  state: State;
  store: WorkspaceStore;
  route: Route;
  onSelectSession: () => void;
  collapsed: boolean;
  onToggle: () => void;
  onNavigate: () => void;
  onNewChat: () => void;
}) {
  const [query, setQuery] = useState('');
  const [creatingProject, setCreatingProject] = useState(false);
  const [projectTitle, setProjectTitle] = useState('');
  const searchInput = useRef<HTMLInputElement>(null);
  const focusSearch = useRef(false);
  const toggleLabel = collapsed ? '打开侧边栏' : '收起侧栏';
  const awaiting = state.tasks.filter(({ status }) => status === 'paused').length;
  const needle = query.trim();
  const sessions = state.sessions;

  useLayoutEffect(() => {
    if (!collapsed && focusSearch.current) {
      focusSearch.current = false;
      searchInput.current?.focus();
    }
  }, [collapsed]);

  return (
    <aside className="sidebar" data-collapsed={collapsed} aria-label="侧边栏">
      <div className="side-top">
        <a className="brand" href="#/sessions" aria-label="Agentic 首页">
          <span className="brand-mark">
            <MessageSquare aria-hidden="true" />
          </span>
          <span className="brand-name">Agentic</span>
        </a>
        <button
          type="button"
          className="icon-btn side-close"
          title={toggleLabel}
          aria-label={toggleLabel}
          aria-expanded={!collapsed}
          onClick={onToggle}
        >
          <PanelLeft />
        </button>
      </div>

      <button
        type="button"
        className="new-chat"
        onClick={onNewChat}
        aria-label="新对话"
        title="新对话"
      >
        <Plus aria-hidden="true" />
        <span>新对话</span>
        <kbd>Ctrl K</kbd>
      </button>

      {collapsed ? (
        <button
          type="button"
          className="icon-btn rail-search"
          title="搜索对话"
          aria-label="搜索对话"
          onClick={() => {
            focusSearch.current = true;
            onToggle();
          }}
        >
          <Search aria-hidden="true" />
        </button>
      ) : (
        <div className="side-search">
          <Search aria-hidden="true" />
          <input
            ref={searchInput}
            type="search"
            aria-label="搜索对话"
            placeholder="搜索对话"
            value={query}
            maxLength={200}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      )}

      <nav className="side-nav" aria-label="功能导航">
        {navigation.map(({ id, label, icon: Icon }) => (
          <a
            key={id}
            href={`#/${id}`}
            className="side-link"
            title={collapsed ? label : undefined}
            aria-label={
              collapsed && id === 'tasks' && awaiting > 0
                ? `${label}，${awaiting} 个任务等待审批`
                : label
            }
            aria-current={route === id ? 'page' : undefined}
            onClick={onNavigate}
          >
            <Icon aria-hidden="true" />
            <span>{label}</span>
            {id === 'tasks' && awaiting > 0 && (
              <span className="side-badge" aria-label={`${awaiting} 个任务等待审批`}>
                {awaiting}
              </span>
            )}
          </a>
        ))}
      </nav>

      {!collapsed &&
        (needle ? (
          <SessionSearch
            key={needle}
            query={needle}
            store={store}
            busy={state.busy}
            onOpen={() => {
              setQuery('');
              onSelectSession();
            }}
          />
        ) : (
          <section className="side-history" aria-label="历史对话">
            <header className="side-heading">
              <span>历史对话</span>
              <span className="count">{state.sessions.length}</span>
            </header>
            <ul className="session-list">
              {sessions.map(({ id, title }) => (
                <li key={id} className="session-row">
                  <button
                    type="button"
                    className="session-open"
                    disabled={state.busy}
                    aria-current={
                      route === 'sessions' && state.history?.id === id ? 'true' : undefined
                    }
                    title={title}
                    onClick={() =>
                      void store
                        .action(() => store.openSession(id))
                        .then((opened) => {
                          if (opened) onSelectSession();
                        })
                    }
                  >
                    <MessageSquare aria-hidden="true" />
                    <span>{title}</span>
                  </button>
                  {route === 'sessions' && state.history?.id === id && (
                    <button
                      type="button"
                      className="session-delete"
                      title="删除对话"
                      aria-label={`删除对话 ${title}`}
                      disabled={state.busy}
                      onClick={(event) => {
                        event.stopPropagation();
                        if (window.confirm(`删除对话「${title}」？`))
                          void store.action(() => store.deleteSession());
                      }}
                    >
                      <Trash2 />
                    </button>
                  )}
                </li>
              ))}
            </ul>
            {!sessions.length && <p className="side-empty">还没有对话</p>}
          </section>
        ))}

      <div className="side-foot">
        <div className="project-row">
          <FolderOpen aria-hidden="true" />
          <select
            aria-label="项目"
            value={state.projectId ?? ''}
            disabled={state.busy || !state.projects.length}
            onChange={(event) => void store.action(() => store.openProject(event.target.value))}
          >
            {!state.projects.length && <option value="">暂无项目</option>}
            {state.projects.map(({ id, title }) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="icon-btn"
            title="新建项目"
            aria-label="新建项目"
            disabled={state.busy}
            onClick={() => setCreatingProject((open) => !open)}
          >
            <Plus />
          </button>
        </div>
        {creatingProject && (
          <form
            className="project-form"
            onSubmit={(event) => {
              event.preventDefault();
              const title = projectTitle.trim();
              if (!title) return;
              void store
                .action(() => store.createProject(title))
                .then((created) => {
                  if (created) {
                    setProjectTitle('');
                    setCreatingProject(false);
                  }
                });
            }}
          >
            <input
              aria-label="项目名称"
              placeholder="项目名称"
              maxLength={200}
              required
              value={projectTitle}
              onChange={(event) => setProjectTitle(event.target.value)}
            />
            <button type="submit" className="primary" disabled={state.busy || !projectTitle.trim()}>
              创建
            </button>
          </form>
        )}
        <button
          type="button"
          className="side-lock"
          aria-label="锁定工作区"
          title="锁定工作区"
          onClick={() => store.lock()}
        >
          <Lock aria-hidden="true" />
          <span>锁定工作区</span>
        </button>
      </div>
    </aside>
  );
}
