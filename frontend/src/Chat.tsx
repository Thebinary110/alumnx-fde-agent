import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { api, ApiError, type Step } from "./api";
import { clock, dayLabel, listTime, ms, preview, RATING_LABELS, RichText, STAGE_LABELS, tokens, usd } from "./format";
import { useDialog } from "./hooks";
import * as Icon from "./icons";
import { KindLegend, Waterfall } from "./Traces";
import type { ConversationDetail, ConversationSummary, Job, Message, Rating, Usage, User } from "./types";

const SUGGESTIONS = [
  "What programs does Alumnx AI Labs offer?",
  "What is the fee for the AI FDE Accelerator?",
  "Who is the founder?",
  "What is a Forward Deployed Engineer?",
];
const ACCEPT = ".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document";

interface Props {
  user: User;
  onUser: (user: User) => void;
  onSignOut: () => void;
  onDashboard: () => void;
  activeId: string | null;
  onOpen: (id: string | null, replace?: boolean) => void;
}

function tempMessage(role: "user" | "assistant", content: string, extra: Partial<Message> = {}): Message {
  return {
    id: `tmp-${Math.random().toString(36).slice(2)}`, seq: 0, role, kind: "text", content, status: null, category: null,
    created_at: new Date().toISOString(), filename: null, sources: [], jobs: [], job_search: null, trace: [], trace_id: null, usage: null,
    feedback: null, pending: true, fresh: true, ...extra,
  };
}

