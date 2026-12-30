import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "./api";
import { clock, dayLabel, ms, RATING_LABELS, STATUS_LABELS, stepLabel, tokens, usd } from "./format";
import { useDialog } from "./hooks";
import * as Icon from "./icons";
import type { ObservabilityData, SpanRow, StepStats, TimelineSpan, TraceDetail, TraceRow } from "./types";
import { Card, DataTable, Empty, Tile, useTip } from "./ui";

/* ------------------------------------------------------------------ kinds of step */

/**
 * Eight kinds of step, drawn as four marks. Colour says what sort of work a step was; the kind's own name is
 * written beside it, so nothing depends on telling two colours apart. The app's own steps are thin neutral
 * lines, not a fourth colour: they are the frame the coloured work sits in.
 */
type Group = "model" | "tool" | "check" | "app";
const GROUP_OF: Record<string, Group> = {
  generation: "model", embedding: "model", tool: "tool", retriever: "tool", guardrail: "check", evaluator: "check", agent: "app", span: "app",
};
const GROUPS: { key: Group; label: string }[] = [
  { key: "model", label: "Model call" },
  { key: "tool", label: "Tool or search" },
  { key: "check", label: "Check or evaluation" },
  { key: "app", label: "The app's own step" },
];
const KIND_LABELS: Record<string, string> = {
  generation: "Model call", embedding: "Embedding", tool: "Tool", retriever: "Search", guardrail: "Guard", evaluator: "Evaluation", agent: "Agent loop", span: "App step",
};
const TRACE_KINDS: Record<string, string> = { chat: "Chat", resume: "Resume upload", maintenance: "Maintenance" };
const groupOf = (kind: string): Group => GROUP_OF[kind] ?? "app";

export function KindLegend() {
  return (
    <ul className="legend inline kinds">
      {GROUPS.map((g) => <li key={g.key}><span className={`swatch k-${g.key}`} aria-hidden="true" />{g.label}</li>)}
    </ul>
  );
}

/* ------------------------------------------------------------------ waterfall */

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

interface Placed<T> { span: T; depth: number }

/** Spans in the order they ran, each under the step that started it. */
function layout<T extends TimelineSpan>(spans: T[]): Placed<T>[] {
  const ids = new Set(spans.map((s) => s.id));
  const children = new Map<string, T[]>();
  for (const s of spans) {
    const key = s.parent_id && ids.has(s.parent_id) ? s.parent_id : "";
    const list = children.get(key);
    if (list) list.push(s); else children.set(key, [s]);
  }
  const out: Placed<T>[] = [];
  const walk = (parent: string, depth: number) => {
    for (const s of [...(children.get(parent) ?? [])].sort((a, b) => a.start_ms - b.start_ms)) {
      out.push({ span: s, depth });
      walk(s.id, depth + 1);
    }
  };
  walk("", 0);
  return out;
}

/** For a search step, what it searched for: ten keyword searches in a row are otherwise ten identical rows. */
function hint(s: TimelineSpan): string {
  const input = (s as Partial<SpanRow>).input;
  if (!isRecord(input)) return "";
  if (typeof input.query === "string" && !input.query.startsWith("(")) return input.query;
  if (Array.isArray(input.queries)) return input.queries.join(" · ");
  return "";
}

/** Things that happened inside a step that are worth a mark on its bar. */
const NOTABLE = /^(retry|waited for the rate limit|empty reply|embedding failed|failed|stopped|another server|waited for the previous)/;
const hasEvents = (s: TimelineSpan): s is SpanRow => Array.isArray((s as SpanRow).events);

