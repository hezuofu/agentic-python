import {
  ArrowDown,
  ArrowUp,
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  ClipboardList,
  Copy,
  Download,
  FileText,
  Folder,
  History,
  Image as ImageIcon,
  LibraryBig,
  List,
  Loader2,
  MessageSquare,
  Mic,
  Paperclip,
  Pencil,
  Play,
  Plus,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import {
  isValidElement,
  memo,
  useCallback,
  useDeferredValue,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { Artifact, HistoryMessage, Json, ToolCallRecord } from '../contracts';
import { highlight } from '../highlight';
import { addPrompt, loadPrompts, removePrompt } from '../prompts';
import { display, type TraceStep, type WorkspaceStore } from '../workspaceStore';
import { TranscriptFind } from './FindBar';

type State = ReturnType<WorkspaceStore['snapshot']>;
type Mode = 'execute' | 'plan_only';

export function statusText(status: string, language: 'zh' | 'en' = 'zh') {
  const zh: Record<string, string> = {
    Planning: '规划中',
    Connecting: '连接中',
    Running: '运行中',
    'Awaiting tool approval': '等待审批',
    Completed: '已完成',
    'Stream unavailable': '连接中断',
    queued: '排队中',
    running: '运行中',
    paused: '等待审批',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
  };
  if (language === 'zh') return zh[status] ?? status.replaceAll('_', ' ');
  const en: Record<string, string> = {
    Planning: 'Planning',
    Connecting: 'Connecting',
    Running: 'Running',
    'Awaiting tool approval': 'Awaiting approval',
    Completed: 'Completed',
    'Stream unavailable': 'Stream unavailable',
    queued: 'Queued',
    running: 'Running',
    paused: 'Needs approval',
    completed: 'Completed',
    failed: 'Failed',
    cancelled: 'Cancelled',
  };
  return en[status] ?? status.replaceAll('_', ' ');
}

function textOf(content: Json | undefined): string {
  if (content == null) return '';
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    const parts = content
      .map((part) =>
        typeof part === 'string'
          ? part
          : typeof part === 'object' && part !== null && !Array.isArray(part)
            ? typeof part.text === 'string'
              ? part.text
              : ''
            : '',
      )
      .filter(Boolean);
    if (parts.length) return parts.join('\n');
  }
  return JSON.stringify(content, null, 2);
}

function nodeText(node: ReactNode): string {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join('');
  if (isValidElement(node)) {
    return nodeText((node.props as { children?: ReactNode }).children);
  }
  return '';
}

const codeExtensions: Record<string, string> = {
  bash: 'sh',
  c: 'c',
  cpp: 'cpp',
  css: 'css',
  diff: 'diff',
  go: 'go',
  html: 'html',
  java: 'java',
  js: 'js',
  json: 'json',
  jsx: 'jsx',
  markdown: 'md',
  md: 'md',
  php: 'php',
  py: 'py',
  python: 'py',
  rb: 'rb',
  rs: 'rs',
  rust: 'rs',
  sh: 'sh',
  shell: 'sh',
  sql: 'sql',
  toml: 'toml',
  ts: 'ts',
  tsx: 'tsx',
  txt: 'txt',
  typescript: 'ts',
  xml: 'xml',
  yaml: 'yaml',
  yml: 'yaml',
  zsh: 'sh',
};

function saveCode(text: string, language: string): void {
  const extension = codeExtensions[language.toLowerCase()] ?? 'txt';
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `snippet.${extension}`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [result, setResult] = useState<'copied' | 'failed'>();
  return (
    <button
      type="button"
      className="icon-btn"
      title={label}
      aria-label={label}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setResult('copied');
        } catch {
          setResult('failed');
        }
        setTimeout(() => setResult(undefined), 1400);
      }}
    >
      {result === 'copied' ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      <span className="sr-only" aria-live="polite">
        {result === 'copied' ? '已复制' : result === 'failed' ? '无法复制，请手动选取文本' : ''}
      </span>
    </button>
  );
}

const collapseAfterLines = 18;

function CodeBlock({ className, children }: { className?: string; children?: ReactNode }) {
  const text = nodeText(children).replace(/\n$/, '');
  const language = /language-([\w+#.-]+)/.exec(className ?? '')?.[1] ?? '';
  const lines = text ? text.split('\n').length : 0;
  const tokens = useMemo(() => highlight(text, language), [text, language]);
  const collapsible = lines > collapseAfterLines;
  const [expanded, setExpanded] = useState(!collapsible);
  const [result, setResult] = useState<'copied' | 'failed'>();
  return (
    <div className="code-card">
      <div className="code-card-head">
        <span className="code-lang">{language || 'text'}</span>
        <span className="code-lines">{lines} 行</span>
        <div className="code-card-actions">
          {collapsible && (
            <button
              type="button"
              className="code-action"
              aria-expanded={expanded}
              onClick={() => setExpanded((open) => !open)}
            >
              {expanded ? <ChevronUp aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
              {expanded ? '收起' : '展开'}
            </button>
          )}
          <button
            type="button"
            className="code-action"
            title="复制代码"
            aria-label="复制代码"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(text);
                setResult('copied');
              } catch {
                setResult('failed');
              }
              setTimeout(() => setResult(undefined), 1400);
            }}
          >
            {result === 'copied' ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
            {result === 'copied' ? '已复制' : '复制'}
          </button>
          <button
            type="button"
            className="code-action"
            title="下载代码"
            aria-label="下载代码"
            onClick={() => saveCode(text, language)}
          >
            <Download aria-hidden="true" />
            下载
          </button>
        </div>
      </div>
      <pre className={collapsible && !expanded ? 'code-clamped' : undefined}>
        <code className={className}>
          {tokens.map((token, index) =>
            token.cls ? (
              <span className={`tok tok-${token.cls}`} key={index}>
                {token.text}
              </span>
            ) : (
              token.text
            ),
          )}
        </code>
      </pre>
      <span className="sr-only" aria-live="polite">
        {result === 'failed' ? '无法复制代码，请手动选取文本' : ''}
      </span>
    </div>
  );
}

type ToolEntry = { call: ToolCallRecord; result?: string };
type ParsedFile = { name: string; content: string };
type Entry =
  | {
      kind: 'user';
      text: string;
      workdir?: string;
      files: ParsedFile[];
      index: number;
      raw: string;
    }
  | { kind: 'assistant'; text: string; tools: ToolEntry[]; index: number };

function parseUserMessage(raw: string, index: number): Extract<Entry, { kind: 'user' }> {
  let rest = raw;
  let workdir: string | undefined;
  const directory = rest.match(/^\[工作目录: ([^\]\n]+)\]\n\n?/);
  if (directory) {
    workdir = directory[1];
    rest = rest.slice(directory[0].length);
  }
  const files: ParsedFile[] = [];
  rest = rest
    .replace(
      /\n*<附件 name="([^"]+)">\n([\s\S]*?)\n<\/附件>/g,
      (_match, name: string, content: string) => {
        files.push({ name, content });
        return '';
      },
    )
    .trimEnd();
  return {
    kind: 'user',
    index,
    raw,
    text: rest.trim(),
    ...(workdir ? { workdir } : {}),
    files,
  };
}

