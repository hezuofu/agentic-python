import type {
  AgentInfo,
  AgentTaskSpec,
  Approval,
  Artifact,
  ChatRequest,
  Connector,
  ConnectorServer,
  ConnectorServerPayload,
  Decision,
  FileContent,
  FileTree,
  GitDiff,
  GitDiffScope,
  GitStatus,
  History,
  Json,
  KnowledgeDocument,
  KnowledgeDocumentDetail,
  KnowledgeFolder,
  KnowledgeTaskGroup,
  Memory,
  ModelInfo,
  Orchestration,
  OrchestrationEvent,
  PluginInfo,
  Project,
  Schedule,
  ScheduleDetail,
  SchedulePayload,
  ScheduleRun,
  Skill,
  SkillDetail,
  RunEvent,
  RunStatus,
  Session,
  SessionPatch,
  SessionSearchPage,
  SessionView,
  Step,
  Task,
  Version,
} from './contracts';
import { readEvents } from './sse';

export type ModelProvider = 'chat_completions' | 'anthropic' | 'responses';

export interface ModelDetail {
  id: string;
  name: string;
  model?: string;
  base_url: string;
  params: Record<string, Json>;
  is_default: boolean;
  enabled: boolean;
  has_key: boolean;
  provider: ModelProvider;
  capabilities: Record<string, boolean>;
}

