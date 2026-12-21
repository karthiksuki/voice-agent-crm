export type OrbState = "idle" | "listening" | "thinking" | "speaking" | "interrupted";

export interface LedgerEntry {
  step: number;
  action: string;
  field: string | null;
  before: unknown;
  after: unknown;
  ok: boolean;
  detail: string;
  ts: number;
}

export interface WorkflowState {
  workflow: string | null;
  phase: "idle" | "collecting" | "review" | "confirmed" | "saved" | "failed";
  fields: Record<string, string>;
  missing: string[];
  confirmed: boolean;
  ledger: LedgerEntry[];
}

export interface ChatItem {
  id: string;
  role: "user" | "agent" | "event" | "error";
  text: string;
  tools?: string[];
  ts: number;
}

export type ServerMessage =
  | { type: "queued"; position: number; session_id: string }
  | { type: "status"; message: string }
  | { type: "ready"; session_id: string }
  | ({ type: "state" } & WorkflowState)
  | { type: "transcript"; role: "user" | "agent"; text: string }
  | { type: "agent_text"; text: string; tools?: string[]; state?: WorkflowState }
  | { type: "interrupted"; epoch: number }
  | { type: "frame"; data: string; url: string }
  | { type: "error"; message: string }
  | { type: "ended"; reason: string };