export function parseThread(messages: HistoryMessage[]): Entry[] {
  const entries: Entry[] = [];
  const open = new Map<string, ToolEntry>();
  for (const [index, message] of messages.entries()) {
    if (message.role === 'user') {
      entries.push(parseUserMessage(textOf(message.content), index));
    } else if (message.role === 'assistant') {
      const raw = message.metadata?.tool_calls;
      const calls = Array.isArray(raw) ? (raw as unknown as ToolCallRecord[]) : [];
      const tools: ToolEntry[] = calls.map((call) => ({ call }));
      calls.forEach((call, index) => {
        if (call.id) open.set(call.id, tools[index]);
      });
      entries.push({ kind: 'assistant', text: textOf(message.content), tools, index });
    } else if (message.role === 'tool') {
      const result = textOf(message.content);
      const hit = message.tool_call_id ? open.get(message.tool_call_id) : undefined;
      if (hit) hit.result = result;
      else
        entries.push({
          kind: 'assistant',
          text: '',
          tools: [{ call: { name: message.name ?? 'tool' }, result }],
          index,
        });
    }
  }
  return entries.filter(
    (entry) => entry.kind === 'user' || Boolean(entry.text) || entry.tools.length > 0,
  );
}

const markdownPlugins = [remarkGfm];
const hiddenMarkdownElements = ['img'];
const artifactScheme = 'artifact://';

