import { File, GitBranch } from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';
import type { Artifact, Result } from '../contracts';
import type { WorkspaceStore } from '../workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;

function Metrics({ result }: { result?: Result }) {
  const rows = Object.entries(result?.usage ?? {}).map(([key, value]) => [
    key.replaceAll('_', ' '),
    value.toLocaleString(),
  ]);
  const input = result?.context?.['agentic.context.estimated_input_tokens'];
  const limit = result?.context?.['agentic.context.input_limit'];
  const cost = result?.estimated_cost_usd;
  if (typeof input === 'number')
    rows.push([
      'Context tokens (est.)',
      typeof limit === 'number' ? `${input} / ${limit}` : String(input),
    ]);
  if (cost != null)
    rows.push([
      'Estimated cost',
      new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        maximumFractionDigits: 6,
      }).format(cost),
    ]);
  return (
    <section>
      <h2>Usage &amp; context</h2>
      {rows.length ? (
        <dl>
          {rows.map(([key, value]) => (
            <Fragment key={key}>
              <dt>{key}</dt>
              <dd>{value}</dd>
            </Fragment>
          ))}
        </dl>
      ) : (
        <p className="muted">Usage unavailable</p>
      )}
      {typeof input === 'number' && typeof limit === 'number' && limit > 0 && (
        <progress max={limit} value={input} aria-label="Estimated context usage" />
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
      if (!disposed) setContent({ src: 'Preview unavailable', error: true });
    });
    return () => {
      disposed = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [artifact, store]);
  if (!content) return <p role="status">Loading preview</p>;
  if (content.error) return <p role="status">{content.src}</p>;
  return content.image ? <img src={content.src} alt={artifact.name} /> : <pre>{content.src}</pre>;
}

export function Inspector({
  state,
  store,
  artifactPage = false,
}: {
  state: State;
  store: WorkspaceStore;
  artifactPage?: boolean;
}) {
  const [artifactId, selectArtifact] = useState<string>();
  const [turn, selectTurn] = useState<number>();
  const artifact = state.artifacts.find(({ id }) => id === artifactId);
  const selectedTurn = state.steps.some((step) => step.turn === turn) ? turn : state.steps[0]?.turn;
  const branch = (step?: number) => {
    const title = window
      .prompt('Branch title', `${state.history?.title ?? ''} branch`.slice(0, 200))
      ?.trim();
    if (title) void store.action(() => store.branch(title, step));
  };
  return (
    <aside
      className={artifactPage ? 'inspector artifact-page' : 'inspector'}
      aria-label={artifactPage ? 'Artifact browser' : 'Run details'}
    >
      {artifactPage ? (
        <div className="page-heading">
          <h1>Artifacts</h1>
          <p className="muted">{state.history?.title ?? 'Select a session'}</p>
        </div>
      ) : (
        <>
          <div className="inspector-header">
            <h2>Run details</h2>
          </div>
          <Metrics result={state.run?.result} />
        </>
      )}
      <section className="artifact-section">
        <h2>{artifactPage ? 'Files' : 'Artifacts'}</h2>
        {state.artifacts.length ? (
          <ul>
            {state.artifacts.map((item) => (
              <li key={item.id}>
                <button
                  className="artifact-row"
                  aria-current={artifactId === item.id}
                  onClick={() => selectArtifact(item.id)}
                >
                  <File /> {item.name}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No artifacts</p>
        )}
        {artifact && (
          <div className="preview">
            <Preview key={artifact.id} artifact={artifact} store={store} />
          </div>
        )}
      </section>
      {state.history && (
        <section>
          <h2>Session checkpoints</h2>
          <label htmlFor="versions">Version</label>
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
                Version {version}
              </option>
            ))}
          </select>
          <button disabled={state.busy || state.version === undefined} onClick={() => branch()}>
            <GitBranch /> Branch version
          </button>
          <label htmlFor="steps">Run step</label>
          <select
            id="steps"
            value={selectedTurn ?? ''}
            disabled={state.busy || !state.steps.length}
            onChange={(event) => selectTurn(Number(event.target.value))}
          >
            {!state.steps.length && <option value="">No checkpoints</option>}
            {state.steps.map(({ turn, agent }) => (
              <option key={turn} value={turn}>
                Turn {turn} / {agent}
              </option>
            ))}
          </select>
          <button
            disabled={state.busy || selectedTurn === undefined}
            onClick={() => branch(selectedTurn)}
          >
            <GitBranch /> Branch &amp; continue
          </button>
        </section>
      )}
    </aside>
  );
}
