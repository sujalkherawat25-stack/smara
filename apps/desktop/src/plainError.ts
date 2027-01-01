/** Every error as one plain sentence and one button that fixes it. The exact message stays behind "Details". Pure helpers. */
export type FixKind = "again" | "settings" | "signin" | "newchat" | "reconnect" | "none";
export type PlainError = { text: string; fix: FixKind; fixLabel: string; details: string };

const RULES: { match: RegExp; text: string; fix: FixKind }[] = [
  { match: /max_output_tokens|response-token limit/i, text: "Smara ran out of room to finish that answer.", fix: "again" },
  { match: /context.{0,12}(length|window)|maximum context|too many tokens|prompt is too long|exceeds? the (model|context)|filled the model/i, text: "This chat has become too long for Smara to keep going.", fix: "newchat" },
  { match: /signed out of your Smara account/i, text: "This PC is signed out of your Smara account, so Smara can't answer. Sign in again: it takes one tap in your chat.", fix: "signin" },
  { match: /\b(401|403)\b|unauthori[sz]ed|invalid.{0,12}(api )?key|incorrect api key|authentication|permission denied by (the )?provider|forbidden/i, text: "Smara could not sign in to the AI service. The key may be wrong or have run out.", fix: "settings" },
  { match: /insufficient|quota|credit|billing|balance|payment required|\b402\b/i, text: "The AI service says the balance is used up.", fix: "settings" },
  { match: /\b429\b|rate.?limit|too many requests|overloaded|capacity/i, text: "The AI service is busy right now. Wait a minute, then try again.", fix: "again" },
  { match: /timed? ?out|timeout|took too long/i, text: "That took too long and Smara gave up waiting.", fix: "again" },
  { match: /offline|network|dns|econn|connection (refused|reset|closed|lost)|unreachable|could not connect|failed to fetch|os error 10054/i, text: "Smara could not reach the internet.", fix: "again" },
  { match: /not connected|disconnected|runtime (stopped|exited|is missing)|native runtime|cleanup is unconfirmed|acceptance unknown/i, text: "Smara lost its connection on this PC.", fix: "reconnect" },
  { match: /no (model|profile)|choose a (configured )?model|add a model/i, text: "Smara has no AI service to use yet.", fix: "settings" },
  { match: /project folder|add this project|choose a (registered )?project|unavailable project/i, text: "Smara needs a folder to work in.", fix: "settings" },
];
const LABEL: Record<FixKind, string> = { again: "Try again", settings: "Open settings", signin: "Sign in", newchat: "Start a new chat", reconnect: "Reconnect", none: "" };

/** The raw text with the clutter taken off (stack lines, JSON), kept for the Details view. */
const tidy = (raw: string) => raw.replace(/\s+/g, " ").trim().slice(0, 600);

export function plainError(raw: unknown): PlainError {
  const details = tidy(String(raw ?? ""));
  const hit = RULES.find(rule => rule.match.test(details));
  if (hit) return { text: hit.text, fix: hit.fix, fixLabel: LABEL[hit.fix], details };
  // An unknown error. A short message the app wrote itself is already plain: keep it, and Dismiss is its way out. Anything raw
  // (stack lines, JSON, error codes) becomes one calm sentence with the one safe thing to do.
  const plain = details.length > 0 && details.length <= 220 && !/[{}<>]|\[\w|0x[0-9a-f]+|\bat \w+::|exception|traceback|stack|\bpanicked\b|\bos error\b|\berrno\b/i.test(details);
  return plain ? { text: details, fix: "none", fixLabel: "", details: "" } : { text: "Something went wrong on this PC.", fix: "again", fixLabel: LABEL.again, details };
}
