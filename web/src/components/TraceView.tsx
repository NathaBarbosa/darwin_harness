import { Accordion } from "@heroui/react";

import type { TraceStep } from "../types";

function timeOf(ts?: string): string {
  if (!ts) return "";
  const date = new Date(ts);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString();
}

function TypeTag({ label, tone }: { label: string; tone: "node" | "tool" | "approval" }) {
  const styles: Record<string, string> = {
    node: "bg-neutral-100 text-neutral-600",
    tool: "bg-amber-100 text-amber-800",
    approval: "bg-blue-100 text-blue-800",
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
          <Accordion.Trigger className="text-xs text-neutral-500">{title}</Accordion.Trigger>
        </Accordion.Heading>
        <Accordion.Panel>
          <Accordion.Body>
            <pre className="text-xs whitespace-pre-wrap">{content}</pre>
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
      <div className="rounded-xl border border-neutral-200 p-3">
        <div className="flex items-center gap-2 text-sm">
          <TypeTag label={starting ? "tool iniciou" : "tool concluiu"} tone="tool" />
          <span className="font-medium">{step.name}</span>
          <span className="ml-auto text-xs text-neutral-400">{time}</span>
        </div>
        {preview ? <Preview title={starting ? "ver entrada" : "ver saída"} content={preview} /> : null}
      </div>
    );
  }

  if (step.type === "approval") {
    const payload = step.payload;
    const target = payload?.command ?? payload?.path ?? "";
    return (
      <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-3">
        <div className="flex items-center gap-2 text-sm">
          <TypeTag label="aprovação" tone="approval" />
          <span className="font-medium break-all">{target}</span>
          <span className="ml-auto text-xs text-neutral-400">{time}</span>
        </div>
      </div>
    );
  }

  // passo de nó
  return (
    <div className="flex items-center gap-2 px-1 text-xs text-neutral-500">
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
      <p className="p-4 text-sm text-neutral-500">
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