export function ChatApp({ user, onUser, onSignOut, onDashboard, activeId, onOpen }: Props) {
  const [chats, setChats] = useState<ConversationSummary[]>([]);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [progress, setProgress] = useState<string | null>(null); // null = idle, "" = working with no step yet
  const typing = progress !== null;
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);

  const refreshChats = useCallback(() => api.conversations().then(setChats).catch(() => undefined), []);

  useEffect(() => {
    api.conversations().then((list) => {
      setChats(list);
      // On a wide screen, open the latest chat instead of an empty pane (unless the link named one).
      if (!activeId && list.length && window.matchMedia("(min-width: 860px)").matches) onOpen(list[0].id, true);
    }).finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setNotice("");
    if (!activeId) return setDetail(null);
    let cancelled = false;
    if (detail?.id === activeId) return; // just created here; nothing to fetch
    api.conversation(activeId).then((d) => !cancelled && setDetail(d)).catch(() => !cancelled && onOpen(null, true));
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId]);

  const newChat = async () => {
    const empty = chats.find((c) => c.message_count === 0);
    if (empty) return onOpen(empty.id);
    const created = await api.createConversation();
    setChats((list) => [created, ...list]);
    onOpen(created.id);
  };

  const removeChat = async (id: string) => {
    if (!window.confirm("Delete this chat? This cannot be undone.")) return;
    await api.deleteConversation(id);
    setChats((list) => list.filter((c) => c.id !== id));
    if (activeId === id) onOpen(null, true);
  };

  const runTurn = async (optimistic: Message, call: (id: string, onStep: (step: Step) => void) => ReturnType<typeof api.send>) => {
    if (typing) return;
    let id = activeId;
    setNotice("");
    try {
      if (!id) {
        const created = await api.createConversation();
        id = created.id;
        setChats((list) => [created, ...list]);
        setDetail({ ...created, messages: [], usage: { total: emptyTotal, by_stage: [] } });
        onOpen(id, true);
      }
      setDetail((d) => (d ? { ...d, messages: [...d.messages, optimistic] } : d));
      setProgress("");
      const out = await call(id, (step) => setProgress(step.text));
      const usage = await api.conversationUsage(id).catch(() => null);
      setDetail((d) => d && d.id === id
        ? { ...d, title: out.title, usage: usage ?? d.usage, messages: [...d.messages.filter((m) => m.id !== optimistic.id), out.user_message, { ...out.reply, fresh: true }] }
        : d);
      if (optimistic.kind === "resume" && out.reply.status !== "error") onUser({ ...user, has_resume: true });
      refreshChats();
    } catch (e) {
      const dropped = e instanceof ApiError && e.status === 0 && id;
      // A dropped connection does not stop the turn on the server, so show what was actually saved.
      const saved = dropped ? await api.conversation(id!).catch(() => null) : null;
      if (saved) setDetail(saved);
      else setDetail((d) => (d ? { ...d, messages: d.messages.filter((m) => m.id !== optimistic.id) } : d));
      setNotice(e instanceof ApiError ? (saved ? `${e.message} Your message was saved; reload in a moment to see the reply.` : e.message) : "Something went wrong. Please try again.");
    } finally {
      setProgress(null);
    }
  };

  const send = (text: string) => runTurn(tempMessage("user", text), (id, onStep) => api.send(id, text, onStep));
  const upload = (file: File) =>
    runTurn(tempMessage("user", `Resume uploaded: ${file.name}`, { kind: "resume", filename: file.name }), (id, onStep) => api.uploadResume(id, file, onStep));

  const rate = async (message: Message, rating: Rating) => {
    setDetail((d) => (d ? { ...d, messages: d.messages.map((m) => (m.id === message.id ? { ...m, feedback: rating } : m)) } : d));
    await api.feedback(message.id, rating).catch(() => setNotice("Your feedback could not be saved. Please try again."));
  };

  return (
    <div className={`shell ${activeId ? "has-active" : ""}`}>
      <aside className="sidebar">
        <header className="side-head">
          <span className="avatar" aria-hidden="true">{user.name.slice(0, 1).toUpperCase()}</span>
          <div className="side-user">
            <strong>{user.name}</strong>
            <span>{user.has_resume ? "Resume on file" : "No resume yet"}</span>
          </div>
          {user.role === "admin" && (
            <button className="icon-btn" onClick={onDashboard} title="Analytics dashboard" aria-label="Analytics dashboard"><Icon.Chart /></button>
          )}
          <button className="icon-btn" onClick={newChat} title="New chat" aria-label="New chat"><Icon.Plus /></button>
          <button className="icon-btn" onClick={onSignOut} title="Sign out" aria-label="Sign out"><Icon.Logout /></button>
        </header>
        <nav className="chat-list" aria-label="Your chats">
          {loading && <p className="empty-list">Loading…</p>}
          {!loading && chats.length === 0 && <p className="empty-list">No chats yet. Start one with the + button.</p>}
          {chats.map((c) => (
            <div key={c.id} className={`chat-row ${c.id === activeId ? "on" : ""}`}>
              <button className="chat-open" onClick={() => onOpen(c.id)} aria-current={c.id === activeId ? "page" : undefined}>
                <span className="avatar bot" aria-hidden="true">A</span>
                <span className="chat-text">
                  <span className="chat-top"><strong>{c.title}</strong><time>{listTime(c.updated_at)}</time></span>
                  <span className="chat-preview">{c.last_role === "user" ? "You: " : ""}{c.last_message ? preview(c.last_message) : "No messages yet"}</span>
                </span>
              </button>
              <button className="icon-btn subtle" onClick={() => removeChat(c.id)} aria-label={`Delete chat ${c.title}`} title="Delete chat"><Icon.Trash /></button>
            </div>
          ))}
        </nav>
      </aside>

      <main className="thread">
        {detail ? (
          <Thread key={detail.id} detail={detail} progress={progress} notice={notice} hasResume={user.has_resume}
            onBack={() => onOpen(null)} onSend={send} onUpload={upload} onRate={rate} onNotice={setNotice} />
        ) : (
          <div className="welcome">
            <span className="brand-mark big" aria-hidden="true">A</span>
            <h2>Alumnx Assistant</h2>
            <p>Ask about programs, fees and schedules, or upload your resume to get matching jobs from the Alumnx Jobs portal.</p>
            <button className="primary" onClick={newChat}>Start a chat</button>
          </div>
        )}
      </main>
    </div>
  );
}

const emptyTotal = { calls: 0, input_tokens: 0, cached_tokens: 0, output_tokens: 0, thinking_tokens: 0, latency_ms: 0, cost_usd: 0, all_priced: true };

