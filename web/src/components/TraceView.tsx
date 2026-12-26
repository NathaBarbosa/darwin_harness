import { Accordion } from "@heroui/react";

import type { TraceStep } from "../types";

function timeOf(ts?: string): string {
  if (!ts) return "";
  const date = new Date(ts);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString();
}

/** Tag mono por tipo de passo — cores de estado do tema OpenCode (dark). */
function TypeTag({
  label,
  tone,
}: {
  label: string;
  tone: "node" | "tool" | "approval" | "info";
}) {
  const styles: Record<string, string> = {
    node: "bg-[var(--oc-layer-03)] text-[var(--oc-text-muted)]",
    tool: "bg-[#4b4025] text-[#f2cf76]", // warning dark (yellow-1200/500)
    approval: "bg-[#021945] text-[#7698fd]", // info dark (blue-1200/500)
    info: "bg-[var(--oc-info-bg)] text-[var(--oc-info)]", // info dark (tema)
  };
  return (
    <span
      className={`rounded-[var(--oc-radius-row)] px-1.5 py-0.5 font-mono text-[10px] font-medium ${styles[tone]}`}
    >
      {label}
    </span>
  );
}

function Preview({ title, content }: { title: string; content: string }) {
  return (
    <Accordion className="mt-2">
      <Accordion.Item>
        <Accordion.Heading>
          <Accordion.Trigger className="font-mono text-[11px] text-[var(--oc-text-faint)]">
            {title}
          </Accordion.Trigger>
        </Accordion.Heading>
        <Accordion.Panel>
          <Accordion.Body>
            <pre className="max-h-64 overflow-y-auto overscroll-contain rounded-[var(--oc-radius-row)] bg-[var(--oc-bg-deep)] p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-[#dbdbdb]">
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
      <div className="rounded-[var(--oc-radius-panel)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)] p-3">
        <div className="flex items-center gap-2 text-sm text-[var(--oc-text-base)]">
          <TypeTag label={starting ? "tool iniciou" : "tool concluiu"} tone="tool" />
          <span className="truncate font-mono text-xs font-medium">{step.name}</span>
          <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
            {time}
          </span>
        </div>
        {preview ? <Preview title={starting ? "ver entrada" : "ver saída"} content={preview} /> : null}
      </div>
    );
  }

  if (step.type === "subtask") {
    const statusLabel: Record<string, string> = {
      planned: "planejou",
      start: "iniciou",
      complete: "concluiu",
      error: "erro",
    };
    const status = step.status ?? "";
    return (
      <div className="rounded-[var(--oc-radius-panel)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)] p-3">
        <div className="flex items-center gap-2 text-sm text-[var(--oc-text-base)]">
          <TypeTag label={`subtask ${statusLabel[status] ?? status}`} tone="info" />
          <span className="truncate font-mono text-xs font-medium">
            [{step.id}] {step.role}
          </span>
          <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
            {time}
          </span>
        </div>
        {step.objective ? (
          <p className="mt-1.5 text-xs leading-relaxed text-[var(--oc-text-muted)]">
            {step.objective}
          </p>
        ) : null}
        {step.depends_on && step.depends_on.length > 0 ? (
          <p className="mt-1 font-mono text-[10px] text-[var(--oc-text-faint)]">
            depende de: {step.depends_on.join(", ")}
          </p>
        ) : null}
        {step.preview ? <Preview title="ver preview" content={step.preview} /> : null}
      </div>
    );
  }

  if (step.type === "validation") {
    const ids = [
      step.role,
      step.requirement_id ? `[${step.requirement_id}]` : "",
      step.check_id ? `[${step.check_id}]` : "",
    ]
      .filter(Boolean)
      .join(" ");
    const result = [step.status, step.verdict, step.outcome].filter(Boolean).join(" · ");
    return (
      <div className="rounded-[var(--oc-radius-panel)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)] p-3">
        <div className="flex items-center gap-2 text-sm text-[var(--oc-text-base)]">
          <TypeTag label={`validation ${step.stage ?? ""}`.trim()} tone="info" />
          <span className="truncate font-mono text-xs font-medium">
            {ids || step.stage || "validation"}
          </span>
          <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
            {time}
          </span>
        </div>
        {result ? (
          <p className="mt-1.5 font-mono text-[11px] text-[var(--oc-text-muted)]">{result}</p>
        ) : null}
        {step.detail ? <Preview title="ver detalhe" content={step.detail} /> : null}
      </div>
    );
  }

  if (step.type === "approval") {
    const payload = step.payload;
    const target =
      payload?.command ??
      payload?.path ??
      (payload?.type === "validation_approval"
        ? `validação — commit ${payload.commit ?? ""} (base ${payload.base ?? ""})`
        : "");
    return (
      <div className="rounded-[var(--oc-radius-panel)] border border-[var(--oc-border)] bg-[var(--oc-layer-01)] p-3">
        <div className="flex items-center gap-2 text-sm text-[var(--oc-text-base)]">
          <TypeTag label="aprovação" tone="approval" />
          <span className="truncate font-mono text-xs font-medium break-all">{target}</span>
          <span className="ml-auto shrink-0 font-mono text-[10px] text-[var(--oc-text-faint)]">
            {time}
          </span>
        </div>
      </div>
    );
  }

  // passo de nó
  return (
    <div className="flex items-center gap-2 px-1 text-xs text-[var(--oc-text-muted)]">
      <TypeTag label={step.node ?? "?"} tone="node" />
      <span>{step.status === "start" ? "iniciou" : "concluiu"}</span>
      <span className="ml-auto font-mono text-[10px] text-[var(--oc-text-faint)]">{time}</span>
    </div>
  );
}

/** Linha do tempo de execução da thread (harness: painel de steps). */
export function TraceView({ steps }: { steps: TraceStep[] }) {
  if (steps.length === 0) {
    return (
      <p className="p-4 text-sm text-[var(--oc-text-muted)]">
        Sem passos ainda — envie uma mensagem para ver a execução ao vivo.
      </p>
    );
  }
  return (
    <div className="mx-auto w-full max-w-[var(--oc-container-session)] space-y-2 p-4">
      {steps.map((step, i) => (
        <TraceEntry key={`${step.seq ?? "live"}-${i}`} step={step} />
      ))}
    </div>
  );
}