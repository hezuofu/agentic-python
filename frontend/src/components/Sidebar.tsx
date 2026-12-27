import {
  Archive,
  Bot,
  Brain,
  Clock,
  FolderOpen,
  Lock,
  MessageSquare,
  PanelLeft,
  Pin,
  Plug,
  Plus,
  Puzzle,
  Search,
  Settings,
  Trash2,
  type LucideIcon,
} from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import type { Project } from '../contracts';
import type { Route } from '../routes';
import type { WorkspaceStore } from '../workspaceStore';
import { SessionSearch } from './SessionSearch';

type State = ReturnType<WorkspaceStore['snapshot']>;

export interface NavItem {
  id: Route;
  label: string;
  icon: LucideIcon;
}

export const navigation: NavItem[] = [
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
  connected,
  onToggle,
  onNavigate,
  onNewChat,
  pinned,
  onTogglePin,
  onConfirm,
  onConnect,
}: {
  state: State;
  store: WorkspaceStore;
  route: Route;
  onSelectSession: () => void;
  collapsed: boolean;
  connected: boolean;
  onToggle: () => void;
  onNavigate: () => void;
  onNewChat: () => void;
  pinned: string[];
  onTogglePin: (id: string) => void;
  onConfirm: (request: {
    title: string;
    description?: string;
    confirmLabel?: string;
    destructive?: boolean;
    onConfirm: () => void | Promise<void>;
  }) => void;
  onConnect: () => void;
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
  const pinnedSessions = sessions.filter(({ id }) => pinned.includes(id));
  const unpinned = sessions.filter(({ id }) => !pinned.includes(id));
  const projectNames = new Map(state.projects.map(({ id, title }) => [id, title]));
  const groups = new Map<string, Project[]>();
  for (const session of unpinned) {
    const name = projectNames.get(session.project_id) ?? '其他';
    const list = groups.get(name) ?? [];
    list.push(session);
    groups.set(name, list);
  }
  useLayoutEffect(() => {
    if (!collapsed && focusSearch.current) {
      focusSearch.current = false;
      searchInput.current?.focus();
    }
  }, [collapsed]);

  const renderRow = ({ id, title }: Project) => (
    <li key={id} className="session-row">
      <button
        type="button"
        className="session-open"
        disabled={state.busy}
        aria-current={route === 'sessions' && state.history?.id === id ? 'true' : undefined}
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
      <button
        type="button"
        className="session-pin"
        title={pinned.includes(id) ? '取消置顶' : '置顶对话'}
        aria-label={pinned.includes(id) ? `取消置顶 ${title}` : `置顶 ${title}`}
        aria-pressed={pinned.includes(id)}
        disabled={state.busy}
        onClick={(event) => {
          event.stopPropagation();
          onTogglePin(id);
        }}
      >
        <Pin aria-hidden="true" />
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
            onConfirm({
              title: `删除对话「${title}」？`,
              description: '该操作会删除服务端会话与其历史记录。',
              confirmLabel: '删除',
              destructive: true,
              onConfirm: () => store.deleteSession(id),
            });
          }}
        >
          <Trash2 />
        </button>
      )}
    </li>
  );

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
        onClick={connected ? onNewChat : onConnect}
        disabled={connected && state.busy}
        aria-label="新对话"
        title={connected ? '新对话' : '请先连接'}
      >
        <Plus aria-hidden="true" />
        <span>新对话</span>
        {connected && <kbd>Ctrl ⇧ N</kbd>}
      </button>

      {!connected && (
        <button type="button" className="side-connect-cta" onClick={onConnect}>
          <Lock aria-hidden="true" />
          <span>连接以解锁全部功能</span>
        </button>
      )}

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
            placeholder="Search sessions..."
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
            href={connected ? `#/${id}` : undefined}
            className="side-link"
            data-disabled={!connected || undefined}
            title={collapsed ? label : undefined}
            aria-label={
              collapsed && id === 'tasks' && awaiting > 0
                ? `${label}，${awaiting} 个任务等待审批`
                : label
            }
            aria-current={route === id ? 'page' : undefined}
            onClick={(event) => {
              if (!connected) {
                event.preventDefault();
                onConnect();
                return;
              }
              onNavigate();
            }}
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
            {pinnedSessions.length > 0 && (
              <div className="side-group">
                <header className="side-group-heading">
                  <span>PINNED</span>
                  <span className="count">{pinnedSessions.length}</span>
                </header>
                <ul className="session-list">{pinnedSessions.map(renderRow)}</ul>
              </div>
            )}
            <header className="side-heading">
              <span>SESSIONS</span>
              <span className="count">{sessions.length}</span>
            </header>
            <div className="side-groups">
              {[...groups.entries()].map(([name, list]) => (
                <div className="side-group" key={name}>
                  <header className="side-group-heading">
                    <span>{name}</span>
                    <span className="count">{list.length}</span>
                  </header>
                  <ul className="session-list">{list.map(renderRow)}</ul>
                </div>
              ))}
            </div>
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
        {!collapsed && (
          <a
            href="#/settings"
            className="side-link side-settings"
            aria-current={route === 'settings' ? 'page' : undefined}
            onClick={onNavigate}
          >
            <Settings aria-hidden="true" />
            <span>设置</span>
          </a>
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