function artifactBasename(value: string): string {
  const clean = value.split(/[?#]/)[0].replace(/^(sandbox:|file:)/i, '');
  return clean.split('/').pop()?.trim().toLowerCase() ?? '';
}

function findArtifact(text: string, artifacts: Artifact[]): Artifact | undefined {
  const name = artifactBasename(text);
  if (!name) return undefined;
  return artifacts.find((item) => item.name.toLowerCase() === name);
}

// Link bare artifact filenames in prose while leaving code fences, inline code
// and existing Markdown links untouched.
function linkifyArtifacts(text: string, artifacts: Artifact[]): string {
  if (!artifacts.length) return text;
  const protectedPattern = /(```[\s\S]*?```|`[^`\n]+`|\[[^\]\n]*\]\([^)\n]*\))/g;
  return text
    .split(protectedPattern)
    .map((segment) => {
      if (segment.startsWith('```') || segment.startsWith('`') || segment.startsWith('[')) {
        return segment;
      }
      return segment.replace(/([\w.-]+(?:\/[\w.-]+)*\.[A-Za-z0-9]+)/g, (match) => {
        const target = findArtifact(match, artifacts);
        return target ? `[${match}](${artifactScheme}${encodeURIComponent(target.id)})` : match;
      });
    })
    .join('');
}

const noArtifacts: Artifact[] = [];

const ReplyText = memo(function ReplyText({
  text,
  artifacts = noArtifacts,
  onOpenArtifact,
}: {
  text: string;
  artifacts?: Artifact[];
  onOpenArtifact?: (id: string) => void;
}) {
  const components = useMemo<Components>(
    () => ({
      pre: ({ children }) => <>{children}</>,
      table: ({ children }) => (
        <div className="markdown-table-scroll" role="region" aria-label="回复表格" tabIndex={0}>
          <table>{children}</table>
        </div>
      ),
      a: ({ href, children }) => {
        const target = href?.startsWith(artifactScheme)
          ? artifacts.find(
              (item) => item.id === decodeURIComponent(href.slice(artifactScheme.length)),
            )
          : (findArtifact(href ?? '', artifacts) ??
            findArtifact(String(children ?? ''), artifacts));
        if (target && onOpenArtifact) {
          return (
            <button
              type="button"
              className="inline-file-link"
              title={`在右侧预览 ${target.name}`}
              onClick={() => onOpenArtifact(target.id)}
            >
              <FileText aria-hidden="true" />
              <span>{children}</span>
            </button>
          );
        }
        return <a href={href}>{children}</a>;
      },
      code: ({ children, className }) => {
        const text = nodeText(children);
        if (className || text.includes('\n')) {
          return <CodeBlock className={className}>{children}</CodeBlock>;
        }
        const target = findArtifact(text, artifacts);
        if (target && onOpenArtifact) {
          return (
            <button
              type="button"
              className="inline-file-link"
              title={`在右侧预览 ${target.name}`}
              onClick={() => onOpenArtifact(target.id)}
            >
              <FileText aria-hidden="true" />
              <span>{children}</span>
            </button>
          );
        }
        return <code className={className}>{children}</code>;
      },
    }),
    [artifacts, onOpenArtifact],
  );
  const source = useMemo(() => linkifyArtifacts(text, artifacts), [text, artifacts]);
  return (
    <div className="markdown">
      <Markdown
        skipHtml
        disallowedElements={hiddenMarkdownElements}
        components={components}
        remarkPlugins={markdownPlugins}
      >
        {source}
      </Markdown>
    </div>
  );
});

function CopyReply({ text }: { text: string }) {
  const [result, setResult] = useState<'copied' | 'failed'>();
  return (
    <div className="reply-actions">
      <button
        type="button"
        className="icon-btn"
        title="复制回复"
        aria-label="复制回复"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(text);
            setResult('copied');
          } catch {
            setResult('failed');
          }
        }}
      >
        {result === 'copied' ? <Check /> : <Copy />}
      </button>
      <span className={result === 'failed' ? '' : 'sr-only'} aria-live="polite">
        {result === 'copied' ? '已复制回复' : result === 'failed' ? '无法复制，请手动选取文本' : ''}
      </span>
    </div>
  );
}

type AttachmentDraft = { id: string; name: string; size: number; content: string };

type SpeechResult = { 0: { transcript: string }; isFinal: boolean; length: number };
type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start(): void;
  stop(): void;
  onresult: ((event: { results: ArrayLike<SpeechResult> }) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
};

function formatSize(size: number) {
  if (size < 1024) return `${size} B`;
  return `${(size / 1024).toFixed(1)} KB`;
}

function dragHasFiles(event: React.DragEvent) {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files');
}

type ComposerState = Pick<State, 'models' | 'model' | 'autoApprove' | 'workdir' | 'pendingFiles'>;

const Composer = memo(function Composer({
  text,
  setText,
  onSend,
  blocked,
  status,
  autoFocus,
  inputRef,
  state,
  store,
}: {
  text: string;
  setText: (value: string) => void;
  onSend: (text: string, mode: Mode) => Promise<boolean>;
  blocked: boolean;
  status?: string;
  autoFocus?: boolean;
  inputRef: Ref<HTMLTextAreaElement>;
  state: ComposerState;
  store: WorkspaceStore;
}) {
  const { models, model, autoApprove, workdir } = state;
  const [attachments, setAttachments] = useState<AttachmentDraft[]>([]);
  const [fileNote, setFileNote] = useState('');
  const [menu, setMenu] = useState<'model' | 'permission' | 'workdir' | 'prompts' | null>(null);
  const [workdirDraft, setWorkdirDraft] = useState('');
  const [prompts, setPrompts] = useState(loadPrompts);
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState('');
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const recognition = useRef<SpeechRecognitionLike | null>(null);
  const speechBase = useRef('');
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (!state.pendingFiles.length) return;
    const incoming = state.pendingFiles;
    store.clearPendingFiles();
    const next = [...attachments];
    const notes = new Set<string>();
    for (const file of incoming) {
      if (next.length >= 5) {
        notes.add('最多添加 5 个附件');
        break;
      }
      if (next.some((item) => item.id === file.id)) continue;
      const used = next.reduce((sum, item) => sum + item.content.length, 0);
      if (used + file.content.length > 12000) {
        notes.add('附件内容总计超出 12000 字符');
        continue;
      }
      next.push({ ...file });
    }
    setAttachments(next);
    if (notes.size) setFileNote([...notes].join('；'));
  }, [attachments, state.pendingFiles, store]);

  useEffect(() => {
    if (!menu) return;
    const trigger = form.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]');
    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !trigger?.parentElement?.contains(event.target)) {
        setMenu(null);
      }
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setMenu(null);
      trigger?.focus();
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', escape);
    };
  }, [menu]);

  const addFiles = async (list: FileList | null) => {
    if (!list?.length) return;
    const next = [...attachments];
    const notes: string[] = [];
    for (const file of Array.from(list)) {
      if (next.length >= 5) {
        notes.push('最多添加 5 个附件');
        break;
      }
      if (file.size > 64_000) {
        notes.push(`${file.name} 超过 64KB`);
        continue;
      }
      const content = await file.text();
      if (content.includes('\u0000')) {
        notes.push(`${file.name} 不是文本文件`);
        continue;
      }
      const used = next.reduce((sum, item) => sum + item.content.length, 0);
      if (used + content.length > 12000) {
        notes.push('附件内容总计超出 12000 字符');
        continue;
      }
      next.push({
        id: `${file.name}-${Date.now()}-${Math.random().toString(36).slice(2)}`,
        name: file.name,
        size: file.size,
        content,
      });
    }
    setAttachments(next);
    setFileNote(notes.join('；'));
    if (fileInput.current) fileInput.current.value = '';
  };

  const compose = (raw: string) => {
    const parts: string[] = [];
    if (workdir.trim()) parts.push(`[工作目录: ${workdir.trim()}]`);
    parts.push(raw);
    for (const file of attachments)
      parts.push(`<附件 name="${file.name.replaceAll('"', "'")}">\n${file.content}\n</附件>`);
    return parts.join('\n\n');
  };

  const submit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!text.trim() || blocked) return;
    const message = compose(text.trim());
    if (message.length > 16000) {
      setFileNote('消息加上附件后超过 16000 字符上限');
      return;
    }
    const choice = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
    const mode = choice === 'plan_only' ? choice : 'execute';
    setFileNote('');
    setMenu(null);
    void onSend(message, mode).then((sent) => {
      if (sent) setAttachments([]);
    });
  };

  const toggleVoice = () => {
    const speechWindow = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const Ctor = speechWindow.SpeechRecognition ?? speechWindow.webkitSpeechRecognition;
    if (!Ctor) {
      setVoiceNote('当前浏览器不支持语音输入，建议使用 Chrome 或 Edge');
      return;
    }
    if (listening) {
      recognition.current?.stop();
      setListening(false);
      setVoiceNote('');
      return;
    }
    try {
      const rec = recognition.current ?? new Ctor();
      recognition.current = rec;
      rec.lang = 'zh-CN';
      rec.continuous = false;
      rec.interimResults = false;
      speechBase.current = text ? `${text.trim()} ` : '';
      rec.onresult = (event) => {
        let transcript = '';
        for (let index = 0; index < event.results.length; index += 1)
          transcript += event.results[index][0]?.transcript ?? '';
        setText(`${speechBase.current}${transcript}`.trimStart());
      };
      rec.onerror = (event) => {
        setListening(false);
        setVoiceNote(event.error === 'not-allowed' ? '麦克风权限未授权' : '语音识别失败');
      };
      rec.onend = () => setListening(false);
      rec.start();
      setListening(true);
      setVoiceNote('正在聆听…');
    } catch {
      setListening(false);
      setVoiceNote('无法启动语音输入');
    }
  };

  const workdirLabel = workdir
    ? (workdir.split(/[\\/]/).filter(Boolean).pop() ?? workdir)
    : '工作目录';

  return (
    <form
      ref={form}
      className="composer"
      onSubmit={submit}
      onDragEnter={(event) => {
        if (!dragHasFiles(event)) return;
        event.preventDefault();
        dragDepth.current += 1;
        if (!blocked) setDragging(true);
      }}
      onDragOver={(event) => {
        if (!dragHasFiles(event)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
      }}
      onDragLeave={() => {
        dragDepth.current = Math.max(0, dragDepth.current - 1);
        if (!dragDepth.current) setDragging(false);
      }}
      onDrop={(event) => {
        if (!dragHasFiles(event)) return;
        event.preventDefault();
        dragDepth.current = 0;
        setDragging(false);
        if (!blocked) void addFiles(event.dataTransfer.files);
      }}
    >
      {dragging && (
        <div className="composer-drop">
          <Paperclip aria-hidden="true" />
          <span>松开以添加文本附件</span>
        </div>
      )}
      {attachments.length > 0 && (
        <div className="attachment-row">
          {attachments.map((file) => (
            <span className="attachment-chip" key={file.id}>
              <Paperclip />
              <span className="attachment-name">{file.name}</span>
              <small>{formatSize(file.size)}</small>
              <button
                type="button"
                aria-label={`移除附件 ${file.name}`}
                onClick={() =>
                  setAttachments((items) => items.filter((item) => item.id !== file.id))
                }
              >
                <X />
              </button>
            </span>
          ))}
        </div>
      )}
      <textarea
        ref={inputRef}
        aria-label="消息"
        placeholder="给 Agentic 发消息…"
        rows={2}
        value={text}
        disabled={blocked}
        autoFocus={autoFocus}
        maxLength={16000}
        onChange={(event) => setText(event.target.value)}
        onPaste={(event) => {
          const dropped = event.clipboardData?.files;
          if (!dropped?.length || blocked) return;
          if (event.clipboardData.getData('text/plain')) return;
          event.preventDefault();
          void addFiles(dropped);
        }}
        onKeyDown={(event) => {
          if (
            event.key !== 'Enter' ||
            event.shiftKey ||
            event.nativeEvent.isComposing ||
            event.keyCode === 229
          )
            return;
          event.preventDefault();
          if (!blocked && text.trim()) {
            const send =
              event.currentTarget.form?.querySelector<HTMLButtonElement>('button[value="execute"]');
            if (send) event.currentTarget.form?.requestSubmit(send);
          }
        }}
      />
      {fileNote && (
        <p className="composer-note" role="status">
          {fileNote}
        </p>
      )}
      {voiceNote && (
        <p className="composer-note" role="status">
          {voiceNote}
        </p>
      )}
      <div className="composer-bar">
        <div className="composer-tools">
          <button
            type="button"
            className="tool-btn tool-icon"
            aria-label="添加附件"
            title="上传文本文件"
            disabled={blocked}
            onClick={() => fileInput.current?.click()}
          >
            <Plus />
          </button>
          <input
            ref={fileInput}
            type="file"
            className="sr-only"
            multiple
            accept=".txt,.md,.markdown,.json,.csv,.tsv,.log,.yaml,.yml,.xml,.html,.css,.js,.ts,.tsx,.jsx,.py,.sql,.toml,.ini,text/*"
            onChange={(event) => void addFiles(event.target.files)}
          />
          {models.length > 0 && (
            <div className="tool-menu">
              <button
                type="button"
                className="tool-btn"
                aria-label="模型选择"
                aria-haspopup="menu"
                aria-expanded={menu === 'model'}
                disabled={blocked}
                onClick={() => setMenu(menu === 'model' ? null : 'model')}
              >
                <Sparkles />
                <span className="tool-label">{model ?? '选择模型'}</span>
                <ChevronDown />
              </button>
              {menu === 'model' && (
                <div className="tool-popover" role="menu" aria-label="选择模型">
                  {models.map((item) => (
                    <button
                      key={item.name}
                      type="button"
                      role="menuitemradio"
                      aria-checked={item.name === model}
                      className="tool-option"
                      onClick={() => {
                        store.selectModel(item.name);
                        setMenu(null);
                      }}
                    >
                      <span>{item.name}</span>
                      {item.default && <span className="tool-tag">默认</span>}
                      {item.name === model && <Check />}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          <div className="tool-menu">
            <button
              type="button"
              className={`tool-btn${autoApprove ? ' warn' : ''}`}
              aria-label="权限审批"
              aria-haspopup="menu"
              aria-expanded={menu === 'permission'}
              disabled={blocked}
              onClick={() => setMenu(menu === 'permission' ? null : 'permission')}
            >
              <ShieldCheck />
              <span className="tool-label">{autoApprove ? '自动批准' : '需审批'}</span>
              <ChevronDown />
            </button>
            {menu === 'permission' && (
              <div className="tool-popover tool-popover-wide" role="menu" aria-label="权限审批">
                <button
                  type="button"
                  role="menuitemradio"
                  aria-checked={!autoApprove}
                  className="tool-option stacked"
                  onClick={() => {
                    store.setAutoApprove(false);
                    setMenu(null);
                  }}
                >
                  <span>
                    <strong>逐项审批</strong>
                    <small>工具调用暂停，等待你确认后执行</small>
                  </span>
                  {!autoApprove && <Check />}
                </button>
                <button
                  type="button"
                  role="menuitemradio"
                  aria-checked={autoApprove}
                  className="tool-option stacked danger"
                  onClick={() => {
                    store.setAutoApprove(true);
                    setMenu(null);
                  }}
                >
                  <span>
                    <strong>自动批准</strong>
                    <small>自动同意需要审批的工具调用</small>
                  </span>
                  {autoApprove && <Check />}
                </button>
              </div>
            )}
          </div>
          <div className="tool-menu">
            <button
              type="button"
              className="tool-btn"
              aria-label="工作目录"
              aria-haspopup="menu"
              aria-expanded={menu === 'workdir'}
              title={workdir || '未选择工作目录'}
              disabled={blocked}
              onClick={() => {
                if (menu === 'workdir') setMenu(null);
                else {
                  setWorkdirDraft(workdir);
                  setMenu('workdir');
                }
              }}
            >
              <Folder />
              <span className="tool-label">{workdirLabel}</span>
              <ChevronDown />
            </button>
            {menu === 'workdir' && (
              <div className="tool-popover tool-popover-wide" role="menu" aria-label="工作目录">
                <label className="tool-field">
                  工作目录路径
                  <input
                    aria-label="工作目录路径"
                    value={workdirDraft}
                    placeholder="/workspace"
                    maxLength={500}
                    onChange={(event) => setWorkdirDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key !== 'Enter') return;
                      event.preventDefault();
                      store.setWorkdir(workdirDraft);
                      setMenu(null);
                    }}
                  />
                </label>
                <div className="tool-popover-actions">
                  <button
                    type="button"
                    className="tool-primary"
                    onClick={() => {
                      store.setWorkdir(workdirDraft);
                      setMenu(null);
                    }}
                  >
                    应用
                  </button>
                  <button
                    type="button"
                    className="tool-secondary"
                    onClick={() => {
                      store.setWorkdir('');
                      setWorkdirDraft('');
                      setMenu(null);
                    }}
                  >
                    清除
                  </button>
                </div>
                <p className="tool-hint">工作目录会随消息告知智能体，便于在正确路径下读写文件。</p>
              </div>
            )}
          </div>
          <div className="tool-menu">
            <button
              type="button"
              className="tool-btn"
              aria-label="提示词模板"
              aria-haspopup="menu"
              aria-expanded={menu === 'prompts'}
              disabled={blocked}
              onClick={() => setMenu(menu === 'prompts' ? null : 'prompts')}
            >
              <LibraryBig />
              <span className="tool-label">模板</span>
              <ChevronDown />
            </button>
            {menu === 'prompts' && (
              <div
                className="tool-popover tool-popover-wide prompt-popover"
                role="menu"
                aria-label="提示词模板"
              >
                {prompts.map((item) => (
                  <div className="prompt-row" key={item.id}>
                    <button
                      type="button"
                      role="menuitem"
                      className="tool-option stacked"
                      onClick={() => {
                        setText(item.text);
                        setMenu(null);
                        form.current?.querySelector<HTMLTextAreaElement>('textarea')?.focus();
                      }}
                    >
                      <span>
                        <strong>{item.title}</strong>
                        <small>{item.text.trim().replace(/\s+/g, ' ').slice(0, 46)}</small>
                      </span>
                    </button>
                    {!item.builtin && (
                      <button
                        type="button"
                        className="icon-btn"
                        title={`删除模板 ${item.title}`}
                        aria-label={`删除模板 ${item.title}`}
                        onClick={() => setPrompts(removePrompt(item.id))}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    )}
                  </div>
                ))}
                <div className="tool-popover-actions">
                  <button
                    type="button"
                    className="tool-secondary"
                    disabled={!text.trim()}
                    onClick={() => setPrompts(addPrompt(text.trim().slice(0, 16), text))}
                  >
                    把当前输入存为模板
                  </button>
                </div>
              </div>
            )}
          </div>
          <button
            type="submit"
            value="plan_only"
            className="chip-btn"
            aria-label="规划"
            disabled={blocked || !text.trim()}
          >
            <ClipboardList /> 规划
          </button>
        </div>
        <div className="composer-right">
          {status && (
            <span className="run-status" role="status">
              {status}
            </span>
          )}
          <button
            type="button"
            className={`icon-btn mic-btn${listening ? ' listening' : ''}`}
            aria-label={listening ? '停止语音输入' : '语音输入'}
            aria-pressed={listening}
            title="语音输入"
            disabled={blocked}
            onClick={toggleVoice}
          >
            <Mic />
          </button>
          <button
            type="submit"
            value="execute"
            className="send-btn"
            aria-label="发送"
            title="发送"
            disabled={blocked || !text.trim()}
          >
            <ArrowUp />
          </button>
        </div>
      </div>
    </form>
  );
});

function ToolList({ tools }: { tools: ToolEntry[] }) {
  return (
    <div className="tool-list">
      {tools.map((tool, index) => (
        <details className="tool-card" key={tool.call.id ?? index}>
          <summary>
            <span className="tool-glyph">
              <Wrench />
            </span>
            <span className="tool-name">{tool.call.name}</span>
            <span className="tool-state" data-done={tool.result !== undefined}>
              {tool.result !== undefined ? (
                <Check aria-hidden="true" />
              ) : (
                <Loader2 className="spin" aria-hidden="true" />
              )}
              {tool.result !== undefined ? '已完成' : '已调用'}
            </span>
            <ChevronDown className="tool-chevron" />
          </summary>
          <div className="tool-body">
            {tool.call.arguments && (
              <div className="tool-field">
                <span className="tool-label">参数</span>
                <pre>{display(tool.call.arguments)}</pre>
              </div>
            )}
            {tool.result !== undefined && (
              <div className="tool-field">
                <span className="tool-label">结果</span>
                <pre>{tool.result || '（空）'}</pre>
              </div>
            )}
          </div>
        </details>
      ))}
    </div>
  );
}

function ApprovalCard({ state, store }: { state: State; store: WorkspaceStore }) {
  const approval = state.run?.approval;
  const blocked = state.busy;
  if (!approval) return null;
  return (
    <form
      className="approval-card"
      key={approval.request_id}
      onSubmit={(event) => {
        event.preventDefault();
        const approved =
          (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'approve';
        const reason = String(new FormData(event.currentTarget).get('reason') ?? '');
        void store.action(() => store.decide(approved, reason.trim()));
      }}
    >
      <header className="approval-head">
        <span className="approval-icon">
          <Wrench />
        </span>
        <div>
          <h3>工具审批</h3>
          <p className="muted">Agent 需要你的许可才能调用下面这个工具</p>
        </div>
      </header>
      <div className="approval-tool">
        <code>{approval.tool_name}</code>
        {approval.reason && <span className="muted"> · {approval.reason}</span>}
      </div>
      <pre className="approval-args">{display(approval.arguments)}</pre>
      <input
        name="reason"
        aria-label="审批理由"
        placeholder="审批理由（可选）"
        maxLength={2000}
        disabled={blocked}
      />
      <div className="approval-actions">
        <button value="reject" disabled={blocked}>
          拒绝
        </button>
        <button value="approve" className="primary" disabled={blocked}>
          批准执行
        </button>
      </div>
    </form>
  );
}

function TraceChips({ trace }: { trace: TraceStep[] }) {
  return (
    <ol className="trace">
      {trace.map((step, index) => (
        <li key={index} className="trace-step" data-state={step.state}>
          {step.kind === 'tool' ? <Wrench /> : <Bot />}
          <span>
            {step.kind === 'tool'
              ? `${step.state === 'running' ? '正在调用' : '已调用'} ${step.label}`
              : step.label}
          </span>
          {step.state === 'running' ? <Loader2 className="spin" /> : <Check />}
        </li>
      ))}
    </ol>
  );
}

function LiveRun({ state, store }: { state: State; store: WorkspaceStore }) {
  const deferredTranscript = useDeferredValue(state.run?.transcript ?? '');
  const run = state.run;
  if (!run) return null;
  const busy = state.busy;
  const activeTask = Boolean(
    state.task && ['queued', 'running', 'paused'].includes(state.task.status),
  );
  const stoppable = run.controllable || activeTask;
  const streaming = !run.approval && (run.controllable || run.status === 'Running');
  return (
    <article className="msg assistant live" data-streaming={streaming ? 'true' : undefined}>
      <div className="msg-body">
        <header className="msg-head">
          <span className="msg-avatar" aria-hidden="true">
            <Sparkles />
          </span>
          <span className="msg-author">Agentic</span>
          <span className="live-chip" data-active={run.controllable ? 'true' : undefined}>
            {run.controllable && <span className="pulse" />}
            {statusText(run.status)}
            {run.id && <code>#{run.id.slice(0, 8)}</code>}
          </span>
        </header>
        {run.trace.length > 0 && <TraceChips trace={run.trace} />}
        {run.transcript && deferredTranscript && <ReplyText text={deferredTranscript} />}
        {run.approval && <ApprovalCard state={state} store={store} />}
        {(run.controllable || stoppable) && (
          <div className="live-controls">
            {run.controllable && (
              <form
                className="steer"
                onSubmit={(event) => {
                  event.preventDefault();
                  const field = event.currentTarget.elements.namedItem(
                    'guidance',
                  ) as HTMLInputElement;
                  if (field.value.trim())
                    void store
                      .action(() => store.steer(field.value.trim()), false)
                      .then((ok) => {
                        if (ok) field.value = '';
                      });
                }}
              >
                <input
                  name="guidance"
                  aria-label="引导消息"
                  placeholder="给这次运行补充指令…"
                  required
                  maxLength={16000}
                  disabled={busy}
                />
                <button disabled={busy}>排队引导</button>
              </form>
            )}
            <button
              type="button"
              className="stop-btn"
              disabled={busy}
              onClick={() => void store.action(() => store.stop(), false)}
            >
              <Square /> 停止
            </button>
          </div>
        )}
      </div>
    </article>
  );
}

function PlanCard({ state, store }: { state: State; store: WorkspaceStore }) {
  const draft = state.draft;
  const blocked = state.busy || Boolean(state.run?.approval);
  if (!draft) return null;
  return (
    <form
      className="plan-card"
      onSubmit={(event) => {
        event.preventDefault();
        if (draft.steps.length && draft.steps.every((step) => step.trim()))
          void store.action(() =>
            store.execute({
              mode: 'execute',
              input: draft.input,
              session_id: draft.sessionId,
              plan: { steps: draft.steps.map((step) => step.trim()) },
            }),
          );
      }}
    >
      <header className="plan-head">
        <span className="plan-icon">
          <ClipboardList />
        </span>
        <div>
          <h3>执行计划</h3>
          <p className="muted">可以先修改、增删步骤，再交给 Agent 执行</p>
        </div>
      </header>
      <ol className="plan-steps">
        {draft.steps.map((step, index) => (
          <li key={index}>
            <span className="plan-num">{index + 1}</span>
            <textarea
              aria-label={`计划步骤 ${index + 1}`}
              value={step}
              disabled={blocked}
              required
              rows={2}
              maxLength={2000}
              onChange={(event) =>
                store.updateDraft(
                  draft.steps.map((text, position) =>
                    index === position ? event.target.value : text,
                  ),
                )
              }
            />
            <button
              type="button"
              className="icon-btn ghost"
              disabled={blocked}
              aria-label={`移除步骤 ${index + 1}`}
              title="移除步骤"
              onClick={() =>
                store.updateDraft(draft.steps.filter((_, position) => index !== position))
              }
            >
              <X />
            </button>
          </li>
        ))}
      </ol>
      <div className="plan-actions">
        <button
          type="button"
          className="chip-btn"
          disabled={blocked || draft.steps.length >= 20}
          onClick={() => store.updateDraft([...draft.steps, ''])}
        >
          <Plus /> 添加步骤
        </button>
        <span className="spacer" />
        <button
          type="button"
          className="ghost-btn"
          disabled={blocked}
          onClick={() => store.updateDraft()}
        >
          放弃
        </button>
        <button
          className="primary"
          disabled={blocked || !draft.steps.length || !draft.steps.every((step) => step.trim())}
        >
          <Play /> 执行计划
        </button>
      </div>
    </form>
  );
}

type UserEntry = Extract<Entry, { kind: 'user' }>;
type AssistantEntry = Extract<Entry, { kind: 'assistant' }>;

const UserMessage = memo(function UserMessage({
  entry,
  blocked,
  store,
}: {
  entry: UserEntry;
  blocked: boolean;
  store: WorkspaceStore;
}) {
  return (
    <article className="msg user" data-message={entry.index}>
      <div className="msg-body">
        <div className="bubble user-bubble">
          {entry.workdir && (
            <span className="msg-workdir">
              <Folder /> {entry.workdir}
            </span>
          )}
          {entry.files.length > 0 && (
            <div className="msg-attachments">
              {entry.files.map((file, fileIndex) => (
                <details className="msg-attachment" key={fileIndex}>
                  <summary>
                    <Paperclip /> {file.name}
                  </summary>
                  <pre>{file.content}</pre>
                </details>
              ))}
            </div>
          )}
          {entry.text && <span className="bubble-text">{entry.text}</span>}
        </div>
        <div className="message-actions">
          <CopyButton text={entry.text} label="复制消息" />
          <button
            type="button"
            className="icon-btn"
            title="编辑并分支"
            aria-label="编辑并分支"
            disabled={blocked}
            onClick={() => {
              const text = window.prompt('编辑后从该消息创建分支', entry.text)?.trim();
              if (!text) return;
              const lf = String.fromCharCode(10);
              const input = [
                entry.workdir && `[工作目录: ${entry.workdir}]`,
                text,
                ...entry.files.map(({ name, content }) =>
                  [`<附件 name="${name}">`, content, '</附件>'].join(lf),
                ),
              ]
                .filter(Boolean)
                .join(lf + lf);
              void store.action(async () => {
                if (input.length > 16000) throw new Error('消息与附件超过 16000 字符');
                await store.resendMessage(entry.index, input);
              });
            }}
          >
            <Pencil />
          </button>
          <button
            type="button"
            className="icon-btn"
            title="重新生成分支"
            aria-label="重新生成分支"
            disabled={blocked}
            onClick={() => void store.action(() => store.resendMessage(entry.index, entry.raw))}
          >
            <RotateCcw />
          </button>
        </div>
      </div>
    </article>
  );
});

const AssistantMessage = memo(function AssistantMessage({
  entry,
  artifacts,
  onOpenArtifact,
  blocked,
  previous,
  store,
}: {
  entry: AssistantEntry;
  artifacts: Artifact[];
  onOpenArtifact?: (id: string) => void;
  blocked: boolean;
  previous?: UserEntry;
  store: WorkspaceStore;
}) {
  return (
    <article className="msg assistant" data-message={entry.index}>
      <div className="msg-body">
        <header className="msg-head">
          <span className="msg-avatar" aria-hidden="true">
            <Sparkles />
          </span>
          <span className="msg-author">Agentic</span>
        </header>
        {entry.text && (
          <ReplyText text={entry.text} artifacts={artifacts} onOpenArtifact={onOpenArtifact} />
        )}
        {entry.tools.length > 0 && <ToolList tools={entry.tools} />}
        <div className="message-actions">
          {entry.text && <CopyReply text={entry.text} />}
          {previous && (
            <button
              type="button"
              className="icon-btn"
              title="重新生成"
              aria-label="重新生成"
              disabled={blocked}
              onClick={() => {
                void store.action(() => store.resendMessage(previous.index, previous.raw));
              }}
            >
              <RotateCcw aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </article>
  );
});

type RailItem = { index: number; no: number; kind: 'user' | 'assistant'; label: string };

const ThreadRail = memo(function ThreadRail({
  items,
  activeNo,
  preview,
  threadKey,
  menuOpen,
  railId,
  toggleRef,
  onToggle,
  onMenuClose,
  onJump,
  onPreview,
  onPreviewClear,
}: {
  items: RailItem[];
  activeNo: number;
  preview?: { thread: string; ordinal: number; top: number };
  threadKey: string;
  menuOpen: boolean;
  railId: string;
  toggleRef: RefObject<HTMLButtonElement | null>;
  onToggle: () => void;
  onMenuClose: () => void;
  onJump: (index: number, ordinal: number) => void;
  onPreview: (button: HTMLButtonElement, ordinal: number) => void;
  onPreviewClear: () => void;
}) {
  return (
    <nav
      className="thread-rail"
      aria-label="消息定位"
      data-dense={items.length > 30 ? 'true' : 'false'}
      data-menu-open={menuOpen}
      onMouseLeave={onPreviewClear}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !menuOpen) return;
        event.stopPropagation();
        onMenuClose();
      }}
    >
      <button
        ref={toggleRef}
        type="button"
        className="icon-btn rail-toggle"
        aria-expanded={menuOpen}
        aria-controls={railId}
        aria-label="消息定位"
        title="消息定位"
        onClick={onToggle}
      >
        <List aria-hidden="true" />
      </button>
      <div id={railId} className="rail-list" onScroll={onPreviewClear}>
        {items.map((item, ordinal) => (
          <button
            key={item.index}
            type="button"
            className="rail-tick"
            aria-current={ordinal === activeNo ? 'true' : undefined}
            data-kind={item.kind}
            aria-label={`定位消息 ${item.no}`}
            aria-description={item.label.slice(0, 160) || '（空消息）'}
            onFocus={(event) => onPreview(event.currentTarget, ordinal)}
            onBlur={onPreviewClear}
            onMouseEnter={(event) => onPreview(event.currentTarget, ordinal)}
            onClick={() => onJump(item.index, ordinal)}
          >
            <span className="rail-label">
              {item.no}. {item.label.slice(0, 160) || '（空消息）'}
            </span>
          </button>
        ))}
      </div>
      {preview?.thread === threadKey && items[preview.ordinal] && (
        <span className="rail-pop" style={{ top: preview.top }} aria-hidden="true">
          {items[preview.ordinal].label.slice(0, 160) || '（空消息）'}
        </span>
      )}
    </nav>
  );
});

export function Conversation({
  state,
  store,
  onSend,
  onOpenArtifact,
  findOpen,
  onFindOpen,
  onFindClose,
  findSeed,
}: {
  state: State;
  store: WorkspaceStore;
  onSend?: (text: string, mode: Mode) => Promise<boolean>;
  onOpenArtifact?: (id: string) => void;
  findOpen?: boolean;
  onFindOpen?: () => void;
  onFindClose?: () => void;
  findSeed?: { text: string; seq: number; message?: number };
}) {
  const { history, run, draft, task, busy } = state;
  const [message, setMessage] = useState('');
  const [awayFromLatest, setAwayFromLatest] = useState(false);
  const [ownFind, setOwnFind] = useState(false);
  const findVisible = findOpen ?? ownFind;
  const openFind = useCallback(() => {
    if (onFindOpen) onFindOpen();
    else setOwnFind(true);
  }, [onFindOpen]);
  const closeFind = useCallback(() => {
    if (onFindClose) onFindClose();
    else setOwnFind(false);
  }, [onFindClose]);
  const scroll = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true);
  const blocked = busy || Boolean(run?.approval);
  const isHome = !history && !run && !draft && !task;
  const entries = useMemo(() => {
    const parsed = parseThread(history?.history ?? []);
    if (run?.input && !run.result) {
      parsed.push(parseUserMessage(run.input, history?.history.length ?? parsed.length));
    }
    return parsed;
  }, [history, run?.input, run?.result]);
  const railItems = useMemo(
    () =>
      entries.map((entry, ordinal) => ({
        index: entry.index,
        no: ordinal + 1,
        kind: entry.kind,
        label:
          entry.kind === 'user'
            ? entry.text
            : entry.text
                .replace(/```[\s\S]*?```/g, ' ')
                .replace(/[#>*`_~|]/g, ' ')
                .replace(/\s+/g, ' ')
                .trim(),
      })),
    [entries],
  );
  const railId = useId();
  const threadKey = `${history?.id ?? ''}:${state.version ?? 1}`;
  const [railMenuThread, setRailMenuThread] = useState<string | null>(null);
  const railMenuOpen = railMenuThread === threadKey;
  const railToggle = useRef<HTMLButtonElement>(null);
  const [preview, setPreview] = useState<{ thread: string; ordinal: number; top: number }>();
  const [activeNo, setActiveNo] = useState(0);
  const jump = useRef<{ thread: string; ordinal: number; top: number } | null>(null);
  const trackFrame = useRef(0);
  const trackActive = useCallback(() => {
    const panel = scroll.current;
    if (!panel) return;
    cancelAnimationFrame(trackFrame.current);
    trackFrame.current = requestAnimationFrame(() => {
      const selected = jump.current;
      if (selected?.thread === threadKey && Math.abs(panel.scrollTop - selected.top) < 1) {
        setActiveNo(selected.ordinal);
        return;
      }
      jump.current = null;
      const nodes = panel.querySelectorAll<HTMLElement>('.msg[data-message]');
      const remaining = panel.scrollHeight - panel.clientHeight - panel.scrollTop;
      if (panel.scrollTop > 0 && remaining <= 1) {
        setActiveNo(Math.max(0, nodes.length - 1));
        return;
      }
      const edge = panel.getBoundingClientRect().top + 32;
      // Message offsets are monotonic; binary search avoids measuring every
      // message on each scroll frame in long threads.
      let low = 0;
      let high = nodes.length - 1;
      let current = 0;
      while (low <= high) {
        const mid = (low + high) >> 1;
        if (nodes[mid].getBoundingClientRect().top > edge) high = mid - 1;
        else {
          current = mid;
          low = mid + 1;
        }
      }
      setActiveNo(current);
    });
  }, [threadKey]);
  useEffect(() => {
    trackActive();
    return () => cancelAnimationFrame(trackFrame.current);
  }, [entries.length, trackActive]);
  const jumpToMessage = useCallback(
    (index: number, ordinal: number) => {
      const panel = scroll.current;
      const target = panel?.querySelector<HTMLElement>(`[data-message="${index}"]`);
      if (!panel || !target) return;
      const margin = Number.parseFloat(getComputedStyle(target).scrollMarginTop) || 0;
      panel.scrollTop +=
        target.getBoundingClientRect().top - panel.getBoundingClientRect().top - margin;
      jump.current = { thread: threadKey, ordinal, top: panel.scrollTop };
      setActiveNo(ordinal);
      // Offscreen messages use content-visibility, so their real height is only
      // known once rendered. Re-align once after the browser lays them out.
      requestAnimationFrame(() => {
        const settled = panel.querySelector<HTMLElement>(`[data-message="${index}"]`);
        if (!settled || !target.isConnected) return;
        const delta =
          settled.getBoundingClientRect().top - panel.getBoundingClientRect().top - margin;
        if (Math.abs(delta) > 1) {
          panel.scrollTop += delta;
          if (jump.current?.thread === threadKey) jump.current.top = panel.scrollTop;
        }
      });
      if (railMenuOpen) {
        setRailMenuThread(null);
        railToggle.current?.focus({ preventScroll: true });
      }
    },
    [railMenuOpen, threadKey],
  );
  const showRailPreview = useCallback(
    (button: HTMLButtonElement, ordinal: number) => {
      const list = button.parentElement;
      if (!list) return;
      const top = button.offsetTop - list.scrollTop + button.offsetHeight / 2;
      setPreview({ thread: threadKey, ordinal, top });
    },
    [threadKey],
  );
  const clearRailPreview = useCallback(() => setPreview(undefined), []);
  const toggleRailMenu = useCallback(
    () => setRailMenuThread(railMenuOpen ? null : threadKey),
    [railMenuOpen, threadKey],
  );
  const closeRailMenu = useCallback(() => {
    setRailMenuThread(null);
    railToggle.current?.focus();
  }, []);
  const lastAssistant = entries.reduce(
    (latest, entry, index) => (entry.kind === 'assistant' ? index : latest),
    -1,
  );
  const userBefore = (index: number) => {
    for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
      const candidate = entries[cursor];
      if (candidate.kind === 'user') return candidate;
    }
    return undefined;
  };
  const latestVersion = state.versions.reduce((max, item) => Math.max(max, item.version), 0);
  const viewingOld = Boolean(
    history && state.version !== undefined && latestVersion > state.version,
  );
  const liveVisible = Boolean(
    run &&
    (run.input ||
      run.trace.length ||
      run.transcript ||
      run.approval ||
      run.controllable ||
      run.status === 'Planning' ||
      run.status === 'Connecting'),
  );

  useLayoutEffect(() => {
    const panel = scroll.current;
    if (panel && follow.current) panel.scrollTop = panel.scrollHeight;
  }, [history, run, draft]);

  useEffect(() => {
    if (isHome) return;
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'f') {
        event.preventDefault();
        openFind();
      }
    };
    document.addEventListener('keydown', shortcut);
    return () => document.removeEventListener('keydown', shortcut);
  }, [isHome, openFind]);

  useEffect(() => {
    closeFind();
  }, [history?.id, closeFind]);

  const composerState = useMemo<ComposerState>(
    () => ({
      models: state.models,
      model: state.model,
      autoApprove: state.autoApprove,
      workdir: state.workdir,
      pendingFiles: state.pendingFiles,
    }),
    [state.models, state.model, state.autoApprove, state.workdir, state.pendingFiles],
  );
  const handleSend = useCallback(
    async (text: string, mode: Mode) => {
      if (!onSend) return false;
      follow.current = true;
      setAwayFromLatest(false);
      const sent = await onSend(text, mode);
      if (sent) setMessage('');
      return sent;
    },
    [onSend],
  );

  const composer = onSend ? (
    <Composer
      text={message}
      setText={setMessage}
      blocked={blocked}
      autoFocus={isHome}
      inputRef={inputRef}
      state={composerState}
      store={store}
      status={run ? statusText(run.status) : undefined}
      onSend={handleSend}
    />
  ) : null;

  if (isHome) {
    return (
      <section className="conversation home" aria-label="对话">
        <div className="home-inner">
          <div className="home-brand" aria-hidden="true">
            AGENTIC
          </div>
          <h2 className="home-title">今天，想聊点什么？</h2>
          {composer}
          <div className="suggestions">
            <button
              type="button"
              className="suggestion-card"
              aria-label="帮我规划"
              onClick={() => {
                if (!message.trim()) setMessage('帮我规划一下：');
                inputRef.current?.focus();
              }}
            >
              <span className="suggestion-icon">
                <ClipboardList aria-hidden="true" />
              </span>
              <span className="suggestion-copy">
                <span className="suggestion-title">帮我规划</span>
                <span className="suggestion-hint">先拆解步骤，确认后再执行</span>
              </span>
            </button>
            {state.ready && (
              <>
                <button
                  type="button"
                  className="suggestion-card"
                  aria-label="多智能体协作"
                  onClick={() => (location.hash = '/agents')}
                >
                  <span className="suggestion-icon">
                    <Bot aria-hidden="true" />
                  </span>
                  <span className="suggestion-copy">
                    <span className="suggestion-title">多智能体协作</span>
                    <span className="suggestion-hint">把复杂任务分给多个 Agent</span>
                  </span>
                </button>
                <button
                  type="button"
                  className="suggestion-card"
                  aria-label="管理记忆"
                  onClick={() => (location.hash = '/memory')}
                >
                  <span className="suggestion-icon">
                    <MessageSquare aria-hidden="true" />
                  </span>
                  <span className="suggestion-copy">
                    <span className="suggestion-title">管理记忆</span>
                    <span className="suggestion-hint">查看并整理长期记忆</span>
                  </span>
                </button>
              </>
            )}
          </div>
          <p className="home-hint">Enter 发送 · Shift + Enter 换行 · Ctrl + K 命令面板</p>
        </div>
      </section>
    );
  }

  return (
    <section className="conversation" aria-label="对话">
      {viewingOld && (
        <div className="version-banner" role="status">
          <History aria-hidden="true" />
          <span>
            正在查看历史版本 v{state.version}，最新为 v{latestVersion}
          </span>
          <button
            type="button"
            className="chip-btn"
            onClick={() => void store.action(() => store.inspectVersion(latestVersion, true))}
          >
            回到最新
          </button>
        </div>
      )}
      <TranscriptFind
        open={findVisible}
        onClose={closeFind}
        containerRef={scroll}
        revision={`${history?.id ?? ''}:${entries.length}:${state.version ?? 1}`}
        seed={findSeed}
      />
      {railItems.length >= 5 && (
        <ThreadRail
          items={railItems}
          activeNo={activeNo}
          preview={preview}
          threadKey={threadKey}
          menuOpen={railMenuOpen}
          railId={railId}
          toggleRef={railToggle}
          onToggle={toggleRailMenu}
          onMenuClose={closeRailMenu}
          onJump={jumpToMessage}
          onPreview={showRailPreview}
          onPreviewClear={clearRailPreview}
        />
      )}
      <div className="conversation-body">
        <div
          className="thread-scroll"
          tabIndex={-1}
          ref={scroll}
          onScroll={(event) => {
            const panel = event.currentTarget;
            follow.current = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 72;
            setAwayFromLatest(!follow.current);
            trackActive();
          }}
        >
          <div className="thread">
            {!entries.length && !liveVisible && !draft && (
              <div className="thread-empty">
                <MessageSquare />
                <p>开始新的对话</p>
              </div>
            )}
            {entries.map((entry, index) =>
              entry.kind === 'user' ? (
                <UserMessage
                  key={`user:${entry.index}`}
                  entry={entry}
                  blocked={blocked}
                  store={store}
                />
              ) : (
                <AssistantMessage
                  key={`assistant:${entry.index}`}
                  entry={entry}
                  artifacts={state.artifacts}
                  onOpenArtifact={onOpenArtifact}
                  blocked={blocked}
                  previous={
                    index === lastAssistant
                      ? (userBefore(index) as UserEntry | undefined)
                      : undefined
                  }
                  store={store}
                />
              ),
            )}
            {state.artifacts.length > 0 && (
              <div className="msg-artifacts">
                <div className="msg-artifacts-head">
                  <span>查看所有产物 ({state.artifacts.length})</span>
                </div>
                <div className="msg-artifacts-grid">
                  {state.artifacts.map((artifact) => {
                    const Icon =
                      artifact.media_type === 'image/png' || artifact.media_type === 'image/jpeg'
                        ? ImageIcon
                        : FileText;
                    return (
                      <button
                        key={artifact.id}
                        type="button"
                        className="msg-artifact-card"
                        aria-label="在右侧打开产物"
                        title={`在右侧预览 ${artifact.name}`}
                        onClick={() => onOpenArtifact?.(artifact.id)}
                      >
                        <Icon aria-hidden="true" />
                        <span className="msg-artifact-name" aria-hidden="true">
                          {artifact.name}
                        </span>
                        <small aria-hidden="true">{formatSize(artifact.size)}</small>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            {liveVisible && <LiveRun state={state} store={store} />}
            {draft && (
              <div className="plan-wrap">
                <PlanCard state={state} store={store} />
              </div>
            )}
          </div>
        </div>
        <div className="composer-dock" data-composer={Boolean(composer)}>
          {awayFromLatest && (
            <button
              type="button"
              className="jump-latest icon-btn"
              title="回到最新消息"
              aria-label="回到最新消息"
              onClick={() => {
                const panel = scroll.current;
                if (panel) panel.scrollTop = panel.scrollHeight;
                follow.current = true;
                setAwayFromLatest(false);
                if (inputRef.current && !inputRef.current.disabled)
                  inputRef.current.focus({ preventScroll: true });
                else scroll.current?.focus({ preventScroll: true });
              }}
            >
              <ArrowDown />
            </button>
          )}
          {composer}
        </div>
      </div>
    </section>
  );
}
