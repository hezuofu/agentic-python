import { ChevronLeft, ChevronRight, MessageSquare, RotateCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { SessionSearchPage } from '../contracts';
import type { WorkspaceStore } from '../workspaceStore';

const pageSize = 20;

export function SessionSearch({
  query,
  store,
  busy,
  onOpen,
}: {
  query: string;
  store: WorkspaceStore;
  busy: boolean;
  onOpen: (query: string, message?: number) => void;
}) {
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    offset: number;
    attempt: number;
    page?: SessionSearchPage;
  }>();
  const current = result?.offset === offset && result.attempt === attempt ? result : undefined;
  const next = current?.page?.next_offset;
  const items = current?.page?.items ?? [];

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
      void store.searchSessions(query, offset, signal).then(
        (page) => {
          if (!controller.signal.aborted) setResult({ offset, attempt, page });
        },
        () => {
          if (!controller.signal.aborted) setResult({ offset, attempt });
        },
      );
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [store, query, offset, attempt]);

  return (
    <section className="side-history" aria-label="搜索结果">
      <header className="side-heading">
        <span>搜索结果</span>
      </header>
      {!items.length && (
        <p className="side-empty" aria-live="polite">
          {!current ? '搜索中…' : current.page ? '没有匹配的对话' : '搜索失败'}
        </p>
      )}
      <ul className="session-list">
        {items.map((item) => (
          <li key={item.id} className="session-row">
            <button
              type="button"
              className="session-open"
              disabled={busy}
              title={item.title}
              onClick={() =>
                void store
                  .action(() => store.openSearchResult(item))
                  .then((opened) => {
                    if (opened) onOpen(query, item.message_index ?? undefined);
                  })
              }
            >
              <MessageSquare aria-hidden="true" />
              <span>
                {item.title}
                <small className="search-project">{item.project_title}</small>
                {item.excerpt && <small className="search-excerpt">{item.excerpt}</small>}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <div className="search-page-controls">
        {offset > 0 && (
          <button
            type="button"
            className="icon-btn"
            aria-label="上一页"
            title="上一页"
            onClick={() => setOffset(Math.max(0, offset - pageSize))}
          >
            <ChevronLeft />
          </button>
        )}
        {current && !current.page && (
          <button
            type="button"
            className="icon-btn"
            aria-label="重试搜索"
            title="重试搜索"
            onClick={() => setAttempt((value) => value + 1)}
          >
            <RotateCw />
          </button>
        )}
        {next != null && (
          <button
            type="button"
            className="icon-btn"
            aria-label="下一页"
            title="下一页"
            onClick={() => setOffset(next)}
          >
            <ChevronRight />
          </button>
        )}
      </div>
    </section>
  );
}
