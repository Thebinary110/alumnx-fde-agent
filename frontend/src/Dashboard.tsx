import { useCallback, useEffect, useMemo, useState, type FocusEvent, type MouseEvent, type ReactNode } from "react";
import { api } from "./api";
import { CATEGORY_LABELS, clock, dayLabel, RATING_LABELS, RichText, STAGE_LABELS, tokens, usd } from "./format";
import { useDialog } from "./hooks";
import * as Icon from "./icons";
import type { AdminConversation, AdminConversationDetail, KbStatus, Overview, Rating, SentimentRow } from "./types";

const RANGES = [7, 30, 90];
const RATINGS: Rating[] = ["happy", "neutral", "not_happy"];
const STATUS_LABELS: Record<string, string> = {
  answered: "Answered from the KB",
  not_in_kb: "Not in the KB",
  jobs: "Job matches",
  chat: "Small talk, no facts needed",
  error: "Error",
};

/* ------------------------------------------------------------------ tooltip */

interface Tip { x: number; y: number; body: ReactNode }

function useTip() {
  const [tip, setTip] = useState<Tip | null>(null);
  // Same details on keyboard focus as on hover.
  const show = (body: ReactNode) => ({
    tabIndex: 0,
    onMouseMove: (e: MouseEvent) => setTip({ x: e.clientX, y: e.clientY, body }),
    onMouseLeave: () => setTip(null),
    onFocus: (e: FocusEvent) => {
      const box = e.currentTarget.getBoundingClientRect();
      setTip({ x: box.left + box.width / 2, y: box.bottom - 8, body });
    },
    onBlur: () => setTip(null),
  });
  const node = tip && (
    <div className="tip" role="tooltip" style={{ left: Math.max(8, Math.min(tip.x + 14, window.innerWidth - 240)), top: Math.min(tip.y + 14, window.innerHeight - 110) }}>{tip.body}</div>
  );
  return { show, node };
}

/* ------------------------------------------------------------------ cards */

function Card({ title, note, table, children, wide }: { title: string; note?: ReactNode; table?: ReactNode; children: ReactNode; wide?: boolean }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={`card ${wide ? "wide" : ""}`}>
      <header>
        <div>
          <h3>{title}</h3>
          {note && <p className="muted">{note}</p>}
        </div>
        {table && (
          <button className="ghost" onClick={() => setAsTable((v) => !v)} aria-pressed={asTable}>{asTable ? "Chart" : "Table"}</button>
        )}
      </header>
      {asTable && table ? table : children}
    </section>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

/* ------------------------------------------------------------------ charts */

interface BarRow { label: string; value: number; display: string; hint?: string }

function HBars({ rows, tone }: { rows: BarRow[]; tone: "blue" | "aqua" }) {
  const { show, node } = useTip();
  const max = Math.max(...rows.map((r) => r.value), 0);
  if (!rows.length || max === 0) return <Empty>Nothing to show for this period yet.</Empty>;
  return (
    <div className="hbars">
      {rows.map((r) => (
        <div className="hbar" key={r.label} {...show(<><strong>{r.label}</strong><span>{r.hint ?? r.display}</span></>)}>
          <span className="hbar-label">{r.label}</span>
          <span className="hbar-track"><span className={`hbar-fill ${tone}`} style={{ width: `${Math.max((r.value / max) * 100, 0.8)}%` }} /></span>
          <span className="hbar-value">{r.display}</span>
        </div>
      ))}
      {node}
    </div>
  );
}

function SentimentBar({ counts, caption }: { counts: Record<Rating, number>; caption: string }) {
  const { show, node } = useTip();
  const total = RATINGS.reduce((sum, r) => sum + (counts[r] ?? 0), 0);
  if (total === 0) return <Empty>No conversations in this group yet.</Empty>;
  return (
    <div className="sentiment">
      <div className="share" role="img" aria-label={`${caption}: ${RATINGS.map((r) => `${RATING_LABELS[r]} ${counts[r]}`).join(", ")}`}>
        {RATINGS.filter((r) => counts[r] > 0).map((r) => (
          <span key={r} className={`seg ${r}`} style={{ flexGrow: counts[r] }}
            {...show(<><strong>{RATING_LABELS[r]}</strong><span>{counts[r]} of {total} conversations ({Math.round((counts[r] / total) * 100)}%)</span></>)} />
        ))}
      </div>
      <ul className="legend rows">
        {RATINGS.map((r) => {
          const Face = Icon.FACES[r];
          return (
            <li key={r}>
              <span className={`swatch ${r}`} aria-hidden="true" />
              <Face width={16} height={16} aria-hidden="true" />
              <span className="legend-label">{RATING_LABELS[r]}</span>
              <span className="legend-value">{counts[r]}</span>
              <span className="legend-share">{Math.round((counts[r] / total) * 100)}%</span>
            </li>
          );
        })}
      </ul>
      {node}
    </div>
  );
}

interface DayPoint { date: string; input_tokens: number; output_tokens: number; cost_usd: number; calls: number }

function fillDays(daily: Overview["daily"], days: number): DayPoint[] {
  const byDate = new Map(daily.map((d) => [d.date, d]));
  const out: DayPoint[] = [];
  const today = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - i));
    const key = d.toISOString().slice(0, 10);
    out.push(byDate.get(key) ?? { date: key, input_tokens: 0, output_tokens: 0, cost_usd: 0, calls: 0 });
  }
  return out;
}

