import { ApiError, WorkspaceApi } from './api';
import type { ApprovalMode } from './preferences';
import { broadcast, closeSync, subscribeSync, type SyncMessage } from './sync';
import type {
  AgentInfo,
  AgentTaskSpec,
  Approval,
  Artifact,
  ChatRequest,
  Connector,
  Decision,
  History,
  Json,
  Memory,
  ModelInfo,
  Orchestration,
  OrchestrationEvent,
  Project,
  Result,
  Session,
  Skill,
  Step,
  Task,
  Version,
} from './contracts';

type Draft = { input: string; sessionId: string; steps: string[] };
export type PendingAttachment = { id: string; name: string; size: number; content: string };
type ChatDefaults = { models: (string | undefined)[]; approvalMode: ApprovalMode; workdir: string };
export type TraceStep = {
  kind: 'tool' | 'agent';
  label: string;
  state: 'running' | 'done';
  callId?: string;
};
type Run = {
  id?: string;
  input?: string;
  status: string;
  transcript: string;
  trace: TraceStep[];
  controllable?: boolean;
  approval?: Approval;
  result?: Result;
};

type State = {
  ready: boolean;
  busy: boolean;
  notice: string;
  projects: Project[];
  projectId?: string;
  sessions: Session[];
  history?: History;
  versions: Version[];
  version?: number;
  steps: Step[];
  artifacts: Artifact[];
  tasks: Task[];
  task?: Task;
  run?: Run;
  draft?: Draft;
  memories: Memory[];
  memorySearch: Memory[];
  skills: Skill[];
  connectors: Connector[];
  agents: AgentInfo[];
  models: ModelInfo[];
  model?: string;
  autoApprove: boolean;
  workdir: string;
  orchestration?: Orchestration;
  orchestrationStatus: Record<string, string>;
  orchestrationEvents: OrchestrationEvent[];
  orchestrationRunning: boolean;
  pendingFiles: PendingAttachment[];
};

const initial: State = {
  ready: false,
  busy: false,
  notice: '',
  projects: [],
  sessions: [],
  versions: [],
  steps: [],
  artifacts: [],
  tasks: [],
  memories: [],
  memorySearch: [],
  skills: [],
  connectors: [],
  agents: [],
  models: [],
  autoApprove: false,
  workdir: '',
  orchestrationStatus: {},
  orchestrationEvents: [],
  orchestrationRunning: false,
  pendingFiles: [],
};

const active = (task: Task) => ['queued', 'running', 'paused'].includes(task.status);
const storageKey = (id: string) => `agentic.run.${id}`;
export const display = (value: Json) =>
  typeof value === 'string' ? value : JSON.stringify(value, null, 2);

export class WorkspaceStore {
  private state = initial;
  private composerDrafts = new Map<string, string>();
  private listeners = new Set<() => void>();
  private api!: WorkspaceApi;
  private poll?: AbortController;
  private taskViewLifetime?: AbortSignal;
  private timer?: number;
  private taskRefresh = 0;
  private stopSync?: () => void;
  // Streaming deltas arrive far faster than the display refreshes. Buffer them
  // and publish at most once per animation frame so the thread stays smooth.
  private pendingRun: Partial<Run> | null = null;
  private runFrame = 0;

  snapshot = () => this.state;

  get client(): WorkspaceApi {
    return this.api;
  }

  createTaskView() {
    const view = new WorkspaceStore();
    view.api = this.api;
    view.set({ ready: true });
    return view;
  }

  composerDraft(key: string) {
    return this.composerDrafts.get(key) ?? '';
  }

  queueAttachments(files: PendingAttachment[]) {
    if (!files.length) return;
    this.set({ pendingFiles: [...this.state.pendingFiles, ...files] });
  }

  clearPendingFiles() {
    if (this.state.pendingFiles.length) this.set({ pendingFiles: [] });
  }

