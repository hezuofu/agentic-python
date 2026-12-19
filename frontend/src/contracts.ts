export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export interface Project {
  id: string;
  title: string;
}
export interface Session extends Project {
  project_id: string;
  version: number;
}
export interface History extends Session {
  history: { role: string; content: Json }[];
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
  | { mode: 'execute'; input: string; session_id: string; plan?: Plan }
  | { mode: 'plan_only'; input: string; session_id: string }
  | { mode: 'continue'; session_id: string };
export interface Artifact {
  id: string;
  run_id: string;
  name: string;
  media_type: 'text/plain' | 'application/json' | 'image/png' | 'image/jpeg';
  size: number;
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
