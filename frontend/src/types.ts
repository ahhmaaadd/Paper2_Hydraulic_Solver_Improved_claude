export type SessionStatus = "idle" | "running" | "awaiting_clarification" | "complete" | "error";
export type MessageKind = "text" | "clarification_request" | "result" | "error";
export type Role = "user" | "assistant" | "system";
export type StageStatus = "pending" | "active" | "complete" | "blocked" | "error";

export interface ClarificationQuestion {
  id: string;
  question: string;
  why_it_matters?: string;
}

export interface ClarificationRequest {
  questions: ClarificationQuestion[];
}

export interface ClarificationAnswer {
  question_id: string;
  answer: string;
}

export interface DesignResult {
  title: string;
  summary: Record<string, unknown>;
  requirements: Record<string, any>;
  research: Record<string, any>;
  topology: Record<string, any>;
  sizing: Record<string, any>;
  simulation: Record<string, any>;
  validation: Record<string, any>;
  assumptions: Array<Record<string, unknown> | string>;
  gaps: Array<Record<string, unknown> | string>;
  citations: Array<{ title?: string; url: string }>;
  report_markdown: string;
  circuit_diagram_svg?: string | null;
  diagram_error?: string | null;
  raw: Record<string, unknown>;
}

export interface ChatMessage {
  id: string;
  role: Role;
  content: string;
  kind: MessageKind;
  created_at: string;
  clarification?: ClarificationRequest;
  result?: DesignResult;
}

export interface StageSnapshot {
  stage: string;
  label: string;
  status: StageStatus;
  detail?: string;
  detail_lines?: string[];
  updated_at: string;
}

export interface ChatEvent {
  sequence: number;
  id: string;
  session_id: string;
  type: "message" | "stage" | "result" | "clarification" | "error" | "session";
  created_at: string;
  payload: Record<string, any>;
}

export interface SessionSnapshot {
  session_id: string;
  status: SessionStatus;
  messages: ChatMessage[];
  stages: StageSnapshot[];
  pending_clarification?: ClarificationRequest;
  result?: DesignResult;
}