interface ThreadProps {
  detail: ConversationDetail;
  progress: string | null;
  notice: string;
  hasResume: boolean;
  onBack: () => void;
  onSend: (text: string) => void;
  onUpload: (file: File) => void;
  onRate: (message: Message, rating: Rating) => void;
  onNotice: (text: string) => void;
}

function Thread({ detail, progress, notice, hasResume, onBack, onSend, onUpload, onRate, onNotice }: ThreadProps) {
  const typing = progress !== null;
  const [draft, setDraft] = useState("");
  const [panel, setPanel] = useState<{ title: string; usage: Usage | null; message?: Message } | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useLayoutEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [detail.messages.length, progress, notice]);

  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 132)}px`;
  }, [draft]);

  const submit = () => {
    const text = draft.trim();
    if (!text || typing) return;
    setDraft("");
    onSend(text);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };
  const onFile = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) return onNotice("That file is larger than 5 MB. Please upload a smaller PDF or Word file.");
    onUpload(file);
  };
  const openMessageUsage = async (message: Message) => {
    setPanel({ title: "How this reply was made", usage: null, message });
    const usage = await api.messageUsage(message.id).catch(() => null);
    setPanel((p) => (p && p.message?.id === message.id ? { ...p, usage: usage ?? { total: emptyTotal, by_stage: [] } } : p));
  };

  const total = detail.usage.total;
  let lastDay = "";
  return (
    <>
      <header className="thread-head">
        <button className="icon-btn back" onClick={onBack} aria-label="Back to chats"><Icon.Back /></button>
        <span className="avatar bot" aria-hidden="true">A</span>
        <div className="thread-title">
          <strong>Alumnx Assistant</strong>
          <span aria-live="polite">{typing ? `${progress || "typing"}…` : "Answers from the Alumnx Knowledge Base"}</span>
        </div>
        <button className="cost-chip" onClick={() => setPanel({ title: "This conversation", usage: detail.usage })}
          title="Tokens and estimated cost of this conversation">
          <span>{tokens(total.input_tokens + total.output_tokens + total.thinking_tokens)} tokens</span>
          <span className="dot" aria-hidden="true">·</span>
          <span>{usd(total.cost_usd)}</span>
        </button>
      </header>

      <div className="messages" role="log" aria-label="Messages">
        {detail.messages.length === 0 && !typing && (
          <div className="starter">
            <p>Hi! I answer from the Alumnx AI Labs Knowledge Base, and I can match your resume to jobs on the Alumnx Jobs portal.</p>
            <div className="chips">
              {SUGGESTIONS.map((s) => <button key={s} onClick={() => onSend(s)}>{s}</button>)}
              <button onClick={() => fileRef.current?.click()}><Icon.Attach width={15} height={15} /> Upload my resume</button>
            </div>
          </div>
        )}
        {detail.messages.map((m) => {
          const day = dayLabel(m.created_at);
          const showDay = day !== lastDay;
          lastDay = day;
          return (
            <div key={m.id} className="msg-wrap">
              {showDay && <div className="day"><span>{day}</span></div>}
              <Bubble message={m} onRate={onRate} onInfo={openMessageUsage} />
            </div>
          );
        })}
        {typing && (
          <div className="row in fresh">
            <div className="bubble in typing" aria-hidden="true"><span className="dots"><i /><i /><i /></span>{progress && <span key={progress} className="step">{progress}</span>}</div>
          </div>
        )}
        {notice && <div className="notice" role="alert">{notice}</div>}
        <div ref={endRef} />
      </div>

      <footer className="composer">
        <input ref={fileRef} type="file" accept={ACCEPT} hidden onChange={onFile} />
        <button className="icon-btn" onClick={() => fileRef.current?.click()} disabled={typing}
          title={hasResume ? "Upload a new resume (PDF or Word)" : "Upload your resume (PDF or Word)"} aria-label="Upload resume"><Icon.Attach /></button>
        <textarea ref={inputRef} rows={1} value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey}
          placeholder="Type a message" aria-label="Message" maxLength={2000} />
        <button className="send" onClick={submit} disabled={!draft.trim() || typing} aria-label="Send"><Icon.Send /></button>
      </footer>

      {panel && <UsagePanel title={panel.title} usage={panel.usage} message={panel.message} onClose={() => setPanel(null)} />}
    </>
  );
}

function Bubble({ message: m, onRate, onInfo }: { message: Message; onRate: (m: Message, r: Rating) => void; onInfo: (m: Message) => void }) {
  const mine = m.role === "user";
  return (
    <div className={`row ${mine ? "out" : "in"} ${m.fresh ? "fresh" : ""}`}>
      <div className={`bubble ${mine ? "out" : "in"} ${m.status === "error" ? "error" : ""}`}>
        {m.kind === "resume" ? (
          <div className="file"><span className="file-icon"><Icon.Doc /></span><span><strong>{m.filename ?? "Resume"}</strong><small>Resume</small></span></div>
        ) : (
          <p className="text"><RichText text={m.content} /></p>
        )}
        {m.jobs.length > 0 && <JobList jobs={m.jobs} search={m.job_search} />}
        {m.status === "not_in_kb" && <span className="tag warn">Not in the Knowledge Base</span>}
        {m.sources.length > 0 && (
          <div className="sources">
            <span>Source{m.sources.length > 1 ? "s" : ""}:</span>
            {m.sources.map((s) => <span key={s.ref} className="source" title={s.path}>{s.title}</span>)}
          </div>
        )}
        <div className="meta">
          {!mine && !m.pending && m.usage && (
            <button className="usage-btn" onClick={() => onInfo(m)} title="Tokens, cost and how this reply was made">
              <Icon.Info width={13} height={13} /> {tokens(m.usage.input_tokens + m.usage.output_tokens + m.usage.thinking_tokens)} tokens · {usd(m.usage.cost_usd)}
            </button>
          )}
          <time>{clock(m.created_at)}</time>
          {mine && <Icon.Ticks className={m.pending ? "ticks" : "ticks read"} aria-label={m.pending ? "Sending" : "Delivered"} />}
        </div>
      </div>
      {!mine && !m.pending && m.status !== "error" && (
        <div className="feedback" role="group" aria-label="Rate this reply">
          {(Object.keys(RATING_LABELS) as Rating[]).map((r) => {
            const Face = Icon.FACES[r];
            return (
              <button key={r} className={`${r} ${m.feedback === r ? "on" : ""}`} aria-pressed={m.feedback === r} onClick={() => onRate(m, r)} title={RATING_LABELS[r]}>
                <Face width={17} height={17} /><span>{RATING_LABELS[r]}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

function JobList({ jobs, search }: { jobs: Job[]; search: Message["job_search"] }) {
  return (
    <div className="jobs">
      {jobs.map((job, i) => (
        <article key={`${job.link}-${i}`} className="job">
          <header>
            <div>
              <h4>{job.title}</h4>
              <p>{[job.company, job.location, job.job_type, job.experience].filter(Boolean).join(" · ")}</p>
            </div>
            {job.fit !== null && (
              <span className={`fit ${job.fit >= 75 ? "high" : job.fit >= 50 ? "mid" : "low"}`} title="How well this role fits your resume">
                <strong>{job.fit}</strong><small>fit</small>
              </span>
            )}
          </header>
          {job.reason && <p className="why">{job.reason}</p>}
          {(job.matched_skills.length > 0 || job.gaps.length > 0) && (
            <div className="skills">
              {job.matched_skills.map((s) => <span key={`m-${s}`} className="skill has">{s}</span>)}
              {job.gaps.map((s) => <span key={`g-${s}`} className="skill gap" title="Asked for by the posting, not found in your resume">Gap: {s}</span>)}
            </div>
          )}
          {job.link && <a className="job-link" href={job.link} target="_blank" rel="noopener noreferrer">View on Alumnx Jobs <Icon.External width={14} height={14} /></a>}
        </article>
      ))}
      {search && (
        <p className="jobs-note">
          {search.ranked_by === "portal"
            ? `Shown in the portal's order (${search.candidates} found).`
            : `Ranked from ${search.candidates} portal result${search.candidates === 1 ? "" : "s"} against your resume${search.ranked_by === "rules" ? " (rule-based ranking)" : ""}.`}
        </p>
      )}
    </div>
  );
}

