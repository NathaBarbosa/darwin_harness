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

/** Passo de trace de execução (GET /api/threads/{id}/trace + eventos ao vivo). */
export interface TraceStep {
  seq?: number;
  ts?: string;
  type: string;
  node?: string;
  status?: string;
  name?: string;
  call_id?: string;
  input_preview?: string;
  output_preview?: string;
  payload?: ApprovalPayload;
  // Passos `subtask` do orquestrador (aditivos)
  id?: string;
  role?: string;
  objective?: string;
  depends_on?: string[];
  preview?: string;
}

/** Estrutura do grafo (GET /api/graph). */
export interface GraphData {
  nodes: Array<{ id: string; name: string }>;
  edges: Array<{ source: string; target: string; conditional: boolean }>;
}