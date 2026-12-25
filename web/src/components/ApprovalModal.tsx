import { Button, Modal } from "@heroui/react";

import type { ApprovalPayload } from "../types";

interface Props {
  approval: ApprovalPayload | null;
  busy: boolean;
  onDecide: (approved: boolean) => void;
}

function previewLines(preview: ApprovalPayload["preview"]): string[] {
  if (typeof preview === "string") return preview.split("\n").slice(0, 12);
  if (preview && typeof preview === "object") {
    const obj = preview as { old?: string; new?: string; occurrences?: number };
    const lines: string[] = [];
    if (typeof obj.occurrences === "number") lines.push(`Ocorrências: ${obj.occurrences}`);
    if (typeof obj.old === "string") lines.push(`— old: ${obj.old.slice(0, 300)}`);
    if (typeof obj.new === "string") lines.push(`+ new: ${obj.new.slice(0, 300)}`);
    return lines;
  }
  return [];
}

/**
 * Modal de aprovação HITL (terminal/comando ou escrita/edição de arquivo).
 * Controlado pelo payload do evento `approval`; fechar sem decidir não
 * cancela a pendência (o histórico da thread a restaura ao recarregar).
 */
export function ApprovalModal({ approval, busy, onDecide }: Props) {
  const isFile = approval?.type === "file_approval";
  const isEdit = approval?.operation === "edit";
  const title =
    approval == null
      ? ""
      : isFile
        ? `Aprovação de ${isEdit ? "edição" : "escrita"} de arquivo`
        : "Aprovação de comando de terminal";
  const target = approval?.command ?? approval?.path ?? "";
  const lines = approval ? previewLines(approval.preview) : [];

  return (
    <Modal isOpen={approval !== null} onOpenChange={() => undefined}>
      <Modal.Backdrop>
        <Modal.Container>
          <Modal.Dialog className="sm:max-w-[520px]">
            <Modal.Header>
              <Modal.Heading>{title}</Modal.Heading>
            </Modal.Header>
            <Modal.Body>
              <p className="mb-2 font-mono text-xs font-medium break-all text-[var(--oc-text-base)]">
                {target}
              </p>
              {lines.length > 0 && (
                <pre className="max-h-64 overflow-y-auto overscroll-contain rounded-[var(--oc-radius-row)] bg-[var(--oc-bg-deep)] p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-[#dbdbdb]">
                  {lines.join("\n")}
                </pre>
              )}
            </Modal.Body>
            <Modal.Footer>
              <Button variant="danger" isDisabled={busy} onPress={() => onDecide(false)}>
                Recusar
              </Button>
              <Button variant="primary" isDisabled={busy} onPress={() => onDecide(true)}>
                Aprovar
              </Button>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}