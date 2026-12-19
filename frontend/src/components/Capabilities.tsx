import {
  Bot,
  Brain,
  ChevronRight,
  CircleCheck,
  CirclePause,
  CircleX,
  GitBranch,
  LoaderCircle,
  Play,
  Plug,
  Plus,
  Puzzle,
  RefreshCw,
  Search,
  Square,
  Trash2,
  Wrench,
  Zap,
} from 'lucide-react';
import { useState } from 'react';
import type {
  AgentInfo,
  AgentOutcome,
  AgentTaskSpec,
  Connector,
  Json,
  Memory,
  OrchestrationEvent,
  Skill,
} from '../contracts';
import type { WorkspaceStore } from '../workspaceStore';
import { display } from '../workspaceStore';

type State = ReturnType<WorkspaceStore['snapshot']>;

function PageHead({
  icon: Icon,
  title,
  subtitle,
  onRefresh,
}: {
  icon: typeof Brain;
  title: string;
  subtitle: string;
  onRefresh: () => void;
}) {
  return (
    <header className="page-head">
      <div>
        <h1>
          <span className="page-icon">
            <Icon />
          </span>
          {title}
        </h1>
        <p className="muted">{subtitle}</p>
      </div>
      <button type="button" className="icon-btn" title="刷新" aria-label="刷新" onClick={onRefresh}>
        <RefreshCw />
      </button>
    </header>
  );
}

export function MemoryPage({ state, store }: { state: State; store: WorkspaceStore }) {
  const [query, setQuery] = useState('');
  const [key, setKey] = useState('');
  const [value, setValue] = useState('');
  const [editing, setEditing] = useState(false);
  const refresh = () => void store.action(() => store.loadMemories(), false);
  const records = query.trim() ? state.memorySearch : state.memories;
  return (
    <main className="page">
      <PageHead
        icon={Brain}
        title="记忆"
        subtitle={`${state.memories.length} 条长期记忆`}
        onRefresh={refresh}
      />
      <div className="toolbar">
        <form
          className="search-bar"
          onSubmit={(event) => {
            event.preventDefault();
            void store.action(() => store.searchMemory(query), false);
          }}
        >
          <Search aria-hidden="true" />
          <input
            type="search"
            aria-label="搜索记忆"
            placeholder="搜索已记住的内容"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              if (!event.target.value.trim()) store.clearMemorySearch();
            }}
          />
          <button aria-label="查找">查找</button>
        </form>
        <button type="button" className="primary" onClick={() => setEditing((open) => !open)}>
          <Plus /> 记住一条
        </button>
      </div>
      {editing && (
        <form
          className="form-card"
          onSubmit={(event) => {
            event.preventDefault();
            if (!key.trim() || !value.trim()) return;
            void store.action(async () => {
              let parsed: Json = value;
              try {
                parsed = JSON.parse(value);
              } catch {
                // Keep the raw string when it is not valid JSON.
              }
              await store.addMemory(key.trim(), parsed);
              setKey('');
              setValue('');
              setEditing(false);
              await store.loadMemories();
            });
          }}
        >
          <div className="form-row">
            <label htmlFor="memory-key">键</label>
            <input
              id="memory-key"
              aria-label="记忆键"
              placeholder="例如 preference.tone"
              value={key}
              onChange={(event) => setKey(event.target.value)}
              required
            />
          </div>
          <div className="form-row">
            <label htmlFor="memory-value">值</label>
            <textarea
              id="memory-value"
              aria-label="记忆值"
              placeholder="内容（文本或 JSON）"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              required
              rows={3}
            />
          </div>
          <div className="form-actions">
            <button type="button" className="ghost-btn" onClick={() => setEditing(false)}>
              取消
            </button>
            <button type="submit" className="primary">
              保存
            </button>
          </div>
        </form>
      )}
      <ul className="card-grid cap-list">
        {records.map((item: Memory) => (
          <li key={item.key} className="item-card">
            <div className="item-head">
              <strong className="mono">{item.key}</strong>
              <button
                type="button"
                className="icon-btn ghost danger"
                title={`删除 ${item.key}`}
                aria-label={`删除 ${item.key}`}
                onClick={() =>
                  void store.action(async () => {
                    await store.deleteMemory(item.key);
                    await store.loadMemories();
                  })
                }
              >
                <Trash2 />
              </button>
            </div>
            <pre>{display(item.value)}</pre>
            {Object.keys(item.metadata).length > 0 && (
              <small className="muted">{display(item.metadata)}</small>
            )}
          </li>
        ))}
      </ul>
      {!records.length && (
        <div className="empty-state">
          <Brain />
          <p>{query.trim() ? '没有匹配的记忆' : '还没有记住任何内容'}</p>
        </div>
      )}
    </main>
  );
}