export function Waterfall<T extends TimelineSpan>({ spans, selected, onSelect, compact }: {
  spans: T[];
  selected?: string | null;
  onSelect?: (id: string) => void;
  compact?: boolean;
}) {
  const { show, node } = useTip();
  const rows = useMemo(() => layout(spans), [spans]);
  if (!rows.length) return <Empty>No steps were recorded for this reply.</Empty>;
  const root = rows[0].span;
  const total = Math.max(...spans.map((s) => s.start_ms + s.duration_ms), root.duration_ms, 0.001);
  const replyAt = root.duration_ms;
  const hasAfter = spans.some((s) => s.after_reply) && replyAt < total * 0.995;
  const pct = (v: number) => Math.min(Math.max((v / total) * 100, 0), 100);
  const ticks = compact ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1];
  return (
    <div className={`wf ${compact ? "compact" : ""}`} style={{ ["--reply" as string]: `${pct(replyAt)}%` }}>
      <div className="wf-axis" aria-hidden="true">
        <span />
        <span className="wf-scale">
          {ticks.map((t) => <i key={t} style={{ left: `${t * 100}%` }} className={t === 0 ? "first" : t === 1 ? "last" : ""}>{ms(total * t)}</i>)}
        </span>
        <span />
      </div>
      <ol className="wf-rows">
        {rows.map(({ span: s, depth }) => {
          const group = groupOf(s.kind);
          const left = pct(s.start_ms);
          const width = Math.min(pct(s.duration_ms), 100 - left);
          const marks = hasEvents(s) ? s.events.filter((e) => NOTABLE.test(e.name)) : [];
          const tip = (
            <>
              <strong>{stepLabel(s.name)}</strong>
              <span>{KIND_LABELS[s.kind] ?? s.kind}: starts at {ms(s.start_ms)}, takes {ms(s.duration_ms)}</span>
              {s.model && <span>{s.model}: {tokens(s.input_tokens)} in, {tokens(s.output_tokens)} out, {usd(s.cost_usd)}</span>}
              {marks.length > 0 && <span>{marks.map((e) => e.name).join("; ")}</span>}
              {s.status === "error" && <span>Failed</span>}
            </>
          );
          const body = (
            <>
              <span className="wf-name" style={{ paddingLeft: depth * (compact ? 10 : 16) }}>
                <span className={`swatch k-${group}`} aria-hidden="true" />
                <span className="wf-label">{stepLabel(s.name)}{hint(s) && <small> {hint(s)}</small>}</span>
                {s.status === "error" && <span className="wf-failed"><Icon.Alert width={13} height={13} aria-hidden="true" />Failed</span>}
              </span>
              <span className={`wf-track ${hasAfter ? "split" : ""}`}>
                <span className={`wf-bar k-${group} ${s.status === "error" ? "failed" : ""}`} style={{ left: `${left}%`, width: `max(${width}%, 3px)` }} />
                {marks.map((e, i) => <span key={i} className="wf-mark" style={{ left: `${pct(e.at_ms)}%` }} />)}
              </span>
              <span className="wf-time">{ms(s.duration_ms)}</span>
            </>
          );
          return (
            <li key={s.id} className={s.after_reply ? "after" : ""}>
              {onSelect
                ? <button className={`wf-row ${selected === s.id ? "on" : ""}`} aria-pressed={selected === s.id} onClick={() => onSelect(s.id)} {...show(tip)}>{body}</button>
                : <div className="wf-row" {...show(tip)}>{body}</div>}
            </li>
          );
        })}
      </ol>
      {hasAfter && <p className="wf-note"><span className="wf-reply-key" aria-hidden="true" />Dashed line: the reply was sent at {ms(replyAt)}. Work to its right ran afterwards and did not keep the learner waiting.</p>}
      {node}
    </div>
  );
}

/* ------------------------------------------------------------------ one step in detail */

const pretty = (v: unknown): string => (typeof v === "string" ? v : JSON.stringify(v, null, 2));
const plain = (v: unknown): string => (typeof v === "string" ? v : typeof v === "number" || typeof v === "boolean" ? String(v) : JSON.stringify(v));

function Block({ title, children, open = true }: { title: string; children: ReactNode; open?: boolean }) {
  return (
    <details className="block" open={open}>
      <summary>{title}</summary>
      {children}
    </details>
  );
}

