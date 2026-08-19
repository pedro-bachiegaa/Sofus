function normalize(text) {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "");
}

// Substring checks, so "abr" alone covers abre/abrir/abra/aberto.
const OPEN_VERBS = ["abr", "mostr", "toca"];

// Table-anchored object ids (main.js) double as the target here, so a
// matched voice command can highlight the same block it's "opening".
const APPS = [
  { id: "spotify", keywords: ["spotify"], url: "https://open.spotify.com", label: "Spotify" },
  { id: "noticias", keywords: ["noticia", "g1"], url: "https://g1.globo.com", label: "G1" },
];

// Deterministic "abrir X" intent matching for known fixed apps — same
// philosophy as the backend's _should_auto_search (llm_client.py): the
// small local model unreliably decides on its own when to call a tool, so
// known simple commands are matched with plain keyword checks instead of
// routing through the LLM and hoping it recognizes the intent.
export function matchOpenIntent(transcript) {
  const text = normalize(transcript);
  const hasOpenVerb = OPEN_VERBS.some((verb) => text.includes(verb));
  if (!hasOpenVerb) return null;

  const app = APPS.find((a) => a.keywords.some((keyword) => text.includes(keyword)));
  return app ? { ...app, type: "open" } : null;
}
