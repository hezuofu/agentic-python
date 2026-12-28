import { Copy, Download, FileSearch, GitBranch, RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { WorkspaceApi } from '../api';
import type { GitChangeStatus, GitDiff, GitDiffScope, GitStatus } from '../contracts';
import { downloadText } from '../transcript';

const statusLabels: Record<GitChangeStatus, string> = {
  modified: '修改',
  added: '新增',
  deleted: '删除',
  renamed: '重命名',
  untracked: '未跟踪',
};

const scopes: { id: GitDiffScope; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'staged', label: '已暂存' },
  { id: 'unstaged', label: '未暂存' },
];

const message = (error: unknown) => (error instanceof Error ? error.message : '读取 Git 状态失败');

function diffKind(line: string): string {
  if (line.startsWith('@@')) return 'hunk';
  if (line.startsWith('+++') || line.startsWith('---')) return 'meta';
  if (line.startsWith('+')) return 'add';
  if (line.startsWith('-')) return 'del';
  if (line.startsWith('diff ') || line.startsWith('index ') || line.startsWith('new file'))
    return 'meta';
  return 'ctx';
}

export function GitPanel({
  client,
  onNotice,
  onOpenFile,
}: {
  client: WorkspaceApi;
  onNotice?: (text: string) => void;
  onOpenFile?: (path: string) => void;
}) {
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [scope, setScope] = useState<GitDiffScope>('all');
  const [selected, setSelected] = useState<string | null>(null);
  const [diff, setDiff] = useState<GitDiff | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let disposed = false;
    setBusy(true);
    setError('');
    client
      .gitStatus()
      .then((next) => {
        if (disposed) return;
        setStatus(next);
        const first = next.changes[0]?.path ?? null;
        setSelected((current) =>
          current && next.changes.some((change) => change.path === current) ? current : first,
        );
      })
      .catch((failure: unknown) => {
        if (!disposed) setError(message(failure));
      })
      .finally(() => {
        if (!disposed) setBusy(false);
      });
    return () => {
      disposed = true;
    };
  }, [client, reloadKey]);

  useEffect(() => {
    if (!status?.is_repo) return;
    let disposed = false;
    setBusy(true);
    client
      .gitDiff(selected ?? undefined, scope)
      .then((next) => {
        if (!disposed) setDiff(next);
      })
      .catch((failure: unknown) => {
        if (!disposed) setError(message(failure));
      })
      .finally(() => {
        if (!disposed) setBusy(false);
      });
    return () => {
      disposed = true;
    };
  }, [client, scope, selected, status?.is_repo, reloadKey]);

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      onNotice?.('已复制差异内容');
    } catch {
      onNotice?.('当前环境不支持复制');
    }
  };

  const lines = diff?.diff ? diff.diff.split('\n') : [];

  return (
    <section className="panel git-panel">
      <h2>Git 变动</h2>
      <div className="git-bar">
        <span className="git-branch" title={status?.branch ?? undefined}>
          <GitBranch aria-hidden="true" />
          {status?.is_repo ? (status.branch ?? 'detached') : '未初始化'}
        </span>
        <button
          type="button"
          className="icon-btn"
          aria-label="刷新 Git 状态"
          title="刷新 Git 状态"
          disabled={busy}
          onClick={() => setReloadKey((key) => key + 1)}
        >
          <RefreshCw />
        </button>
      </div>

      {error && (
        <p className="muted small" role="status">
          {error}
        </p>
      )}

      {status && !status.is_repo && (
        <p className="muted small">
          当前工作区根目录不是 Git 仓库。在根目录执行 <code>git init</code> 后即可查看变动。
        </p>
      )}

      {status?.is_repo && (
        <>
          <ul className="git-list">
            <li>
              <button
                type="button"
                className="git-row"
                aria-current={selected === null ? 'true' : undefined}
                onClick={() => setSelected(null)}
              >
                <span className="git-status all">整体</span>
                <span className="git-path">整个仓库</span>
                <span className="muted small">{status.changes.length} 项改动</span>
              </button>
            </li>
            {status.changes.map((change) => (
              <li
                key={`${change.path}-${change.staged ? 'staged' : 'worktree'}`}
                className="git-item"
              >
                <button
                  type="button"
                  className="git-row"
                  aria-current={selected === change.path ? 'true' : undefined}
                  title={change.path}
                  onClick={() => setSelected(change.path)}
                >
                  <span className={`git-status ${change.status}`}>
                    {statusLabels[change.status]}
                  </span>
                  <span className="git-path">{change.path}</span>
                  <span className="muted small">{change.staged ? '已暂存' : ''}</span>
                </button>
                {onOpenFile && change.status !== 'deleted' && (
                  <button
                    type="button"
                    className="icon-btn git-open"
                    aria-label={`在工作区打开 ${change.path}`}
                    title="在工作区打开该文件"
                    onClick={() => onOpenFile(change.path)}
                  >
                    <FileSearch />
                  </button>
                )}
              </li>
            ))}
          </ul>

          <div className="git-scopes" role="group" aria-label="差异范围">
            {scopes.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed={scope === item.id}
                onClick={() => setScope(item.id)}
              >
                {item.label}
              </button>
            ))}
            {diff?.diff && (
              <>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="复制差异"
                  title="复制差异"
                  onClick={() => void copy(diff.diff)}
                >
                  <Copy />
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="下载差异"
                  title="下载差异"
                  onClick={() =>
                    downloadText(`${selected ?? 'workspace'}.diff`, 'text/plain', diff.diff)
                  }
                >
                  <Download />
                </button>
              </>
            )}
          </div>

          {lines.length ? (
            <pre className="git-diff" aria-label="差异内容">
              {lines.map((line, index) => (
                <div key={index} className={`diff-${diffKind(line)}`}>
                  {line || ' '}
                </div>
              ))}
            </pre>
          ) : (
            <p className="muted small">{busy ? '正在读取差异…' : '该范围没有差异'}</p>
          )}
          {diff?.truncated && <p className="muted small">差异内容超过 200 KB，已截断</p>}
        </>
      )}
    </section>
  );
}
