// Talks to the existing /api/chat endpoint (same one static/chat.js uses).
// The HUD never talks to Ollama/tools directly — this is the seam: if the
// backend agent grows into a richer AgentService (tools, automations,
// smart-home, etc. per the roadmap), only the server side changes, and the
// HUD keeps calling the same endpoint.
export class AgentClient {
  async sendMessage(text, { onStatus, onChunk, onDone } = {}) {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let fullText = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const events = buffer.split("\n\n");
      buffer = events.pop();

      for (const event of events) {
        if (event.startsWith("event: done")) continue;

        if (event.startsWith("event: status")) {
          const line = event.split("\n").find((l) => l.startsWith("data: "));
          if (line) onStatus?.(line.slice("data: ".length));
          continue;
        }

        const line = event.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const chunk = line.slice("data: ".length).replaceAll("\\n", "\n");
        fullText += chunk;
        onChunk?.(chunk, fullText);
      }
    }

    onDone?.(fullText);
    return fullText;
  }
}