  saveComposerDraft(key: string, text: string) {
    if (text) this.composerDrafts.set(key, text);
    else this.composerDrafts.delete(key);
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private set(change: Partial<State>) {
    // Any wholesale run replacement supersedes buffered stream deltas.
    if (this.pendingRun && 'run' in change) this.dropPendingRun();
    let changed = false;
    for (const key of Object.keys(change) as (keyof State)[]) {
      if (!Object.is(this.state[key], change[key])) {
        changed = true;
        break;
      }
    }
    // Repeated writes with identical values (polling, focus refreshes) should
    // not wake every subscriber.
    if (!changed) return;
    this.state = { ...this.state, ...change };
    this.listeners.forEach((listener) => listener());
  }

  private dropPendingRun() {
    this.pendingRun = null;
    if (this.runFrame) {
      cancelAnimationFrame(this.runFrame);
      this.runFrame = 0;
    }
  }

  private flushRun() {
    if (this.runFrame) {
      cancelAnimationFrame(this.runFrame);
      this.runFrame = 0;
    }
    const change = this.pendingRun;
    this.pendingRun = null;
    if (change && this.state.run) this.set({ run: { ...this.state.run, ...change } });
  }

  private queueRun(change: Partial<Run>) {
    if (!this.state.run) return;
    this.pendingRun = { ...(this.pendingRun ?? {}), ...change };
    if (this.runFrame) return;
    this.runFrame = requestAnimationFrame(() => {
      this.runFrame = 0;
      this.flushRun();
    });
  }

  private changeRun(change: Partial<Run>) {
    if (!this.state.run) return;
    const pending = this.pendingRun;
    this.dropPendingRun();
    const base = pending ? { ...this.state.run, ...pending } : this.state.run;
    this.set({ run: { ...base, ...change } });
  }

  private currentRun(): Run | undefined {
    if (!this.state.run) return undefined;
    return this.pendingRun ? { ...this.state.run, ...this.pendingRun } : this.state.run;
  }

  async action(work: () => Promise<void>, exclusive = true) {
    if (exclusive && this.state.busy) return false;
    this.set({ notice: '', ...(exclusive ? { busy: true } : {}) });
    try {
      await work();
      return true;
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) {
        this.set({ notice: error instanceof Error ? error.message : '请求失败' });
      }
      return false;
    } finally {
      if (exclusive) this.set({ busy: false });
    }
  }

  async unlock(token: string, restoreChat = false) {
    this.api?.close();
    this.api = new WorkspaceApi(token);
    const projects = await this.api.projects();
    this.set({ projects });
    const preferred = projects.find(({ id }) => id === sessionStorage.getItem('agentic.project'));
    await this.openProject(preferred?.id ?? projects[0]?.id, restoreChat);
    await this.loadModels();
    if (!this.state.history) this.applyChatDefaults();
    await this.refreshTasks();
    this.set({ ready: true });
    localStorage.setItem('agentic.token', token);
    sessionStorage.removeItem('agentic.locked');
    // Capability endpoints are optional on the server; load them independently
    // so an unavailable screen never blocks chat.
    for (const load of [
      () => this.loadMemories(),
      () => this.loadSkills(),
      () => this.loadConnectors(),
      () => this.loadAgents(),
    ]) {
      void load().catch(() => {});
    }
    this.timer = window.setInterval(() => {
      void this.refreshTasks().catch(() => {});
    }, 5000);
    this.stopSync?.();
    this.stopSync = subscribeSync((message) => this.applySync(message));
  }

  lock() {
    localStorage.removeItem('agentic.token');
    sessionStorage.setItem('agentic.locked', '1');
    this.stopSync?.();
    this.stopSync = undefined;
    closeSync();
    this.api.close();
    window.clearInterval(this.timer);
    location.reload();
  }

  private epoch = 0;
  private sessionRefresh = 0;

