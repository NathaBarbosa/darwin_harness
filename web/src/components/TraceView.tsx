import { Accordion } from "@heroui/react";

import type { TraceStep } from "../types";

function timeOf(ts?: string): string {
  if (!ts) return "";
  const date = new Date(ts);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString();
}

function TypeTag({ label, tone }: { label: string; tone: "node" | "tool" | "approval" }) {
  const styles: Record<string, string> = {
    node: "bg-[var(--darwin-surface-2)] text-[var(--darwin-muted)]",
    tool: "bg-[#3a2f16] text-[#e8c468]",
    approval: "bg-[#2f2a4d] text-[#c3b6ff]",
  };
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${styles[tone]}`}>{label}</span>
  );
}

function Preview({ title, content }: { title: string; content: string }) {
  return (
    <Accordion className="mt-2">
      <Accordion.Item>
        <Accordion.Heading>
          <Accordion.Trigger className="text-xs text-[var(--darwin-muted)]">{title}</Accordion.Trigger>
        </Accordion.Heading>
        <Accordion.Panel>
          <Accordion.Body>
            <pre className="rounded-lg bg-black/25 p-2 text-xs whitespace-pre-wrap text-[#c9c9c9]">
              {content}
            </pre>
          </Accordion.Body>
        </Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  );
}

function TraceEntry({ step }: { step: TraceStep }) {
  const time = timeOf(step.ts);

  if (step.type === "tool") {
    const starting = step.status === "start";
    const preview = starting ? step.input_preview : step.output_preview;
    return (
      <div className="rounded-xl border border-[var(--darwin-border)] bg-[var(--darwin-surface)] p-3">
        <div className="flex items-center gap-2 text-sm text-[var(--darwin-text)]">
          <TypeTag label={starting ? "tool iniciou" : "tool concluiu"} tone="tool" />
          <span className="font-medium">{step.name}</span>
          <span className="ml-auto text-xs text-[var(--darwin-muted)]">{time}</span>
        </div>
        {preview ? <Preview title={starting ? "ver entrada" : "ver saída"} content={preview} /> : null}
      </div>
    );
  }

  if (step.type === "approval") {
    const payload = step.payload;
    const target = payload?.command ?? payload?.path ?? "";
    return (
      <div className="rounded-xl border border-[#3d3560] bg-[#26223a] p-3">
        <div className="flex items-center gap-2 text-sm text-[var(--darwin-text)]">
          <TypeTag label="aprovação" tone="approval" />
          <span className="font-medium break-all">{target}</span>
          <span className="ml-auto text-xs text-[var(--darwin-muted)]">{time}</span>
        </div>
      </div>
    );
  }

  // passo de nó
  return (
    <div className="flex items-center gap-2 px-1 text-xs text-[var(--darwin-muted)]">
      <TypeTag label={step.node ?? "?"} tone="node" />
      <span>{step.status === "start" ? "iniciou" : "concluiu"}</span>
      <span className="ml-auto">{time}</span>
    </div>
  );
}

/** Linha do tempo de execução da thread (passos de nós, tools e aprovações). */
export function TraceView({ steps }: { steps: TraceStep[] }) {
  if (steps.length === 0) {
    return (
      <p className="p-4 text-sm text-[var(--darwin-muted)]">
        Sem passos ainda — envie uma mensagem para ver a execução ao vivo.
      </p>
    );
  }
  return (
    <div className="space-y-2 p-4">
      {steps.map((step, i) => (
        <TraceEntry key={`${step.seq ?? "live"}-${i}`} step={step} />
      ))}
    </div>
  );
}