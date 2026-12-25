// Tipos compartilhados da interface (contrato web-api).

export interface ThreadMeta {
  id: string;
  created_at: string;
}

export interface ApiMessage {
  role: "human" | "ai";
  content: string;
}

/** Payload do evento `approval` (interrupts terminal_approval/file_approval). */
export interface ApprovalPayload {
  type: string;
  command?: string;
  operation?: string;
  path?: string;
  preview?: string | { old?: string; new?: string; occurrences?: number };
}

export interface HistoryResponse {
  messages: Array<{ role: string; content: string; name?: string }>;
  pending_approval: ApprovalPayload | null;
}