export interface ModelPayload {
  name: string;
  model?: string;
  base_url: string;
  api_key?: string;
  params: Record<string, Json>;
  is_default: boolean;
  enabled: boolean;
  provider?: ModelProvider;
}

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
      const code =
        typeof error?.code === 'string'
          ? error.code
          : typeof error?.detail?.code === 'string'
            ? error.detail.code
            : `HTTP ${response.status}`;
      throw new ApiError(response.status, code);
    }
    return response;
  }

  private async json<T>(path: string, options?: RequestInit): Promise<T> {
    return (await this.request(path, options)).json();
  }

  private post<T>(path: string, body: unknown, signal?: AbortSignal) {
    return this.json<T>(path, { method: 'POST', body: JSON.stringify(body), signal });
  }

  projects() {
    return this.json<Project[]>('/projects');
  }
  createProject(title: string) {
    return this.post<Project>('/projects', { title });
  }
  renameProject(id: string, title: string) {
    return this.json<Project>(`/projects/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    });
  }
  deleteProject(id: string) {
    return this.request(`/projects/${id}`, { method: 'DELETE' });
  }
  sessions(id: string, view: SessionView = 'active') {
    return this.json<Session[]>(`/projects/${id}/sessions?archived=${view}`);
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
  renameSession(id: string, title: string) {
    return this.json<Session>(`/sessions/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    });
  }
  patchSession(id: string, patch: SessionPatch) {
    return this.json<Session>(`/sessions/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    });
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
  taskOnce(id: string, signal?: AbortSignal) {
    return this.json<Task>(`/tasks/${id}`, { signal });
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
  approval(id: string, signal?: AbortSignal) {
    return this.json<Approval>(`/runs/${id}/approval`, { signal });
  }
  artifacts(id: string) {
    return this.json<Artifact[]>(`/runs/${id}/artifacts`);
  }
  files(runId?: string) {
    const query = runId ? `?run_id=${encodeURIComponent(runId)}` : '';
    return this.json<Artifact[]>(`/files${query}`);
  }
  file(id: string) {
    return this.json<Artifact>(`/files/${encodeURIComponent(id)}`);
  }
  fileContent(id: string) {
    return this.request(`/files/${encodeURIComponent(id)}/content`);
  }
  fileUrl(id: string) {
    return this.json<{ url: string; expires_in: number }>(`/files/${encodeURIComponent(id)}/url`);
  }
  deleteFile(id: string) {
    return this.request(`/files/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  preview(artifact: Artifact) {
    return this.fileContent(artifact.id);
  }

  workspaceTree(path = '.') {
    const query = new URLSearchParams({ path });
    return this.json<FileTree>(`/workspace/tree?${query}`);
  }
  workspaceFile(path: string) {
    const query = new URLSearchParams({ path });
    return this.json<FileContent>(`/workspace/file?${query}`);
  }
  gitStatus() {
    return this.json<GitStatus>('/workspace/git/status');
  }
  gitDiff(path?: string, scope: GitDiffScope = 'all') {
    const query = new URLSearchParams({ scope });
    if (path) query.set('path', path);
    return this.json<GitDiff>(`/workspace/git/diff?${query}`);
  }

  knowledgeFolders() {
    return this.json<KnowledgeFolder[]>('/knowledge/folders');
  }
  createKnowledgeFolder(body: { name: string; parent_id?: string | null }) {
    return this.post<KnowledgeFolder>('/knowledge/folders', body);
  }
  updateKnowledgeFolder(id: string, body: { name?: string; parent_id?: string | null }) {
    return this.json<KnowledgeFolder>(`/knowledge/folders/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  }
  deleteKnowledgeFolder(id: string) {
    return this.request(`/knowledge/folders/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  knowledgeDocuments(
    params: {
      folder_id?: string;
      q?: string;
      filter?: 'all' | 'recent' | 'favorite';
      media_type?: string;
    } = {},
  ) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value) query.set(key, value);
    }
    const suffix = query.toString();
    return this.json<KnowledgeDocument[]>(`/knowledge/documents${suffix ? `?${suffix}` : ''}`);
  }
  knowledgeDocument(id: string) {
    return this.json<KnowledgeDocumentDetail>(`/knowledge/documents/${encodeURIComponent(id)}`);
  }
  knowledgeContent(id: string) {
    return this.request(`/knowledge/documents/${encodeURIComponent(id)}/content`);
  }
  createKnowledgeDocument(body: { name: string; content?: string; folder_id?: string | null }) {
    return this.post<KnowledgeDocumentDetail>('/knowledge/documents', body);
  }
  uploadKnowledgeDocument(body: {
    name: string;
    content_base64: string;
    folder_id?: string | null;
  }) {
    return this.post<KnowledgeDocumentDetail>('/knowledge/documents/upload', body);
  }
  addKnowledgeLink(body: { url: string; name?: string; folder_id?: string | null }) {
    return this.post<KnowledgeDocumentDetail>('/knowledge/documents/link', body);
  }
  writeKnowledgeDocument(id: string, content: string) {
    return this.json<KnowledgeDocumentDetail>(
      `/knowledge/documents/${encodeURIComponent(id)}/content`,
      {
        method: 'PUT',
        body: JSON.stringify({ content }),
      },
    );
  }
  updateKnowledgeDocument(
    id: string,
    body: { name?: string; folder_id?: string | null; favorite?: boolean },
  ) {
    return this.json<KnowledgeDocument>(`/knowledge/documents/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  }
  deleteKnowledgeDocument(id: string) {
    return this.request(`/knowledge/documents/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  knowledgeTasks() {
    return this.json<KnowledgeTaskGroup[]>('/knowledge/tasks');
  }
  saveKnowledgeArtifact(fileId: string, folderId?: string | null) {
    return this.post<KnowledgeDocument>(
      `/knowledge/tasks/${encodeURIComponent(fileId)}/save`,
      folderId ? { folder_id: folderId } : {},
    );
  }
  schedules() {
    return this.json<Schedule[]>('/schedules');
  }
  schedule(id: string) {
    return this.json<ScheduleDetail>(`/schedules/${encodeURIComponent(id)}`);
  }
  createSchedule(body: SchedulePayload) {
    return this.post<Schedule>('/schedules', body);
  }
  updateSchedule(id: string, body: Partial<SchedulePayload>) {
    return this.json<Schedule>(`/schedules/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  }
  deleteSchedule(id: string) {
    return this.request(`/schedules/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  runSchedule(id: string) {
    return this.post<ScheduleRun>(`/schedules/${encodeURIComponent(id)}/run`, {});
  }
  scheduleRuns(id: string) {
    return this.json<ScheduleRun[]>(`/schedules/${encodeURIComponent(id)}/runs`);
  }
  memories() {
    return this.json<Memory[]>('/memory');
  }
  addMemory(key: string, value: Json, metadata: Record<string, Json> = {}) {
    return this.post('/memory', { key, value, metadata });
  }
  searchMemory(query: string, signal: AbortSignal) {
    return this.post<Memory[]>('/memory/search', { key: 'query', value: query }, signal);
  }
  deleteMemory(key: string) {
    return this.request(`/memory/${encodeURIComponent(key)}`, { method: 'DELETE' });
  }
  skills() {
    return this.json<Skill[]>('/skills');
  }
  skillDetail(name: string) {
    return this.json<SkillDetail>(`/skills/${encodeURIComponent(name)}`);
  }
  toggleSkill(name: string, enabled: boolean) {
    return this.json<Skill>(`/skills/${encodeURIComponent(name)}`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    });
  }
  connectors() {
    return this.json<Connector[]>('/connectors');
  }
  callConnector(name: string, args: Record<string, Json>) {
    return this.post<Json>(`/connectors/${encodeURIComponent(name)}/call`, { arguments: args });
  }
  mcpServers() {
    return this.json<ConnectorServer[]>('/connectors/servers');
  }
  createMcpServer(payload: ConnectorServerPayload) {
    return this.post<ConnectorServer>('/connectors/servers', payload);
  }
  updateMcpServer(id: string, payload: Partial<ConnectorServerPayload>) {
    return this.json<ConnectorServer>(`/connectors/servers/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  }
  deleteMcpServer(id: string) {
    return this.request(`/connectors/servers/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  testMcpServer(id: string) {
    return this.post<ConnectorServer>(`/connectors/servers/${encodeURIComponent(id)}/test`, {});
  }
  callMcpTool(serverId: string, tool: string, args: Record<string, Json>) {
    return this.post<Json>(
      `/connectors/servers/${encodeURIComponent(serverId)}/tools/${encodeURIComponent(tool)}/call`,
      { arguments: args },
    );
  }
  plugins() {
    return this.json<PluginInfo[]>('/plugins');
  }
  togglePlugin(id: string, enabled: boolean) {
    return this.json<PluginInfo>(`/plugins/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    });
  }
  rescanPlugins() {
    return this.post<PluginInfo[]>('/plugins/rescan', {});
  }
  agents() {
    return this.json<AgentInfo[]>('/agents');
  }
  models() {
    return this.json<ModelInfo[]>('/models');
  }
  config(category: string) {
    return this.json<Record<string, Json>>(`/config/${encodeURIComponent(category)}`);
  }
  putConfig(category: string, values: Record<string, Json>) {
    return this.json<Record<string, Json>>(`/config/${encodeURIComponent(category)}`, {
      method: 'PUT',
      body: JSON.stringify(values),
    });
  }
  modelDetails() {
    return this.json<ModelDetail[]>('/models/details');
  }
  createModel(body: ModelPayload) {
    return this.post<ModelDetail>('/models', body);
  }
  updateModel(id: string, body: ModelPayload) {
    return this.json<ModelDetail>(`/models/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  }
  deleteModel(id: string) {
    return this.request(`/models/${encodeURIComponent(id)}`, { method: 'DELETE' });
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