function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const scaled = value / power;
  const step = [1, 1.5, 2, 3, 4, 5, 6, 8, 10].find((n) => scaled <= n) ?? 10;
  return step * power;
}

/** Axis ticks: short and all in one style (60k, not 60.0k; $0.02, not $0.0200). */
const axisTokens = (n: number) => (n >= 1000 ? `${+(n / 1000).toFixed(1)}k` : String(Math.round(n)));
const axisUsd = (n: number) => (n === 0 ? "$0" : `$${+n.toPrecision(2)}`);

const shortDate = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString([], { day: "numeric", month: "short", timeZone: "UTC" });

function DailyColumns({ points, series, format, axis }: {
  points: DayPoint[];
  series: { key: "input_tokens" | "output_tokens" | "cost_usd"; label: string; tone: string }[];
  format: (n: number) => string;
  axis: (n: number) => string;
}) {
  const { show, node } = useTip();
  const W = 640, H = 190, left = 46, right = 8, top = 8, bottom = 24;
  const totals = points.map((p) => series.reduce((sum, s) => sum + p[s.key], 0));
  const peak = Math.max(...totals, 0);
  if (peak === 0) return <Empty>No model calls in this period yet.</Empty>;
  const max = niceMax(peak);
  const band = (W - left - right) / points.length;
  const barW = Math.min(24, Math.max(band - 2, 1.5));
  const y = (v: number) => top + (H - top - bottom) * (1 - v / max);
  const ticks = [0, max / 2, max];
  const every = Math.ceil(points.length / 7);
  return (
    <div className="daily">
      {series.length > 1 && (
        <ul className="legend inline">{series.map((s) => <li key={s.key}><span className={`swatch ${s.tone}`} aria-hidden="true" />{s.label}</li>)}</ul>
      )}
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${series.map((s) => s.label).join(" and ")} per day`}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={left} x2={W - right} y1={y(t)} y2={y(t)} className="grid" />
            <text x={left - 8} y={y(t) + 4} textAnchor="end" className="axis">{axis(t)}</text>
          </g>
        ))}
        {points.map((p, i) => {
          const cx = left + band * i + band / 2;
          let acc = 0;
          const day = totals[i];
          return (
            <g key={p.date} {...show(
              <><strong>{shortDate(p.date)}</strong>{series.map((s) => <span key={s.key}>{s.label}: {format(p[s.key])}</span>)}<span>{p.calls} model calls</span></>,
            )}>
              <rect x={left + band * i} y={top} width={band} height={H - top - bottom} fill="transparent" />
              {series.map((s, n) => {
                const v = p[s.key];
                if (v <= 0) return null;
                const y1 = y(acc + v), y0 = y(acc);
                acc += v;
                const isTop = acc >= day - 1e-12;
                const h = Math.max(y0 - y1 - (n > 0 ? 2 : 0), 1); // 2px surface gap between stacked segments
                const r = isTop ? Math.min(4, barW / 2, h) : 0;
                const x0 = cx - barW / 2;
                return (
                  <path key={s.key} className={`fill-${s.tone}`}
                    d={`M${x0},${y1 + h} V${y1 + r} Q${x0},${y1} ${x0 + r},${y1} H${x0 + barW - r} Q${x0 + barW},${y1} ${x0 + barW},${y1 + r} V${y1 + h} Z`} />
                );
              })}
              {(i % every === 0 || i === points.length - 1) && (i === points.length - 1 || points.length - 1 - i >= every / 2) && (
                <text x={cx} y={H - 6} textAnchor="middle" className="axis">{shortDate(p.date)}</text>
              )}
            </g>
          );
        })}
      </svg>
      {node}
    </div>
  );
}

function DataTable({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ sentiment badge */

function SentimentBadge({ row }: { row: SentimentRow }) {
  if (!row.value || !row.source) return <span className="muted">Not evaluated</span>;
  const Face = Icon.FACES[row.value];
  return (
    <span className="sent">
      <span className={`sent-value ${row.value}`}><Face width={15} height={15} aria-hidden="true" />{RATING_LABELS[row.value]}</span>
      <span className={`src ${row.source}`}>{row.source === "human" ? "Human" : "AI-evaluated"}</span>
    </span>
  );
}

/* ------------------------------------------------------------------ page */

export function Dashboard({ onBack }: { onBack: () => void }) {
  const [days, setDays] = useState(30);
  const [data, setData] = useState<Overview | null>(null);
  const [rows, setRows] = useState<AdminConversation[]>([]);
  const [kb, setKb] = useState<KbStatus | null>(null);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [syncing, setSyncing] = useState("");
  const [loading, setLoading] = useState(false);
  const [showAll, setShowAll] = useState(false);

  const load = useCallback(() => {
    setError("");
    setLoading(true);
    Promise.all([api.overview(days), api.adminConversations(days), api.kb()])
      .then(([o, c, k]) => { setData(o); setRows(c); setKb(k); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the dashboard."))
      .finally(() => setLoading(false));
  }, [days]);
  useEffect(load, [load]);

  const syncKb = async () => {
    setSyncing("Fetching the document…");
    try {
      const out = await api.syncKb();
      setSyncing(out.changed ? `Updated: ${out.sections} sections.` : "Already up to date.");
      setKb(await api.kb());
    } catch (e) {
      setSyncing(e instanceof Error ? e.message : "Sync failed.");
    }
  };

  const points = useMemo(() => (data ? fillDays(data.daily, days) : []), [data, days]);
  // The same question asked five times is one gap in the Knowledge Base, not five.
  const gaps = useMemo(() => {
    const groups = new Map<string, { question: string; count: number; latest: string; conversation_id: string; category: string | null }>();
    for (const u of data?.unanswered ?? []) {
      const key = u.question.trim().toLowerCase().replace(/[?.!\s]+$/, "");
      const g = groups.get(key);
      if (!g) groups.set(key, { question: u.question.trim(), count: 1, latest: u.asked_at, conversation_id: u.conversation_id, category: u.category });
      else {
        g.count += 1;
        if (u.asked_at > g.latest) { g.latest = u.asked_at; g.conversation_id = u.conversation_id; }
      }
    }
    return [...groups.values()].sort((a, b) => b.count - a.count || (a.latest < b.latest ? 1 : -1));
  }, [data]);
  if (error) return <main className="dash"><p className="form-error" role="alert">{error}</p><button className="ghost" onClick={onBack}>Back to chat</button></main>;
  if (!data) return <div className="splash" role="status">Loading the dashboard…</div>;

  const t = data.totals;
  const human = data.sentiment_by_source.human;
  const ai = data.sentiment_by_source.ai;
  const humanN = RATINGS.reduce((s, r) => s + human[r], 0);
  const aiN = RATINGS.reduce((s, r) => s + ai[r], 0);
  const happyShare = humanN ? Math.round((human.happy / humanN) * 100) : null;
  const categoryRows = [...data.categories].sort((a, b) => b.count - a.count)
    .map((c) => ({ label: CATEGORY_LABELS[c.category] ?? c.category, value: c.count, display: String(c.count), hint: `${c.count} question${c.count === 1 ? "" : "s"}` }));
  const stageRows = [...data.usage.by_stage].sort((a, b) => b.cost_usd - a.cost_usd)
    .map((s) => ({ label: STAGE_LABELS[s.stage] ?? s.stage, value: s.cost_usd, display: usd(s.cost_usd), hint: `${usd(s.cost_usd)} · ${s.calls} calls · ${tokens(s.input_tokens)} in, ${tokens(s.output_tokens + s.thinking_tokens)} out` }));
  const statusRows = data.reply_status.map((s) => ({ label: STATUS_LABELS[s.status] ?? s.status, value: s.count, display: String(s.count) }));

  return (
    <div className="dash-page">
      <header className="dash-head">
        <div className="dash-head-inner">
          <button className="icon-btn" onClick={onBack} aria-label="Back to chat"><Icon.Back /></button>
          <div className="dash-title">
            <h1>Assistant analytics</h1>
            <p>What learners ask, how they feel, and what it costs.</p>
          </div>
          <button className="icon-btn" onClick={load} aria-label="Refresh" title="Refresh"><Icon.Refresh /></button>
        </div>
      </header>
      <main className="dash">

      <div className="filter-row">
        <div className="filters" role="group" aria-label="Period">
          {RANGES.map((r) => <button key={r} className={days === r ? "on" : ""} aria-pressed={days === r} onClick={() => setDays(r)}>Last {r} days</button>)}
        </div>
        <span className="muted">Everything below covers this period. Days are counted in UTC.</span>
      </div>

      {data.models.stand_in && (
        <p className="dash-warning" role="status">
          <strong>Stand-in model.</strong> No Gemini API key is configured, so replies come from a scripted stand-in.
          Token counts and costs on this page are placeholders, not real usage.
        </p>
      )}

      <div className={loading ? "dash-body loading" : "dash-body"}>
      <section className="tiles">
        <Tile label="Conversations" value={String(t.conversations)} sub={`from ${t.users} learner${t.users === 1 ? "" : "s"}`} />
        <Tile label="Questions asked" value={String(t.user_messages)} sub={data.uncategorised ? `${data.uncategorised} not yet labelled` : "all labelled by topic"} />
        <Tile label="Answer rate" value={t.kb_answer_rate === null ? "–" : `${Math.round(t.kb_answer_rate * 100)}%`}
          sub={`${data.unanswered.length} question${data.unanswered.length === 1 ? "" : "s"} not in the Knowledge Base`} />
        <Tile label="Happy learners" value={happyShare === null ? "–" : `${happyShare}%`} sub={`of ${humanN} conversation${humanN === 1 ? "" : "s"} rated by a human`} />
        <Tile label="Estimated cost" value={usd(t.cost_usd)} sub={`${usd(t.cost_per_conversation)} per conversation`} />
        <Tile label="Tokens" value={tokens(t.input_tokens + t.output_tokens)} sub={`${tokens(t.input_tokens)} in, ${tokens(t.output_tokens)} out`} />
      </section>

      <div className="grid">
        <Card title="What learners ask about" note="Each question is labelled by the analyst after the reply is sent."
          table={<DataTable head={["Topic", "Questions"]} rows={categoryRows.map((r) => [r.label, r.value])} />}>
          <HBars rows={categoryRows} tone="blue" />
        </Card>

        <Card title="What to add to the Knowledge Base next" note="Questions the assistant refused because the answer is not in the document, most asked first.">
          {gaps.length === 0 ? <Empty>Every question in this period was answered.</Empty> : (
            <ol className="gaps">
              {gaps.slice(0, 7).map((g) => (
                <li key={g.question}>
                  <button onClick={() => setOpenId(g.conversation_id)} title="Open the latest conversation where this was asked">
                    <span className="gap-count" aria-label={`Asked ${g.count} time${g.count === 1 ? "" : "s"}`}>{g.count}×</span>
                    <span className="gap-text">
                      <span>{g.question}</span>
                      <small>Last asked {dayLabel(g.latest).toLowerCase()} at {clock(g.latest)}{g.category ? `, ${(CATEGORY_LABELS[g.category] ?? g.category).toLowerCase()}` : ""}</small>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          )}
          {gaps.length > 7 && <p className="muted">And {gaps.length - 7} more, in the conversations below.</p>}
        </Card>

        <Card wide title="Satisfaction, by where the signal came from"
          note="A conversation counts as human-provided when the learner rated at least one reply (their latest rating is used). All others are AI-evaluated from the conversation. The two are never merged."
          table={<DataTable head={["Source", "Happy", "Neutral", "Not happy", "Conversations"]}
            rows={[["Human-provided", human.happy, human.neutral, human.not_happy, humanN], ["AI-evaluated", ai.happy, ai.neutral, ai.not_happy, aiN]]} />}>
          <div className="two">
            <div className="source-block">
              <h4><span className="src human">Human</span> Feedback learners gave <small>{humanN} conversation{humanN === 1 ? "" : "s"}</small></h4>
              <SentimentBar counts={human} caption="Human-provided feedback" />
              <p className="muted">
                {data.feedback_count} individual repl{data.feedback_count === 1 ? "y" : "ies"} rated
                {data.feedback_count > 0 && `: ${RATINGS.map((r) => `${data.feedback_distribution[r] ?? 0} ${RATING_LABELS[r].toLowerCase()}`).join(", ")}`}.
              </p>
            </div>
            <div className="source-block">
              <h4><span className="src ai">AI-evaluated</span> Sentiment inferred by the agent <small>{aiN} conversation{aiN === 1 ? "" : "s"} without feedback</small></h4>
              <SentimentBar counts={ai} caption="AI-evaluated sentiment" />
              <p className="muted">
                {data.agreement.conversations > 0
                  ? `Check on the AI evaluation: in ${data.agreement.conversations} conversation${data.agreement.conversations === 1 ? "" : "s"} that also have human feedback, it matched the human rating ${data.agreement.agree} time${data.agreement.agree === 1 ? "" : "s"} (${Math.round((data.agreement.agree / data.agreement.conversations) * 100)}%).`
                  : "No conversation has both a human rating and an AI evaluation yet, so its accuracy is unmeasured."}
              </p>
            </div>
          </div>
        </Card>

        <Card title="Tokens per day" note="Output includes thinking tokens, which are billed as output."
          table={<DataTable head={["Day", "Input", "Output", "Calls"]} rows={points.filter((p) => p.calls).map((p) => [shortDate(p.date), tokens(p.input_tokens), tokens(p.output_tokens), p.calls])} />}>
          <DailyColumns points={points} format={tokens} axis={axisTokens}
            series={[{ key: "input_tokens", label: "Input tokens", tone: "blue" }, { key: "output_tokens", label: "Output tokens", tone: "orange" }]} />
        </Card>

        <Card title="Estimated cost per day" note={`Today: ${usd(data.budget.spent_today_usd)} of the ${usd(data.budget.daily_cap_usd)} daily cap.${data.budget.provider ? ` The key's own meter: ${usd(data.budget.provider.remaining_usd)} left of ${usd(data.budget.provider.budget_usd)}.` : ""}`}
          table={<DataTable head={["Day", "Estimated cost"]} rows={points.filter((p) => p.calls).map((p) => [shortDate(p.date), usd(p.cost_usd)])} />}>
          <DailyColumns points={points} format={usd} axis={axisUsd} series={[{ key: "cost_usd", label: "Estimated cost", tone: "aqua" }]} />
        </Card>

        <Card title="Where the money goes" note="Estimated cost by stage of the pipeline."
          table={<DataTable head={["Stage", "Calls", "Input", "Output", "Cost"]}
            rows={data.usage.by_stage.map((s) => [STAGE_LABELS[s.stage] ?? s.stage, s.calls, tokens(s.input_tokens), tokens(s.output_tokens + s.thinking_tokens), usd(s.cost_usd)])} />}>
          <HBars rows={stageRows} tone="aqua" />
        </Card>

        <Card title="How the assistant replied" note="Set by the answer guard, not by a model."
          table={<DataTable head={["Outcome", "Replies"]} rows={statusRows.map((r) => [r.label, r.value])} />}>
          <HBars rows={statusRows} tone="blue" />
        </Card>

        <Card wide title="Conversations" note="Select a row to read the conversation with its per-reply cost.">
          {rows.length === 0 ? <Empty>No conversations in this period yet.</Empty> : (
            <div className="table-wrap">
              <table className="data rows">
                <thead><tr><th>Conversation</th><th>Topic</th><th>Sentiment</th><th>Questions</th><th>Unanswered</th><th>Tokens</th><th>Cost</th><th>Last active</th></tr></thead>
                <tbody>
                  {(showAll ? rows : rows.slice(0, 8)).map((r) => (
                    <tr key={r.id} tabIndex={0} onClick={() => setOpenId(r.id)} onKeyDown={(e) => e.key === "Enter" && setOpenId(r.id)}>
                      <td><strong>{r.title}</strong><small>{r.user}, {r.email}</small></td>
                      <td>{r.top_category ? CATEGORY_LABELS[r.top_category] ?? r.top_category : "–"}</td>
                      <td><SentimentBadge row={r.sentiment} /></td>
                      <td>{r.user_messages}</td>
                      <td>{r.unanswered || "–"}</td>
                      <td>{tokens(r.tokens)}</td>
                      <td>{usd(r.cost_usd)}</td>
                      <td>{dayLabel(r.updated_at)} {clock(r.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {rows.length > 8 && (
            <button className="ghost more" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show fewer" : `Show all ${rows.length} conversations`}</button>
          )}
        </Card>

        <Card wide title="Setup" note="What this deployment is running.">
          <dl className="setup">
            <div><dt>Chat model</dt><dd>{data.models.stand_in ? "Stand-in (no key configured)" : data.models.chat}</dd></div>
            <div><dt>Analyst model</dt><dd>{data.models.light}</dd></div>
            <div><dt>Embedding model</dt><dd>{data.models.embedding}</dd></div>
            <div><dt>Jobs portal</dt><dd>{data.models.jobs_portal ? "Connected over MCP" : "Not connected"}</dd></div>
            {data.budget.provider && (
              <div><dt>Key's budget, as its endpoint meters it</dt><dd>{usd(data.budget.provider.spent_usd)} spent of {usd(data.budget.provider.budget_usd)}, over {data.budget.provider.requests} requests from every place the key is used</dd></div>
            )}
            <div><dt>Knowledge Base mode</dt><dd>{data.models.kb_mode === "full" ? "Whole document in the prompt" : "Search per question"}</dd></div>
            <div><dt>Knowledge Base</dt><dd>{kb ? `${kb.sections} sections, version ${kb.content_hash.slice(0, 8)}` : "–"}</dd></div>
            <div><dt>Last synced</dt><dd>{kb?.synced_at ? `${dayLabel(kb.synced_at)} ${clock(kb.synced_at)}` : "–"}</dd></div>
          </dl>
          <div className="sync">
            <button className="ghost" onClick={syncKb}><Icon.Refresh width={15} height={15} /> Sync Knowledge Base from the Google Doc</button>
            {syncing && <span className="muted" role="status">{syncing}</span>}
          </div>
        </Card>
      </div>
      </div>
      </main>

      {openId && <ConversationDrawer id={openId} onClose={() => setOpenId(null)} />}
    </div>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="tile">
      <span className="tile-label">{label}</span>
      <strong>{value}</strong>
      <span className="tile-sub">{sub}</span>
    </div>
  );
}

function ConversationDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const [detail, setDetail] = useState<AdminConversationDetail | null>(null);
  const ref = useDialog(onClose);
  useEffect(() => {
    setDetail(null);
    api.adminConversation(id).then(setDetail).catch(() => onClose());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  return (
    <div className="scrim" onClick={onClose}>
      <aside ref={ref} className="panel wide-panel" role="dialog" aria-modal="true" aria-label="Conversation" onClick={(e) => e.stopPropagation()}>
        <header><h3>{detail?.title ?? "Conversation"}</h3><button className="icon-btn" data-autofocus onClick={onClose} aria-label="Close"><Icon.Close /></button></header>
        {!detail ? <p className="muted">Loading…</p> : (
          <>
            <div className="stat-row">
              <div><small>Sentiment</small><SentimentBadge row={detail.sentiment} /></div>
              <div><small>Tokens</small><strong>{tokens(detail.usage.total.input_tokens + detail.usage.total.output_tokens + detail.usage.total.thinking_tokens)}</strong></div>
              <div><small>Estimated cost</small><strong>{usd(detail.usage.total.cost_usd)}</strong></div>
            </div>
            {detail.sentiment.ai && (
              <p className="muted">
                AI evaluation: {RATING_LABELS[detail.sentiment.ai]}{detail.sentiment.ai_reason ? ` — ${detail.sentiment.ai_reason}` : ""}
                {detail.sentiment.human ? ` Human rating: ${RATING_LABELS[detail.sentiment.human]}.` : ""}
              </p>
            )}
            <ol className="transcript">
              {detail.messages.map((m) => (
                <li key={m.id} className={m.role}>
                  <div className="who">
                    <strong>{m.role === "user" ? "Learner" : "Assistant"}</strong>
                    <time>{clock(m.created_at)}</time>
                    {m.category && <span className="pill">{CATEGORY_LABELS[m.category] ?? m.category}</span>}
                    {m.status && m.role === "assistant" && <span className={`pill ${m.status === "not_in_kb" ? "warn" : ""}`}>{STATUS_LABELS[m.status] ?? m.status}</span>}
                    {m.feedback && <span className={`sent-value ${m.feedback}`}>Human: {RATING_LABELS[m.feedback]}</span>}
                  </div>
                  <p className="text"><RichText text={m.kind === "resume" ? `Resume uploaded: ${m.filename ?? "file"}` : m.content} /></p>
                  {m.jobs.length > 0 && <p className="muted">Jobs shown: {m.jobs.map((j) => `${j.title} (${j.fit ?? "–"})`).join(", ")}</p>}
                  {m.sources.length > 0 && <p className="muted">Sources: {m.sources.map((s) => s.title).join(", ")}</p>}
                  {m.role === "assistant" && m.usage_detail.total.calls > 0 && (
                    <p className="muted">
                      {m.usage_detail.by_stage.map((s) => `${STAGE_LABELS[s.stage] ?? s.stage}: ${tokens(s.input_tokens)} in, ${tokens(s.output_tokens + s.thinking_tokens)} out`).join(" · ")}
                      {" · "}{usd(m.usage_detail.total.cost_usd)}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          </>
        )}
      </aside>
    </div>
  );
}
