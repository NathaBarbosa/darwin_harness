import { useEffect, useRef, useState } from "react";
import { Alert, Spinner } from "@heroui/react";

import { ApprovalModal } from "./components/ApprovalModal";
import { GraphView } from "./components/GraphView";
import { TraceView } from "./components/TraceView";
import type {
  ApiMessage,
  ApprovalPayload,
  HistoryResponse,
  ThreadMeta,
  TraceStep,
} from "./types";
import { parseSse } from "./sse";

/**
 * Partes ao vivo do turno, na ordem em que chegam (estilo timeline do
 * harness OpenCode Desktop): raciocínio colapsável, chamadas de tool com
 * status/preview e blocos de texto em streaming.
 */
type LivePart =
  | { kind: "reasoning"; content: string }
  | {
      kind: "tool";
      callId: string;
      name: string;
      status: string;
      inputPreview: string;
      outputPreview: string;
    }
  | {
      kind: "subtask";
      id: string;
      role: string;
      objective: string;
      dependsOn: string[];
      status: string;
      preview: string;
    }
  | {
      kind: "validation";
      key: string;
      stage: string;
      status: string;
      role: string;
      requirementId: string;
      checkId: string;
      verdict: string;
      outcome: string;
      detail: string;
    }
  | { kind: "text"; content: string };

type View = "chat" | "graph" | "trace";

const VIEW_LABELS: Record<View, string> = {
  chat: "Conversa",
  graph: "Grafo",
  trace: "Execução",
};

function strField(data: Record<string, unknown>, key: string): string | undefined {
  const value = data[key];
  return typeof value === "string" ? value : undefined;
}

