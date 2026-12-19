import type {
  Approval,
  Artifact,
  ChatRequest,
  Decision,
  History,
  Project,
  RunEvent,
  RunStatus,
  Session,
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
  branch(id: string, version: number, title: string) {
    return this.post<Session>(`/sessions/${id}/branch`, { version, title });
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
