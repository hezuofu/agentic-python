import {
  ArrowUp,
  Bot,
  Check,
  ChevronDown,
  Clock,
  ClipboardList,
  Folder,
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
  Wrench,
  X,
} from 'lucide-react';
import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { HistoryMessage, Json, ToolCallRecord } from '../contracts';
import { display, type TraceStep, type WorkspaceStore } from '../workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;
type Mode = 'execute' | 'plan_only' | 'background';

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

type ToolEntry = { call: ToolCallRecord; result?: string };
type ParsedFile = { name: string; content: string };
type Entry =
  | { kind: 'user'; text: string; workdir?: string; files: ParsedFile[]; index: number; raw: string }
  | { kind: 'assistant'; text: string; tools: ToolEntry[] };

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
      entries.push({ kind: 'assistant', text: textOf(message.content), tools });
    } else if (message.role === 'tool') {
      const result = textOf(message.content);
      const hit = message.tool_call_id ? open.get(message.tool_call_id) : undefined;
      if (hit) hit.result = result;
      else
        entries.push({
          kind: 'assistant',
          text: '',
          tools: [{ call: { name: message.name ?? 'tool' }, result }],
        });
    }
  }
  return entries.filter(
    (entry) => entry.kind === 'user' || Boolean(entry.text) || entry.tools.length > 0,
  );
}

