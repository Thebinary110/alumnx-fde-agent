export type Rating = "happy" | "neutral" | "not_happy";

export interface User {
  id: string;
  name: string;
  email: string;
  role: "user" | "admin";
  has_resume: boolean;
}

export interface UsageTotal {
  calls: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  thinking_tokens: number;
  latency_ms: number;
  cost_usd: number;
  all_priced: boolean;
}

export interface StageUsage extends Omit<UsageTotal, "all_priced"> {
  stage: string;
  models: string[];
}

export interface Usage {
  total: UsageTotal;
  by_stage: StageUsage[];
}

export interface Source {
  ref: string;
  title: string;
  path: string;
}

export interface Job {
  title: string;
  company: string;
  location: string;
  link: string;
  fit: number | null;
  reason: string;
  matched_skills: string[];
  gaps: string[];
  experience: string;
  job_type: string;
  found_by: string[];
}

export interface TraceStep {
  tool: string;
  queries?: string[];
  sections?: string[];
  query?: string | null;
  use_resume?: boolean;
  searches?: { tool: string; query: string; found: number; error: string | null }[];
  candidates?: number;
  ranked_by?: string;
  shown?: number;
  on_file?: boolean;
  note?: string;
}

export interface Message {
  id: string;
  seq: number;
  role: "user" | "assistant";
  kind: "text" | "resume" | "jobs";
  content: string;
  status: "answered" | "not_in_kb" | "jobs" | "chat" | "error" | null;
  category: string | null;
  created_at: string;
  filename: string | null;
  sources: Source[];
  jobs: Job[];
  job_search: { candidates: number; ranked_by: string; note: string } | null;
  trace: TraceStep[];
  usage: UsageTotal | null;
  feedback: Rating | null;
  pending?: boolean;
  fresh?: boolean; // arrived in this session; animates in once
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  last_message: string;
  last_role: "user" | "assistant" | null;
}

export interface ConversationDetail extends ConversationSummary {
  messages: Message[];
  usage: Usage;
}

export interface TurnResponse {
  user_message: Message;
  reply: Message;
  title: string;
}

export interface SentimentRow {
  human: Rating | null;
  ai: Rating | null;
  ai_reason: string | null;
  source: "human" | "ai" | null;
  value: Rating | null;
}

export interface Overview {
  range_days: number;
  totals: {
    users: number;
    conversations: number;
    user_messages: number;
    replies: number;
    input_tokens: number;
    output_tokens: number;
    cost_usd: number;
    cost_per_conversation: number;
    kb_answer_rate: number | null;
    resume_matches: number;
    errors: number;
  };
  budget: {
    spent_today_usd: number;
    daily_cap_usd: number;
    provider: { budget_usd: number; spent_usd: number; remaining_usd: number; requests: number } | null;
  };
  categories: { category: string; count: number }[];
  uncategorised: number;
  reply_status: { status: string; count: number }[];
  sentiment_by_source: Record<"human" | "ai", Record<Rating, number>>;
  feedback_distribution: Partial<Record<Rating, number>>;
  feedback_count: number;
  agreement: { conversations: number; agree: number };
  usage: Usage;
  daily: { date: string; input_tokens: number; output_tokens: number; cost_usd: number; calls: number }[];
  unanswered: { question: string; conversation_id: string; asked_at: string; category: string | null }[];
  models: { chat: string; light: string; embedding: string; kb_mode: string; stand_in: boolean; jobs_portal: boolean };
}

export interface AdminConversation {
  id: string;
  title: string;
  user: string;
  email: string;
  updated_at: string;
  user_messages: number;
  unanswered: number;
  top_category: string | null;
  sentiment: SentimentRow;
  tokens: number;
  cost_usd: number;
}

export interface AdminConversationDetail {
  id: string;
  title: string;
  summary: string;
  sentiment: SentimentRow;
  usage: Usage;
  messages: (Message & { usage_detail: Usage })[];
}

export interface KbStatus {
  content_hash: string;
  sections: number;
  embedding_model: string | null;
  source: string | null;
  synced_at: string | null;
}
