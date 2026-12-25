import { useEffect, useRef, useState } from "react";
import { Alert, Button, Spinner, TextArea } from "@heroui/react";

import { ApprovalModal } from "./components/ApprovalModal";
import type { ApiMessage, ApprovalPayload, HistoryResponse, ThreadMeta } from "./types";
import { parseSse } from "./sse";

/** Mensagem do assistente em construção durante o turno (streaming ao vivo). */
interface LiveState {
  content: string;
  reasoning: string;
  tool: string | null;
}

const EMPTY_LIVE: LiveState = { content: "", reasoning: "", tool: null };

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
  const didInit = useRef(false);

  function setLiveBoth(next: LiveState | null) {
    liveRef.current = next;
    setLive(next);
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
        } else if (event === "approval") {
          finished = true;
          setApproval(data as unknown as ApprovalPayload);
        } else if (event === "done") {
          finished = true;
          const cur = liveRef.current;
          if (cur && (cur.content || cur.reasoning)) {
            setMessages((m) => [...m, { role: "ai", content: cur.content }]);
          }
          setLiveBoth(null);
        } else if (event === "error") {
          finished = true;
          setError(String(data.message ?? "erro no turno"));
          setLiveBoth(null);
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
    <div className="flex h-dvh bg-white text-neutral-900">
      <aside className="flex w-64 shrink-0 flex-col border-r border-neutral-200">
        <div className="flex items-center justify-between border-b border-neutral-200 p-3">
          <h1 className="text-lg font-semibold">Darwin</h1>
          <Button size="sm" onPress={() => void newThread()}>
            Nova
          </Button>
        </div>
        <nav className="flex-1 overflow-y-auto p-2">
          {threads.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => void selectThread(t.id)}
              className={`mb-1 block w-full truncate rounded-lg px-3 py-2 text-left text-sm ${
                t.id === activeId ? "bg-neutral-200 font-medium" : "hover:bg-neutral-100"
              }`}
              title={t.id}
            >
              {t.id.slice(0, 8)} · {t.created_at.slice(5, 16).replace("T", " ")}
            </button>
          ))}
        </nav>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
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
            <p className="m-auto text-neutral-500">Conectando ao Darwin…</p>
          )}
          {messages.map((m, i) => (
            <MessageBubble key={i} message={m} />
          ))}
          {live && <LiveBubble live={live} />}
          {live?.tool && (
            <p className="flex items-center gap-2 text-sm text-neutral-500">
              <Spinner size="sm" /> usando ferramenta: {live.tool}
            </p>
          )}
          {busy && !live && (
            <p className="flex items-center gap-2 text-sm text-neutral-500">
              <Spinner size="sm" /> pensando…
            </p>
          )}
        </div>

        <div className="flex items-end gap-2 border-t border-neutral-200 p-3">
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
      </main>

      <ApprovalModal approval={approval} busy={busy} onDecide={(a) => void decideApproval(a)} />
    </div>
  );
}

function MessageBubble({ message }: { message: ApiMessage }) {
  if (message.role === "human") {
    return (
      <div className="max-w-[80%] self-end rounded-2xl bg-neutral-900 px-4 py-2 text-sm whitespace-pre-wrap text-white">
        {message.content}
      </div>
    );
  }
  return (
    <div className="max-w-[80%] self-start rounded-2xl bg-neutral-100 px-4 py-2 text-sm whitespace-pre-wrap">
      {message.content}
    </div>
  );
}

function LiveBubble({ live }: { live: LiveState }) {
  return (
    <div className="max-w-[80%] self-start rounded-2xl bg-neutral-100 px-4 py-2 text-sm whitespace-pre-wrap">
      {live.reasoning && (
        <details className="mb-2 text-neutral-500">
          <summary className="cursor-pointer text-xs">raciocínio</summary>
          <p className="mt-1 text-xs whitespace-pre-wrap">{live.reasoning}</p>
        </details>
      )}
      {live.content || <span className="text-neutral-400">…</span>}
    </div>
  );
}