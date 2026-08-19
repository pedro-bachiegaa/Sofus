// Strips markdown-ish formatting the model tends to produce (headers,
// bullets, bold/italic, code fences, table pipes, links) so text-to-speech
// doesn't read literal asterisks/pipes/hashes/underscores out loud.
export function sanitizeForSpeech(text) {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^#{1,6}\s*/gm, "")
    .replace(/^\s*[-*_]{3,}\s*$/gm, "")
    .replace(/^\s*[-*•]\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/_([^_]+)_/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/\|/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

// Pulls whole sentences out of a growing text buffer so the caller can
// speak each one as soon as it's complete, instead of waiting for the
// entire streamed reply. Returns the sentences found plus whatever
// incomplete text is left over (to be re-checked once more text arrives).
export function splitCompleteSentences(buffer) {
  const sentenceEnd = /[.!?]+(?:\s+|$)/g;
  let lastIndex = 0;
  let match;
  const sentences = [];

  while ((match = sentenceEnd.exec(buffer)) !== null) {
    sentences.push(buffer.slice(lastIndex, match.index + match[0].length));
    lastIndex = sentenceEnd.lastIndex;
  }

  return { sentences, rest: buffer.slice(lastIndex) };
}
