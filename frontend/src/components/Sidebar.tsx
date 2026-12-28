import {
  Archive,
  ArchiveRestore,
  Bot,
  Brain,
  CalendarClock,
  ChevronRight,
  FolderOpen,
  LibraryBig,
  Lock,
  MessageSquare,
  PanelLeft,
  Pencil,
  Pin,
  Plus,
  Puzzle,
  Search,
  Settings,
  Trash2,
  type LucideIcon,
} from 'lucide-react';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { Session } from '../contracts';
import type { Route } from '../routes';
import type { WorkspaceStore } from '../workspaceStore';
import { parseThread } from './Conversation';
import { SessionSearch } from './SessionSearch';

type State = ReturnType<WorkspaceStore['snapshot']>;
type GroupMode = 'project' | 'time';

const collapsedGroupsKey = 'agentic.sidebar.groups';
const groupModeKey = 'agentic.sidebar.grouping';
const outlineOpenKey = 'agentic.sidebar.outline';
const archivedGroup = '已归档';

function readOutlineOpen(): boolean {
  try {
    return localStorage.getItem(outlineOpenKey) !== 'false';
  } catch {
    return true;
  }
}

function readCollapsedGroups(): string[] {
  try {
    const raw = localStorage.getItem(collapsedGroupsKey);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string')
      : [];
  } catch {
    return [];
  }
}

function readGroupMode(): GroupMode {
  try {
    return localStorage.getItem(groupModeKey) === 'time' ? 'time' : 'project';
  } catch {
    return 'project';
  }
}

const day = 86_400_000;

/** Buckets follow the reader's wall clock, so the labels stay meaningful. */
function timeBucket(seconds: number): string {
  const date = new Date(seconds * 1000);
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  const elapsed = midnight.getTime() - new Date(date).setHours(0, 0, 0, 0);
  if (elapsed <= 0) return '今天';
  if (elapsed <= day) return '昨天';
  if (elapsed <= 7 * day) return '近 7 天';
  if (elapsed <= 30 * day) return '近 30 天';
  return '更早';
}

export interface NavItem {
  id: Route;
  label: string;
  icon: LucideIcon;
}

export const navigation: NavItem[] = [
  { id: 'schedules', label: '定时任务', icon: CalendarClock },
  { id: 'knowledge', label: '知识库', icon: LibraryBig },
  { id: 'artifacts', label: '产物', icon: Archive },
  { id: 'memory', label: '记忆', icon: Brain },
  { id: 'skills', label: '扩展', icon: Puzzle },
  { id: 'agents', label: '多智能体', icon: Bot },
];

const extensionRoutes: readonly Route[] = ['skills', 'connectors', 'plugins'];

