import { useEffect, useRef, useState } from "react";
import { Alert, Button, Spinner, Tabs, TextArea } from "@heroui/react";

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

/** Mensagem do assistente em construção durante o turno (streaming ao vivo). */
interface LiveState {
  content: string;
  reasoning: string;
  tool: string | null;
}

const EMPTY_LIVE: LiveState = { content: "", reasoning: "", tool: null };

function strField(data: Record<string, unknown>, key: string): string | undefined {
  const value = data[key];
  return typeof value === "string" ? value : undefined;
}

export default function App() {
  const [threads, setThreads] = useState<ThreadMeta[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ApiMessage[]>([]);
  const [live, setLive] = useState<LiveState | null>(null);
  const liveRef = useRef<LiveState | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [approval, setApproval] = useState<ApprovalPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeNode, setActiveNode] = useState<string | null>(null);
  const [traceSteps, setTraceSteps] = useState<TraceStep[]>([]);
  const didInit = useRef(false);

  function setLiveBoth(next: LiveState | null) {
    liveRef.current = next;
    setLive(next);
  }

  function appendTrace(entry: TraceStep) {
    setTraceSteps((prev) => [...prev, entry]);
  }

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
    setLiveBoth(null);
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
          const cur = liveRef.current ?? EMPTY_LIVE;
          setLiveBoth({ ...cur, content: cur.content + String(data.text ?? "") });
        } else if (event === "reasoning") {
          const cur = liveRef.current ?? EMPTY_LIVE;
          setLiveBoth({ ...cur, reasoning: cur.reasoning + String(data.text ?? "") });
        } else if (event === "tool") {
          const cur = liveRef.current ?? EMPTY_LIVE;
          setLiveBoth({
            ...cur,
            tool: data.status === "start" ? String(data.name ?? "ferramenta") : null,
          });
          appendTrace({
            ts: new Date().toISOString(),
            type: "tool",
            name: strField(data, "name"),
            status: strField(data, "status"),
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
          const cur = liveRef.current;
          if (cur && (cur.content || cur.reasoning)) {
            setMessages((m) => [...m, { role: "ai", content: cur.content }]);
          }
          setLiveBoth(null);
          setActiveNode(null);
        } else if (event === "error") {
          finished = true;
          setError(String(data.message ?? "erro no turno"));
          setLiveBoth(null);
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

  return (
    <div className="flex h-dvh bg-background text-foreground">
      <aside className="flex w-64 shrink-0 flex-col border-r border-white/10 bg-[var(--darwin-sidebar)]">
        <div className="flex items-center justify-between border-b border-white/10 p-3">
          <h1 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-[var(--darwin-text)]">
            <span className="inline-block size-2.5 rounded-full bg-[var(--darwin-accent)] shadow-[0_0_8px_var(--darwin-accent)]" />
            Darwin
          </h1>
          <Button size="sm" onPress={() => void newThread()}>
            Nova
          </Button>
        </div>
        <nav className="flex-1 overflow-y-auto overscroll-contain p-2">
          {threads.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => void selectThread(t.id)}
              className={`mb-1 block w-full truncate rounded-lg px-3 py-2 text-left text-sm transition-colors ${
                t.id === activeId
                  ? "bg-[var(--darwin-surface-2)] font-medium text-[var(--darwin-text)]"
                  : "text-[var(--darwin-muted)] hover:bg-[var(--darwin-surface)] hover:text-[var(--darwin-text)]"
              }`}
              title={t.id}
            >
              {t.id.slice(0, 8)} · {t.created_at.slice(5, 16).replace("T", " ")}
            </button>
          ))}
        </nav>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col">
        <Tabs className="flex min-h-0 flex-1 flex-col">
          <Tabs.ListContainer>
            <Tabs.List aria-label="Painéis do Darwin">
              <Tabs.Tab id="chat">
                Conversa
                <Tabs.Indicator />
              </Tabs.Tab>
              <Tabs.Tab id="graph">
                Grafo
                <Tabs.Indicator />
              </Tabs.Tab>
              <Tabs.Tab id="trace">
                Execução
                <Tabs.Indicator />
              </Tabs.Tab>
            </Tabs.List>
          </Tabs.ListContainer>

          <Tabs.Panel id="chat" className="flex min-h-0 flex-1 flex-col">
            <div className="flex flex-1 flex-col gap-3 overflow-y-auto overscroll-contain p-4">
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
                <p className="m-auto text-[var(--darwin-muted)]">Conectando ao Darwin…</p>
              )}
              {messages.map((m, i) => (
                <MessageBubble key={i} message={m} />
              ))}
              {live && <LiveBubble live={live} />}
              {live?.tool && (
                <p className="flex items-center gap-2 text-sm text-[var(--darwin-muted)]">
                  <Spinner size="sm" /> usando ferramenta: {live.tool}
                </p>
              )}
              {busy && !live && (
                <p className="flex items-center gap-2 text-sm text-[var(--darwin-muted)]">
                  <Spinner size="sm" /> pensando…
                </p>
              )}
            </div>

            <div className="flex items-end gap-2 border-t border-white/10 p-3">
              <TextArea
                aria-label="Mensagem para o Darwin"
                placeholder="Escreva sua mensagem… (Enter envia, Shift+Enter quebra linha)"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void sendMessage();
                  }
                }}
                rows={2}
                fullWidth
                disabled={busy || !activeId}
              />
              <Button
                onPress={() => void sendMessage()}
                isDisabled={busy || !input.trim() || !activeId}
              >
                Enviar
              </Button>
            </div>
          </Tabs.Panel>

          <Tabs.Panel id="graph" className="min-h-0 flex-1 overflow-hidden">
            <GraphView activeNode={activeNode} />
          </Tabs.Panel>

          <Tabs.Panel id="trace" className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
            <TraceView steps={traceSteps} />
          </Tabs.Panel>
        </Tabs>
      </main>

      <ApprovalModal approval={approval} busy={busy} onDecide={(a) => void decideApproval(a)} />
    </div>
  );
}

function MessageBubble({ message }: { message: ApiMessage }) {
  if (message.role === "human") {
    return (
      <div className="max-w-[80%] self-end rounded-2xl rounded-br-md bg-[var(--darwin-user-bg)] px-4 py-2 text-sm whitespace-pre-wrap text-[var(--darwin-user-fg)]">
        {message.content}
      </div>
    );
  }
  return (
    <div className="max-w-[80%] self-start rounded-2xl rounded-bl-md bg-[var(--darwin-surface)] px-4 py-2 text-sm whitespace-pre-wrap text-[var(--darwin-text)]">
      {message.content}
    </div>
  );
}

function LiveBubble({ live }: { live: LiveState }) {
  return (
    <div className="max-w-[80%] self-start rounded-2xl rounded-bl-md bg-[var(--darwin-surface)] px-4 py-2 text-sm whitespace-pre-wrap text-[var(--darwin-text)]">
      {live.reasoning && (
        <details className="mb-2 text-[var(--darwin-muted)]">
          <summary className="cursor-pointer text-xs">raciocínio</summary>
          <p className="mt-1 text-xs whitespace-pre-wrap">{live.reasoning}</p>
        </details>
      )}
      {live.content || <span className="text-[var(--darwin-muted)]">…</span>}
    </div>
  );
}