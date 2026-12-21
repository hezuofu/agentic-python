import { FileText, GitBranch, Image as ImageIcon, Inbox, X } from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';
import type { Artifact, Result } from '../contracts';
import type { WorkspaceStore } from '../workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;
type DetailView = 'artifacts' | 'usage' | 'versions';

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

export function Inspector({
  state,
  store,
  artifactPage = false,
  onClose,
}: {
  state: State;
  store: WorkspaceStore;
  artifactPage?: boolean;
  onClose?: () => void;
}) {
  const [artifactId, selectArtifact] = useState<string>();
  const [turn, selectTurn] = useState<number>();
  const [view, selectView] = useState<DetailView>('usage');
  const artifact = state.artifacts.find(({ id }) => id === artifactId) ?? state.artifacts[0];
  const selectedTurn = state.steps.some((step) => step.turn === turn) ? turn : state.steps[0]?.turn;

  const branch = (stepTo?: number) => {
    const title = window
      .prompt('分支标题', `${state.history?.title ?? ''} 分支`.slice(0, 200))
      ?.trim();
    if (title) void store.action(() => store.branch(title, stepTo));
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
      <header className="inspector-head">
        <h2>运行详情</h2>
        {onClose && (
          <button
            type="button"
            className="icon-btn"
            aria-label="关闭运行详情"
            title="关闭运行详情"
            onClick={onClose}
          >
            <X />
          </button>
        )}
      </header>
      {onClose && (
        <div className="inspector-views" role="group" aria-label="详情分类">
          <button
            type="button"
            aria-pressed={view === 'artifacts'}
            onClick={() => selectView('artifacts')}
          >
            产物
          </button>
          <button type="button" aria-pressed={view === 'usage'} onClick={() => selectView('usage')}>
            运行
          </button>
          {state.history && (
            <button
              type="button"
              aria-pressed={view === 'versions'}
              onClick={() => selectView('versions')}
            >
              版本
            </button>
          )}
        </div>
      )}
      {(!onClose || view === 'usage') && <Metrics result={state.run?.result} />}
      {(!onClose || view === 'artifacts') && (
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
      {state.history && (!onClose || view === 'versions') && (
        <section className="panel">
          <h2>检查点</h2>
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
        </section>
      )}
    </aside>
  );
}
