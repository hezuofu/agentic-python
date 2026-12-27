export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export interface Project {
  id: string;
  title: string;
}
export interface Session extends Project {
  project_id: string;
  version: number;
}
export interface SessionSearchHit extends Session {
  project_title: string;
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