/** What a model call was sent: instructions, then the messages in order, the way the model saw them. */
function Prompt({ value }: { value: Record<string, unknown> }) {
  const messages = Array.isArray(value.messages) ? (value.messages as Record<string, unknown>[]) : [];
  const tools = Array.isArray(value.tools_offered) ? (value.tools_offered as string[]) : [];
  const instructions = typeof value.instructions === "string" ? value.instructions : "";
  return (
    <>
      {instructions.startsWith("(the same instructions") ? <p className="muted">Instructions: {instructions.slice(1, -1)}.</p> : instructions && (
        <Block title={`Instructions (${instructions.length.toLocaleString("en-IN")} characters)`} open={false}>
          <pre className="payload scroll">{instructions}</pre>
        </Block>
      )}
      <Block title={`Messages sent (${messages.length})`}>
        <ol className="prompt">
          {messages.map((m, i) => (
            <li key={i} className={`role-${String(m.role)}`}>
              <span className="pill">{m.role === "model" ? "Assistant" : m.role === "tool" ? "Tool result" : "User"}</span>
              {typeof m.text === "string" && m.text && <pre className="payload">{m.text}</pre>}
              {Array.isArray(m.tool_calls) && <pre className="payload">{pretty({ tool_calls: m.tool_calls })}</pre>}
              {Array.isArray(m.results) && <pre className="payload scroll">{pretty(m.results)}</pre>}
            </li>
          ))}
        </ol>
      </Block>
      {(tools.length > 0 || typeof value.reply_format === "string") && (
        <p className="muted">
          {tools.length > 0 && <>Tools offered: {tools.join(", ")}. </>}
          {typeof value.reply_format === "string" && <>Reply format: {value.reply_format}.</>}
        </p>
      )}
    </>
  );
}

