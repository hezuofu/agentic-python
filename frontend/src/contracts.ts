export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export interface Project {
  id: string;
  title: string;
}
export interface Session extends Project {
  project_id: string;
  version: number;
  updated_at: number;
  archived: boolean;
}
export interface SessionPatch {
  title?: string;
  archived?: boolean;
}
export type SessionView = 'active' | 'archived' | 'all';
export interface SessionSearchHit extends Session {
  project_title: string;
  message_index: number | null;
  excerpt: string | null;
}
export interface SessionSearchPage {
  items: SessionSearchHit[];
  next_offset: number | null;
}
export interface ToolCallRecord {
  id?: string;
  name: string;
  arguments?: Record<string, Json>;
}
export interface HistoryMessage {
  role: string;
  content: Json;
  name?: string | null;
  tool_call_id?: string | null;
  metadata?: {
    tool_calls?: ToolCallRecord[];
    [key: string]: Json | ToolCallRecord[] | undefined;
  } | null;
}
export interface History extends Session {
  history: HistoryMessage[];
}
export interface Version {
  version: number;
  run_id: string | null;
}
export interface Step {
  turn: number;
  agent: string;
}
export interface Plan {
  steps: string[];
}
export type ChatRequest =
  | { mode: 'execute'; input: string; session_id: string; plan?: Plan; model?: string | null }
  | { mode: 'plan_only'; input: string; session_id: string; model?: string | null }
  | { mode: 'continue'; session_id: string; model?: string | null };
export interface Artifact {
  id: string;
  run_id: string;
  name: string;
  media_type: 'text/plain' | 'application/json' | 'image/png' | 'image/jpeg';
  size: number;
  uri?: string | null;
  etag?: string | null;
}
export interface Result {
  run_id: string;
  output: Json;
  usage: Record<string, number>;
  context?: Record<string, number | boolean> | null;
  estimated_cost_usd?: number | null;
  artifacts?: Artifact[] | null;
}
export interface Approval {
  run_id: string;
  request_id: string;
  tool_name: string;
  arguments: Record<string, Json>;
  reason: string;
}
export interface Decision {
  request_id: string;
  approved: boolean;
  reason: string;
}
export interface RunStatus {
  run_id: string;
  status: string;
  approval_required: boolean;
}
export interface RunError {
  code: string;
  run_id?: string;
}
export interface Memory {
  key: string;
  value: Json;
  metadata: Record<string, Json>;
}
export interface Skill {
  name: string;
  description: string;
  version: string | null;
  author: string | null;
  source: 'builtin' | 'plugin';
  plugin_id: string | null;
  enabled: boolean;
}
export interface SkillDetail extends Skill {
  content: string;
}
export interface Connector {
  callable: boolean;
  name: string;
  description: string;
  input_schema: Record<string, Json> | null;
  annotations: Record<string, Json> | null;
}
export type ConnectorTool = Connector;
export interface ConnectorServer {
  id: string;
  name: string;
  description: string;
  transport: string;
  url: string | null;
  status: 'connected' | 'idle' | 'disabled' | 'error';
  error: string | null;
  enabled: boolean;
  read_only: boolean;
  builtin: boolean;
  source: 'builtin' | 'custom' | 'plugin';
  plugin_id: string | null;
  has_auth: boolean;
  header_names: string[];
  allowed_tools: string[];
  timeout_ms: number | null;
  tools: ConnectorTool[];
}
export interface ConnectorServerPayload {
  name: string;
  description?: string;
  url: string;
  headers?: Record<string, string>;
  allowed_tools?: string[];
  timeout_ms?: number | null;
  enabled?: boolean;
}
export interface PluginInfo {
  id: string;
  name: string;
  description: string;
  version: string | null;
  enabled: boolean;
  error: string | null;
  skills: string[];
  connectors: string[];
}
export interface AgentInfo {
  name: string;
  description: string;
  tools: string[];
}
export interface ModelInfo {
  name: string;
  default: boolean;
}
export interface AgentTaskSpec {
  key: string;
  agent: string;
  task: string;
  depends_on?: string[];
}
export interface AgentOutcome {
  status: 'succeeded' | 'failed' | 'blocked';
  output: Json;
  error_type: string | null;
  blocked_by: string[];
}
export interface Orchestration {
  outcomes: Record<string, AgentOutcome>;
}
export type OrchestrationEventType =
  | 'task_pending'
  | 'task_started'
  | 'task_succeeded'
  | 'task_failed'
  | 'task_blocked'
  | 'run_complete';
