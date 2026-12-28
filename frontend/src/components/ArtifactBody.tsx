import { Code, Eye, LoaderCircle, Maximize2, Minimize2 } from 'lucide-react';
import { useMemo, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

export type ArtifactKind =
  'image' | 'html' | 'svg' | 'markdown' | 'csv' | 'json' | 'mermaid' | 'text';

const extension = (name: string) => name.split('.').pop()?.toLowerCase() ?? '';

export function artifactKind(name: string, mediaType: string): ArtifactKind {
  if (mediaType.startsWith('image/')) return 'image';
  switch (extension(name)) {
    case 'html':
    case 'htm':
      return 'html';
    case 'svg':
      return 'svg';
    case 'md':
    case 'markdown':
    case 'mdx':
      return 'markdown';
    case 'csv':
    case 'tsv':
      return 'csv';
    case 'json':
      return 'json';
    case 'mmd':
    case 'mermaid':
      return 'mermaid';
    default:
      return 'text';
  }
}

const maxRows = 200;
const maxColumns = 16;

function parseDelimited(source: string, separator: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  for (let index = 0; index < source.length; index += 1) {
    const char = source[index];
    if (quoted) {
      if (char === '"') {
        if (source[index + 1] === '"') {
          field += '"';
          index += 1;
        } else quoted = false;
      } else field += char;
      continue;
    }
    if (char === '"') {
      quoted = true;
      continue;
    }
    if (char === separator) {
      row.push(field);
      field = '';
      continue;
    }
    if (char === '\n') {
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
      if (rows.length > maxRows) break;
      continue;
    }
    if (char !== '\r') field += char;
  }
  if (rows.length <= maxRows && (field || row.length)) {
    row.push(field);
    rows.push(row);
  }
  return rows;
}

function prettyJson(source: string): string {
  try {
    return JSON.stringify(JSON.parse(source), null, 2);
  } catch {
    return source;
  }
}

function TableView({ source, separator }: { source: string; separator: string }) {
  const rows = useMemo(() => parseDelimited(source, separator), [source, separator]);
  if (!rows.length) return <p className="muted small">表格为空</p>;
  const header = rows[0].slice(0, maxColumns);
  const body = rows.slice(1, maxRows);
  return (
    <div className="artifact-table-wrap">
      <table className="artifact-table">
        <thead>
          <tr>
            {header.map((cell, index) => (
              <th key={index}>{cell}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((line, index) => (
            <tr key={index}>
              {header.map((_, column) => (
                <td key={column}>{line[column] ?? ''}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {(rows.length > maxRows || header.length >= maxColumns) && (
        <p className="muted small">
          仅展示前 {maxRows} 行、{maxColumns} 列，完整内容请复制或下载
        </p>
      )}
    </div>
  );
}

type MermaidApi = {
  initialize: (config: Record<string, unknown>) => void;
  render: (id: string, code: string) => Promise<{ svg: string }>;
};

const mermaidUrl = 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';

function MermaidView({ source }: { source: string }) {
  const [svg, setSvg] = useState('');
  const [state, setState] = useState<'idle' | 'loading' | 'done' | 'failed'>('idle');
  const render = async () => {
    setState('loading');
    try {
      const module: { default: MermaidApi } = await import(/* @vite-ignore */ mermaidUrl);
      module.default.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'neutral' });
      const drawn = await module.default.render(`mermaid-${Date.now()}`, source);
      setSvg(drawn.svg);
      setState('done');
    } catch {
      setState('failed');
    }
  };
  if (state === 'done') {
    return <div className="artifact-mermaid" dangerouslySetInnerHTML={{ __html: svg }} />;
  }
  return (
    <div className="artifact-fallback">
      <p className="muted small">
        {state === 'failed'
          ? '无法加载 Mermaid 渲染库（需要访问 cdn.jsdelivr.net），已保留源码。'
          : '图表按需渲染，首次需要联网加载 Mermaid。'}
      </p>
      <button
        type="button"
        className="chip-btn"
        disabled={state === 'loading'}
        onClick={() => void render()}
      >
        {state === 'loading' ? (
          <LoaderCircle className="spin" aria-hidden="true" />
        ) : (
          <Eye aria-hidden="true" />
        )}
        {state === 'loading' ? '渲染中…' : '渲染图表'}
      </button>
      <pre className="preview-text">{source}</pre>
    </div>
  );
}

export function ArtifactBody({
  kind,
  name,
  text,
}: {
  kind: ArtifactKind;
  name: string;
  text: string;
}) {
  const previewable = kind === 'html' || kind === 'svg' || kind === 'markdown' || kind === 'csv';
  const [mode, setMode] = useState<'preview' | 'source'>(previewable ? 'preview' : 'source');
  const [full, setFull] = useState(false);

  const body = (() => {
    if (kind === 'html' && mode === 'preview') {
      return (
        <iframe
          className="artifact-frame"
          title={`预览 ${name}`}
          sandbox="allow-scripts allow-forms allow-modals allow-popups"
          srcDoc={text}
        />
      );
    }
    if (kind === 'svg' && mode === 'preview') {
      return (
        <div className="artifact-svg">
          <img alt={name} src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`} />
        </div>
      );
    }
    if (kind === 'markdown' && mode === 'preview') {
      return (
        <div className="artifact-markdown">
          <Markdown
            remarkPlugins={[remarkGfm]}
            disallowedElements={['img', 'script', 'iframe', 'object', 'embed']}
          >
            {text}
          </Markdown>
        </div>
      );
    }
    if (kind === 'csv' && mode === 'preview') {
      return <TableView source={text} separator={extension(name) === 'tsv' ? '\t' : ','} />;
    }
    if (kind === 'mermaid') return <MermaidView source={text} />;
    if (kind === 'json') return <pre className="preview-text">{prettyJson(text)}</pre>;
    return <pre className="preview-text">{text}</pre>;
  })();

  return (
    <div className="artifact-body" data-full={full || undefined}>
      {(previewable || kind === 'mermaid') && (
        <div className="artifact-modes">
          {previewable && (
            <>
              <button
                type="button"
                aria-pressed={mode === 'preview'}
                onClick={() => setMode('preview')}
              >
                <Eye aria-hidden="true" /> 预览
              </button>
              <button
                type="button"
                aria-pressed={mode === 'source'}
                onClick={() => setMode('source')}
              >
                <Code aria-hidden="true" /> 源码
              </button>
            </>
          )}
          {(kind === 'html' || kind === 'svg') && mode === 'preview' && (
            <button
              type="button"
              className="icon-btn"
              aria-label={full ? '退出全屏预览' : '全屏预览'}
              title={full ? '退出全屏预览' : '全屏预览'}
              onClick={() => setFull((value) => !value)}
            >
              {full ? <Minimize2 /> : <Maximize2 />}
            </button>
          )}
        </div>
      )}
      {body}
      {kind === 'html' && mode === 'preview' && (
        <p className="muted small">页面在无同源权限的沙箱里运行，无法读取当前应用的数据。</p>
      )}
    </div>
  );
}
