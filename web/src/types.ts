// Tipos compartilhados da interface (contrato web-api).

export interface ThreadMeta {
  id: string;
  created_at: string;
}

export interface ApiMessage {
  role: "human" | "ai";
  content: string;
}

/** Comando proposto pelo gate de validação (`validation_approval`). */
export interface ApprovalCommand {
  id?: string;
  command: string;
  requirements?: string[];
  rationale?: string;
}

/** Payload do evento `approval` (terminal_approval/file_approval/validation_approval). */
export interface ApprovalPayload {
  type: string;
  command?: string;
  operation?: string;
  path?: string;
  preview?: string | { old?: string; new?: string; occurrences?: number };
  // Gate de validação (aditivos)
  commit?: string;
  base?: string;
  commands?: ApprovalCommand[];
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
  // Passos `validation` (aditivos)
  stage?: string;
  requirement_id?: string;
  check_id?: string;
  verdict?: string;
  outcome?: string;
  detail?: string;
}

/** Estrutura do grafo (GET /api/graph). */
export interface GraphData {
  nodes: Array<{ id: string; name: string }>;
  edges: Array<{ source: string; target: string; conditional: boolean }>;
}