/** Text that is itself JSON (a reply to a schema) is laid out as JSON; anything else is shown as written. */
function readable(text: string): string {
  const trimmed = text.trim();
  if (!/^[[{]/.test(trimmed)) return text;
  try { return JSON.stringify(JSON.parse(trimmed), null, 2); } catch { return text; }
}

function Payload({ title, value }: { title: string; value: unknown }) {
  if (value === null || value === undefined) return null;
  if (isRecord(value) && typeof value.text === "string" && Object.keys(value).every((k) => k === "text" || k === "tool_calls")) {
    return (
      <>
        {value.text && <Block title="Reply from the model"><pre className="payload scroll">{readable(value.text)}</pre></Block>}
        {Array.isArray(value.tool_calls) && <Block title="Tools the model asked for"><pre className="payload scroll">{pretty(value.tool_calls)}</pre></Block>}
      </>
    );
  }
  if (isRecord(value) && typeof value.withheld === "string") {
    return <p className="withheld"><Icon.Lock width={15} height={15} aria-hidden="true" /><span><strong>{title} not kept.</strong> {value.withheld}.</span></p>;
  }
  if (isRecord(value) && Array.isArray(value.messages)) return <Prompt value={value} />;
  return <Block title={title}><pre className="payload scroll">{pretty(value)}</pre></Block>;
}

function SpanDetail({ span }: { span: SpanRow }) {
  const group = groupOf(span.kind);
  const facts = Object.entries(span.attrs).filter(([key]) => key !== "after_reply" && key !== "priced");
  return (
    <section className="span-detail" aria-live="polite">
      <header>
        <span className={`swatch k-${group}`} aria-hidden="true" />
        <h4>{stepLabel(span.name)}</h4>
        <span className="pill">{KIND_LABELS[span.kind] ?? span.kind}</span>
        {span.status === "error" && <span className="pill bad"><Icon.Alert width={12} height={12} aria-hidden="true" />Failed</span>}
        {span.after_reply && <span className="pill">After the reply</span>}
      </header>
      {span.status === "error" && span.message && <p className="form-error" role="alert">{span.message}</p>}
      <dl className="setup facts">
        <div><dt>Recorded as</dt><dd className="mono">{span.name}</dd></div>
        <div><dt>Started</dt><dd>{ms(span.start_ms)} into the turn</dd></div>
        <div><dt>Took</dt><dd>{ms(span.duration_ms)}</dd></div>
        {span.model && <div><dt>Model</dt><dd>{span.model}</dd></div>}
        {span.model && (
          <div><dt>Tokens</dt><dd>
            {tokens(span.input_tokens)} in, {tokens(span.output_tokens)} out
            {span.cached_tokens > 0 && `, ${tokens(span.cached_tokens)} of the input from cache`}
            {span.thinking_tokens > 0 && `, ${tokens(span.thinking_tokens)} of the output spent thinking`}
          </dd></div>
        )}
        {span.model && <div><dt>Estimated cost</dt><dd>{span.attrs.priced === false ? "No published price for this model, so counted as $0" : usd(span.cost_usd)}</dd></div>}
        {facts.map(([key, value]) => <div key={key}><dt>{key.replace(/_/g, " ")}</dt><dd>{plain(value)}</dd></div>)}
      </dl>
      {span.events.length > 0 && (
        <Block title={`What happened inside (${span.events.length})`}>
          <ol className="events">
            {span.events.map((e, i) => (
              <li key={i}>
                <time>{ms(e.at_ms)}</time>
                <span>{e.name}{Object.keys(e.attrs).length > 0 && <small>{Object.entries(e.attrs).map(([k, v]) => `${k.replace(/_/g, " ")}: ${plain(v)}`).join(" · ")}</small>}</span>
              </li>
            ))}
          </ol>
        </Block>
      )}
      <Payload title="Input" value={span.input} />
      <Payload title="Output" value={span.output} />
    </section>
  );
}

/* ------------------------------------------------------------------ one trace */

function Outcome({ row }: { row: TraceRow }) {
  if (row.status === "error") return <span className="pill bad"><Icon.Alert width={12} height={12} aria-hidden="true" />Failed</span>;
  if (!row.reply_status) return <span className="pill">Done</span>;
  return <span className={`pill ${row.reply_status === "not_in_kb" ? "warn" : ""}`}>{STATUS_LABELS[row.reply_status] ?? row.reply_status}</span>;
}

/** Where to look first: the step that broke, or else the slowest model call. */
function firstOfInterest(trace: TraceDetail): string | null {
  const parents = new Set(trace.spans.filter((s) => s.status === "error").map((s) => s.parent_id));
  const broke = trace.spans.find((s) => s.status === "error" && !parents.has(s.id));
  if (broke) return broke.id;
  const calls = trace.spans.filter((s) => s.kind === "generation").sort((a, b) => b.duration_ms - a.duration_ms);
  return calls[0]?.id ?? trace.spans[0]?.id ?? null;
}

function TraceDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const [trace, setTrace] = useState<TraceDetail | null>(null);
  const [missing, setMissing] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [asTable, setAsTable] = useState(false);
  const [copied, setCopied] = useState(false);
  const ref = useDialog(onClose);
  useEffect(() => {
    setTrace(null);
    setMissing(false);
    api.trace(id).then((t) => { setTrace(t); setSelected(firstOfInterest(t)); }).catch(() => setMissing(true));
  }, [id]);
  const copy = () => {
    navigator.clipboard?.writeText(id).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1500); }).catch(() => undefined);
  };
  const span = trace?.spans.find((s) => s.id === selected) ?? null;
  const ordered = useMemo(() => (trace ? layout(trace.spans) : []), [trace]);
  return (
    <div className="scrim" onClick={onClose}>
      <aside ref={ref} className="panel trace-panel" role="dialog" aria-modal="true" aria-label="Trace" onClick={(e) => e.stopPropagation()}>
        <header>
          <h3>{trace ? (trace.kind === "maintenance" ? stepLabel(trace.name) : trace.asked || trace.name) : "Trace"}</h3>
          <button className="icon-btn" data-autofocus onClick={onClose} aria-label="Close"><Icon.Close /></button>
        </header>
        {missing ? <p className="muted">This trace is no longer stored. Traces are removed with their conversation, or when they pass the retention period.</p>
          : !trace ? <p className="muted">Loading…</p> : (
          <>
            <p className="trace-meta">
              <span>{TRACE_KINDS[trace.kind] ?? trace.kind}</span>
              <span>{dayLabel(trace.started_at)} {clock(trace.started_at)}</span>
              {trace.user && <span>{trace.user}, {trace.email}</span>}
              <button className="ghost small" onClick={copy} title="Copy the trace id"><Icon.Copy width={13} height={13} aria-hidden="true" /><span className="mono">{copied ? "Copied" : `${id.slice(0, 12)}…`}</span></button>
              {trace.langfuse_url && <a className="ghost small" href={trace.langfuse_url} target="_blank" rel="noreferrer">Open in Langfuse <Icon.External width={13} height={13} aria-hidden="true" /></a>}
            </p>
            <div className="stat-row six">
              <div><small>Reply ready in</small><strong>{ms(trace.duration_ms)}</strong></div>
              <div><small>Steps</small><strong>{trace.span_count}</strong></div>
              <div><small>Model calls</small><strong>{trace.model_calls}</strong></div>
              <div><small>Tokens</small><strong>{tokens(trace.tokens)}</strong></div>
              <div><small>Estimated cost</small><strong>{usd(trace.cost_usd)}</strong></div>
              <div><small>Outcome</small><span><Outcome row={trace} /></span></div>
            </div>
            {(trace.human_feedback || trace.ai_sentiment || trace.flags.length > 0) && (
              <p className="trace-meta">
                {trace.human_feedback && <span><span className="src human">Human</span> rated this reply {RATING_LABELS[trace.human_feedback].toLowerCase()}</span>}
                {trace.ai_sentiment && <span><span className="src ai">AI-evaluated</span> conversation sentiment: {RATING_LABELS[trace.ai_sentiment].toLowerCase()}</span>}
                {trace.flags.length > 0 && <span>Answer guard: {trace.flags.map((f) => f.replace(/_/g, " ")).join(", ")}</span>}
              </p>
            )}
            {trace.failed_steps.length > 0 && (
              <ul className="failures">
                {trace.failed_steps.map((f, i) => <li key={i}><Icon.Alert width={14} height={14} aria-hidden="true" /><span><strong>{stepLabel(f.step)}</strong> failed: {f.why}</span></li>)}
              </ul>
            )}
            <section className="trace-time">
              <header>
                <div><h4>Timeline</h4><KindLegend /></div>
                <button className="ghost" onClick={() => setAsTable((v) => !v)} aria-pressed={asTable}>{asTable ? "Timeline" : "Table"}</button>
              </header>
              {asTable ? (
                <DataTable head={["Step", "Kind", "Starts at", "Takes", "Tokens", "Cost", "Result"]}
                  rows={ordered.map(({ span: s, depth }) => [
                    `${"– ".repeat(depth)}${stepLabel(s.name)}`, KIND_LABELS[s.kind] ?? s.kind, ms(s.start_ms), ms(s.duration_ms),
                    s.model ? tokens(s.input_tokens + s.output_tokens) : "–", s.model ? usd(s.cost_usd) : "–", s.status === "error" ? "Failed" : "OK",
                  ])} />
              ) : <Waterfall spans={trace.spans} selected={selected} onSelect={setSelected} />}
            </section>
            {span ? <SpanDetail span={span} /> : <p className="muted">Select a step to see what it was given and what it produced.</p>}
          </>
        )}
      </aside>
    </div>
  );
}