  /**
   * Other tabs keep their own view of the workspace; structural changes arrive
   * here so a rename, delete or new session does not look like data loss there.
   */
  private applySync(message: SyncMessage) {
    if (!this.state.ready) return;
    if (message.kind === 'session-renamed') {
      const { sessions, history } = this.state;
      this.set({
        sessions: sessions.map((session) =>
          session.id === message.id ? { ...session, title: message.title } : session,
        ),
        history: history?.id === message.id ? { ...history, title: message.title } : history,
      });
      return;
    }
    if (message.kind === 'session-deleted') {
      if (this.state.history?.id === message.id) {
        sessionStorage.removeItem('agentic.session');
        this.startNewChat();
      }
      this.set({ sessions: this.state.sessions.filter(({ id }) => id !== message.id) });
      return;
    }
    if (message.kind === 'projects') {
      void this.refreshProjects().catch(() => {});
      return;
    }
    if (!message.projectId || message.projectId === this.state.projectId) {
      void this.refreshSessions().catch(() => {});
    }
  }

  /** Active and archived sessions share one list; rows read `session.archived`. */
  private async loadSessions(projectId: string) {
    const [active, archived] = await Promise.all([
      this.api.sessions(projectId, 'active'),
      this.api.sessions(projectId, 'archived'),
    ]);
    return [...active, ...archived];
  }

  private resetSelection() {
    this.epoch += 1;
    this.poll?.abort();
    this.set({
      task: undefined,
      run: undefined,
      history: undefined,
      draft: undefined,
      versions: [],
      version: undefined,
      steps: [],
      artifacts: [],
    });
  }

  searchSessions(query: string, offset: number, signal: AbortSignal) {
    return this.api.searchSessions(query, offset, signal);
  }

  async openSearchResult({ id, project_id }: Session) {
    const epoch = this.epoch;
    const [sessions, history, versions] = await Promise.all([
      this.loadSessions(project_id),
      this.api.history(id),
      this.api.versions(id),
    ]);
    if (!sessions.some((session) => session.id === id)) throw new Error('对话已不存在');
    const runId = versions.find((item) => item.version === history.version)?.run_id;
    const [steps, artifacts] = await Promise.all([
      runId ? this.api.steps(id, runId) : [],
      runId ? this.api.files(runId) : [],
    ]);
    if (epoch !== this.epoch) throw new DOMException('Selection changed', 'AbortError');
    this.resetSelection();
    this.set({
      projectId: project_id,
      autoApprove: false,
      sessions,
      history,
      versions,
      version: history.version,
      steps,
      artifacts,
    });
    sessionStorage.setItem('agentic.project', project_id);
    await this.rememberSession(id);
  }

  async openProject(id?: string, restoreChat = true) {
    const sessions = id ? await this.loadSessions(id) : [];
    this.set({ projectId: id, sessions });
    if (id) sessionStorage.setItem('agentic.project', id);
    const live = sessions.filter((session) => !session.archived);
    const preferred = live.find((item) => item.id === sessionStorage.getItem('agentic.session'));
    await this.openSession(restoreChat ? (preferred?.id ?? live[0]?.id) : undefined);
  }

  async returnToSession() {
    const live = this.state.sessions.filter((session) => !session.archived);
    const preferred = live.find((item) => item.id === sessionStorage.getItem('agentic.session'));
    await this.openSession(preferred?.id ?? live[0]?.id);
  }

  async createProject(title: string) {
    const project = await this.api.createProject(title);
    this.set({ projects: await this.api.projects() });
    await this.openProject(project.id);
  }

  async createSession(title: string) {
    const id = this.state.projectId;
    if (!id) return;
    const session = await this.api.createSession(id, title);
    this.set({ sessions: await this.loadSessions(id) });
    broadcast({ kind: 'sessions', projectId: id });
    await this.openSession(session.id, true);
  }

