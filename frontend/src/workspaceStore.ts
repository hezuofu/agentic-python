import { ApiError, WorkspaceApi } from './api';
import type {
  Approval,
  Artifact,
  ChatRequest,
  Decision,
  History,
  Json,
  Project,
  Result,
  Step,
  Task,
  Version,
} from './contracts';

type Draft = { input: string; sessionId: string; steps: string[] };
type Run = {
  id?: string;
  status: string;
  transcript: string;
  events: string[];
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
  sessions: Project[];
  history?: History;
  versions: Version[];
  version?: number;
  steps: Step[];
  artifacts: Artifact[];
  tasks: Task[];
  task?: Task;
  run?: Run;
  draft?: Draft;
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
};

const active = (task: Task) => ['queued', 'running', 'paused'].includes(task.status);
const storageKey = (id: string) => `agentic.run.${id}`;
export const display = (value: Json) =>
  typeof value === 'string' ? value : JSON.stringify(value, null, 2);

export class WorkspaceStore {
  private state = initial;
  private listeners = new Set<() => void>();
  private api!: WorkspaceApi;
  private poll?: AbortController;
  private timer?: number;
  private taskRefresh = 0;

  snapshot = () => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private set(change: Partial<State>) {
    this.state = { ...this.state, ...change };
    this.listeners.forEach((listener) => listener());
  }

  private changeRun(change: Partial<Run>) {
    if (this.state.run) this.set({ run: { ...this.state.run, ...change } });
  }

