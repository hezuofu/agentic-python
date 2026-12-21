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
  Skill,
  RunEvent,
  RunStatus,
  Session,
  SessionSearchPage,
  Step,
  Task,
  Version,
} from './contracts';
import { readEvents } from './sse';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    code: string,
  ) {
    super(code.replaceAll('_', ' '));
  }
}

export async function localSessionToken(): Promise<string | undefined> {
  try {
    const response = await fetch('/v1/local-session', { cache: 'no-store' });
    if (!response.ok) return undefined;
    const body = await response.json();
    return typeof body?.token === 'string' && body.token ? body.token : undefined;
  } catch {
    return undefined;
  }
}

const eventNames = new Set([
  'run_started',
  'delta',
  'agent_updated',
  'handoff_requested',
  'handoff_completed',
  'message_output_created',
  'tool_called',
  'tool_output',
  'approval_requested',
  'completed',
  'error',
]);

export class WorkspaceApi {
  private lifetime = new AbortController();

  constructor(private token: string) {}

  close() {
    this.token = '';
    this.lifetime.abort();
  }

  private async request(path: string, options: RequestInit = {}) {
    const headers = new Headers(options.headers);
    headers.set('Authorization', `Bearer ${this.token}`);
    if (options.body) headers.set('Content-Type', 'application/json');
    const signal = options.signal
      ? AbortSignal.any([options.signal, this.lifetime.signal])
      : this.lifetime.signal;
    const response = await fetch(`/v1${path}`, { ...options, headers, signal, cache: 'no-store' });
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      const code = typeof error?.code === 'string' ? error.code : `HTTP ${response.status}`;
      throw new ApiError(response.status, code);
    }
    return response;
  }

  private async json<T>(path: string, options?: RequestInit): Promise<T> {
    return (await this.request(path, options)).json();
  }

  private post<T>(path: string, body: unknown) {
    return this.json<T>(path, { method: 'POST', body: JSON.stringify(body) });
  }

  projects() {
    return this.json<Project[]>('/projects');
  }
  createProject(title: string) {
    return this.post<Project>('/projects', { title });
  }
  sessions(id: string) {
    return this.json<Session[]>(`/projects/${id}/sessions`);
  }
  searchSessions(query: string, offset: number, signal: AbortSignal) {
    return this.json<SessionSearchPage>('/sessions/search', {
      method: 'POST',
      body: JSON.stringify({ query, offset }),
      signal,
    });
  }
  createSession(id: string, title: string) {
    return this.post<Session>(`/projects/${id}/sessions`, { title });
  }
  history(id: string, version?: number) {
    const suffix = version === undefined ? '' : `/versions/${version}`;
    return this.json<History>(`/sessions/${id}${suffix}`);
  }
  deleteSession(id: string) {
    return this.request(`/sessions/${id}`, { method: 'DELETE' });
  }
  versions(id: string) {
    return this.json<Version[]>(`/sessions/${id}/versions`);
  }
  branch(id: string, version: number, title: string, beforeMessage?: number) {
    return this.post<Session>(`/sessions/${id}/branch`, {
      version,
      title,
      before_message: beforeMessage,
    });
  }
  steps(id: string, run: string) {
    return this.json<Step[]>(`/sessions/${id}/runs/${run}/steps`);
  }
  branchStep(id: string, run: string, turn: number, title: string) {
    return this.post<Session>(`/sessions/${id}/runs/${run}/steps/${turn}/branch`, { title });
  }
  tasks() {
    return this.json<Task[]>('/tasks');
  }
  task(id: string, revision: number, signal: AbortSignal) {
    return this.json<Task>(`/tasks/${id}?after=${revision}`, { signal });
  }
  submitTask(body: ChatRequest) {
    return this.post<Task>('/tasks', body);
  }
  cancelTask(id: string) {
    return this.request(`/tasks/${id}/cancel`, { method: 'POST' });
  }
  status(id: string) {
    return this.json<RunStatus>(`/runs/${id}`);
  }
  steer(id: string, input: string) {
    return this.request(`/runs/${id}/steer`, { method: 'POST', body: JSON.stringify({ input }) });
  }
  stop(id: string) {
    return this.request(`/runs/${id}/stop`, { method: 'POST' });
  }
  approval(id: string) {
    return this.json<Approval>(`/runs/${id}/approval`);
  }
  artifacts(id: string) {
    return this.json<Artifact[]>(`/runs/${id}/artifacts`);
  }
  preview(artifact: Artifact) {
    return this.request(`/runs/${artifact.run_id}/artifacts/${artifact.id}`);
  }

  memories() {
    return this.json<Memory[]>('/memory');
  }
  addMemory(key: string, value: Json, metadata: Record<string, Json> = {}) {
    return this.post('/memory', { key, value, metadata });
  }
  searchMemory(query: string) {
    return this.post<Memory[]>('/memory/search', { key: 'query', value: query });
  }
  deleteMemory(key: string) {
    return this.request(`/memory/${encodeURIComponent(key)}`, { method: 'DELETE' });
  }
  skills() {
    return this.json<Skill[]>('/skills');
  }
  connectors() {
    return this.json<Connector[]>('/connectors');
  }
  callConnector(name: string, args: Record<string, Json>) {
    return this.post<Json>(`/connectors/${encodeURIComponent(name)}/call`, { arguments: args });
  }
  agents() {
    return this.json<AgentInfo[]>('/agents');
  }
  models() {
    return this.json<ModelInfo[]>('/models');
  }
  orchestrate(tasks: AgentTaskSpec[], maxConcurrency = 4) {
    return this.post<Orchestration>('/agents/orchestrate', {
      tasks,
      max_concurrency: maxConcurrency,
    });
  }

  async *orchestrateStream(
    tasks: AgentTaskSpec[],
    signal: AbortSignal,
    maxConcurrency = 4,
  ): AsyncGenerator<OrchestrationEvent> {
    const response = await this.request('/agents/orchestrate/stream', {
      method: 'POST',
      body: JSON.stringify({ tasks, max_concurrency: maxConcurrency }),
      signal,
    });
    if (!response.body) throw new Error('No response stream');
    for await (const frame of readEvents(response.body)) {
      if (frame.name === 'complete') break;
      if (frame.name === 'error') {
        const payload = JSON.parse(frame.data) as { message?: string };
        throw new Error(payload.message || 'Orchestration failed');
      }
      if (!frame.data) continue;
      const payload = JSON.parse(frame.data) as OrchestrationEvent;
      yield { ...payload, type: payload.type ?? (frame.name as OrchestrationEvent['type']) };
    }
  }

  async *stream(
    body: ChatRequest | Decision,
    signal: AbortSignal,
    resumeId?: string,
    onRunId?: (id: string) => void,
  ): AsyncGenerator<RunEvent> {
    const path = resumeId ? `/runs/${resumeId}/approval/stream` : '/chat/stream?events=activity';
    const response = await this.request(path, {
      method: 'POST',
      body: JSON.stringify(body),
      signal,
      headers: { Accept: 'text/event-stream' },
    });
    if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
      throw new Error('Expected an activity stream');
    }
    const id = response.headers.get('X-Run-ID');
    if (id) onRunId?.(id);
    for await (const frame of readEvents(response.body)) {
      if (!eventNames.has(frame.name)) continue;
      yield { name: frame.name, data: JSON.parse(frame.data) } as RunEvent;
    }
  }
}