/* ------------------------------------------------------------------ where the time goes */

function StepTable({ steps }: { steps: StepStats[] }) {
  const { show, node } = useTip();
  const [all, setAll] = useState(false);
  if (!steps.length) return <Empty>No steps recorded in this period yet.</Empty>;
  const scale = Math.max(...steps.map((s) => s.p95_ms ?? 0), 0.001);
  const shown = all ? steps : steps.slice(0, 12);
  return (
    <>
      <div className="table-wrap">
        <table className="data steps">
          <thead><tr><th>Step</th><th aria-label="Typical time, drawn as a bar, with a line out to the slow end" /><th>Typical</th><th>19 in 20 under</th><th>Slowest</th><th>Runs</th><th>Failed</th></tr></thead>
          <tbody>
            {shown.map((s) => {
              const group = groupOf(s.kind);
              const p50 = ((s.p50_ms ?? 0) / scale) * 100;
              const p95 = ((s.p95_ms ?? 0) / scale) * 100;
              return (
                <tr key={`${s.name}|${s.kind}`} {...show(
                  <><strong>{stepLabel(s.name)}</strong><span>{KIND_LABELS[s.kind] ?? s.kind}, {s.calls} run{s.calls === 1 ? "" : "s"}</span>
                    <span>Typical {ms(s.p50_ms ?? 0)}; 19 in 20 under {ms(s.p95_ms ?? 0)}; slowest {ms(s.max_ms)}</span>
                    {s.errors > 0 && <span>{s.errors} failed</span>}</>,
                )}>
                  <td><span className="step-name"><span className={`swatch k-${group}`} aria-hidden="true" /><span>{stepLabel(s.name)}<small>{KIND_LABELS[s.kind] ?? s.kind}</small></span></span></td>
                  <td className="bar-cell">
                    <span className="range">
                      <span className={`range-tail k-${group}`} style={{ left: `${p50}%`, width: `${Math.max(p95 - p50, 0)}%` }} />
                      <span className={`range-bar k-${group}`} style={{ width: `max(${p50}%, 3px)` }} />
                    </span>
                  </td>
                  <td>{ms(s.p50_ms ?? 0)}</td>
                  <td>{ms(s.p95_ms ?? 0)}</td>
                  <td>{ms(s.max_ms)}</td>
                  <td>{s.calls}</td>
                  <td>{s.errors > 0 ? <span className="failed-count"><Icon.Alert width={13} height={13} aria-hidden="true" />{s.errors}</span> : "–"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {steps.length > 12 && <button className="ghost more" onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${steps.length} steps`}</button>}
      {node}
    </>
  );
}

/* ------------------------------------------------------------------ page */

const RANGES = [7, 30, 90];
const ONLY: { key: "all" | "errors" | "slow"; label: string }[] = [
  { key: "all", label: "Latest" },
  { key: "errors", label: "Failed" },
  { key: "slow", label: "Slowest" },
];
const ago = (seconds: number | null): string =>
  seconds === null ? "nothing sent yet" : seconds < 90 ? "last sent just now" : seconds < 5400 ? `last sent ${Math.round(seconds / 60)} min ago` : `last sent ${Math.round(seconds / 3600)} h ago`;

export function Observability({ refresh, traceId, onOpen }: { refresh: number; traceId: string | null; onOpen: (id: string | null) => void }) {
  const [days, setDays] = useState(30);
  const [only, setOnly] = useState<"all" | "errors" | "slow">("all");
  const [data, setData] = useState<ObservabilityData | null>(null);
  const [rows, setRows] = useState<TraceRow[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    setError("");
    setLoading(true);
    Promise.all([api.observability(days), api.traces(days, only)])
      .then(([o, t]) => { setData(o); setRows(t); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the traces."))
      .finally(() => setLoading(false));
  }, [days, only, refresh]);

  if (error) return <p className="form-error" role="alert">{error}</p>;
  if (!data) return <div className="splash" role="status">Loading the traces…</div>;

  const t = data.turns;
  const e = data.events;
  const failedSteps = data.steps.reduce((sum, s) => sum + s.errors, 0);
  const sent = data.export.destinations.reduce((sum, d) => sum + d.sent_spans, 0);
  const langfuse = data.export.destinations.find((d) => d.name === "langfuse");
  const outside = langfuse ?? data.export.destinations[0];
  const visible = showAll ? rows : rows.slice(0, 10);
  return (
    <>
      <div className="filter-row">
        <div className="filters" role="group" aria-label="Period">
          {RANGES.map((r) => <button key={r} className={days === r ? "on" : ""} aria-pressed={days === r} onClick={() => setDays(r)}>Last {r} days</button>)}
        </div>
        <span className="muted">One trace per turn. Each step is timed where it runs; nothing here is estimated.</span>
      </div>

      <div className={loading ? "dash-body loading" : "dash-body"}>
        <section className="tiles">
          <Tile label="Turns traced" value={String(t.count)} sub={t.spans_per_turn === null ? "none in this period" : `${t.spans_per_turn} steps per turn on average`} />
          <Tile label="Typical reply time" value={t.p50_ms === null ? "–" : ms(t.p50_ms)} sub="half of all turns were faster" />
          <Tile label="Slow reply time" value={t.p95_ms === null ? "–" : ms(t.p95_ms)} sub={t.max_ms === null ? "19 in 20 turns were faster" : `19 in 20 turns were faster; slowest ${ms(t.max_ms)}`} />
          <Tile label="Failed turns" value={String(t.errors)} sub={`${failedSteps} step${failedSteps === 1 ? "" : "s"} failed in all, some inside turns that still answered`} />
          <Tile label="Waited on the rate limit" value={ms(e.rate_limit_wait_seconds * 1000)} sub={`${e.rate_limit_waits} wait${e.rate_limit_waits === 1 ? "" : "s"}, ${e.retries} model call${e.retries === 1 ? "" : "s"} retried`} />
          <Tile label={langfuse ? "Sent to Langfuse" : "Sent to an outside tool"} value={data.export.enabled ? `${sent.toLocaleString("en-IN")} steps` : "Off"}
            sub={outside ? `${outside.host}: ${outside.state}` : "kept in this app only until keys are set"} />
        </section>

        <div className="grid">
          <Card wide title="Where the time goes" note="Every kind of step in this period, the ones that take the most time in total first. The bar is the typical run (the median); the thin line runs out to the time 19 in 20 runs stay under.">
            <KindLegend />
            <StepTable steps={data.steps} />
          </Card>

          <Card title="What went wrong, and what the app did about it" note="Counted from events recorded inside the steps.">
            <DataTable head={["Event", "Times"]} rows={[
              ["Model call failed and was tried again", e.retries],
              ["Call held back to stay under the rate limit", e.rate_limit_waits],
              ["Model sent an empty reply and was asked again", e.empty_replies_asked_again],
              ["Embedding failed, so the search used keywords only", e.keyword_only_searches],
              ...data.guard_flags.map((f): [string, number] => [`Answer guard stepped in: ${f.flag.replace(/_/g, " ")}`, f.count]),
            ]} />
          </Card>

          <Card title="Where traces are kept and sent" note="What is stored, for how long, and what leaves this app.">
            <dl className="setup">
              <div><dt>Stored in this app's database</dt><dd>{data.store.mode === "on" ? `${data.store.traces_stored.toLocaleString("en-IN")} traces` : "Tracing is switched off"}{data.store.oldest ? `, the oldest from ${dayLabel(data.store.oldest).toLowerCase()}` : ""}</dd></div>
              <div><dt>Kept for</dt><dd>{data.store.retention_days} days, or until the learner deletes the conversation</dd></div>
              <div><dt>Most kept per step</dt><dd>{data.store.most_characters_kept_per_step.toLocaleString("en-IN")} characters of input and of output</dd></div>
              <div><dt>Never kept</dt><dd>Resume text, the file's name, API keys, the jobs portal link</dd></div>
              {data.export.destinations.map((d) => (
                <div key={d.name}><dt>{d.name === "langfuse" ? "Langfuse" : "OpenTelemetry endpoint"} ({d.host})</dt>
                  <dd>{d.state}; {d.sent_spans.toLocaleString("en-IN")} steps sent, {ago(d.last_sent_seconds_ago)}{d.failed_requests > 0 ? `; ${d.failed_requests} request${d.failed_requests === 1 ? "" : "s"} failed` : ""}</dd></div>
              ))}
              {data.export.enabled
                ? <div><dt>What is sent</dt><dd>{data.export.content_sent ? "Steps with their input and output, emails and phone numbers masked" : "Names, timings, tokens and cost only"}{data.export.dropped > 0 ? `; ${data.export.dropped} dropped because the queue was full` : ""}</dd></div>
                : <div><dt>Outside tool</dt><dd>None. Set the Langfuse keys, or any OpenTelemetry endpoint, to send every trace there as well.</dd></div>}
            </dl>
          </Card>

          <Card wide title="Traces" note="Select a turn to see its steps on a timeline, with what each step was given and what it produced.">
            <div className="filters small" role="group" aria-label="Which traces">
              {ONLY.map((o) => <button key={o.key} className={only === o.key ? "on" : ""} aria-pressed={only === o.key} onClick={() => { setOnly(o.key); setShowAll(false); }}>{o.label}</button>)}
            </div>
            {rows.length === 0 ? <Empty>{only === "errors" ? "No turn failed in this period." : "No turns traced in this period yet."}</Empty> : (
              <div className="table-wrap">
                <table className="data rows traces">
                  <thead><tr><th>Turn</th><th>When</th><th>Outcome</th><th>Took</th><th>Steps</th><th>Model calls</th><th>Tokens</th><th>Cost</th></tr></thead>
                  <tbody>
                    {visible.map((r) => (
                      <tr key={r.id} tabIndex={0} onClick={() => onOpen(r.id)} onKeyDown={(ev) => ev.key === "Enter" && onOpen(r.id)}>
                        <td><strong>{r.kind === "maintenance" ? stepLabel(r.name) : r.asked || r.name}</strong><small>{[TRACE_KINDS[r.kind] ?? r.kind, r.kind === "maintenance" && r.asked, r.user && `${r.user}, ${r.email}`, r.tools.length > 0 && `used ${r.tools.join(", ")}`].filter(Boolean).join(" · ")}</small></td>
                        <td>{dayLabel(r.started_at)} {clock(r.started_at)}</td>
                        <td><Outcome row={r} />{r.failed_steps.length > 0 && r.status !== "error" && <small>{r.failed_steps.length} step{r.failed_steps.length === 1 ? "" : "s"} failed inside</small>}</td>
                        <td>{ms(r.duration_ms)}</td>
                        <td>{r.span_count}</td>
                        <td>{r.model_calls}</td>
                        <td>{tokens(r.tokens)}</td>
                        <td>{usd(r.cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {rows.length > 10 && <button className="ghost more" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show fewer" : `Show all ${rows.length} traces`}</button>}
          </Card>
        </div>
      </div>

      {traceId && <TraceDrawer id={traceId} onClose={() => onOpen(null)} />}
    </>
  );
}
