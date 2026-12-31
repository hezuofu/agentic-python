import {
  Activity,
  BookPlus,
  Copy,
  Download,
  ExternalLink,
  FileText,
  Files,
  GitBranch,
  GitCompare,
  Image as ImageIcon,
  Inbox,
  Info,
  LoaderCircle,
  Plus,
  RefreshCw,
  TerminalSquare,
  X,
} from 'lucide-react';
import { Fragment, memo, useEffect, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import type { Artifact, Result } from '../contracts';
import type { DiffRow } from '../sessiondiff';
import { conversationDiff } from '../sessiondiff';
import { downloadText } from '../transcript';
import { display } from '../workspaceStore';
import type { PendingAttachment, WorkspaceStore } from '../workspaceStore';
import { ArtifactBody, artifactKind } from './ArtifactBody';
import { FileBrowser } from './FileBrowser';
import { GitPanel } from './GitPanel';

type State = ReturnType<WorkspaceStore['snapshot']>;
type DetailView = 'overview' | 'artifacts' | 'run' | 'versions' | 'logs' | 'files' | 'git';
type ResultTab = { id: string; kind: DetailView | 'blank'; label: string };

const defaultTabs: ResultTab[] = [
  { id: 'overview', kind: 'overview', label: '概览' },
  { id: 'artifacts', kind: 'artifacts', label: '产物' },
  { id: 'run', kind: 'run', label: '运行' },
  { id: 'versions', kind: 'versions', label: '版本' },
  { id: 'logs', kind: 'logs', label: '日志' },
  { id: 'files', kind: 'files', label: '文件' },
  { id: 'git', kind: 'git', label: 'Git' },
];

const addableKinds: DetailView[] = [
  'overview',
  'artifacts',
  'files',
  'git',
  'run',
  'versions',
  'logs',
];

const tabLabels: Record<DetailView | 'blank', string> = {
  overview: '概览',
  artifacts: '产物',
  files: '文件',
  git: 'Git',
  run: '运行',
  versions: '版本',
  logs: '日志',
  blank: '新标签页',
};

const tabsKey = 'agentic.inspector.tabs';
const activeKey = 'agentic.inspector.tab';
const widthKey = 'agentic.inspector.width';

const knownKinds = new Set<string>([...addableKinds, 'blank']);

function readTabs(): ResultTab[] {
  try {
    const raw = localStorage.getItem(tabsKey);
    if (!raw) return defaultTabs;
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return defaultTabs;
    const tabs: ResultTab[] = [];
    for (const item of parsed) {
      if (!item || typeof item !== 'object') continue;
      const record = item as Record<string, unknown>;
      const { id, kind, label } = record;
      if (typeof id !== 'string' || typeof kind !== 'string' || typeof label !== 'string') continue;
      if (!knownKinds.has(kind)) continue;
      if (tabs.some((tab) => tab.id === id)) continue;
      tabs.push({ id, kind: kind as ResultTab['kind'], label });
    }
    return tabs.length ? tabs : defaultTabs;
  } catch {
    return defaultTabs;
  }
}

function readActive(): string | undefined {
  try {
    return localStorage.getItem(activeKey) ?? undefined;
  } catch {
    return undefined;
  }
}

function readWidth(): number | undefined {
  try {
    const value = Number(localStorage.getItem(widthKey));
    return Number.isFinite(value) && value >= 280 ? value : undefined;
  } catch {
    return undefined;
  }
}

function remember(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage can be unavailable; the panel still works for this session.
  }
}

const metricLabels: Record<string, string> = {
  input_tokens: '输入 tokens',
  output_tokens: '输出 tokens',
  turns: '轮次',
  tool_calls: '工具调用',
  retries: '重试',
};