function UsagePanel({ title, usage, message, onClose }: { title: string; usage: Usage | null; message?: Message; onClose: () => void }) {
  const ref = useDialog(onClose);
  return (
    <div className="scrim" onClick={onClose}>
      <aside ref={ref} className="panel" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <header><h3>{title}</h3><button className="icon-btn" data-autofocus onClick={onClose} aria-label="Close"><Icon.Close /></button></header>
        {!usage ? <p className="muted">Loading…</p> : (
          <>
            <div className="stat-row">
              <div><small>Input tokens</small><strong>{tokens(usage.total.input_tokens)}</strong></div>
              <div><small>Output tokens</small><strong>{tokens(usage.total.output_tokens + usage.total.thinking_tokens)}</strong></div>
              <div><small>Estimated cost</small><strong>{usd(usage.total.cost_usd)}</strong></div>
            </div>
            {usage.by_stage.length > 0 ? (
              <table className="usage-table">
                <thead><tr><th>Stage</th><th>Calls</th><th>Input</th><th>Output</th><th>Cost</th></tr></thead>
                <tbody>
                  {usage.by_stage.map((s) => (
                    <tr key={s.stage}>
                      <td>{STAGE_LABELS[s.stage] ?? s.stage}<small>{s.models.join(", ")}</small></td>
                      <td>{s.calls}</td><td>{tokens(s.input_tokens)}</td><td>{tokens(s.output_tokens + s.thinking_tokens)}</td><td>{usd(s.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <p className="muted">No model calls yet.</p>}
            {usage.total.cached_tokens > 0 && <p className="muted">{tokens(usage.total.cached_tokens)} input tokens were served from the provider's cache at a lower price.</p>}
            <p className="muted">Costs are estimates from the provider's published prices per million tokens.{usage.total.all_priced ? "" : " Some calls used a model with no known price and are counted as $0."}</p>
          </>
        )}
        {message && message.trace.length > 0 && (
          <section className="trace">
            <h4>Steps the agent took</h4>
            <ol>
              {message.trace.map((t, i) => (
                <li key={i}>
                  {t.tool === "search_knowledge_base" && (<>Searched the Knowledge Base for {(t.queries ?? []).map((q) => `“${q}”`).join(", ")} and read {t.sections?.length ?? 0} sections.</>)}
                  {t.tool === "read_resume" && (<>{t.on_file ? "Read your resume profile." : "Looked for a resume; none on file."}</>)}
                  {t.tool === "find_jobs" && (
                    <>Searched the jobs portal {(t.searches ?? []).length} way{(t.searches ?? []).length === 1 ? "" : "s"}
                      {(t.searches ?? []).length > 0 && (<> ({(t.searches ?? []).map((s) => `${s.query}: ${s.error ? "failed" : s.found}`).join("; ")})</>)}
                      , merged {t.candidates ?? 0} unique jobs and showed {t.shown ?? 0}{t.ranked_by === "model" ? ", re-ranked against your resume" : ""}.{t.note ? ` ${t.note}` : ""}</>
                  )}
                </li>
              ))}
            </ol>
          </section>
        )}
        {usage?.timeline && usage.timeline.length > 0 && (
          <section className="trace">
            <h4>Where the time went</h4>
            <p className="muted">
              Your reply was ready in {ms(usage.timeline[0].duration_ms)}, after {usage.timeline.filter((s) => !s.after_reply).length - 1} steps.
              Each bar is one step, placed when it ran.
            </p>
            <Waterfall spans={usage.timeline} compact />
            <KindLegend />
          </section>
        )}
      </aside>
    </div>
  );
}