export function SkillsPage({ state, store }: { state: State; store: WorkspaceStore }) {
  const skills: Skill[] = state.skills;
  return (
    <main className="page">
      <PageHead
        icon={Puzzle}
        title="技能"
        subtitle={`${skills.length} 个可用技能`}
        onRefresh={() => void store.action(() => store.loadSkills(), false)}
      />
      <ul className="card-grid cap-list">
        {skills.map((skill) => (
          <li key={skill.name} className="item-card">
            <div className="item-head">
              <span className="item-icon">
                <Puzzle />
              </span>
              <strong>{skill.name}</strong>
              <span className="tag">SKILL.md</span>
            </div>
            <p className="muted small">{skill.description}</p>
          </li>
        ))}
      </ul>
      {!skills.length && (
        <div className="empty-state">
          <Puzzle />
          <p>还没有配置技能。设置 AGENTIC_SKILLS_DIR 与 AGENTIC_SKILLS 后即可在此看到。</p>
        </div>
      )}
    </main>
  );
}

export function ConnectorsPage({ state, store }: { state: State; store: WorkspaceStore }) {
  const connectors: Connector[] = state.connectors;
  const [open, setOpen] = useState<string | null>(null);
  const [args, setArgs] = useState('{}');
  const [output, setOutput] = useState('');
  return (
    <main className="page">
      <PageHead
        icon={Plug}
        title="连接器"
        subtitle={`${connectors.length} 个 MCP 工具`}
        onRefresh={() => void store.action(() => store.loadConnectors(), false)}
      />
      <ul className="card-list cap-list">
        {connectors.map((tool) => (
          <li key={tool.name} className="item-card">
            <button
              type="button"
              className="item-toggle"
              aria-expanded={open === tool.name}
              onClick={() => setOpen(open === tool.name ? null : tool.name)}
            >
              <span className="item-icon">
                <Wrench />
              </span>
              <span className="item-title">
                <strong>{tool.name}</strong>
                <small className="muted">{tool.description}</small>
              </span>
              <ChevronRight className="chevron" />
            </button>
            {open === tool.name && (
              <div className="item-body">
                {tool.input_schema && (
                  <div className="tool-field">
                    <span className="tool-label">输入结构</span>
                    <pre>{display(tool.input_schema)}</pre>
                  </div>
                )}
                <div className="tool-field">
                  <span className="tool-label">调用参数（JSON）</span>
                  <textarea
                    aria-label={`调用参数 ${tool.name}`}
                    value={args}
                    onChange={(event) => setArgs(event.target.value)}
                    rows={3}
                  />
                </div>
                <div className="form-actions">
                  <button
                    type="button"
                    className="primary"
                    disabled={!tool.callable}
                    onClick={() =>
                      void store.action(async () => {
                        let parsed: Record<string, Json> = {};
                        try {
                          parsed = JSON.parse(args);
                        } catch {
                          throw new Error('参数必须是合法的 JSON');
                        }
                        const result = await store.callConnector(tool.name, parsed);
                        setOutput(display(result));
                      })
                    }
                  >
                    调用工具
                  </button>
                </div>
                {output && (
                  <div className="tool-field">
                    <span className="tool-label">返回结果</span>
                    <pre className="cap-output">{output}</pre>
                  </div>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {!connectors.length && (
        <div className="empty-state">
          <Plug />
          <p>还没有注册 MCP 连接器</p>
        </div>
      )}
    </main>
  );
}

type TaskStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'blocked';

const statusMeta = {
  pending: { label: '待运行', Icon: CirclePause },
  running: { label: '运行中', Icon: LoaderCircle },
  succeeded: { label: '成功', Icon: CircleCheck },
  failed: { label: '失败', Icon: CircleX },
  blocked: { label: '阻塞', Icon: CirclePause },
} as const;

function StatusGlyph({ status }: { status: TaskStatus }) {
  const { label, Icon } = statusMeta[status];
  return (
    <span className={`status-pill cc-status-${status}`}>
      <Icon /> {label}
    </span>
  );
}

function OutcomeBadge({ outcome }: { outcome: AgentOutcome }) {
  return <StatusGlyph status={outcome.status} />;
}

let taskSeq = 0;
function newTask(agent: string): AgentTaskSpec & { _id: number } {
  taskSeq += 1;
  return { _id: taskSeq, key: `task${taskSeq}`, agent, task: '' };
}
type EditableTask = AgentTaskSpec & { _id: number };

/** Lay tasks out in dependency waves so edges flow left-to-right. */
function layoutTasks(tasks: AgentTaskSpec[]) {
  const depth = new Map<string, number>();
  const byKey = new Map(tasks.map((task) => [task.key, task]));
  const resolve = (key: string, seen: Set<string>): number => {
    if (depth.has(key)) return depth.get(key)!;
    if (seen.has(key)) return 0;
    seen.add(key);
    const deps = byKey.get(key)?.depends_on ?? [];
    const value = deps.length ? Math.max(...deps.map((dep) => resolve(dep, seen) + 1)) : 0;
    depth.set(key, value);
    return value;
  };
  tasks.forEach((task) => resolve(task.key, new Set()));
  const waves = new Map<number, string[]>();
  tasks.forEach((task) => {
    const d = depth.get(task.key) ?? 0;
    waves.set(d, [...(waves.get(d) ?? []), task.key]);
  });
  const column = new Map<string, { x: number; y: number }>();
  waves.forEach((keys, d) => {
    keys.forEach((key, i) => column.set(key, { x: 24 + d * 196, y: 26 + i * 88 }));
  });
  const maxWave = Math.max(0, ...[...waves.keys()]);
  const maxRows = Math.max(1, ...[...waves.values()].map((keys) => keys.length));
  return {
    column,
    width: 24 + maxWave * 196 + 176,
    height: 26 + maxRows * 88 + 24,
    waves: [...waves.entries()].sort((a, b) => a[0] - b[0]).map(([, keys]) => keys),
  };
}

function DagView({ tasks, status }: { tasks: AgentTaskSpec[]; status: Record<string, string> }) {
  const { column, width, height, waves } = layoutTasks(tasks);
  return (
    <div className="cc-dag-scroll">
      <svg
        className="cc-dag"
        viewBox={`0 0 ${width} ${height}`}
        width={width}
        height={height}
        role="img"
        aria-label="任务依赖图"
      >
        <defs>
          <marker
            id="dag-arrow"
            viewBox="0 0 8 8"
            refX="6"
            refY="4"
            markerWidth="6"
            markerHeight="6"
            orient="auto"
          >
            <path d="M0 0 8 4 0 8Z" fill="currentColor" />
          </marker>
        </defs>
        {tasks.flatMap((task) =>
          (task.depends_on ?? []).map((dep) => {
            const from = column.get(dep);
            const to = column.get(task.key);
            if (!from || !to) return null;
            const x1 = from.x + 148;
            const y1 = from.y + 25;
            const x2 = to.x - 2;
            const y2 = to.y + 25;
            const mid = (x1 + x2) / 2;
            return (
              <path
                key={`${dep}-${task.key}`}
                className="cc-dag-edge"
                markerEnd="url(#dag-arrow)"
                d={`M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`}
              />
            );
          }),
        )}
        {tasks.map((task) => {
          const pos = column.get(task.key)!;
          const state = (status[task.key] ?? 'pending') as TaskStatus;
          return (
            <g
              key={task.key}
              className={`cc-dag-node cc-node-${state}`}
              transform={`translate(${pos.x}, ${pos.y})`}
            >
              <rect width={148} height={50} rx={12} />
              <text className="cc-dag-key" x={14} y={21}>
                {task.key}
              </text>
              <text className="cc-dag-agent" x={14} y={38}>
                {task.agent}
              </text>
              <circle cx={130} cy={25} r={5} />
            </g>
          );
        })}
        {waves.length === 0 && (
          <text className="cc-dag-empty" x={24} y={38}>
            还没有任务
          </text>
        )}
      </svg>
    </div>
  );
}

export function AgentsPage({ state, store }: { state: State; store: WorkspaceStore }) {
  const agents: AgentInfo[] = state.agents;
  const agentNames = agents.map((agent) => agent.name);
  const [tasks, setTasks] = useState<EditableTask[]>([]);
  const [concurrency, setConcurrency] = useState(4);

  const updateTask = (id: number, change: Partial<EditableTask>) =>
    setTasks((current) => current.map((task) => (task._id === id ? { ...task, ...change } : task)));
  const addTask = (agent?: string) =>
    setTasks((current) => [
      ...current,
      newTask(agent && agentNames.includes(agent) ? agent : (agentNames[0] ?? 'chat')),
    ]);
  const removeTask = (id: number) =>
    setTasks((current) => current.filter((task) => task._id !== id));

  const valid = tasks.length > 0 && tasks.every((task) => task.key.trim() && task.task.trim());
  const run = () => {
    const specs: AgentTaskSpec[] = tasks.map((task) => ({
      key: task.key.trim(),
      agent: task.agent,
      task: task.task.trim(),
      depends_on: task.depends_on?.length ? task.depends_on : undefined,
    }));
    void store.orchestrateLive(specs, concurrency);
  };

  const events = state.orchestrationEvents;
  const outcomes = state.orchestration?.outcomes ?? {};
  const outcomeKeys = Object.keys(outcomes);
  const succeeded = Object.values(outcomes).filter(
    (outcome) => outcome.status === 'succeeded',
  ).length;

  return (
    <main className="page cc-page">
      <PageHead
        icon={Bot}
        title="多智能体指挥中心"
        subtitle={`${agents.length} 个智能体 · 任务依赖编排 · 实时执行轨迹`}
        onRefresh={() => void store.action(() => store.loadAgents(), false)}
      />

      <div className="stat-row">
        <div className="stat">
          <span className="stat-label">智能体</span>
          <strong>{agents.length}</strong>
        </div>
        <div className="stat">
          <span className="stat-label">计划任务</span>
          <strong>{tasks.length}</strong>
        </div>
        <div className="stat">
          <span className="stat-label">已完成</span>
          <strong>{succeeded}</strong>
        </div>
        <div className="stat">
          <span className="stat-label">状态</span>
          <strong>{state.orchestrationRunning ? '编排中' : '空闲'}</strong>
        </div>
      </div>

      <section className="cc-fleet">
        <div className="section-head">
          <h2>
            <Bot /> 智能体舰队
          </h2>
          <span className="muted small">点击卡片右侧 + 为该智能体安排任务</span>
        </div>
        <div className="fleet-grid">
          {agents.map((agent) => (
            <article className="agent-card cc-agent-card" key={agent.name}>
              <span className="agent-glyph">
                <Bot />
              </span>
              <div className="agent-body">
                <strong>{agent.name}</strong>
                <p className="muted small">{agent.description || '暂无描述'}</p>
                <div className="tool-tags">
                  {agent.tools.length ? (
                    agent.tools.slice(0, 4).map((tool) => (
                      <span className="tag" key={tool}>
                        {tool}
                      </span>
                    ))
                  ) : (
                    <span className="muted small">无工具</span>
                  )}
                  {agent.tools.length > 4 && <span className="tag">+{agent.tools.length - 4}</span>}
                </div>
              </div>
              <button
                type="button"
                className="icon-btn solid"
                title={`为 ${agent.name} 安排任务`}
                aria-label={`为 ${agent.name} 安排任务`}
                onClick={() => addTask(agent.name)}
              >
                <Plus />
              </button>
            </article>
          ))}
          {!agents.length && (
            <div className="empty-state small">
              <Bot />
              <p>还没有配置智能体。设置 AGENTIC_AGENTS 与模型环境变量后即可在此编排。</p>
            </div>
          )}
        </div>
      </section>

      <div className="cc-grid">
        <section className="panel cc-builder">
          <div className="section-head">
            <h2>
              <Zap /> 任务计划
            </h2>
            <button type="button" className="primary small" onClick={() => addTask()}>
              <Plus /> 添加任务
            </button>
          </div>
          <ol className="cc-task-list">
            {tasks.map((task, index) => {
              const deps = tasks
                .filter((other) => other._id !== task._id)
                .map((other) => other.key);
              return (
                <li className="cc-task" key={task._id}>
                  <div className="cc-task-top">
                    <span className="cc-task-index">{index + 1}</span>
                    <input
                      aria-label={`任务 ${index + 1} 标识`}
                      className="cc-key-input mono"
                      placeholder="任务标识"
                      value={task.key}
                      onChange={(event) => updateTask(task._id, { key: event.target.value })}
                    />
                    <select
                      aria-label={`任务 ${index + 1} 智能体`}
                      value={task.agent}
                      onChange={(event) => updateTask(task._id, { agent: event.target.value })}
                    >
                      {(agentNames.length ? agentNames : ['chat']).map((name) => (
                        <option key={name} value={name}>
                          {name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="icon-btn ghost danger"
                      title="移除任务"
                      aria-label={`移除任务 ${index + 1}`}
                      onClick={() => removeTask(task._id)}
                    >
                      <Trash2 />
                    </button>
                  </div>
                  <textarea
                    aria-label={`任务 ${index + 1} 指令`}
                    placeholder="这个智能体要做什么？"
                    value={task.task}
                    rows={2}
                    onChange={(event) => updateTask(task._id, { task: event.target.value })}
                  />
                  <div className="cc-deps">
                    <GitBranch aria-hidden="true" />
                    <span className="muted small">依赖</span>
                    {deps.length ? (
                      deps.map((dep) => (
                        <label key={dep} className="dep-chip">
                          <input
                            type="checkbox"
                            aria-label={`任务 ${index + 1} 依赖 ${dep}`}
                            checked={task.depends_on?.includes(dep) ?? false}
                            onChange={(event) => {
                              const current = task.depends_on ?? [];
                              const next = event.target.checked
                                ? [...current, dep]
                                : current.filter((value) => value !== dep);
                              updateTask(task._id, { depends_on: next });
                            }}
                          />
                          {dep}
                        </label>
                      ))
                    ) : (
                      <span className="muted small">无</span>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
          {!tasks.length && (
            <p className="muted small cc-hint">从上方舰队选择智能体，或直接添加一个空任务。</p>
          )}
          <div className="cc-controls">
            <label className="concurrency">
              <span className="muted small">
                最大并发 <strong>{concurrency}</strong>
              </span>
              <input
                aria-label="最大并发"
                type="range"
                min={1}
                max={16}
                value={concurrency}
                onChange={(event) => setConcurrency(Number(event.target.value))}
              />
            </label>
            {state.orchestrationRunning ? (
              <button
                type="button"
                className="ghost-btn danger"
                onClick={() => store.cancelOrchestration()}
              >
                <Square /> 停止
              </button>
            ) : (
              <button type="button" className="primary" disabled={!valid} onClick={run}>
                <Play /> 运行编排
              </button>
            )}
          </div>
        </section>

        <div className="cc-right">
          <section className="panel cc-dag-panel">
            <div className="section-head">
              <h2>
                <GitBranch /> 执行依赖图
              </h2>
              <span className="muted small">{tasks.length} 个节点</span>
            </div>
            <DagView tasks={tasks} status={state.orchestrationStatus} />
          </section>

          <section className="panel cc-trace">
            <div className="section-head">
              <h2>
                <RefreshCw /> 实时轨迹
              </h2>
              <span className="muted small">
                {succeeded}/{tasks.length} 完成
                {state.orchestrationRunning && <LoaderCircle className="spin" />}
              </span>
            </div>
            {events.length ? (
              <ol className="cc-event-list">
                {events.map((event, index) => (
                  <EventRow event={event} key={index} />
                ))}
              </ol>
            ) : (
              <p className="muted small cc-hint">运行计划后，这里会实时滚动任务事件。</p>
            )}
          </section>

          {outcomeKeys.length > 0 && (
            <section className="panel cc-outcomes">
              <div className="section-head">
                <h2>
                  <CircleCheck /> 结果
                </h2>
              </div>
              <ul className="card-list">
                {Object.entries(outcomes).map(([key, outcome]) => (
                  <li key={key} className="item-card">
                    <div className="item-head">
                      <strong className="mono">{key}</strong>
                      <OutcomeBadge outcome={outcome} />
                    </div>
                    {outcome.output != null && <pre>{display(outcome.output)}</pre>}
                    {outcome.error_type && <small className="muted">{outcome.error_type}</small>}
                    {outcome.blocked_by && outcome.blocked_by.length > 0 && (
                      <small className="muted">被阻塞：{outcome.blocked_by.join(', ')}</small>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      </div>
    </main>
  );
}

function EventRow({ event }: { event: OrchestrationEvent }) {
  const label: Record<string, string> = {
    task_pending: '排队',
    task_started: '开始',
    task_succeeded: '成功',
    task_failed: '失败',
    task_blocked: '被阻塞',
    run_complete: '完成',
    result: '返回结果',
    error: '错误',
    complete: '结束',
  };
  const tone = event.type.replace('task_', '');
  return (
    <li className={`cc-event cc-event-${tone}`}>
      <span className="cc-event-dot" />
      <span className="cc-event-key mono">{event.key ?? (event.code ? event.code : 'run')}</span>
      <span className="cc-event-label">{label[event.type] ?? event.type}</span>
      {event.agent && <span className="muted">· {event.agent}</span>}
      {event.error_type && <span className="muted">· {event.error_type}</span>}
      {event.blocked_by && event.blocked_by.length > 0 && (
        <span className="muted">· 阻塞于 {event.blocked_by.join(', ')}</span>
      )}
      {event.message && <span className="cc-event-error">{event.message}</span>}
    </li>
  );
}