function formatSize(size: number) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function Metrics({ result }: { result?: Result }) {
  const rows: [string, string][] = Object.entries(result?.usage ?? {}).map(([key, value]) => [
    metricLabels[key] ?? key.replaceAll('_', ' '),
    value.toLocaleString(),
  ]);
  const input = result?.context?.['agentic.context.estimated_input_tokens'];
  const limit = result?.context?.['agentic.context.input_limit'];
  const cost = result?.estimated_cost_usd;
  if (typeof input === 'number')
    rows.push([
      '上下文估算',
      typeof limit === 'number'
        ? `${input.toLocaleString()} / ${limit.toLocaleString()}`
        : String(input),
    ]);
  if (cost != null)
    rows.push([
      '预估费用',
      new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        maximumFractionDigits: 6,
      }).format(cost),
    ]);
  return (
    <section className="panel">
      <h2>用量与上下文</h2>
      {rows.length ? (
        <dl className="metrics">
          {rows.map(([key, value]) => (
            <Fragment key={key}>
              <dt>{key}</dt>
              <dd>{value}</dd>
            </Fragment>
          ))}
        </dl>
      ) : (
        <p className="muted small">运行结束后显示用量</p>
      )}
      {typeof input === 'number' && typeof limit === 'number' && limit > 0 && (
        <div className="context-meter" aria-label="上下文占用">
          <span style={{ width: `${Math.min(100, (input / limit) * 100)}%` }} />
        </div>
      )}
    </section>
  );
}

function ArtifactPreview({
  artifact,
  store,
  onNotice,
}: {
  artifact: Artifact;
  store: WorkspaceStore;
  onNotice?: (text: string) => void;
}) {
  const [content, setContent] = useState<{
    src: string;
    image?: boolean;
    text?: string;
    error?: boolean;
  }>();
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let disposed = false;
    let url: string | undefined;
    const load = async () => {
      const response = await store.preview(artifact);
      if (artifact.media_type === 'image/png' || artifact.media_type === 'image/jpeg') {
        const blob = await response.blob();
        if (disposed) return;
        url = URL.createObjectURL(blob.slice(0, blob.size, artifact.media_type));
        setContent({ src: url, image: true });
      } else {
        const source = await response.text();
        if (!disposed) setContent({ src: source, text: source });
      }
    };
    void load().catch(() => {
      if (!disposed) setContent({ src: '无法预览该产物', error: true });
    });
    return () => {
      disposed = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [artifact, store]);

  const copy = async () => {
    if (content?.text == null) return;
    try {
      await navigator.clipboard.writeText(content.text);
      onNotice?.('已复制产物正文');
    } catch {
      onNotice?.('当前环境不支持复制');
    }
  };

  const download = () => {
    if (!content || content.error) return;
    if (content.image) {
      const anchor = document.createElement('a');
      anchor.href = content.src;
      anchor.download = artifact.name;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      return;
    }
    if (content.text != null) downloadText(artifact.name, artifact.media_type, content.text);
  };

  const saveToKnowledge = () => {
    if (content?.text == null || saving) return;
    setSaving(true);
    store.client
      .createKnowledgeDocument({
        name: artifact.name.slice(0, 200),
        content: content.text.slice(0, 200_000),
      })
      .then(
        () => onNotice?.(`已把「${artifact.name}」存入知识库`),
        () => onNotice?.('存入知识库失败，请稍后重试'),
      )
      .finally(() => setSaving(false));
  };

  const kind = artifactKind(artifact.name, artifact.media_type);

  return (
    <div className="preview">
      <div className="preview-actions">
        {content?.text != null && (
          <button
            type="button"
            className="icon-btn"
            aria-label="复制产物正文"
            title="复制产物正文"
            onClick={() => void copy()}
          >
            <Copy />
          </button>
        )}
        <button
          type="button"
          className="icon-btn"
          aria-label="下载产物"
          title="下载产物"
          disabled={!content || content.error}
          onClick={download}
        >
          <Download />
        </button>
        {content?.text != null && (
          <button
            type="button"
            className="icon-btn"
            aria-label="存入知识库"
            title="存入知识库"
            disabled={saving}
            onClick={saveToKnowledge}
          >
            {saving ? <LoaderCircle className="spin" /> : <BookPlus />}
          </button>
        )}
      </div>
      {!content ? (
        <p className="muted small">正在加载预览…</p>
      ) : content.error ? (
        <p className="muted small">{content.src}</p>
      ) : content.image ? (
        <img src={content.src} alt={artifact.name} />
      ) : (
        <ArtifactBody kind={kind} name={artifact.name} text={content.text ?? content.src} />
      )}
    </div>
  );
}