export interface OrchestrationEvent {
  type: OrchestrationEventType | 'result' | 'error' | 'complete';
  key?: string;
  agent?: string;
  output?: Json;
  error_type?: string | null;
  blocked_by?: string[];
  outcomes?: Record<string, AgentOutcome>;
  code?: string;
  message?: string;
}
export interface Task {
  run_id: string;
  status: 'queued' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled';
  revision: number;
  result: Result | RunError | null;
  session_id?: string | null;
}
interface Activity {
  run_started: { run_id: string };
  delta: { run_id: string; turn: number; text: string };
  agent_updated: { run_id: string; agent: string };
  handoff_requested: { run_id: string; agent: string };
  handoff_completed: { run_id: string; agent: string };
  message_output_created: { run_id: string };
  tool_called: { run_id: string; call_id: string; tool_name: string };
  tool_output: { run_id: string; call_id: string };
  approval_requested: { run_id: string; code: 'approval_required' };
  completed: Result;
  error: RunError;
}
export type RunEvent = { [K in keyof Activity]: { name: K; data: Activity[K] } }[keyof Activity];

export interface KnowledgeFolder {
  id: string;
  parent_id: string | null;
  name: string;
  document_count: number;
  created_at: string;
}
export type KnowledgeSource = 'created' | 'upload' | 'link' | 'artifact';
export interface KnowledgeDocument {
  id: string;
  folder_id: string | null;
  name: string;
  media_type: string;
  size: number;
  uri: string | null;
  etag?: string | null;
  source: KnowledgeSource;
  url: string | null;
  favorite: boolean;
  created_at: string;
  updated_at: string;
  opened_at: string;
}
export interface KnowledgeDocumentDetail extends KnowledgeDocument {
  text: string;
}
export interface KnowledgeTaskGroup {
  key: string;
  run_id: string;
  session_id: string | null;
  title: string;
  artifacts: Artifact[];
}

export type ScheduleKind = 'once' | 'interval' | 'daily' | 'weekly' | 'monthly';
export interface ScheduleTrigger {
  kind: ScheduleKind;
  run_at?: string | null;
  time_of_day?: string | null;
  weekdays?: number[] | null;
  day_of_month?: number | null;
  interval_minutes?: number | null;
}
export interface Schedule {
  id: string;
  name: string;
  prompt: string;
  model: string | null;
  trigger: ScheduleTrigger;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: Task['status'] | null;
  created_at: string;
  updated_at: string;
}
export type ScheduleRunTrigger = 'schedule' | 'manual';
export interface ScheduleRun {
  id: string;
  schedule_id: string;
  run_id: string;
  trigger: ScheduleRunTrigger;
  status: Task['status'];
  scheduled_for: string | null;
  created_at: string;
}
export interface ScheduleDetail extends Schedule {
  runs: ScheduleRun[];
}
export interface SchedulePayload {
  name: string;
  prompt: string;
  model?: string | null;
  trigger: ScheduleTrigger;
  enabled?: boolean;
}

export type FileKind = 'file' | 'dir';
export interface FileEntry {
  path: string;
  name: string;
  kind: FileKind;
  size: number | null;
  modified: number | null;
}
export interface FileTree {
  path: string;
  entries: FileEntry[];
  truncated: boolean;
}
export interface FileContent {
  path: string;
  size: number;
  media: 'text' | 'binary';
  text: string | null;
  truncated: boolean;
}
export type GitChangeStatus = 'modified' | 'added' | 'deleted' | 'renamed' | 'untracked';
export interface GitChange {
  path: string;
  status: GitChangeStatus;
  staged: boolean;
}
export interface GitStatus {
  is_repo: boolean;
  branch: string | null;
  changes: GitChange[];
}
export type GitDiffScope = 'all' | 'staged' | 'unstaged';
export interface GitDiff {
  is_repo: boolean;
  path: string | null;
  scope: GitDiffScope;
  diff: string;
  truncated: boolean;
}
