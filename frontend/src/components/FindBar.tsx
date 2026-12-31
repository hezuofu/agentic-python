import { ChevronDown, ChevronUp, Search, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';

interface Registry {
  set(name: string, value: unknown): void;
  delete(name: string): void;
}

type HighlightCtor = new (...ranges: Range[]) => object;

const registry = () =>
  (globalThis as { CSS?: { highlights?: Registry } }).CSS?.highlights ?? undefined;
const highlightApi = () => (globalThis as { Highlight?: HighlightCtor }).Highlight ?? undefined;

const BASE = 'agentic-find';
const CURRENT = 'agentic-find-current';
const maxMatches = 400;

function collectText(root: Node): Text[] {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  let node = walker.nextNode();
  while (node) {
    const text = node as Text;
    const parent = text.parentElement;
    if (parent && !parent.closest('script, style, .sr-only') && text.data.trim()) {
      nodes.push(text);
    }
    node = walker.nextNode();
  }
  return nodes;
}

function findRanges(root: Node, query: string): Range[] {
  const needle = query.toLowerCase();
  if (!needle) return [];
  const ranges: Range[] = [];
  for (const node of collectText(root)) {
    const haystack = node.data.toLowerCase();
    let offset = haystack.indexOf(needle);
    while (offset !== -1 && ranges.length < maxMatches) {
      const range = document.createRange();
      range.setStart(node, offset);
      range.setEnd(node, offset + needle.length);
      ranges.push(range);
      offset = haystack.indexOf(needle, offset + needle.length);
    }
    if (ranges.length >= maxMatches) break;
  }
  return ranges;
}

function paint(ranges: Range[], active: number) {
  const store = registry();
  const Ctor = highlightApi();
  store?.delete(BASE);
  store?.delete(CURRENT);
  if (!store || !Ctor || !ranges.length) return;
  store.set(BASE, new Ctor(...ranges));
  const current = ranges[active];
  if (current) store.set(CURRENT, new Ctor(current));
}

function reveal(container: HTMLElement | null, range: Range) {
  if (!container) return;
  const box = container.getBoundingClientRect();
  const rect = range.getBoundingClientRect();
  if (!rect.height && !rect.width) return;
  const target = rect.top - box.top - box.height / 2 + rect.height / 2;
  const motion = document.documentElement.dataset.motion;
  const reduced =
    motion === 'on' ||
    (motion !== 'off' && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  container.scrollBy({ top: target, behavior: reduced ? 'auto' : 'smooth' });
}

export function TranscriptFind({
  open,
  onClose,
  containerRef,
  revision,
  seed,
}: {
  open: boolean;
  onClose: () => void;
  containerRef: RefObject<HTMLDivElement | null>;
  revision: unknown;
  seed?: { text: string; seq: number; message?: number };
}) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const [total, setTotal] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const ranges = useRef<Range[]>([]);
  const revealSeed = useRef(false);
  const seedMessage = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (!seed?.text) return;
    revealSeed.current = true;
    seedMessage.current = seed.message;
    setQuery(seed.text);
    setActive(0);
  }, [seed]);

  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(() => {
      input.current?.focus();
      input.current?.select();
    }, 0);
    return () => clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open) {
      ranges.current = [];
      setTotal(0);
      setActive(0);
      paint([], 0);
      return;
    }
    const root = containerRef.current;
    if (!root) return;
    const found = findRanges(root, query);
    ranges.current = found;
    const index = found.length ? Math.min(active, found.length - 1) : 0;
    setTotal(found.length);
    setActive(index);
    paint(found, index);
    if (revealSeed.current) {
      revealSeed.current = false;
      // A search hit names the message it came from: land on that message and
      // prefer its own match over the first one in the transcript.
      const target =
        seedMessage.current === undefined
          ? null
          : root.querySelector<HTMLElement>(`[data-message="${seedMessage.current}"]`);
      seedMessage.current = undefined;
      target?.scrollIntoView({ block: 'center' });
      const local = target ? found.findIndex((range) => target.contains(range.startContainer)) : -1;
      if (local >= 0 && local !== index) {
        setActive(local);
        paint(found, local);
      }
      const landed = local >= 0 ? local : index;
      if (found[landed]) reveal(root, found[landed]);
    }
    // `active` is intentionally excluded: navigation repaints on its own.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, query, revision, containerRef]);

  const step = (delta: number) => {
    const found = ranges.current;
    if (!found.length) return;
    const next = (active + delta + found.length) % found.length;
    setActive(next);
    paint(found, next);
    reveal(containerRef.current, found[next]);
  };

  const summary = useMemo(() => {
    if (!query.trim()) return '';
    return total ? `${active + 1}/${total}` : '无匹配';
  }, [active, query, total]);

  if (!open) return null;

  return (
    <div className="find-bar" role="search" aria-label="在对话中查找">
      <Search aria-hidden="true" />
      <input
        ref={input}
        value={query}
        aria-label="查找关键词"
        placeholder="在对话中查找"
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            onClose();
            return;
          }
          if (event.key !== 'Enter') return;
          event.preventDefault();
          step(event.shiftKey ? -1 : 1);
        }}
      />
      <span className="find-count" role="status" aria-live="polite">
        {summary}
      </span>
      <button
        type="button"
        className="icon-btn"
        title="上一处"
        aria-label="上一处"
        disabled={!total}
        onClick={() => step(-1)}
      >
        <ChevronUp aria-hidden="true" />
      </button>
      <button
        type="button"
        className="icon-btn"
        title="下一处"
        aria-label="下一处"
        disabled={!total}
        onClick={() => step(1)}
      >
        <ChevronDown aria-hidden="true" />
      </button>
      <button
        type="button"
        className="icon-btn"
        title="关闭查找"
        aria-label="关闭查找"
        onClick={onClose}
      >
        <X aria-hidden="true" />
      </button>
    </div>
  );
}
