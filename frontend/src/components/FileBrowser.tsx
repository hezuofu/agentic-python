import {
  ArrowUp,
  ChevronRight,
  Copy,
  Download,
  File as FileIcon,
  Folder,
  MessageSquarePlus,
  RefreshCw,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import type { WorkspaceApi } from '../api';
import type { FileContent, FileEntry, FileTree } from '../contracts';
import { downloadText } from '../transcript';
import type { PendingAttachment } from '../workspaceStore';

export function formatBytes(size: number | null): string {
  if (size === null) return '—';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function formatWhen(modified: number | null): string {
  if (!modified) return '';
  return new Date(modified * 1000).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

const message = (error: unknown) =>
  error instanceof Error ? error.message : '读取失败，请稍后重试';

export function FileBrowser({
  client,
  seed,
  onNotice,
  onQuote,
}: {
  client: WorkspaceApi;
  seed?: { path: string; seq: number };
  onNotice?: (text: string) => void;
  onQuote?: (file: PendingAttachment) => void;
}) {
  const [path, setPath] = useState('.');
  const [tree, setTree] = useState<FileTree | null>(null);
  const [content, setContent] = useState<FileContent | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let disposed = false;
    setBusy(true);
    setError('');
    client
      .workspaceTree(path)
      .then((next) => {
        if (!disposed) setTree(next);
      })
      .catch((failure: unknown) => {
        if (disposed) return;
        setTree(null);
        setError(message(failure));
      })
      .finally(() => {
        if (!disposed) setBusy(false);
      });
    return () => {
      disposed = true;
    };
  }, [client, path, reloadKey]);

  useEffect(() => {
    if (!seed?.path) return;
    let disposed = false;
    const target = seed.path;
    setPath(target.includes('/') ? target.slice(0, target.lastIndexOf('/')) : '.');
    setBusy(true);
    setError('');
    client
      .workspaceFile(target)
      .then((next) => {
        if (!disposed) setContent(next);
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
  }, [client, seed]);

  const openEntry = (entry: FileEntry) => {
    setError('');
    if (entry.kind === 'dir') {
      setContent(null);
      setPath(entry.path);
      return;
    }
    setBusy(true);
    client
      .workspaceFile(entry.path)
      .then(setContent)
      .catch((failure: unknown) => setError(message(failure)))
      .finally(() => setBusy(false));
  };

  const segments = path === '.' ? [] : path.split('/');
  const parent = segments.length > 1 ? segments.slice(0, -1).join('/') : '.';
  const copy = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      onNotice?.('已复制文件内容');
    } catch {
      onNotice?.('当前环境不支持复制');
    }
  };

  return (
    <section className="panel files-panel">
      <h2>工作区文件</h2>
      <div className="file-bar">
        <button
          type="button"
          className="icon-btn"
          aria-label="上一级目录"
          title="上一级目录"
          disabled={path === '.' || busy}
          onClick={() => {
            setContent(null);
            setPath(parent);
          }}
        >
          <ArrowUp />
        </button>
        <button
          type="button"
          className="icon-btn"
          aria-label="刷新目录"
          title="刷新目录"
          disabled={busy}
          onClick={() => setReloadKey((key) => key + 1)}
        >
          <RefreshCw />
        </button>
        <nav className="file-crumbs" aria-label="当前目录">
          <button type="button" onClick={() => setPath('.')} aria-current={!segments.length}>
            根目录
          </button>
          {segments.map((name, index) => {
            const target = segments.slice(0, index + 1).join('/');
            return (
              <span key={target}>
                <ChevronRight aria-hidden="true" />
                <button
                  type="button"
                  aria-current={index === segments.length - 1}
                  onClick={() => {
                    setContent(null);
                    setPath(target);
                  }}
                >
                  {name}
                </button>
              </span>
            );
          })}
        </nav>
      </div>

      {error && (
        <p className="muted small" role="status">
          {error}
        </p>
      )}

      {tree && (
        <>
          {tree.entries.length ? (
            <ul className="file-list">
              {tree.entries.map((entry) => (
                <li key={entry.path}>
                  <button
                    type="button"
                    className="file-row"
                    aria-current={content?.path === entry.path ? 'true' : undefined}
                    title={entry.path}
                    onClick={() => openEntry(entry)}
                  >
                    {entry.kind === 'dir' ? (
                      <Folder aria-hidden="true" />
                    ) : (
                      <FileIcon aria-hidden="true" />
                    )}
                    <span className="file-name">{entry.name}</span>
                    <span className="muted small">{formatBytes(entry.size)}</span>
                    <span className="muted small file-time">{formatWhen(entry.modified)}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted small">{busy ? '正在读取…' : '目录为空'}</p>
          )}
          {tree.truncated && <p className="muted small">条目较多，仅展示前 400 项</p>}
        </>
      )}

      {content && (
        <div className="file-preview">
          <header>
            <strong title={content.path}>{content.path}</strong>
            <span className="muted small">
              {formatBytes(content.size)}
              {content.truncated ? ' · 已截断' : ''}
            </span>
            {content.media === 'text' && content.text !== null && (
              <>
                {onQuote && (
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label="把文件内容加入对话"
                    title="把文件内容加入对话"
                    onClick={() =>
                      onQuote({
                        id: `${content.path}-${Date.now()}`,
                        name: content.path.split('/').pop() ?? content.path,
                        size: content.size ?? content.text?.length ?? 0,
                        content: content.text ?? '',
                      })
                    }
                  >
                    <MessageSquarePlus />
                  </button>
                )}
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="复制文件内容"
                  title="复制文件内容"
                  onClick={() => void copy(content.text ?? '')}
                >
                  <Copy />
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="下载文件"
                  title="下载文件"
                  onClick={() =>
                    downloadText(
                      content.path.split('/').pop() ?? 'file.txt',
                      'text/plain',
                      content.text ?? '',
                    )
                  }
                >
                  <Download />
                </button>
              </>
            )}
          </header>
          {content.media === 'text' ? (
            <pre className="preview-text">{content.text}</pre>
          ) : (
            <p className="muted small">二进制文件不支持在这里预览</p>
          )}
        </div>
      )}
    </section>
  );
}