function ArtifactList({
  state,
  activeId,
  onSelect,
}: {
  state: State;
  activeId?: string;
  onSelect: (id: string) => void;
}) {
  if (!state.artifacts.length) return <p className="muted small">暂无产物</p>;
  return (
    <ul className="artifact-list">
      {state.artifacts.map((item) => {
        const Icon =
          item.media_type === 'image/png' || item.media_type === 'image/jpeg'
            ? ImageIcon
            : FileText;
        return (
          <li key={item.id}>
            <button
              type="button"
              className="artifact-row"
              title={item.uri ?? undefined}
              aria-current={activeId === item.id ? 'true' : undefined}
              onClick={() => onSelect(item.id)}
            >
              <Icon aria-hidden="true" />
              <span className="artifact-name">{item.name}</span>
              <span className="muted small">{formatSize(item.size)}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function logLines(state: State): string[] {
  return [
    ...(state.run?.trace ?? []).map((step) => `[${step.state}] ${step.kind}: ${step.label}`),
    ...state.steps.map((step) => `[step ${step.turn}] ${step.agent}`),
    ...(state.run?.result ? ['[result]', display(state.run.result.output)] : []),
    ...(state.run?.status ? `[status] ${state.run.status}` : []),
  ];
}

function TraceLog({
  state,
  follow,
  onNotice,
}: {
  state: State;
  follow: boolean;
  onNotice?: (text: string) => void;
}) {
  const lines = logLines(state);
  const body = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const element = body.current;
    if (!element || !follow) return;
    element.scrollTop = element.scrollHeight;
  }, [follow, lines.length]);
  if (!lines.length)
    return (
      <div className="empty-state">
        <TerminalSquare aria-hidden="true" />
        <h3>等待运行事件</h3>
        <p>运行开始后，工具调用与智能体切换会显示在这里</p>
      </div>
    );
  const copyAll = async () => {
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      onNotice?.('已复制运行日志');
    } catch {
      onNotice?.('当前环境不支持复制');
    }
  };
  return (
    <div className="log-block">
      <div className="log-actions">
        <button
          type="button"
          className="icon-btn"
          aria-label="复制日志"
          title="复制日志"
          onClick={() => void copyAll()}
        >
          <Copy />
        </button>
        <button
          type="button"
          className="icon-btn"
          aria-label="下载日志"
          title="下载日志"
          onClick={() => downloadText('run.log', 'text/plain', `${lines.join('\n')}\n`)}
        >
          <Download />
        </button>
        <span className="log-follow-state">{follow ? '自动滚动中' : '已暂停自动滚动'}</span>
      </div>
      <pre className="terminal-lines" ref={body}>
        {lines.map((line, index) => (
          <div key={index}>{line}</div>
        ))}
      </pre>
    </div>
  );
}

function Overview({ state }: { state: State }) {
  const history = state.history;
  if (!history) return <p className="muted small">选择一个对话查看概览</p>;
  const project = state.projects.find((item) => item.id === history.project_id);
  const users = history.history.filter((message) => message.role === 'user').length;
  const replies = history.history.filter((message) => message.role === 'assistant').length;
  const rows: [string, string][] = [
    ['标题', history.title],
    ['项目', project?.title ?? '未归属'],
    ['会话', history.id.slice(0, 8)],
    ['当前版本', `v${history.version}`],
    ['消息', `${users} 条提问 · ${replies} 条回复`],
    ['版本数', `${state.versions.length}`],
    ['运行检查点', `${state.steps.length}`],
    ['产物', `${state.artifacts.length}`],
    ['运行状态', state.run?.status ?? state.task?.status ?? '空闲'],
  ];
  return (
    <section className="panel">
      <h2>会话概览</h2>
      <dl className="metrics">
        {rows.map(([key, value]) => (
          <Fragment key={key}>
            <dt>{key}</dt>
            <dd title={value}>{value}</dd>
          </Fragment>
        ))}
      </dl>
    </section>
  );
}

function VersionsPanel({ state, store }: { state: State; store: WorkspaceStore }) {
  const [turn, selectTurn] = useState<number>();
  const [base, setBase] = useState<number>();
  const [target, setTarget] = useState<number>();
  const [rows, setRows] = useState<DiffRow[]>();
  const [error, setError] = useState('');
  const history = state.history;
  const selectedTurn = state.steps.some((step) => step.turn === turn) ? turn : state.steps[0]?.turn;

  useEffect(() => {
    if (!state.versions.length) {
      setBase(undefined);
      setTarget(undefined);
      return;
    }
    const current = state.version ?? state.versions[state.versions.length - 1].version;
    const index = state.versions.findIndex((item) => item.version === current);
    setTarget(current);
    setBase(state.versions[Math.max(0, index - 1)].version);
  }, [history?.id, state.version, state.versions]);

  useEffect(() => {
    if (!history || base === undefined || target === undefined || base === target) {
      setRows(undefined);
      return;
    }
    let disposed = false;
    const client = store.client;
    setError('');
    Promise.all([client.history(history.id, base), client.history(history.id, target)])
      .then(([before, after]) => {
        if (!disposed) setRows(conversationDiff(before.history, after.history));
      })
      .catch((failure: unknown) => {
        if (disposed) return;
        setRows(undefined);
        setError(failure instanceof Error ? failure.message : '读取版本内容失败');
      });
    return () => {
      disposed = true;
    };
  }, [base, history, store, target]);

  const branch = (stepTo?: number) => {
    const title = window
      .prompt('分支标题', `${state.history?.title ?? ''} 分支`.slice(0, 200))
      ?.trim();
    if (title) void store.action(() => store.branch(title, stepTo));
  };

  if (!history)
    return (
      <section className="panel">
        <h2>检查点</h2>
        <p className="muted small">开始对话后可使用检查点与分支</p>
      </section>
    );

  return (
    <>
      <section className="panel">
        <h2>检查点</h2>
        <ul className="version-list" aria-label="版本列表">
          {state.versions.map(({ version, run_id }) => (
            <li key={version}>
              <button
                type="button"
                aria-pressed={state.version === version}
                disabled={state.busy}
                onClick={() => void store.action(() => store.inspectVersion(version, true))}
              >
                <span>版本 {version}</span>
                <span className="muted small" aria-hidden="true">
                  {run_id ? run_id.slice(0, 8) : '无运行'}
                </span>
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="ghost-btn block"
          disabled={state.busy || state.version === undefined}
          onClick={() => branch()}
        >
          <GitBranch /> 分支此版本
        </button>
        <label htmlFor="steps">运行检查点</label>
        <select
          id="steps"
          value={selectedTurn ?? ''}
          disabled={state.busy || !state.steps.length}
          onChange={(event) => selectTurn(Number(event.target.value))}
        >
          {!state.steps.length && <option value="">暂无检查点</option>}
          {state.steps.map(({ turn: value, agent }) => (
            <option key={value} value={value}>
              第 {value} 轮 · {agent}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="ghost-btn block"
          disabled={state.busy || selectedTurn === undefined}
          onClick={() => branch(selectedTurn)}
        >
          <GitBranch /> 从检查点分支并继续
        </button>
      </section>

      <section className="panel">
        <h2>版本对比</h2>
        {state.versions.length < 2 ? (
          <p className="muted small">至少两个版本才能对比</p>
        ) : (
          <>
            <div className="version-compare">
              <label>
                基线
                <select
                  aria-label="基线版本"
                  value={base ?? ''}
                  onChange={(event) => setBase(Number(event.target.value))}
                >
                  {state.versions.map(({ version }) => (
                    <option key={version} value={version}>
                      版本 {version}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                对比
                <select
                  aria-label="对比版本"
                  value={target ?? ''}
                  onChange={(event) => setTarget(Number(event.target.value))}
                >
                  {state.versions.map(({ version }) => (
                    <option key={version} value={version}>
                      版本 {version}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {error && (
              <p className="muted small" role="status">
                {error}
              </p>
            )}
            {base === target && <p className="muted small">两个版本相同，没有差异</p>}
            {rows && (
              <ul className="version-diff" aria-label="版本差异">
                {rows.map((row, index) => (
                  <li key={index} data-kind={row.kind}>
                    {row.kind === 'gap' ? (
                      <span className="muted small">{row.label}</span>
                    ) : (
                      <>
                        <span className="diff-role">{row.role}</span>
                        <span className="diff-text">{row.text}</span>
                      </>
                    )}
                  </li>
                ))}
                {!rows.length && <li data-kind="gap">两个版本消息完全一致</li>}
              </ul>
            )}
          </>
        )}
      </section>
    </>
  );
}

type InspectorProps = {
  state: State;
  store: WorkspaceStore;
  artifactPage?: boolean;
  onClose?: () => void;
  focusArtifact?: { id: string; seq: number };
  onNotice?: (text: string) => void;
  onUseAttachment?: (file: PendingAttachment) => void;
};

/**
 * The inspector never reads the streaming transcript, so stream frames that
 * only append text must not re-render (or re-diff) the whole side panel.
 */
function inspectorPropsEqual(previous: InspectorProps, next: InspectorProps): boolean {
  if (
    previous.artifactPage !== next.artifactPage ||
    previous.focusArtifact !== next.focusArtifact ||
    previous.onClose !== next.onClose ||
    previous.onNotice !== next.onNotice ||
    previous.onUseAttachment !== next.onUseAttachment ||
    previous.store !== next.store
  ) {
    return false;
  }
  const a = previous.state;
  const b = next.state;
  return (
    a.artifacts === b.artifacts &&
    a.busy === b.busy &&
    a.history === b.history &&
    a.projects === b.projects &&
    a.steps === b.steps &&
    a.task === b.task &&
    a.version === b.version &&
    a.versions === b.versions &&
    a.run?.id === b.run?.id &&
    a.run?.status === b.run?.status &&
    a.run?.trace === b.run?.trace &&
    a.run?.result === b.run?.result
  );
}

function InspectorPanel({
  state,
  store,
  artifactPage = false,
  onClose,
  focusArtifact,
  onNotice,
  onUseAttachment,
}: InspectorProps) {
  const [artifactId, selectArtifact] = useState<string>();
  const [filesSeed, setFilesSeed] = useState<{ path: string; seq: number }>();
  const [tabs, setTabs] = useState<ResultTab[]>(readTabs);
  const [activeTab, setActiveTab] = useState<string>(() => {
    const stored = readActive();
    const list = readTabs();
    if (stored && list.some((tab) => tab.id === stored)) return stored;
    return list.some((tab) => tab.id === 'run') ? 'run' : list[0].id;
  });
  const [menuOpen, setMenuOpen] = useState(false);
  const [follow, setFollow] = useState(true);
  const [width, setWidth] = useState<number | undefined>(readWidth);
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{ x: number; width: number } | null>(null);
  const panel = useRef<HTMLElement>(null);

  useEffect(() => {
    remember(tabsKey, JSON.stringify(tabs));
  }, [tabs]);
  useEffect(() => {
    remember(activeKey, activeTab);
  }, [activeTab]);
  useEffect(() => {
    if (!tabs.some((tab) => tab.id === activeTab)) setActiveTab(tabs[0]?.id ?? 'run');
  }, [activeTab, tabs]);
  useEffect(() => {
    if (!focusArtifact) return;
    setActiveTab('artifacts');
    selectArtifact(focusArtifact.id);
  }, [focusArtifact]);

  const view = tabs.find((tab) => tab.id === activeTab)?.kind ?? 'run';
  const artifact = state.artifacts.find(({ id }) => id === artifactId) ?? state.artifacts[0];

  const tabIcons: Record<DetailView | 'blank', typeof FileText> = {
    overview: Info,
    artifacts: FileText,
    files: Files,
    git: GitCompare,
    run: Activity,
    versions: GitBranch,
    logs: TerminalSquare,
    blank: Inbox,
  };

  const openTab = (kind: DetailView | 'blank') => {
    setMenuOpen(false);
    const existing = tabs.find((tab) => tab.kind === kind);
    if (existing) {
      setActiveTab(existing.id);
      return;
    }
    const id = kind === 'blank' ? `blank-${Date.now()}` : kind;
    setTabs((current) => [...current, { id, kind, label: tabLabels[kind] }]);
    setActiveTab(id);
  };

  const closeTab = (id: string) => {
    setTabs((current) => {
      if (current.length <= 1) return current;
      const index = current.findIndex((tab) => tab.id === id);
      const next = current.filter((tab) => tab.id !== id);
      if (activeTab === id) setActiveTab(next[Math.max(0, index - 1)].id);
      return next;
    });
  };

  const openWorkspaceFile = (path: string) => {
    setMenuOpen(false);
    setFilesSeed({ path, seq: Date.now() });
    const existing = tabs.find((tab) => tab.kind === 'files');
    if (existing) setActiveTab(existing.id);
    else openTab('files');
  };

  const copyPath = async (name: string) => {
    try {
      await navigator.clipboard.writeText(name);
      onNotice?.('已复制文件名');
    } catch {
      onNotice?.('当前环境不支持复制');
    }
  };

  const startDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!onClose) return;
    event.preventDefault();
    const start = panel.current?.getBoundingClientRect().width ?? width ?? 400;
    drag.current = { x: event.clientX, width: start };
    setDragging(true);
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const moveDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    if (!current) return;
    const ceiling = Math.max(320, window.innerWidth * 0.72);
    const next = Math.min(Math.max(current.width + (current.x - event.clientX), 300), ceiling);
    setWidth(Math.round(next));
  };

  const endDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    drag.current = null;
    setDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId);
    if (width) remember(widthKey, String(width));
  };

  const title =
    view === 'artifacts'
      ? (artifact?.name ?? '产物')
      : view === 'overview'
        ? (state.history?.title ?? '会话概览')
        : view === 'run'
          ? '运行概览'
          : view === 'versions'
            ? '检查点'
            : view === 'logs'
              ? '运行日志'
              : view === 'files'
                ? '工作区文件'
                : view === 'git'
                  ? 'Git 变动'
                  : '新标签页';

  if (artifactPage) {
    const hasArtifacts = state.artifacts.length > 0;
    return (
      <main className="page artifacts-page">
        <header className="page-head">
          <div>
            <h1>产物</h1>
            <p className="muted">
              {state.history
                ? `${state.history.title} · ${state.artifacts.length} 个文件`
                : '选择一个对话查看产物'}
            </p>
          </div>
          {state.version !== undefined && (
            <button
              type="button"
              className="icon-btn"
              title="刷新产物"
              aria-label="刷新产物"
              onClick={() => {
                const version = state.version;
                if (version !== undefined) {
                  void store.action(() => store.inspectVersion(version, false, true), false);
                }
              }}
            >
              <RefreshCw />
            </button>
          )}
        </header>
        {!hasArtifacts ? (
          <div className="empty-state artifacts-empty">
            <Inbox aria-hidden="true" />
            <h3>{state.history ? '这次对话还没有生成文件' : '还没有可预览的内容'}</h3>
            <p>
              在对话中让 Agent
              写文件、生成页面或表格，运行产出会在这里汇总预览，也可以一键存入知识库。
            </p>
            <a className="primary" href="#/sessions">
              去对话生成产物
            </a>
          </div>
        ) : (
          <div className="artifacts-layout">
            <section className="panel artifact-index">
              <h2>文件</h2>
              <ArtifactList state={state} activeId={artifact?.id} onSelect={selectArtifact} />
            </section>
            <section className="panel artifact-view" aria-label="产物预览">
              {artifact ? (
                <>
                  <header className="artifact-view-head">
                    <h2>{artifact.name}</h2>
                    <span className="muted small">
                      {artifact.media_type} · {formatSize(artifact.size)}
                    </span>
                  </header>
                  <ArtifactPreview
                    key={artifact.id}
                    artifact={artifact}
                    store={store}
                    onNotice={onNotice}
                  />
                </>
              ) : (
                <div className="empty-state">
                  <Inbox />
                  <p>运行产出会显示在这里</p>
                </div>
              )}
            </section>
          </div>
        )}
      </main>
    );
  }

  return (
    <aside
      className={`inspector${onClose ? ' conversation-inspector' : ''}${dragging ? ' dragging' : ''}`}
      aria-label="运行详情"
      ref={panel}
      style={width ? { width: `${width}px` } : undefined}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && onClose) {
          event.stopPropagation();
          onClose();
        }
      }}
    >
      {onClose && (
        <div
          className="inspector-resizer"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整面板宽度"
          onPointerDown={startDrag}
          onPointerMove={moveDrag}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
        />
      )}

      <div className="result-tabs" role="group" aria-label="结果页签">
        {tabs.map((tab) => {
          const Icon = tabIcons[tab.kind];
          return (
            <span
              key={tab.id}
              className={`result-tab-wrap${activeTab === tab.id ? ' active' : ''}`}
            >
              <button
                type="button"
                className="result-tab"
                aria-pressed={activeTab === tab.id}
                onClick={() => setActiveTab(tab.id)}
              >
                <Icon aria-hidden="true" />
                <span>{tab.label}</span>
              </button>
              {tabs.length > 1 && (
                <button
                  type="button"
                  className="result-tab-close"
                  aria-label={`关闭${tab.label}`}
                  title="关闭标签页"
                  onClick={() => closeTab(tab.id)}
                >
                  <X />
                </button>
              )}
            </span>
          );
        })}
        <div className="result-tab-add-wrap">
          <button
            type="button"
            className="result-tab-add"
            aria-label="新建标签页"
            aria-expanded={menuOpen}
            title="新建标签页"
            onClick={() => setMenuOpen((open) => !open)}
          >
            <Plus />
          </button>
          {menuOpen && (
            <div className="result-tab-menu" role="menu" aria-label="新建标签页">
              {addableKinds.map((kind) => (
                <button
                  key={kind}
                  type="button"
                  role="menuitem"
                  onClick={() => openTab(kind)}
                  disabled={tabs.some((tab) => tab.kind === kind)}
                >
                  {tabLabels[kind]}
                </button>
              ))}
              <button type="button" role="menuitem" onClick={() => openTab('blank')}>
                空白页签
              </button>
            </div>
          )}
        </div>
        {onClose && (
          <button
            type="button"
            className="icon-btn result-collapse"
            aria-label="关闭运行详情"
            title="关闭运行详情"
            onClick={onClose}
          >
            <X />
          </button>
        )}
      </div>

      <div className="result-toolbar">
        <span
          className="result-file-name"
          title={view === 'artifacts' ? artifact?.name : undefined}
        >
          {title}
        </span>
        {view === 'artifacts' && artifact && (
          <>
            <button
              type="button"
              className="icon-btn"
              aria-label="复制文件名"
              title="复制文件名"
              onClick={() => void copyPath(artifact.name)}
            >
              <Copy />
            </button>
            <button
              type="button"
              className="icon-btn"
              aria-label="查看所有产物"
              title="查看所有产物"
              onClick={() => {
                window.location.hash = '#/artifacts';
              }}
            >
              <ExternalLink />
            </button>
          </>
        )}
      </div>

      <div className="inspector-body">
        {view === 'blank' && (
          <div className="result-blank">
            <Inbox aria-hidden="true" />
            <h3>新建标签页</h3>
            <p>在这里对照查看当前任务的产物、文件与 Git 变动</p>
            <div className="result-blank-actions">
              <button type="button" onClick={() => setActiveTab('overview')}>
                会话概览
              </button>
              <button type="button" onClick={() => setActiveTab('artifacts')}>
                产物预览
              </button>
              <button type="button" onClick={() => setActiveTab('files')}>
                工作区文件
              </button>
              <button type="button" onClick={() => setActiveTab('git')}>
                Git 变动
              </button>
              <button type="button" onClick={() => setActiveTab('versions')}>
                检查点
              </button>
              <button type="button" onClick={() => setActiveTab('logs')}>
                运行日志
              </button>
            </div>
          </div>
        )}

        {view === 'overview' && <Overview state={state} />}

        {view === 'artifacts' && (
          <section className="panel">
            <h2>产物</h2>
            <ArtifactList state={state} activeId={artifact?.id} onSelect={selectArtifact} />
            {artifact && (
              <ArtifactPreview
                key={artifact.id}
                artifact={artifact}
                store={store}
                onNotice={onNotice}
              />
            )}
          </section>
        )}

        {view === 'files' && (
          <FileBrowser
            client={store.client}
            seed={filesSeed}
            onNotice={onNotice}
            onQuote={onUseAttachment}
          />
        )}

        {view === 'git' && (
          <GitPanel client={store.client} onNotice={onNotice} onOpenFile={openWorkspaceFile} />
        )}

        {view === 'run' && (
          <>
            <Metrics result={state.run?.result} />
            <section className="panel">
              <h2>运行轨迹</h2>
              {state.run?.trace && state.run.trace.length > 0 ? (
                <ul className="trace-list">
                  {state.run.trace.map((step, index) => (
                    <li key={index} data-state={step.state}>
                      <span className="trace-state">{step.state === 'done' ? '✓' : '…'}</span>
                      <span className="trace-kind">{step.kind}</span>
                      <span className="trace-label">{step.label}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted small">暂无运行轨迹</p>
              )}
            </section>
          </>
        )}

        {view === 'versions' && <VersionsPanel state={state} store={store} />}

        {view === 'logs' && (
          <section className="panel">
            <h2>运行日志</h2>
            <TraceLog state={state} follow={follow} onNotice={onNotice} />
            <button
              type="button"
              className="ghost-btn block"
              onClick={() => setFollow((value) => !value)}
            >
              {follow ? '暂停自动滚动' : '开启自动滚动'}
            </button>
          </section>
        )}
      </div>
    </aside>
  );
}

export const Inspector = memo(InspectorPanel, inspectorPropsEqual);