  async refreshProjects() {
    const projects = await this.api.projects();
    const current = this.state.projectId;
    if (!current || projects.some((project) => project.id === current)) {
      this.set({ projects });
      return;
    }
    this.set({ projects });
    await this.openProject(projects[0]?.id);
  }

  async renameProject(id: string, title: string) {
    const updated = await this.api.renameProject(id, title);
    this.set({
      projects: this.state.projects.map((project) =>
        project.id === id ? { ...project, title: updated.title } : project,
      ),
    });
    broadcast({ kind: 'projects' });
  }

  async deleteProject(id: string) {
    await this.api.deleteProject(id);
    broadcast({ kind: 'projects' });
    const remaining = this.state.projects.filter((project) => project.id !== id);
    this.set({ projects: remaining });
    if (this.state.projectId !== id) return;
    sessionStorage.removeItem('agentic.project');
    this.set({ sessions: [] });
    this.startNewChat();
    await this.openProject(remaining[0]?.id);
  }

  async archiveSession(id: string, archived: boolean) {
    const updated = await this.api.patchSession(id, { archived });
    const { sessions, history } = this.state;
    this.set({
      sessions: sessions.map((session) =>
        session.id === id ? { ...session, archived: updated.archived } : session,
      ),
      history: history?.id === id ? { ...history, archived: updated.archived } : history,
    });
    broadcast({ kind: 'sessions', projectId: updated.project_id });
    if (archived && history?.id === id) {
      const live = this.state.sessions.find((session) => !session.archived);
      await this.openSession(live?.id);
    }
  }

  async sendMessage(text: string, mode: 'execute' | 'plan_only') {
    if (!this.state.history) {
      if (!this.state.projectId) await this.createProject('Personal');
      const title = Array.from(text.replace(/\s+/g, ' ')).slice(0, 64).join('');
      await this.createSession(title);
    }
    const session = this.state.history;
    if (!session) throw new Error('Could not create a chat');
    const request = {
      input: text,
      session_id: session.id,
      ...(this.state.model ? { model: this.state.model } : {}),
    };
    await this.execute({ ...request, mode });
  }

  async renameSession(id: string, title: string) {
    const api = this.api;
    const updated = await api.renameSession(id, title);
    if (this.api !== api || !this.state.ready) return;
    const { sessions, history } = this.state;
    this.set({
      sessions: sessions.map((session) =>
        session.id === id ? { ...session, title: updated.title } : session,
      ),
      history: history?.id === id ? { ...history, title: updated.title } : history,
    });
    broadcast({ kind: 'session-renamed', id, title: updated.title });
  }

  async deleteSession(id: string) {
    await this.api.deleteSession(id);
    sessionStorage.removeItem(storageKey(id));
    const { history, sessions } = this.state;
    const remaining = sessions.filter((session) => session.id !== id);
    this.set({ sessions: remaining });
    broadcast({ kind: 'session-deleted', id });
    if (history?.id === id) {
      sessionStorage.removeItem('agentic.session');
      this.startNewChat();
    }
  }

  async openSession(id?: string, preserveApproval = false) {
    this.resetSelection();
    if (id && !preserveApproval) this.set({ autoApprove: false });
    if (!id) return;
    const epoch = this.epoch;
    await this.refreshSession(id);
    if (epoch !== this.epoch) return;
    await this.rememberSession(id);
  }

  private async rememberSession(id: string) {
    sessionStorage.setItem('agentic.session', id);
    const remembered = sessionStorage.getItem(storageKey(id));
    if (remembered && /^[0-9a-f]{32}$/.test(remembered)) {
      if (!(await this.recoverApproval(remembered))) sessionStorage.removeItem(storageKey(id));
    }
  }

  private async refreshSession(id: string, keepArtifacts = false) {
    const epoch = this.epoch;
    const [history, versions] = await Promise.all([this.api.history(id), this.api.versions(id)]);
    if (epoch !== this.epoch) return;
    const run = this.state.run;
    this.set({
      history,
      versions,
      version: history.version,
      ...(keepArtifacts && run
        ? { run: { ...run, input: undefined, transcript: '', trace: [] } }
        : {}),
    });
    await this.inspectVersion(history.version, false, keepArtifacts);
  }

