// Deterministic, zero-latency replies for the dashboard's most common
// simple exchanges — greetings, the time, and "remember X" — matched and
// answered entirely client-side (or via one direct, LLM-free endpoint for
// remembering), without ever waiting on Ollama. Anything that doesn't match
// one of these still falls through to the normal /api/chat flow; this is
// only for the handful of cases common enough that the LLM's "thinking"
// time is pure wasted latency.
function normalize(text) {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^\w\s]/g, "")
    .trim();
}

const GREETINGS = {
  "oi": "Oi! Como posso ajudar?",
  "ola": "Olá! Como posso ajudar?",
  "e ai": "E aí! Como posso ajudar?",
  "bom dia": "Bom dia! Como posso ajudar?",
  "boa tarde": "Boa tarde! Como posso ajudar?",
  "boa noite": "Boa noite! Como posso ajudar?",
  "tudo bem": "Tudo bem! E você?",
  "tudo bom": "Tudo bom! E você?",
  "como vai": "Vou bem! Como posso ajudar?",
  "obrigado": "De nada!",
  "obrigada": "De nada!",
  "valeu": "De nada!",
};

export function matchGreeting(text) {
  return GREETINGS[normalize(text)] ?? null;
}

const TIME_QUERY_PATTERN = /\bque\s+horas?\s+(sao|e)\b|\bhoras\s+agora\b/;

export function matchTimeQuery(text) {
  if (!TIME_QUERY_PATTERN.test(normalize(text))) return null;
  const now = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return `Agora são ${now}.`;
}

const REMEMBER_PATTERN = /^\s*(?:lembre|anote|n[aã]o esque[cç]a)(?:\s+que)?\s+(.+)/i;

export function matchRememberCommand(text) {
  const match = REMEMBER_PATTERN.exec(text);
  if (!match) return null;
  const fact = match[1].trim();
  return fact ? { fact } : null;
}
