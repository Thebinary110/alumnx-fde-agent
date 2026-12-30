import type { ReactNode } from "react";

export const STAGE_LABELS: Record<string, string> = {
  "agent:plan": "Deciding what to do",
  "agent:answer": "Writing the reply",
  "kb:embed": "Knowledge Base search",
  "kb:index": "Indexing the Knowledge Base",
  "resume:profile": "Reading the resume",
  "jobs:rerank": "Ranking jobs",
  "memory:summary": "Summarising the chat",
  analyst: "Analytics, after the reply",
};

export const STATUS_LABELS: Record<string, string> = {
  answered: "Answered from the KB",
  not_in_kb: "Not in the KB",
  jobs: "Job matches",
  chat: "Small talk, no facts needed",
  error: "Error",
};

/** Names of the steps of a turn, as a trace records them, in plain words. */
const STEP_LABELS: Record<string, string> = {
  "chat turn": "The whole turn",
  "resume upload": "The whole upload",
  "index the Knowledge Base": "Indexing the Knowledge Base",
  "load the conversation": "Loading the conversation",
  "agent loop": "The agent's work",
  search_knowledge_base: "Tool: search the Knowledge Base",
  read_resume: "Tool: read the resume profile",
  find_jobs: "Tool: find jobs",
  "Knowledge Base search": "Ranking Knowledge Base sections",
  "portal: connect and list tools": "Jobs portal: connecting",
  "portal: search_jobs_by_keyword": "Jobs portal: keyword search",
  "portal: search_jobs_by_resume": "Jobs portal: search by profile",
  "merge the searches": "Merging the searches",
  "score by rules": "Scoring jobs by rules",
  "answer guard": "Answer guard",
  "store the reply": "Saving the reply",
  "analyst, after the reply": "Work after the reply",
  "read the file": "Reading the file",
  "remove contact details": "Removing contact details",
  "store the profile": "Saving the profile",
  "split into sections": "Splitting into sections",
  "model call": "Model call",
  embedding: "Embedding",
};

export const stepLabel = (name: string): string => STEP_LABELS[name] ?? STAGE_LABELS[name] ?? name;

/** A length of time, from under a millisecond to minutes. */
export function ms(value: number): string {
  if (value < 1) return value > 0 ? "<1 ms" : "0 ms";
  if (value < 1000) return `${Math.round(value)} ms`;
  if (value < 10_000) return `${(value / 1000).toFixed(2)} s`;
  if (value < 60_000) return `${(value / 1000).toFixed(1)} s`;
  return `${Math.floor(value / 60_000)} min ${Math.round((value % 60_000) / 1000)} s`;
}

export const CATEGORY_LABELS: Record<string, string> = {
  programs_and_fees: "Programs and fees",
  schedule_and_curriculum: "Schedule and curriculum",
  company_and_founder: "Company and founder",
  placement_and_outcomes: "Placement and outcomes",
  career_advice: "Career advice",
  resume_and_jobs: "Resume and jobs",
  talent_hunt: "FDE Talent Hunt",
  projects_and_stories: "Projects and stories",
  greeting_or_smalltalk: "Greeting or small talk",
  out_of_scope: "Out of scope",
  other: "Other",
};

export const RATING_LABELS = { happy: "Happy", neutral: "Neutral", not_happy: "Not happy" } as const;

export function tokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 10_000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString("en-IN");
}

export function usd(value: number): string {
  if (value === 0) return "$0";
  if (value < 0.01) return `$${value.toFixed(5)}`;
  if (value < 1) return `$${value.toFixed(4)}`;
  return `$${value.toFixed(2)}`;
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function dayLabel(iso: string): string {
  const date = new Date(iso);
  const today = new Date();
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diff = Math.round((start(today) - start(date)) / 86_400_000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  return date.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}

export function listTime(iso: string): string {
  const label = dayLabel(iso);
  return label === "Today" ? clock(iso) : label === "Yesterday" ? label : new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
}

const LINK = /(https?:\/\/[^\s)]+|\b(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|in|ai|org|io)(?:\/[^\s)]*)?)/gi;
const EMAIL = /^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$/;

function inline(text: string, key: string): ReactNode[] {
  // *bold* and _italic_ as in WhatsApp, plus links. Built as elements, never as HTML strings.
  const out: ReactNode[] = [];
  // Markers must sit on word boundaries, so snake_case names and 2*3 are left alone.
  const pattern = /((?<![\w*])\*[^*\n]+\*(?![\w*])|(?<![\w_])_[^_\n]+_(?![\w_]))/g;
  let last = 0;
  let i = 0;
  const pushPlain = (chunk: string) => {
    let cursor = 0;
    for (const match of chunk.matchAll(LINK)) {
      const url = match[0].replace(/[.,;:]+$/, "");
      const start = match.index ?? 0;
      if (start > 0 && chunk[start - 1] === "@") continue; // part of an email address
      out.push(chunk.slice(cursor, start));
      out.push(
        <a key={`${key}-l${i++}`} href={url.startsWith("http") ? url : `https://${url}`} target="_blank" rel="noopener noreferrer">
          {url}
        </a>,
      );
      cursor = start + url.length;
    }
    out.push(chunk.slice(cursor));
  };
  for (const match of text.matchAll(pattern)) {
    const start = match.index ?? 0;
    pushPlain(text.slice(last, start));
    const body = match[0].slice(1, -1);
    out.push(match[0][0] === "*" ? <strong key={`${key}-b${i++}`}>{body}</strong> : <em key={`${key}-i${i++}`}>{body}</em>);
    last = start + match[0].length;
  }
  pushPlain(text.slice(last));
  return out;
}

/** Models sometimes write Markdown (**bold**, # headings) instead of WhatsApp marks; fold both into one form. */
export function normalise(text: string): string {
  return text.replace(/\*\*([^*\n]+)\*\*/g, "*$1*").replace(/^#{1,6}\s+(.+)$/gm, "*$1*");
}

/** Plain one-line preview for chat lists: no formatting marks. */
export function preview(text: string): string {
  return normalise(text).replace(/(?<![\w*])\*([^*\n]+)\*(?![\w*])/g, "$1").replace(/\s+/g, " ").trim();
}

export function RichText({ text }: { text: string }) {
  const lines = normalise(text).split("\n");
  return (
    <>
      {lines.map((line, n) => {
        const bullet = /^\s*(?:[•\-*]\s+)(.*)$/.exec(line);
        if (bullet) {
          return (
            <span className="bullet" key={n}>
              <span aria-hidden="true">•</span>
              <span>{inline(bullet[1], `${n}`)}</span>
            </span>
          );
        }
        return (
          <span key={n}>
            {EMAIL.test(line.trim()) ? line : inline(line, `${n}`)}
            {n < lines.length - 1 ? "\n" : ""}
          </span>
        );
      })}
    </>
  );
}