  async inspectVersion(version: number, showHistory = false, keepArtifacts = false) {
    const id = this.state.history?.id;
    if (!id) return;
    const epoch = this.epoch;
    const runId = this.state.versions.find((item) => item.version === version)?.run_id;
    const [steps, artifacts, history] = await Promise.all([
      runId ? this.api.steps(id, runId) : [],
      keepArtifacts ? this.state.artifacts : runId ? this.api.files(runId) : [],
      showHistory ? this.api.history(id, version) : this.state.history,
    ]);
    if (epoch !== this.epoch) return;
    this.set({ version, steps, artifacts, history });
  }

  async branch(title: string, turn?: number) {
    const { history, version, versions } = this.state;
    if (!history || version === undefined) return;
    const run = versions.find((item) => item.version === version)?.run_id;
    const session =
      turn !== undefined && run
        ? await this.api.branchStep(history.id, run, turn, title)
        : await this.api.branch(history.id, version, title);
    this.set({ sessions: await this.loadSessions(session.project_id) });
    broadcast({ kind: 'sessions', projectId: session.project_id });
    await this.openSession(session.id);
    if (turn !== undefined) await this.execute({ mode: 'continue', session_id: session.id });
  }

  async resendMessage(index: number, input: string) {
    const { history } = this.state;
    if (!history) return;
    const title = `${history.title.slice(0, 180)} · 分支`;
    const branch = await this.api.branch(history.id, history.version, title, index);
    this.set({ sessions: await this.loadSessions(branch.project_id) });
    broadcast({ kind: 'sessions', projectId: branch.project_id });
    await this.openSession(branch.id);
    await this.execute({ mode: 'execute', input, session_id: branch.id });
  }

  async refreshSessions() {
    const id = this.state.projectId;
    if (!id) return;
    const request = ++this.sessionRefresh;
    const epoch = this.epoch;
    const sessions = await this.loadSessions(id);
    if (request === this.sessionRefresh && epoch === this.epoch && id === this.state.projectId) {
      this.set({ sessions });
    }
  }

  async refreshTasks() {
    const request = ++this.taskRefresh;
    const tasks = await this.api.tasks();
    if (this.taskRefresh !== request) return;
    const previous = this.state.tasks;
    const unchanged =
      tasks.length === previous.length &&
      tasks.every((task, index) => JSON.stringify(task) === JSON.stringify(previous[index]));
    if (!unchanged) this.set({ tasks });
  }

  async loadMemories() {
    this.set({ memories: await this.api.memories(), memorySearch: [] });
  }

  async searchMemory(query: string, signal: AbortSignal) {
    const results = await this.api.searchMemory(query, signal);
    signal.throwIfAborted();
    this.set({ memorySearch: results });
  }

  clearMemorySearch() {
    this.set({ memorySearch: [] });
  }

  async addMemory(key: string, value: Json) {
    await this.api.addMemory(key, value);
  }

  async deleteMemory(key: string) {
    await this.api.deleteMemory(key);
  }

  async loadSkills() {
    this.set({ skills: await this.api.skills() });
  }

  async loadConnectors() {
    this.set({ connectors: await this.api.connectors() });
  }

  callConnector(name: string, args: Record<string, Json>) {
    return this.api.callConnector(name, args);
  }

  async loadModels() {
    const models = await this.api.models().catch(() => []);
    this.set({ models, model: this.defaultModel(models), workdir: this.chatDefaults.workdir });
  }

  private chatDefaults: ChatDefaults = { models: [], approvalMode: 'ask', workdir: '' };

