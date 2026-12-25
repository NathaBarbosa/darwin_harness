// Parser de SSE sobre fetch/ReadableStream (EventSource é GET-only e o chat é POST).

export interface SseEvent {
  event: string;
  data: Record<string, unknown>;
}

/** Consome uma resposta `text/event-stream` e emite eventos `{event, data}`. */
export async function* parseSse(response: Response): AsyncGenerator<SseEvent> {
  if (!response.body) throw new Error("resposta sem corpo (stream)");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep = buffer.indexOf("\n\n");
    while (sep !== -1) {
      const raw = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      sep = buffer.indexOf("\n\n");
      let event = "message";
      let data = "";
      for (const line of raw.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7).trim();
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (!data) continue;
      try {
        yield { event, data: JSON.parse(data) as Record<string, unknown> };
      } catch {
        // evento malformado: ignora (stream continua)
      }
    }
  }
}