export function Sidebar({
  state,
  store,
  route,
  onSelectSession,
  onSearchOpen,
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
  onSearchOpen?: (query: string, message?: number) => void;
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
  const [editingProject, setEditingProject] = useState<{ id: string; title: string } | null>(null);
  const [groupMode, setGroupMode] = useState<GroupMode>(readGroupMode);
  const [editing, setEditing] = useState<{ id: string; title: string } | null>(null);
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>(readCollapsedGroups);
  const [outlineOpen, setOutlineOpen] = useState(readOutlineOpen);
  const anchorTimer = useRef<number | undefined>(undefined);
  const searchInput = useRef<HTMLInputElement>(null);
  const focusSearch = useRef(false);
  const cancelEdit = useRef(false);
  const renameGuard = useRef<string | null>(null);
  const toggleLabel = collapsed ? '打开侧边栏' : '收起侧栏';
  const needle = query.trim();
  const sessions = state.sessions;
  const liveSessions = sessions.filter((session) => !session.archived);
  const archivedSessions = sessions.filter((session) => session.archived);
  const pinnedSessions = liveSessions.filter(({ id }) => pinned.includes(id));
  const unpinned = liveSessions.filter(({ id }) => !pinned.includes(id));
  const projectNames = new Map(state.projects.map(({ id, title }) => [id, title]));
  const groups: [string, Session[]][] = [];
  if (groupMode === 'time') {
    for (const bucket of ['今天', '昨天', '近 7 天', '近 30 天', '更早']) {
      const list = unpinned.filter((session) => timeBucket(session.updated_at) === bucket);
      if (list.length) groups.push([bucket, list]);
    }
  } else {
    const buckets = new Map<string, Session[]>();
    for (const session of unpinned) {
      const name = projectNames.get(session.project_id) ?? '其他';
      const list = buckets.get(name) ?? [];
      list.push(session);
      buckets.set(name, list);
    }
    groups.push(...buckets.entries());
  }
  const currentProject = state.projects.find(({ id }) => id === state.projectId);
  const activity = new Map<string, 'queued' | 'running' | 'paused'>();
  for (const task of state.tasks) {
    if (!task.session_id) continue;
    if (task.status === 'queued' || task.status === 'running' || task.status === 'paused')
      activity.set(task.session_id, task.status);
  }
  const badgeLabels = { queued: '排队', running: '运行中', paused: '待审批' } as const;

  const outlineItems = useMemo(() => {
    const items: { index: number; no: number; text: string }[] = [];
    for (const entry of parseThread(state.history?.history ?? [])) {
      if (entry.kind !== 'user') continue;
      items.push({ index: entry.index, no: items.length + 1, text: entry.text });
    }
    return items;
  }, [state.history]);

  const jumpToMessage = (index: number) => {
    const target = document.querySelector<HTMLElement>(`.thread-scroll [data-message="${index}"]`);
    if (!target) return;
    target.scrollIntoView({ block: 'start', behavior: 'auto' });
    target.classList.remove('msg-anchor');
    target.classList.add('msg-anchor');
    window.clearTimeout(anchorTimer.current);
    anchorTimer.current = window.setTimeout(() => {
      target.classList.remove('msg-anchor');
    }, 1600);
  };

  useEffect(() => {
    try {
      localStorage.setItem(outlineOpenKey, String(outlineOpen));
    } catch {
      // Storage can be unavailable; the toggle still works for this session.
    }
  }, [outlineOpen]);

  useEffect(() => {
    try {
      localStorage.setItem(collapsedGroupsKey, JSON.stringify(collapsedGroups));
    } catch {
      // Storage can be unavailable; collapse state still works for this session.
    }
  }, [collapsedGroups]);

  useEffect(() => {
    try {
      localStorage.setItem(groupModeKey, groupMode);
    } catch {
      // Grouping preference is best-effort for the same reason as collapsing.
    }
  }, [groupMode]);

  const toggleGroup = (name: string) => {
    setCollapsedGroups((current) =>
      current.includes(name) ? current.filter((item) => item !== name) : [...current, name],
    );
  };

  const commitRename = () => {
    if (!editing) return;
    if (cancelEdit.current) {
      cancelEdit.current = false;
      renameGuard.current = null;
      setEditing(null);
      return;
    }
    if (renameGuard.current === editing.id) return;
    renameGuard.current = editing.id;
    const value = editing.title.trim();
    const original = sessions.find((session) => session.id === editing.id)?.title;
    setEditing(null);
    if (value && value !== original)
      void store.action(() => store.renameSession(editing.id, value));
  };
  useLayoutEffect(() => {
    if (!collapsed && focusSearch.current) {
      focusSearch.current = false;
      searchInput.current?.focus();
    }
  }, [collapsed]);

  const renderRow = ({ id, title, archived }: Session) => {
    const status = activity.get(id);
    const active = route === 'sessions' && state.history?.id === id;
    const archiveLabel = archived ? `取消归档 ${title}` : `归档 ${title}`;
    return (
      <li
        key={id}
        className="session-row"
        data-active={active || undefined}
        data-archived={archived || undefined}
      >
        {editing?.id === id ? (
          <form
            className="session-edit"
            onSubmit={(event) => {
              event.preventDefault();
              commitRename();
            }}
          >
            <input
              autoFocus
              aria-label={`重命名 ${title}`}
              value={editing.title}
              maxLength={200}
              onChange={(event) => setEditing({ id, title: event.target.value })}
              onBlur={commitRename}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.stopPropagation();
                  cancelEdit.current = true;
                  setEditing(null);
                }
              }}
            />
          </form>
        ) : (
          <button
            type="button"
            className="session-open"
            disabled={state.busy}
            aria-current={active ? 'true' : undefined}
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
            {status && (
              <span className="session-badge" data-status={status}>
                {badgeLabels[status]}
              </span>
            )}
          </button>
        )}
        {editing?.id !== id && (
          <>
            <button
              type="button"
              className="session-rename"
              title="重命名对话"
              aria-label={`重命名对话 ${title}`}
              disabled={state.busy}
              onClick={(event) => {
                event.stopPropagation();
                renameGuard.current = null;
                setEditing({ id, title });
              }}
            >
              <Pencil aria-hidden="true" />
            </button>
            <button
              type="button"
              className="session-archive"
              title={archived ? '取消归档对话' : '归档对话'}
              aria-label={archiveLabel}
              aria-pressed={archived || undefined}
              disabled={state.busy}
              onClick={(event) => {
                event.stopPropagation();
                void store.action(() => store.archiveSession(id, !archived));
              }}
            >
              {archived ? <ArchiveRestore /> : <Archive />}
            </button>
            {!archived && (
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
            )}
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
          </>
        )}
      </li>
    );
  };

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
            placeholder="搜索对话..."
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
            aria-label={label}
            aria-current={
              route === id || (id === 'skills' && extensionRoutes.includes(route))
                ? 'page'
                : undefined
            }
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
            onOpen={(keyword, message) => {
              setQuery('');
              onSelectSession();
              onSearchOpen?.(keyword, message);
            }}
          />
        ) : (
          <section className="side-history" aria-label="历史对话">
            {outlineItems.length >= 5 && (
              <section
                className="side-outline"
                aria-label="本对话目录"
                data-open={outlineOpen ? 'true' : 'false'}
              >
                <header className="side-group-heading side-outline-heading">
                  <button
                    type="button"
                    className="side-group-toggle"
                    aria-expanded={outlineOpen}
                    title={outlineOpen ? '收起本对话目录' : '展开本对话目录'}
                    onClick={() => setOutlineOpen((open) => !open)}
                  >
                    <ChevronRight aria-hidden="true" />
                    <span>本对话</span>
                  </button>
                  <span className="count">{outlineItems.length}</span>
                </header>
                {outlineOpen && (
                  <ol className="side-outline-list">
                    {outlineItems.map((item) => (
                      <li key={item.index}>
                        <button
                          type="button"
                          className="side-outline-item"
                          title={item.text}
                          onClick={() => jumpToMessage(item.index)}
                        >
                          <span className="side-outline-no">{item.no}</span>
                          <span>{item.text}</span>
                        </button>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            )}
            {pinnedSessions.length > 0 && (
              <div className="side-group">
                <header className="side-group-heading">
                  <span>置顶</span>
                  <span className="count">{pinnedSessions.length}</span>
                </header>
                <ul className="session-list">{pinnedSessions.map(renderRow)}</ul>
              </div>
            )}
            <header className="side-heading">
              <span>对话</span>
              <span className="side-heading-tools">
                <button
                  type="button"
                  className="side-mode"
                  aria-label="按项目分组"
                  aria-pressed={groupMode === 'project'}
                  onClick={() => setGroupMode('project')}
                >
                  项目
                </button>
                <button
                  type="button"
                  className="side-mode"
                  aria-label="按时间分组"
                  aria-pressed={groupMode === 'time'}
                  onClick={() => setGroupMode('time')}
                >
                  时间
                </button>
                <span className="count">{liveSessions.length}</span>
              </span>
            </header>
            <div className="side-groups">
              {groups.map(([name, list]) => {
                const closed = collapsedGroups.includes(name);
                return (
                  <div className="side-group" key={name} data-collapsed={closed || undefined}>
                    <header className="side-group-heading">
                      <button
                        type="button"
                        className="side-group-toggle"
                        aria-expanded={!closed}
                        title={closed ? `展开「${name}」` : `收起「${name}」`}
                        onClick={() => toggleGroup(name)}
                      >
                        <ChevronRight aria-hidden="true" />
                        <span>{name}</span>
                      </button>
                      <span className="count">{list.length}</span>
                    </header>
                    {!closed && <ul className="session-list">{list.map(renderRow)}</ul>}
                  </div>
                );
              })}
            </div>
            {archivedSessions.length > 0 && (
              <div
                className="side-group side-archived"
                data-collapsed={collapsedGroups.includes(archivedGroup) || undefined}
              >
                <header className="side-group-heading">
                  <button
                    type="button"
                    className="side-group-toggle"
                    aria-expanded={!collapsedGroups.includes(archivedGroup)}
                    title={
                      collapsedGroups.includes(archivedGroup)
                        ? `展开「${archivedGroup}」`
                        : `收起「${archivedGroup}」`
                    }
                    onClick={() => toggleGroup(archivedGroup)}
                  >
                    <ChevronRight aria-hidden="true" />
                    <span>{archivedGroup}</span>
                  </button>
                  <span className="count">{archivedSessions.length}</span>
                </header>
                {!collapsedGroups.includes(archivedGroup) && (
                  <ul className="session-list">{archivedSessions.map(renderRow)}</ul>
                )}
              </div>
            )}
            {!liveSessions.length && <p className="side-empty">还没有对话</p>}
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
          {currentProject && (
            <>
              <button
                type="button"
                className="icon-btn"
                title="重命名项目"
                aria-label={`重命名项目 ${currentProject.title}`}
                disabled={state.busy}
                onClick={() => {
                  setCreatingProject(false);
                  setEditingProject({ id: currentProject.id, title: currentProject.title });
                }}
              >
                <Pencil />
              </button>
              <button
                type="button"
                className="icon-btn"
                title="删除项目"
                aria-label={`删除项目 ${currentProject.title}`}
                disabled={state.busy}
                onClick={() =>
                  onConfirm({
                    title: `删除项目「${currentProject.title}」？`,
                    description: '项目下的全部对话与历史版本会一并删除，且无法恢复。',
                    confirmLabel: '删除项目',
                    destructive: true,
                    onConfirm: () => store.deleteProject(currentProject.id),
                  })
                }
              >
                <Trash2 />
              </button>
            </>
          )}
        </div>
        {editingProject && (
          <form
            className="project-form"
            onSubmit={(event) => {
              event.preventDefault();
              const title = editingProject.title.trim();
              if (!title) return;
              const { id } = editingProject;
              setEditingProject(null);
              void store.action(() => store.renameProject(id, title));
            }}
          >
            <input
              autoFocus
              aria-label="项目新名称"
              maxLength={200}
              required
              value={editingProject.title}
              onChange={(event) =>
                setEditingProject({ id: editingProject.id, title: event.target.value })
              }
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.stopPropagation();
                  setEditingProject(null);
                }
              }}
            />
            <button
              type="submit"
              className="primary"
              disabled={state.busy || !editingProject.title.trim()}
            >
              保存
            </button>
          </form>
        )}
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
      </div>
    </aside>
  );
}