  private defaultModel(models = this.state.models) {
    return (
      [...this.chatDefaults.models, localStorage.getItem('agentic.model')].find(
        (name): name is string => models.some((item) => item.name === name),
      ) ??
      models.find((item) => item.default)?.name ??
      models[0]?.name
    );
  }

  configureChatDefaults(defaults: ChatDefaults) {
    this.chatDefaults = { ...defaults, workdir: defaults.workdir.trim() };
    if (this.state.ready && !this.state.history && !this.state.run) this.applyChatDefaults();
  }

  private applyChatDefaults() {
    this.set({
      model: this.defaultModel(),
      workdir: this.chatDefaults.workdir,
      autoApprove: this.chatDefaults.approvalMode === 'auto',
    });
  }

  startNewChat() {
    this.resetSelection();
    this.applyChatDefaults();
  }

  selectModel(name: string) {
    if (!this.state.models.some((item) => item.name === name)) return;
    localStorage.setItem('agentic.model', name);
    this.set({ model: name });
  }

  setAutoApprove(autoApprove: boolean) {
    this.set({ autoApprove });
  }

  setWorkdir(path: string) {
    this.set({ workdir: path.trim() });
  }

  async loadAgents() {
    this.set({ agents: await this.api.agents() });
  }

  async orchestrate(tasks: AgentTaskSpec[], maxConcurrency?: number) {
    this.set({ orchestration: await this.api.orchestrate(tasks, maxConcurrency) });
  }

  private orchAbort?: AbortController;

  cancelOrchestration() {
    this.orchAbort?.abort();
  }

  clearOrchestration() {
    this.set({
      orchestration: undefined,
      orchestrationStatus: {},
      orchestrationEvents: [],
    });
  }