function HeroArt() {
  return (
    <svg className="hero-art" viewBox="0 0 220 130" aria-hidden="true">
      <defs>
        <linearGradient id="hero-cloud" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#dbeafe" />
          <stop offset="100%" stopColor="#eef2ff" />
        </linearGradient>
        <linearGradient id="hero-plane" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#3b82f6" />
          <stop offset="100%" stopColor="#6366f1" />
        </linearGradient>
      </defs>
      <ellipse cx="110" cy="112" rx="78" ry="10" fill="#e2e8f0" opacity=".65" />
      <circle cx="110" cy="60" r="48" fill="url(#hero-cloud)" />
      <circle cx="66" cy="40" r="24" fill="url(#hero-cloud)" opacity=".8" />
      <circle cx="156" cy="44" r="20" fill="url(#hero-cloud)" opacity=".8" />
      <path d="M152 30 62 62l42 10 14 26Z" fill="url(#hero-plane)" />
      <path d="M104 72 152 30 90 84Z" fill="#1d4ed8" opacity=".28" />
      <path
        d="M44 62c6-9 16-12 25-9M170 78c5-7 13-10 22-8"
        fill="none"
        stroke="#93c5fd"
        strokeWidth="2.4"
        strokeLinecap="round"
        opacity=".8"
      />
      <path d="M176 28l3.2 6.4 6.8 3.2-6.8 3.2-3.2 6.4-3.2-6.4-6.8-3.2 6.8-3.2Z" fill="#a5b4fc" />
      <circle cx="40" cy="34" r="3" fill="#bfdbfe" />
      <circle cx="190" cy="56" r="2.4" fill="#c7d2fe" />
    </svg>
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

function Composer({
  text,
  setText,
  onSend,
  blocked,
  status,
  autoFocus,
  state,
  store,
}: {
  text: string;
  setText: (value: string) => void;
  onSend: (text: string, mode: Mode) => void;
  blocked: boolean;
  status?: ReactNode;
  autoFocus?: boolean;
  state: State;
  store: WorkspaceStore;
}) {
  const { models, model, autoApprove, workdir } = state;
  const [attachments, setAttachments] = useState<AttachmentDraft[]>([]);
  const [fileNote, setFileNote] = useState('');
  const [menu, setMenu] = useState<'model' | 'permission' | 'workdir' | null>(null);
  const [workdirDraft, setWorkdirDraft] = useState('');
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const recognition = useRef<SpeechRecognitionLike | null>(null);
  const speechBase = useRef('');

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
    const mode = choice === 'plan_only' || choice === 'background' ? choice : 'execute';
    setFileNote('');
    setMenu(null);
    onSend(message, mode);
    setAttachments([]);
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
    <form className="composer" onSubmit={submit}>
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
        aria-label="消息"
        placeholder="给 Agentic 发消息…"
        rows={2}
        value={text}
        disabled={blocked}
        autoFocus={autoFocus}
        maxLength={16000}
        onChange={(event) => setText(event.target.value)}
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
          <button
            type="submit"
            value="plan_only"
            className="chip-btn"
            aria-label="规划"
            disabled={blocked || !text.trim()}
          >
            <ClipboardList /> 规划
          </button>
          <button
            type="submit"
            value="background"
            className="chip-btn"
            aria-label="后台运行"
            disabled={blocked || !text.trim()}
          >
            <Clock /> 后台运行
          </button>
        </div>
        <div className="composer-right">
          {status}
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
}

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
  const run = state.run;
  if (!run) return null;
  const busy = state.busy;
  const activeTask = Boolean(
    state.task && ['queued', 'running', 'paused'].includes(state.task.status),
  );
  const stoppable = run.controllable || activeTask;
  return (
    <article className="msg assistant live">
      <span className="avatar agent">
        <Bot />
      </span>
      <div className="msg-body">
        <header className="msg-head">
          <span className="msg-author">Agentic</span>
          <span className="live-chip" data-active={run.controllable ? 'true' : undefined}>
            {run.controllable && <span className="pulse" />}
            {statusText(run.status)}
            {run.id && <code>#{run.id.slice(0, 8)}</code>}
          </span>
        </header>
        {run.trace.length > 0 && <TraceChips trace={run.trace} />}
        {run.transcript && (
          <div className="markdown">
            <Markdown skipHtml disallowedElements={['img']} remarkPlugins={[remarkGfm]}>
              {run.transcript}
            </Markdown>
          </div>
        )}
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

export function Conversation({
  state,
  store,
  onSend,
}: {
  state: State;
  store: WorkspaceStore;
  onSend?: (text: string, mode: Mode) => Promise<boolean>;
}) {
  const { history, run, draft, task, busy } = state;
  const [message, setMessage] = useState('');
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const blocked = busy || Boolean(run?.approval);
  const isHome = !history && !run && !draft && !task;
  const entries = useMemo(() => parseThread(history?.history ?? []), [history]);
  const liveVisible = Boolean(
    run &&
    (run.trace.length ||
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

  const composer = onSend ? (
    <Composer
      text={message}
      setText={setMessage}
      blocked={blocked}
      autoFocus={isHome}
      state={state}
      store={store}
      status={
        run ? (
          <span className="run-status" role="status">
            {statusText(run.status)}
          </span>
        ) : undefined
      }
      onSend={(text, mode) => {
        follow.current = true;
        void onSend(text, mode).then((sent) => {
          if (sent) setMessage('');
        });
      }}
    />
  ) : null;

  if (isHome) {
    const suggestion = (label: string) => () => setMessage(label);
    return (
      <section className="conversation home" aria-label="对话">
        <div className="home-inner">
          <HeroArt />
          <h2 className="home-title">今天，想聊点什么？</h2>
          <p className="home-sub">描述你的目标，我可以直接执行、先出计划，或放到后台慢慢跑。</p>
          {composer}
          <div className="suggestions">
            <button type="button" className="chip" onClick={suggestion('帮我规划一下：')}>
              <ClipboardList /> 帮我规划
            </button>
            <button type="button" className="chip" onClick={() => (location.hash = '/tasks')}>
              <Clock /> 后台任务
            </button>
            <button type="button" className="chip" onClick={() => (location.hash = '/agents')}>
              <Bot /> 多智能体协作
            </button>
            <button type="button" className="chip" onClick={() => (location.hash = '/memory')}>
              <MessageSquare /> 管理记忆
            </button>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section className="conversation" aria-label="对话">
      <div
        className="thread-scroll"
        ref={scroll}
        onScroll={(event) => {
          const panel = event.currentTarget;
          follow.current = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 72;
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
              <article className="msg user" key={index}>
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
                    <div className="form-actions">
                      <button type="button" className="icon-btn" title="编辑并分支" aria-label="编辑并分支" disabled={blocked}
                        onClick={() => {
                          const text = window.prompt('编辑后从该消息创建分支', entry.text)?.trim();
                          if (!text) return;
                          const lf = String.fromCharCode(10);
                          const input = [
                            entry.workdir && `[工作目录: ${entry.workdir}]`,
                            text,
                            ...entry.files.map(({ name, content }) =>
                              [`<附件 name="${name}">`, content, '</附件>'].join(lf)),
                          ].filter(Boolean).join(lf + lf);
                          void store.action(async () => {
                            if (input.length > 16000) throw new Error('消息与附件超过 16000 字符');
                            await store.resendMessage(entry.index, input);
                          });
                        }}><Pencil /></button>
                      <button type="button" className="icon-btn" title="重新生成分支" aria-label="重新生成分支" disabled={blocked}
                        onClick={() => void store.action(() => store.resendMessage(entry.index, entry.raw))}><RotateCcw /></button>
                    </div>
                  </div>
                </div>
              </article>
            ) : (
              <article className="msg assistant" key={index}>
                <span className="avatar agent">
                  <Bot />
                </span>
                <div className="msg-body">
                  <header className="msg-head">
                    <span className="msg-author">Agentic</span>
                  </header>
                  {entry.text && (
                    <div className="markdown">
                      <Markdown skipHtml disallowedElements={['img']} remarkPlugins={[remarkGfm]}>
                        {entry.text}
                      </Markdown>
                    </div>
                  )}
                  {entry.tools.length > 0 && <ToolList tools={entry.tools} />}
                </div>
              </article>
            ),
          )}
          {liveVisible && <LiveRun state={state} store={store} />}
          {draft && (
            <div className="plan-wrap">
              <PlanCard state={state} store={store} />
            </div>
          )}
        </div>
      </div>
      <div className="composer-dock">{composer}</div>
    </section>
  );
}