  async action(work: () => Promise<void>, exclusive = true) {
    if (exclusive && this.state.busy) return false;
    this.set({ notice: '', ...(exclusive ? { busy: true } : {}) });
    try {
      await work();
      return true;
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) {
        this.set({ notice: error instanceof Error ? error.message : 'Request failed' });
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
    await this.refreshTasks();
    this.set({ ready: true });
    this.timer = window.setInterval(() => {
      void this.refreshTasks().catch(() => {});
    }, 5000);
  }

  lock() {
    this.api.close();
    window.clearInterval(this.timer);
    location.reload();
  }

  private resetSelection() {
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

  async openProject(id?: string, restoreChat = true) {
    const sessions = id ? await this.api.sessions(id) : [];
    this.set({ projectId: id, sessions });
    if (id) sessionStorage.setItem('agentic.project', id);
    const preferred = sessions.find(
      (item) => item.id === sessionStorage.getItem('agentic.session'),
    );
    await this.openSession(restoreChat ? (preferred?.id ?? sessions[0]?.id) : undefined);
  }

  async returnToSession() {
    const preferred = this.state.sessions.find(
      (item) => item.id === sessionStorage.getItem('agentic.session'),
    );
    await this.openSession(preferred?.id ?? this.state.sessions[0]?.id);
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
    this.set({ sessions: await this.api.sessions(id) });
    await this.openSession(session.id);
  }

  async sendMessage(text: string, mode: 'execute' | 'plan_only' | 'background') {
    if (!this.state.history) {
      if (!this.state.projectId) await this.createProject('Personal');
      const title = Array.from(text.replace(/\s+/g, ' ')).slice(0, 64).join('');
      await this.createSession(title);
    }
    const session = this.state.history;
    if (!session) throw new Error('Could not create a chat');
    const request = { input: text, session_id: session.id };
    if (mode === 'background') await this.submitTask({ ...request, mode: 'execute' });
    else await this.execute({ ...request, mode });
  }

  async deleteSession() {
    const { projectId, history } = this.state;
    if (!history) return;
    await this.api.deleteSession(history.id);
    sessionStorage.removeItem(storageKey(history.id));
    await this.openProject(projectId);
  }

  async openSession(id?: string) {
    this.resetSelection();
    if (!id) return;
    await this.refreshSession(id);
    sessionStorage.setItem('agentic.session', id);
    const remembered = sessionStorage.getItem(storageKey(id));
    if (remembered && /^[0-9a-f]{32}$/.test(remembered)) {
      if (!(await this.recoverApproval(remembered))) sessionStorage.removeItem(storageKey(id));
    }
  }

  private async refreshSession(id: string, keepArtifacts = false) {
    const [history, versions] = await Promise.all([this.api.history(id), this.api.versions(id)]);
    this.set({ history, versions, version: history.version });
    await this.inspectVersion(history.version, false, keepArtifacts);
  }

  async inspectVersion(version: number, showHistory = false, keepArtifacts = false) {
    const id = this.state.history?.id;
    if (!id) return;
    const runId = this.state.versions.find((item) => item.version === version)?.run_id;
    const [steps, artifacts, history] = await Promise.all([
      runId ? this.api.steps(id, runId) : [],
      keepArtifacts ? this.state.artifacts : runId ? this.api.artifacts(runId) : [],
      showHistory ? this.api.history(id, version) : this.state.history,
    ]);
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
    this.set({ sessions: await this.api.sessions(session.project_id) });
    await this.openSession(session.id);
    if (turn !== undefined) await this.execute({ mode: 'continue', session_id: session.id });
  }

  async refreshTasks() {
    const request = ++this.taskRefresh;
    const tasks = await this.api.tasks();
    if (this.taskRefresh === request) this.set({ tasks });
  }

  async submitTask(request: ChatRequest) {
    const task = await this.api.submitTask(request);
    await this.refreshTasks();
    await this.openTask(task);
  }

  async openTask(task: Task) {
    this.resetSelection();
    await this.updateTask(task);
    this.watchTask(task);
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
        events: this.state.run?.events ?? [],
        result,
        approval: undefined,
        controllable: false,
      },
      artifacts: result?.artifacts ?? [],
    });
    if (task.status === 'paused') await this.loadApproval(task.run_id);
  }

  private watchTask(task: Task) {
    if (!active(task)) return;
    this.poll?.abort();
    const controller = (this.poll = new AbortController());
    const watch = async () => {
      let current = task;
      while (active(current) && !controller.signal.aborted) {
        const next = await this.api.task(current.run_id, current.revision, controller.signal);
        if (controller.signal.aborted) return;
        if (next.revision !== current.revision) await this.updateTask(next);
        current = next;
      }
      if (!controller.signal.aborted) await this.refreshTasks();
    };
    void watch().catch((error: unknown) => {
      if (!controller.signal.aborted)
        this.set({ notice: error instanceof Error ? error.message : 'Task update failed' });
    });
  }

  private async loadApproval(id: string) {
    const approval = await this.api.approval(id);
    if (this.state.run?.id === id) this.changeRun({ approval, status: 'Awaiting tool approval' });
  }

  private async recoverApproval(id: string) {
    const status = await this.api.status(id).catch((error: unknown) => {
      if (error instanceof ApiError && error.status === 404) return null;
      throw error;
    });
    if (!status?.approval_required) return false;
    this.set({
      run: { transcript: '', events: [], ...this.state.run, id, status: 'Awaiting tool approval' },
    });
    await this.loadApproval(id);
    return true;
  }

  steer(message: string) {
    const id = this.state.run?.id;
    return id
      ? this.api.steer(id, message).then(() => {
          this.set({ notice: 'Guidance queued' });
        })
      : Promise.resolve();
  }

  async stop() {
    const { run, task } = this.state;
    if (task) await this.api.cancelTask(task.run_id);
    else if (run?.id) await this.api.stop(run.id);
    this.set({ notice: 'Stop requested' });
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
    const planning = 'mode' in body && body.mode === 'plan_only' ? body : undefined;
    this.poll?.abort();
    this.set({
      draft: undefined,
      artifacts: [],
      run: {
        id: resumeId,
        status: planning ? 'Planning' : 'Connecting',
        transcript: '',
        events: [],
      },
    });
    const record = (id: string) => {
      this.changeRun({ id });
      if (history && !planning) sessionStorage.setItem(storageKey(history.id), id);
    };
    const controller = new AbortController();
    const tools = new Map<string, string>();
    let turn: number | undefined;
    try {
      for await (const { name, data } of this.api.stream(
        body,
        controller.signal,
        resumeId,
        record,
      )) {
        if (name === 'run_started') {
          record(data.run_id);
          this.changeRun({ status: 'Running', controllable: true });
        } else if (name === 'delta') {
          this.changeRun({
            transcript: (turn === data.turn ? (this.state.run?.transcript ?? '') : '') + data.text,
          });
          turn = data.turn;
        } else if (name === 'tool_called') {
          tools.set(data.call_id, data.tool_name);
          this.event(`Tool called / ${data.tool_name}`);
        } else if (name === 'tool_output') {
          this.event(`Tool completed / ${tools.get(data.call_id) ?? data.call_id}`);
        } else if (
          name === 'agent_updated' ||
          name === 'handoff_requested' ||
          name === 'handoff_completed'
        ) {
          this.event(`${name.replaceAll('_', ' ')} / ${data.agent}`);
        } else if (name === 'approval_requested') {
          record(data.run_id);
          await this.loadApproval(data.run_id);
          return;
        } else if (name === 'completed') {
          this.finish(data, planning);
          if (history && !planning) {
            sessionStorage.removeItem(storageKey(history.id));
            await this.refreshSession(history.id, true);
            this.changeRun({ transcript: '' });
          }
          return;
        } else if (name === 'error') {
          this.changeRun({ status: data.code.replaceAll('_', ' '), transcript: '' });
          if (resumeId) await this.recoverApproval(resumeId);
          return;
        }
      }
      throw new Error('Stream interrupted. Refresh the session or task before retrying.');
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
          this.set({ notice: 'Task status unavailable. Refresh tasks to reconnect.' });
        }
      }
    }
  }

  private event(label: string) {
    this.changeRun({ events: [...(this.state.run?.events ?? []), label] });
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
        throw new Error('The model did not return a valid plan');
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