function strArrayField(data: Record<string, unknown>, key: string): string[] {
  const value = data[key];
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

/** Agrupa eventos `validation` ao vivo por estágio + requisito/check. */
function validationKey(data: Record<string, unknown>): string {
  const stage = strField(data, "stage") ?? "validation";
  const requirementId = strField(data, "requirement_id") ?? "";
  const checkId = strField(data, "check_id") ?? "";
  if (stage === "check") return `check:${checkId}`;
  if (stage === "inspect") return `inspect:${requirementId}`;
  if (stage === "challenge") return `challenge:${requirementId}`;
  if (stage === "verdict") return requirementId ? `verdict:${requirementId}` : "verdict:global";
  return stage;
}

/** Texto completo das partes de texto ao vivo (vira a mensagem no `done`). */
function liveText(parts: LivePart[]): string {
  return parts
    .filter((p): p is Extract<LivePart, { kind: "text" }> => p.kind === "text")
    .map((p) => p.content)
    .join("");
}

export default function App() {
  const [threads, setThreads] = useState<ThreadMeta[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ApiMessage[]>([]);
  const [parts, setParts] = useState<LivePart[] | null>(null);
  const partsRef = useRef<LivePart[] | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [approval, setApproval] = useState<ApprovalPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeNode, setActiveNode] = useState<string | null>(null);
  const [traceSteps, setTraceSteps] = useState<TraceStep[]>([]);
  const [view, setView] = useState<View>("chat");
  const didInit = useRef(false);
  const timelineRef = useRef<HTMLDivElement>(null);

  function setPartsBoth(next: LivePart[] | null) {
    partsRef.current = next;
    setParts(next);
  }

  /** Acrescenta texto à última part de texto (cria uma se necessário). */
  function appendText(delta: string) {
    const cur = partsRef.current ?? [];
    const next = [...cur];
    const last = next[next.length - 1];
    if (last && last.kind === "text") {
      next[next.length - 1] = { kind: "text", content: last.content + delta };
    } else {
      next.push({ kind: "text", content: delta });
    }
    setPartsBoth(next);
  }

  /** Reasoning acumula numa única part colapsável. */
  function appendReasoning(delta: string) {
    const cur = partsRef.current ?? [];
    const idx = cur.findIndex((p) => p.kind === "reasoning");
    const next = [...cur];
    if (idx >= 0 && next[idx].kind === "reasoning") {
      const part = next[idx] as Extract<LivePart, { kind: "reasoning" }>;
      next[idx] = { kind: "reasoning", content: part.content + delta };
    } else {
      next.push({ kind: "reasoning", content: delta });
    }
    setPartsBoth(next);
  }

  /** Tool start/complete casa por call_id (nova part quando inicia). */
  function upsertTool(
    callId: string,
    name: string,
    status: string,
    previews: { input?: string; output?: string },
  ) {
    const cur = partsRef.current ?? [];
    const idx = cur.findIndex((p) => p.kind === "tool" && p.callId === callId);
    const next = [...cur];
    if (idx >= 0 && next[idx].kind === "tool") {
      const part = next[idx] as Extract<LivePart, { kind: "tool" }>;
      next[idx] = {
        ...part,
        status,
        inputPreview: previews.input ?? part.inputPreview,
        outputPreview: previews.output ?? part.outputPreview,
      };
    } else {
      next.push({
        kind: "tool",
        callId,
        name,
        status,
        inputPreview: previews.input ?? "",
        outputPreview: previews.output ?? "",
      });
    }
    setPartsBoth(next);
  }

  /** Eventos de subtarefa (planned/start/complete/error) atualizam a linha pelo id. */
  function upsertSubtask(
    id: string,
    role: string,
    objective: string,
    dependsOn: string[],
    status: string,
    preview: string,
  ) {
    const cur = partsRef.current ?? [];
    const idx = cur.findIndex((p) => p.kind === "subtask" && p.id === id);
    const next = [...cur];
    if (idx >= 0 && next[idx].kind === "subtask") {
      const part = next[idx] as Extract<LivePart, { kind: "subtask" }>;
      next[idx] = {
        ...part,
        role: role || part.role,
        objective: objective || part.objective,
        dependsOn: dependsOn.length > 0 ? dependsOn : part.dependsOn,
        status,
        preview: preview || part.preview,
      };
    } else {
      next.push({ kind: "subtask", id, role, objective, dependsOn, status, preview });
    }
    setPartsBoth(next);
  }

  /** Eventos `validation` (stage/status/role/ids) atualizam a linha pela chave. */
  function upsertValidation(
    key: string,
    fields: {
      stage: string;
      status: string;
      role: string;
      requirementId: string;
      checkId: string;
      verdict: string;
      outcome: string;
      detail: string;
    },
  ) {
    const cur = partsRef.current ?? [];
    const idx = cur.findIndex((p) => p.kind === "validation" && p.key === key);
    const next = [...cur];
    if (idx >= 0 && next[idx].kind === "validation") {
      const part = next[idx] as Extract<LivePart, { kind: "validation" }>;
      next[idx] = {
        ...part,
        stage: fields.stage || part.stage,
        status: fields.status || part.status,
        role: fields.role || part.role,
        requirementId: fields.requirementId || part.requirementId,
        checkId: fields.checkId || part.checkId,
        verdict: fields.verdict || part.verdict,
        outcome: fields.outcome || part.outcome,
        detail: fields.detail || part.detail,
      };
    } else {
      next.push({ kind: "validation", key, ...fields });
    }
    setPartsBoth(next);
  }

  function appendTrace(entry: TraceStep) {
    setTraceSteps((prev) => [...prev, entry]);
  }

  // Auto-scroll da timeline: segue o streaming só quando o usuário está
  // próximo do fim (não sequestra a leitura ao rolar para cima).
  useEffect(() => {
    const el = timelineRef.current;
    if (!el || view !== "chat") return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    if (nearBottom) el.scrollTop = el.scrollHeight;
  }, [parts, messages, busy, view]);

  async function refreshThreads(): Promise<ThreadMeta[]> {
    const res = await fetch("/api/threads");
    if (!res.ok) throw new Error(`GET /api/threads falhou: ${res.status}`);
    const data = (await res.json()) as { threads: ThreadMeta[] };
    setThreads(data.threads);
    return data.threads;
  }

  async function selectThread(id: string) {
    setActiveId(id);
    setMessages([]);
    setPartsBoth(null);
    setApproval(null);
    setError(null);
    setActiveNode(null);
    setTraceSteps([]);
    const res = await fetch(`/api/threads/${id}/messages`);
    if (!res.ok) return;
    const data = (await res.json()) as HistoryResponse;
    const visible = data.messages.filter(
      (m): m is { role: "human" | "ai"; content: string; name?: string } =>
        m.role === "human" || m.role === "ai",
    );
    setMessages(visible.map((m) => ({ role: m.role, content: m.content })));
    // pendência de aprovação sobrevive ao refresh (reabre o modal)
    if (data.pending_approval) setApproval(data.pending_approval);
    // trace histórico da thread (observabilidade autônoma)
    const traceRes = await fetch(`/api/threads/${id}/trace`);
    if (traceRes.ok) {
      const traceData = (await traceRes.json()) as { steps: TraceStep[] };
      setTraceSteps(traceData.steps);
    }
  }

  async function newThread() {
    const res = await fetch("/api/threads", { method: "POST" });
    if (!res.ok) {
      setError(`criar thread falhou: ${res.status}`);
      return;
    }
    const data = (await res.json()) as { id: string };
    await refreshThreads();
    await selectThread(data.id);
  }

  useEffect(() => {
    if (didInit.current) return;
    didInit.current = true;
    void (async () => {
      try {
        const existing = await refreshThreads();
        if (existing.length > 0) await selectThread(existing[0].id);
        else await newThread();
      } catch (err) {
        setError(`servidor indisponível: ${String(err)}`);
      }
    })();
  }, []);

  /** Consome o stream SSE de um turno (chat ou retomada de aprovação). */
  async function consumeStream(res: Response) {
    let finished = false;
    try {
      for await (const { event, data } of parseSse(res)) {
        if (event === "token") {
          appendText(String(data.text ?? ""));
        } else if (event === "reasoning") {
          appendReasoning(String(data.text ?? ""));
        } else if (event === "tool") {
          const status = String(data.status ?? "");
          const name = String(data.name ?? "ferramenta");
          const callId = strField(data, "call_id") ?? `${name}-${Date.now()}`;
          upsertTool(callId, name, status, {
            input: strField(data, "input_preview"),
            output: strField(data, "output_preview"),
          });
          appendTrace({
            ts: new Date().toISOString(),
            type: "tool",
            name,
            status,
            call_id: strField(data, "call_id"),
            input_preview: strField(data, "input_preview"),
            output_preview: strField(data, "output_preview"),
          });
        } else if (event === "step") {
          const node = String(data.node ?? "");
          setActiveNode(node);
          appendTrace({
            ts: new Date().toISOString(),
            type: "step",
            node,
            status: strField(data, "status"),
          });
        } else if (event === "subtask") {
          const id = strField(data, "id") ?? "";
          if (id) {
            const role = strField(data, "role") ?? "";
            const objective = strField(data, "objective") ?? "";
            const dependsOn = strArrayField(data, "depends_on");
            const status = strField(data, "status") ?? "";
            const preview = strField(data, "preview") ?? "";
            upsertSubtask(id, role, objective, dependsOn, status, preview);
            appendTrace({
              ts: new Date().toISOString(),
              type: "subtask",
              id,
              role,
              objective,
              depends_on: dependsOn,
              status,
              preview,
            });
          }
        } else if (event === "validation") {
          const fields = {
            stage: strField(data, "stage") ?? "",
            status: strField(data, "status") ?? "",
            role: strField(data, "role") ?? "",
            requirementId: strField(data, "requirement_id") ?? "",
            checkId: strField(data, "check_id") ?? "",
            verdict: strField(data, "verdict") ?? "",
            outcome: strField(data, "outcome") ?? "",
            detail: strField(data, "detail") ?? "",
          };
          upsertValidation(validationKey(data), fields);
          appendTrace({
            ts: new Date().toISOString(),
            type: "validation",
            stage: fields.stage,
            status: fields.status,
            role: fields.role,
            requirement_id: fields.requirementId,
            check_id: fields.checkId,
            verdict: fields.verdict,
            outcome: fields.outcome,
            detail: fields.detail,
          });
        } else if (event === "approval") {
          finished = true;
          appendTrace({
            ts: new Date().toISOString(),
            type: "approval",
            payload: data as unknown as ApprovalPayload,
          });
          setApproval(data as unknown as ApprovalPayload);
        } else if (event === "done") {
          finished = true;
          const text = liveText(partsRef.current ?? []);
          if (text) {
            setMessages((m) => [...m, { role: "ai", content: text }]);
          }
          setPartsBoth(null);
          setActiveNode(null);
        } else if (event === "error") {
          finished = true;
          setError(String(data.message ?? "erro no turno"));
          setPartsBoth(null);
          setActiveNode(null);
        }
      }
      if (!finished) setError("conexão encerrada antes do fim do turno");
    } finally {
      setBusy(false);
    }
  }

  async function sendMessage() {
    const text = input.trim();
    if (!text || !activeId || busy) return;
    setInput("");
    setError(null);
    setBusy(true);
    setMessages((m) => [...m, { role: "human", content: text }]);
    setPartsBoth([]);
    try {
      const res = await fetch(`/api/threads/${activeId}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      if (!res.ok) {
        setError(`erro ${res.status} ao enviar mensagem`);
        setBusy(false);
        return;
      }
      await consumeStream(res);
    } catch (err) {
      setError(`falha de rede: ${String(err)}`);
      setBusy(false);
    }
  }

  async function decideApproval(approved: boolean) {
    if (!activeId || busy) return;
    setApproval(null);
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`/api/threads/${activeId}/approval`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved }),
      });
      if (!res.ok) {
        setError(`erro ${res.status} na decisão de aprovação`);
        setBusy(false);
        return;
      }
      await consumeStream(res);
    } catch (err) {
      setError(`falha de rede: ${String(err)}`);
      setBusy(false);
    }
  }

  const activeMeta = threads.find((t) => t.id === activeId);

  return (
    <div className="flex h-dvh bg-[var(--oc-bg-base)] font-sans text-[var(--oc-text-base)]">
      {/* --- Sidebar de conversas (harness: sidebar de sessões) --- */}
      <aside className="flex w-60 shrink-0 flex-col border-r border-[var(--oc-border)] bg-[var(--oc-bg-base)]">
        <div className="flex items-center gap-2 px-4 pt-4 pb-2">
          <span className="inline-block size-2 rounded-full bg-[var(--oc-accent)] shadow-[0_0_10px_var(--oc-accent)]" />
          <h1 className="text-sm font-semibold tracking-tight text-[var(--oc-text-base)]">
            Darwin
          </h1>
        </div>
        <div className="px-2 pb-2">
          <button
            type="button"
            onClick={() => void newThread()}
            className="flex w-full items-center gap-2 rounded-[var(--oc-radius-row)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)] px-3 py-2 text-sm text-[var(--oc-text-base)] transition-colors hover:bg-[var(--oc-overlay-hover)]"
          >
            <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
              <path
                d="M7 1.5v11M1.5 7h11"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
            </svg>
            Nova conversa
          </button>
        </div>
        <div className="px-4 pt-1 pb-1.5 font-mono text-[10px] font-medium tracking-widest text-[var(--oc-text-faint)] uppercase">
          Conversas
        </div>
        <nav className="flex-1 overflow-y-auto overscroll-contain px-2 pb-2">
          {threads.map((t) => {
            const active = t.id === activeId;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => void selectThread(t.id)}
                title={t.id}
                className={`group relative mb-0.5 block w-full rounded-[var(--oc-radius-row)] px-3 py-2 text-left transition-colors ${
                  active ? "bg-[var(--oc-layer-02)]" : "hover:bg-[var(--oc-overlay-hover)]"
                }`}
              >
                {active && (
                  <span className="absolute top-1/2 left-0 h-4 w-0.5 -translate-y-1/2 rounded-full bg-[var(--oc-accent)]" />
                )}
                <span
                  className={`block truncate font-mono text-xs ${
                    active
                      ? "text-[var(--oc-text-base)]"
                      : "text-[var(--oc-text-muted)] group-hover:text-[var(--oc-text-base)]"
                  }`}
                >
                  {t.id.slice(0, 8)}
                </span>
                <span className="block font-mono text-[10px] text-[var(--oc-text-faint)]">
                  {t.created_at.slice(5, 16).replace("T", " ")}
                </span>
              </button>
            );
          })}
        </nav>
      </aside>

      {/* --- Coluna principal: topbar + painel ativo + composer --- */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--oc-border)] px-3">
          <div className="min-w-0">
            <span className="block truncate font-mono text-xs text-[var(--oc-text-base)]">
              {activeId ? activeId.slice(0, 13) : "—"}
            </span>
            {activeMeta && (
              <span className="block font-mono text-[10px] text-[var(--oc-text-faint)]">
                {activeMeta.created_at.slice(0, 16).replace("T", " ")}
              </span>
            )}
          </div>
          <div className="ml-auto flex items-center gap-0.5 rounded-[var(--oc-radius-row)] bg-[var(--oc-layer-01)] p-0.5">
            {(Object.keys(VIEW_LABELS) as View[]).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setView(v)}
                className={`rounded-[4px] px-3 py-1 text-xs transition-colors ${
                  view === v
                    ? "bg-[var(--oc-layer-03)] font-medium text-[var(--oc-text-base)]"
                    : "text-[var(--oc-text-muted)] hover:bg-[var(--oc-overlay-hover)] hover:text-[var(--oc-text-base)]"
                }`}
              >
                {VIEW_LABELS[v]}
              </button>
            ))}
          </div>
        </header>

        {view === "chat" && (
          <>
            <div
              ref={timelineRef}
              className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain"
            >
              <div className="mx-auto flex w-full max-w-[var(--oc-container-session)] flex-1 flex-col gap-4 px-5 py-5">
                {error && (
                  <Alert status="danger">
                    <Alert.Indicator />
                    <Alert.Content>
                      <Alert.Title>Erro</Alert.Title>
                      <Alert.Description>{error}</Alert.Description>
                    </Alert.Content>
                  </Alert>
                )}
                {!activeId && !busy && (
                  <p className="m-auto text-sm text-[var(--oc-text-muted)]">
                    Conectando ao Darwin…
                  </p>
                )}
                {activeId && messages.length === 0 && !parts && !busy && (
                  <div className="m-auto max-w-md text-center">
                    <span className="mx-auto mb-3 inline-block size-2.5 rounded-full bg-[var(--oc-accent)] shadow-[0_0_12px_var(--oc-accent)]" />
                    <p className="text-sm text-[var(--oc-text-muted)]">
                      Comece uma conversa. Para pesquisa com fontes, peça assim:{" "}
                      <button
                        type="button"
                        className="font-mono text-xs text-[var(--oc-accent-text)] hover:underline"
                        onClick={() =>
                          setInput("pesquise a fundo sobre LangGraph e traga as fontes")
                        }
                      >
                        "pesquise a fundo sobre X…"
                      </button>
                    </p>
                  </div>
                )}
                {messages.map((m, i) => (
                  <MessageRow key={i} message={m} />
                ))}
                {parts && parts.length > 0 && <LiveParts parts={parts} />}
                {busy && (!parts || parts.length === 0) && (
                  <p className="flex items-center gap-2 text-sm text-[var(--oc-text-faint)]">
                    <Spinner size="sm" /> pensando…
                  </p>
                )}
              </div>
            </div>

            {/* Composer (harness: painel fixo na base) */}
            <div className="shrink-0 border-t border-[var(--oc-border)] p-[var(--oc-inset-shell)]">
              <div className="mx-auto w-full max-w-[var(--oc-container-session)] rounded-[var(--oc-radius-panel)] border border-[var(--oc-border-strong)] bg-[var(--oc-layer-01)] transition-colors focus-within:border-[var(--oc-accent-text)]">
                <textarea
                  aria-label="Mensagem para o Darwin"
                  placeholder="Escreva sua mensagem…"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void sendMessage();
                    }
                  }}
                  rows={2}
                  disabled={busy || !activeId}
                  className="w-full resize-none bg-transparent px-3.5 pt-3 text-sm text-[var(--oc-text-base)] placeholder:text-[var(--oc-text-faint)] outline-none disabled:opacity-50"
                />
                <div className="flex items-center justify-between gap-2 px-3 pb-2.5">
                  <span className="font-mono text-[10px] text-[var(--oc-text-faint)]">
                    Enter envia · Shift+Enter quebra linha
                  </span>
                  <button
                    type="button"
                    aria-label="Enviar mensagem"
                    onClick={() => void sendMessage()}
                    disabled={busy || !input.trim() || !activeId}
                    className="grid size-8 shrink-0 place-items-center rounded-[var(--oc-radius-row)] bg-[var(--oc-accent)] text-white transition-colors hover:bg-[var(--oc-accent-hover)] disabled:bg-[var(--oc-layer-03)] disabled:text-[var(--oc-text-faint)]"
                  >
                    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
                      <path
                        d="M7 11.5v-9M3.5 6L7 2.5 10.5 6"
                        stroke="currentColor"
                        strokeWidth="1.6"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </button>
                </div>
              </div>
            </div>
          </>
        )}

        {view === "graph" && (
          <div className="min-h-0 flex-1 overflow-hidden">
            <GraphView activeNode={activeNode} />
          </div>
        )}

        {view === "trace" && (
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
            <TraceView steps={traceSteps} />
          </div>
        )}
      </main>

      <ApprovalModal approval={approval} busy={busy} onDecide={(a) => void decideApproval(a)} />
    </div>
  );
}

/** Linha do transcript: rótulo mono faint + conteúdo (humano em painel). */
function MessageRow({ message }: { message: ApiMessage }) {
  if (message.role === "human") {
    return (
      <div>
        <div className="mb-1 font-mono text-[10px] font-medium tracking-widest text-[var(--oc-text-faint)] uppercase">
          Você
        </div>
        <div className="rounded-[var(--oc-radius-panel)] bg-[var(--oc-layer-01)] px-4 py-3 text-sm leading-relaxed whitespace-pre-wrap text-[var(--oc-text-base)]">
          {message.content}
        </div>
      </div>
    );
  }
  return (
    <div>
      <div className="mb-1 font-mono text-[10px] font-medium tracking-widest text-[var(--oc-text-faint)] uppercase">
        Darwin
      </div>
      <div className="text-sm leading-relaxed whitespace-pre-wrap text-[var(--oc-text-base)]">
        {message.content}
      </div>
    </div>
  );
}

/** Partes ao vivo do turno, na ordem: reasoning, tools e texto. */
function LiveParts({ parts }: { parts: LivePart[] }) {
  return (
    <>
      {parts.map((part, i) => {
        if (part.kind === "reasoning") {
          return (
            <details
              key={i}
              className="rounded-[var(--oc-radius-row)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)] px-3 py-2"
            >
              <summary className="cursor-pointer font-mono text-[11px] text-[var(--oc-text-faint)] select-none">
                raciocínio
              </summary>
              <p className="mt-1.5 text-xs leading-relaxed whitespace-pre-wrap text-[var(--oc-text-muted)]">
                {part.content}
              </p>
            </details>
          );
        }
        if (part.kind === "tool") {
          return <ToolRow key={i} part={part} />;
        }
        if (part.kind === "subtask") {
          return <SubtaskRow key={i} part={part} />;
        }
        if (part.kind === "validation") {
          return <ValidationRow key={part.key} part={part} />;
        }
        return (
          <div key={i}>
            <div className="mb-1 font-mono text-[10px] font-medium tracking-widest text-[var(--oc-text-faint)] uppercase">
              Darwin
            </div>
            <div className="text-sm leading-relaxed whitespace-pre-wrap text-[var(--oc-text-base)]">
              {part.content || <span className="text-[var(--oc-text-faint)]">…</span>}
            </div>
          </div>
        );
      })}
    </>
  );
}

/** Linha de tool ao vivo: chevron + dot de status + nome mono + preview. */
function ToolRow({ part }: { part: Extract<LivePart, { kind: "tool" }> }) {
  const [open, setOpen] = useState(false);
  const running = part.status === "start";
  const preview = running ? part.inputPreview : part.outputPreview || part.inputPreview;
  return (
    <div className="rounded-[var(--oc-radius-row)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:bg-[var(--oc-overlay-hover)]"
      >
        <svg
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          aria-hidden="true"
          className={`shrink-0 text-[var(--oc-text-faint)] transition-transform ${open ? "rotate-90" : ""}`}
        >
          <path
            d="M3.5 2l3 3-3 3"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span
          className={`size-1.5 shrink-0 rounded-full ${
            running
              ? "animate-pulse bg-[var(--oc-accent-text)]"
              : "bg-[var(--oc-success)]"
          }`}
        />
        <span className="truncate font-mono text-xs text-[var(--oc-text-base)]">{part.name}</span>
        <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
          {running ? "executando…" : "concluído"}
        </span>
      </button>
      {open && preview && (
        <pre className="mx-2 mb-2 max-h-56 overflow-y-auto overscroll-contain rounded-[var(--oc-radius-row)] bg-[var(--oc-bg-deep)] p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-[#dbdbdb]">
          {preview}
        </pre>
      )}
    </div>
  );
}

const VALIDATION_OK_STATUSES = new Set([
  "resolved",
  "ready",
  "complete",
  "approved",
  "passed",
  "outcome",
]);
const VALIDATION_RUNNING_STATUSES = new Set(["start", "proposed"]);
const VALIDATION_WARN_STATUSES = new Set(["skipped", "degraded", "warning"]);

function validationDot(status: string): string {
  if (VALIDATION_OK_STATUSES.has(status)) return "bg-[var(--oc-success)]";
  if (VALIDATION_RUNNING_STATUSES.has(status)) {
    return "animate-pulse bg-[var(--oc-accent-text)]";
  }
  if (VALIDATION_WARN_STATUSES.has(status)) return "bg-[#f2cf76]";
  return "bg-[var(--oc-danger)]";
}

/** Linha de validação em worktree: estágio, papel/ids, status e preview. */
function ValidationRow({ part }: { part: Extract<LivePart, { kind: "validation" }> }) {
  const [open, setOpen] = useState(false);
  const ids = [
    part.role,
    part.requirementId ? `[${part.requirementId}]` : "",
    part.checkId ? `[${part.checkId}]` : "",
  ]
    .filter(Boolean)
    .join(" ");
  const result = part.verdict || part.outcome;
  return (
    <div className="rounded-[var(--oc-radius-row)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:bg-[var(--oc-overlay-hover)]"
      >
        <svg
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          aria-hidden="true"
          className={`shrink-0 text-[var(--oc-text-faint)] transition-transform ${open ? "rotate-90" : ""}`}
        >
          <path
            d="M3.5 2l3 3-3 3"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span className={`size-1.5 shrink-0 rounded-full ${validationDot(part.status)}`} />
        <span className="shrink-0 rounded-[var(--oc-radius-row)] bg-[var(--oc-layer-03)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--oc-text-muted)]">
          validation · {part.stage || "?"}
        </span>
        <span className="truncate font-mono text-xs text-[var(--oc-text-base)]">
          {ids || part.stage}
        </span>
        <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
          {[part.status, result].filter(Boolean).join(" · ")}
        </span>
      </button>
      {open && (
        <div className="mx-2 mb-2 space-y-2">
          {part.detail && (
            <pre className="max-h-56 overflow-y-auto overscroll-contain rounded-[var(--oc-radius-row)] bg-[var(--oc-bg-deep)] p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-[#dbdbdb]">
              {part.detail}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

const SUBTASK_STATUS: Record<string, { label: string; dot: string }> = {
  planned: { label: "planejada", dot: "bg-[var(--oc-text-faint)]" },
  start: { label: "executando…", dot: "animate-pulse bg-[var(--oc-accent-text)]" },
  complete: { label: "concluída", dot: "bg-[var(--oc-success)]" },
  error: { label: "erro", dot: "bg-[var(--oc-danger)]" },
};

/** Linha de subtarefa do orquestrador: papel mono, dot de status, objetivo e preview. */
function SubtaskRow({ part }: { part: Extract<LivePart, { kind: "subtask" }> }) {
  const [open, setOpen] = useState(false);
  const meta = SUBTASK_STATUS[part.status] ?? {
    label: part.status || "subtarefa",
    dot: "bg-[var(--oc-text-faint)]",
  };
  return (
    <div className="rounded-[var(--oc-radius-row)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:bg-[var(--oc-overlay-hover)]"
      >
        <svg
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          aria-hidden="true"
          className={`shrink-0 text-[var(--oc-text-faint)] transition-transform ${open ? "rotate-90" : ""}`}
        >
          <path
            d="M3.5 2l3 3-3 3"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span className={`size-1.5 shrink-0 rounded-full ${meta.dot}`} />
        <span className="shrink-0 rounded-[var(--oc-radius-row)] bg-[var(--oc-layer-03)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--oc-text-muted)]">
          {part.role || "agente"}
        </span>
        <span className="truncate font-mono text-xs text-[var(--oc-text-base)]">
          [{part.id}] {part.objective}
        </span>
        <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
          {meta.label}
        </span>
      </button>
      {open && (
        <div className="mx-2 mb-2 space-y-2">
          <p className="px-1 text-xs leading-relaxed text-[var(--oc-text-muted)]">
            {part.objective}
          </p>
          {part.dependsOn.length > 0 && (
            <p className="px-1 font-mono text-[10px] text-[var(--oc-text-faint)]">
              depende de: {part.dependsOn.join(", ")}
            </p>
          )}
          {part.preview && (
            <pre className="max-h-56 overflow-y-auto overscroll-contain rounded-[var(--oc-radius-row)] bg-[var(--oc-bg-deep)] p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-[#dbdbdb]">
              {part.preview}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}