  async orchestrateLive(tasks: AgentTaskSpec[], maxConcurrency = 4) {
    this.orchAbort?.abort();
    const controller = (this.orchAbort = new AbortController());
    this.set({
      orchestration: undefined,
      orchestrationStatus: Object.fromEntries(tasks.map((task) => [task.key, 'pending'])),
      orchestrationEvents: [],
      orchestrationRunning: true,
      notice: '',
    });
    const status: Record<string, string> = { ...this.state.orchestrationStatus };
    const events: OrchestrationEvent[] = [];
    try {
      for await (const event of this.api.orchestrateStream(
        tasks,
        controller.signal,
        maxConcurrency,
      )) {
        if (controller.signal.aborted) break;
        events.push(event);
        if (event.key && event.type.startsWith('task_')) {
          status[event.key] =
            event.type === 'task_succeeded'
              ? 'succeeded'
              : event.type === 'task_failed'
                ? 'failed'
                : event.type === 'task_blocked'
                  ? 'blocked'
                  : event.type === 'task_started'
                    ? 'running'
                    : 'pending';
        }
        if (event.type === 'result' && event.outcomes) {
          this.set({ orchestration: { outcomes: event.outcomes } });
        }
        this.set({
          orchestrationStatus: { ...status },
          orchestrationEvents: [...events],
        });
      }
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) {
        this.set({ notice: error instanceof Error ? error.message : '编排失败' });
      }
    } finally {
      if (this.orchAbort === controller) this.set({ orchestrationRunning: false });
    }
  }

  async openTaskById(runId: string, signal: AbortSignal) {
    this.taskViewLifetime = signal;
    const task = await this.api.taskOnce(runId, signal);
    signal.throwIfAborted();
    this.resetSelection();
    await this.updateTask(task);
    if (!signal.aborted) this.watchTask(task);
  }

  private async updateTask(task: Task) {
    const result = task.result && 'output' in task.result ? task.result : undefined;
    const code =
      task.result && 'code' in task.result ? task.result.code.replaceAll('_', ' ') : task.status;
    this.set({
      task,
      run: {
        ...this.state.run,
        id: task.run_id,
        status: code,
        transcript: result ? display(result.output) : '',
        trace: this.state.run?.trace ?? [],
        result,
        approval: undefined,
        controllable: false,
      },
      artifacts: result?.artifacts ?? [],
    });
    if (task.status === 'paused') await this.loadApproval(task.run_id);
  }

  private watchTask(task: Task) {
    const lifetime = this.taskViewLifetime;
    if (!active(task) || lifetime?.aborted) return;
    this.poll?.abort();
    const controller = (this.poll = new AbortController());
    const signal = lifetime ? AbortSignal.any([controller.signal, lifetime]) : controller.signal;
    const watch = async () => {
      let current = task;
      while (active(current) && !signal.aborted) {
        const next = await this.api.task(current.run_id, current.revision, signal);
        if (signal.aborted) return;
        if (next.revision !== current.revision) await this.updateTask(next);
        current = next;
      }
      if (!signal.aborted) await this.refreshTasks();
    };
    void watch().catch((error: unknown) => {
      if (!signal.aborted)
        this.set({ notice: error instanceof Error ? error.message : '任务更新失败' });
    });
  }

  private async loadApproval(id: string) {
    const approval = await this.api.approval(id, this.taskViewLifetime);
    if (this.state.run?.id !== id) return;
    this.changeRun({ approval, status: 'Awaiting tool approval' });
    return approval;
  }

  private async recoverApproval(id: string) {
    const status = await this.api.status(id).catch((error: unknown) => {
      if (error instanceof ApiError && error.status === 404) return null;
      throw error;
    });
    if (!status?.approval_required) return false;
    this.set({
      run: { transcript: '', trace: [], ...this.state.run, id, status: 'Awaiting tool approval' },
    });
    await this.loadApproval(id);
    return true;
  }

  steer(message: string) {
    const id = this.state.run?.id;
    return id
      ? this.api.steer(id, message).then(() => {
          this.set({ notice: '已排队引导' });
        })
      : Promise.resolve();
  }

  async stop() {
    const { run, task } = this.state;
    if (task) await this.api.cancelTask(task.run_id);
    else if (run?.id) await this.api.stop(run.id);
    this.set({ notice: '已请求停止' });
  }

  async cancelTask(runId: string) {
    await this.api.cancelTask(runId);
    await this.refreshTasks();
    if (this.state.task?.run_id === runId) {
      const fresh = this.state.tasks.find((task) => task.run_id === runId);
      if (fresh) await this.updateTask(fresh);
    }
  }

  async decide(approved: boolean, reason: string) {
    const approval = this.state.run?.approval;
    if (approval)
      await this.execute({ request_id: approval.request_id, approved, reason }, approval.run_id);
  }

  updateDraft(steps?: string[]) {
    const draft = this.state.draft;
    this.set({ draft: draft && steps ? { ...draft, steps } : undefined });
  }

  async execute(body: ChatRequest | Decision, resumeId?: string) {
    const { history, task } = this.state;
    const autoApprove =
      !resumeId && !task && 'mode' in body && body.mode === 'execute' && this.state.autoApprove;
    const epoch = this.epoch;
    const payload: ChatRequest | Decision =
      'mode' in body && this.state.model ? { ...body, model: this.state.model } : body;
    const planning = 'mode' in payload && payload.mode === 'plan_only' ? payload : undefined;
    this.poll?.abort();
    this.set({
      draft: undefined,
      ...(autoApprove ? { autoApprove: false } : {}),
      artifacts: [],
      run: {
        id: resumeId,
        input: 'input' in body && !planning ? body.input : undefined,
        status: planning ? 'Planning' : 'Connecting',
        transcript: '',
        trace: [],
      },
    });
    const record = (id: string) => {
      this.changeRun({ id });
      if (history && !planning) sessionStorage.setItem(storageKey(history.id), id);
    };
    const controller = new AbortController();
    let turn: number | undefined;
    try {
      for await (const { name, data } of this.api.stream(
        payload,
        controller.signal,
        resumeId,
        record,
      )) {
        if (name === 'run_started') {
          record(data.run_id);
          this.changeRun({ status: 'Running', controllable: true });
        } else if (name === 'delta') {
          const base = this.currentRun();
          this.queueRun({
            transcript: (turn === data.turn ? (base?.transcript ?? '') : '') + data.text,
          });
          turn = data.turn;
        } else if (name === 'tool_called') {
          this.trace({
            kind: 'tool',
            label: data.tool_name,
            callId: data.call_id,
            state: 'running',
          });
        } else if (name === 'tool_output') {
          const callId = data.call_id;
          const trace = (this.state.run?.trace ?? []).map((step) =>
            step.kind === 'tool' && step.state === 'running' && step.callId === callId
              ? { ...step, state: 'done' as const }
              : step,
          );
          this.changeRun({ trace });
        } else if (
          name === 'agent_updated' ||
          name === 'handoff_requested' ||
          name === 'handoff_completed'
        ) {
          const label =
            name === 'agent_updated'
              ? `Agent · ${data.agent}`
              : name === 'handoff_completed'
                ? `Handoff → ${data.agent}`
                : `Handoff requested · ${data.agent}`;
          this.trace({ kind: 'agent', label, state: 'done' });
        } else if (name === 'approval_requested') {
          record(data.run_id);
          const approval = await this.loadApproval(data.run_id);
          if (autoApprove && approval) {
            window.setTimeout(() => {
              const current = this.state.run?.approval;
              if (
                this.epoch === epoch &&
                !this.state.busy &&
                current?.run_id === data.run_id &&
                current.request_id === approval.request_id
              ) {
                void this.action(() => this.decide(true, 'One-time approval'));
              }
            }, 0);
          }
          return;
        } else if (name === 'completed') {
          this.finish(data, planning);
          if (history && !planning) {
            sessionStorage.removeItem(storageKey(history.id));
            if (this.state.history?.id === history.id) {
              await this.refreshSession(history.id, true);
            }
            broadcast({ kind: 'sessions', projectId: history.project_id });
          }
          return;
        } else if (name === 'error') {
          this.changeRun({ status: data.code.replaceAll('_', ' '), transcript: '' });
          if (resumeId) await this.recoverApproval(resumeId);
          return;
        }
      }
      throw new Error('流式连接中断，请刷新会话或任务后重试');
    } catch (error) {
      const id = this.state.run?.id;
      if (id && (await this.recoverApproval(id).catch(() => false))) return;
      if (this.state.run?.status !== 'Completed')
        this.changeRun({ status: 'Stream unavailable', transcript: '' });
      throw error;
    } finally {
      this.changeRun({ controllable: false });
      if (task) {
        try {
          await this.refreshTasks();
          const current = this.state.tasks.find((item) => item.run_id === task.run_id);
          if (current) {
            await this.updateTask(current);
            this.watchTask(current);
          }
        } catch {
          this.set({ notice: '任务状态暂不可用，刷新任务可重连' });
        }
      }
    }
  }

  private trace(step: TraceStep) {
    this.changeRun({ trace: [...(this.state.run?.trace ?? []), step] });
  }

  private finish(result: Result, planning?: Extract<ChatRequest, { mode: 'plan_only' }>) {
    if (planning) {
      const output = result.output;
      if (
        !output ||
        typeof output !== 'object' ||
        Array.isArray(output) ||
        !Array.isArray(output.steps) ||
        !output.steps.every((step): step is string => typeof step === 'string')
      ) {
        throw new Error('模型没有返回有效的执行计划');
      }
      this.set({
        draft: { input: planning.input, sessionId: planning.session_id, steps: output.steps },
      });
    }
    this.changeRun({
      result,
      transcript: planning ? '' : display(result.output),
      status: 'Completed',
    });
    this.set({ artifacts: result.artifacts ?? [] });
  }

  preview(artifact: Artifact) {
    return this.api.preview(artifact);
  }
}
