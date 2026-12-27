import {
  Activity,
  Copy,
  ExternalLink,
  FileText,
  GitBranch,
  Image as ImageIcon,
  Inbox,
  Plus,
  TerminalSquare,
  X,
} from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';
import type { Artifact, Result } from '../contracts';
import { display } from '../workspaceStore';
import type { WorkspaceStore } from '../workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;
type DetailView = 'artifacts' | 'run' | 'versions' | 'logs';
type ResultTab = { id: string; kind: DetailView | 'blank'; label: string };

const defaultTabs: ResultTab[] = [
  { id: 'artifacts', kind: 'artifacts', label: '产物' },
  { id: 'run', kind: 'run', label: '运行' },
  { id: 'versions', kind: 'versions', label: '版本' },
  { id: 'logs', kind: 'logs', label: '日志' },
];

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

function Preview({ artifact, store }: { artifact: Artifact; store: WorkspaceStore }) {
  const [content, setContent] = useState<{ src: string; image?: boolean; error?: boolean }>();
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
        if (!disposed) setContent({ src: source });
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
  if (!content) return <p className="muted small">正在加载预览…</p>;
  if (content.error) return <p className="muted small">{content.src}</p>;
  return content.image ? (
    <img src={content.src} alt={artifact.name} />
  ) : (
    <pre className="preview-text">{content.src}</pre>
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

function TraceLog({ state }: { state: State }) {
  const lines = [
    ...(state.run?.trace ?? []).map((step) => `[${step.state}] ${step.kind}: ${step.label}`),
    ...state.steps.map((step) => `[step ${step.turn}] ${step.agent}`),
    ...(state.run?.result ? ['[result]', display(state.run.result.output)] : []),
    ...(state.run?.status ? `[status] ${state.run.status}` : []),
  ];
  if (!lines.length)
    return (
      <div className="empty-state">
        <TerminalSquare aria-hidden="true" />
        <h3>等待运行事件</h3>
        <p>运行开始后，工具调用与智能体切换会显示在这里</p>
      </div>
    );
  return (
    <pre className="terminal-lines">
      {lines.map((line, index) => (
        <div key={index}>{line}</div>
      ))}
    </pre>
  );
}

export function Inspector({
  state,
  store,
  artifactPage = false,
  onClose,
  focusArtifact,
}: {
  state: State;
  store: WorkspaceStore;
  artifactPage?: boolean;
  onClose?: () => void;
  focusArtifact?: { id: string; seq: number };
}) {
  const [artifactId, selectArtifact] = useState<string>();
  const [turn, selectTurn] = useState<number>();
  const [tabs, setTabs] = useState<ResultTab[]>(defaultTabs);
  const [activeTab, setActiveTab] = useState('run');
  const view = tabs.find((tab) => tab.id === activeTab)?.kind ?? 'run';

  useEffect(() => {
    if (!focusArtifact) return;
    setActiveTab('artifacts');
    selectArtifact(focusArtifact.id);
  }, [focusArtifact]);
  const artifact = state.artifacts.find(({ id }) => id === artifactId) ?? state.artifacts[0];
  const selectedTurn = state.steps.some((step) => step.turn === turn) ? turn : state.steps[0]?.turn;

  const branch = (stepTo?: number) => {
    const title = window
      .prompt('分支标题', `${state.history?.title ?? ''} 分支`.slice(0, 200))
      ?.trim();
    if (title) void store.action(() => store.branch(title, stepTo));
  };

  const tabIcons: Record<DetailView | 'blank', typeof FileText> = {
    artifacts: FileText,
    run: Activity,
    versions: GitBranch,
    logs: TerminalSquare,
    blank: Inbox,
  };

  const addTab = () => {
    const id = `blank-${Date.now()}`;
    setTabs((current) => [...current, { id, kind: 'blank', label: '新标签页' }]);
    setActiveTab(id);
  };

  const closeTab = (id: string) => {
    setTabs((current) => {
      if (current.length <= 1) return current;
      const next = current.filter((tab) => tab.id !== id);
      if (activeTab === id) setActiveTab(next[next.length - 1].id);
      return next;
    });
  };

  const copyPath = async (name: string) => {
    try {
      await navigator.clipboard.writeText(name);
    } catch {
      // Clipboard may be unavailable in non-secure contexts.
    }
  };

  if (artifactPage) {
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
        </header>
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
                <Preview key={artifact.id} artifact={artifact} store={store} />
              </>
            ) : (
              <div className="empty-state">
                <Inbox />
                <p>运行产出会显示在这里</p>
              </div>
            )}
          </section>
        </div>
      </main>
    );
  }

  return (
    <aside
      className={`inspector${onClose ? ' conversation-inspector' : ''}`}
      aria-label="运行详情"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && onClose) {
          event.stopPropagation();
          onClose();
        }
      }}
    >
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
              {tab.id.startsWith('blank-') && (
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
        <button
          type="button"
          className="result-tab-add"
          aria-label="新建标签页"
          title="新建标签页"
          onClick={addTab}
        >
          <Plus />
        </button>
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
          {view === 'artifacts'
            ? (artifact?.name ?? '产物')
            : view === 'run'
              ? '运行概览'
              : view === 'versions'
                ? '检查点'
                : view === 'logs'
                  ? '运行日志'
                  : '新标签页'}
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
            <p>在这里对照查看当前任务的产物、运行情况与检查点</p>
            <div className="result-blank-actions">
              <button type="button" onClick={() => setActiveTab('run')}>
                运行概览
              </button>
              <button type="button" onClick={() => setActiveTab('artifacts')}>
                产物预览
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
        {view === 'artifacts' && (
          <section className="panel">
            <h2>产物</h2>
            <ArtifactList state={state} activeId={artifact?.id} onSelect={selectArtifact} />
            {artifact && (
              <div className="preview">
                <Preview key={artifact.id} artifact={artifact} store={store} />
              </div>
            )}
          </section>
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

        {view === 'versions' && (
          <section className="panel">
            <h2>检查点</h2>
            {state.history ? (
              <>
                <label htmlFor="versions">版本</label>
                <select
                  id="versions"
                  value={state.version}
                  disabled={state.busy}
                  onChange={(event) =>
                    void store.action(() => store.inspectVersion(Number(event.target.value), true))
                  }
                >
                  {state.versions.map(({ version }) => (
                    <option key={version} value={version}>
                      版本 {version}
                    </option>
                  ))}
                </select>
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
              </>
            ) : (
              <p className="muted small">开始对话后可使用检查点与分支</p>
            )}
          </section>
        )}

        {view === 'logs' && (
          <section className="panel">
            <h2>运行日志</h2>
            <TraceLog state={state} />
          </section>
        )}
      </div>
    </aside>
  );
}
