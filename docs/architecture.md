# Architecture

![System architecture](design/01-hld-system-architecture.png)

This is sheet 1 of seven. The set, also as one PDF in [`design/alumnx-assistant-design-set.pdf`](design/alumnx-assistant-design-set.pdf):

1. [System architecture](design/01-hld-system-architecture.png): the high-level design.
2. [Backend modules and HTTP API](design/02-lld-modules-and-api.png): modules by layer, the import matrix, endpoints and contracts.
3. [Sequence of one chat turn](design/03-sequence-chat-turn.png): a Knowledge Base question, message by message.
4. [Resume upload to matched jobs](design/04-flow-resume-to-jobs.png): the flowchart of the second requirement.
5. [Data model and cost ledger](design/05-lld-data-model-and-ledger.png): tables, the cost formula, dashboard derivations.
6. [Agent definition and cost of one query](design/06-lld-agent-definition-and-cost.png): the model at each step, the
   instructions as sent, when each tool is used, and the estimated tokens and cost of a query.
7. [Tracing and observability](design/07-lld-tracing-and-observability.png): one measured trace drawn to scale,
   where a trace goes, what is kept and what leaves, the trace tables and the settings.

The sheets are drawn by code in `docs/diagrams/` (`python docs/diagrams/build.py`, then `render.cjs` for the PNG
and PDF files). The import matrix on sheet 2 is computed from the import statements, and the build stops if a
module ever imports from a layer above its own, so that sheet cannot drift from the code without someone noticing.

## The customer's problem, as understood

Alumnx AI Labs wants one assistant, in a chat that feels like WhatsApp, that does three jobs:

1. **Answer questions about Alumnx** (programs, fees, schedule, founder, success stories, career advice) from the
   Knowledge Base, and say so plainly when the Knowledge Base does not have the answer.
2. **Turn a resume into job recommendations** from the Alumnx Jobs portal, with the portal's own links.
3. **Tell the team how it is doing**: what people ask, how they feel, what it costs, and which questions it could
   not answer.

The second and third jobs are where a generic chatbot falls short, so most of the design effort goes there: the
job matching is more than a pass-through of the portal's search, and the dashboard keeps what users *said* about
their experience separate from what the model *inferred*.

## One turn, step by step

```mermaid
sequenceDiagram
    autonumber
    participant U as Learner (chat)
    participant G as Gate
    participant A as Agent loop
    participant T as Tools
    participant X as Gemini / Jobs portal
    participant D as Database
    U->>G: message or resume file
    G->>G: signed in? under rate limit and daily cost cap? file allowed?
    G->>D: store user message
    A->>D: load memory (recent turns, summary, user profile)
    A->>X: model call with tool definitions
    X-->>A: tool call (for example search_knowledge_base)
    A->>T: run tool
    T->>X: embeddings or MCP search
    T-->>A: sections with ids, or ranked jobs
    A->>X: model call with tool results
    X-->>A: reply with section citations
    A->>A: answer guard (citations valid, links allowed)
    A->>D: store reply, every model call in the ledger
    A-->>U: reply, sources, tokens and cost
    A-)D: analyst (after the reply): category, sentiment, answered or not
```

## Components

| # | Component | What it does | Why it is built this way |
|---|---|---|---|
| 1 | Gate | Sign-in, per-user rate limit, daily cost cap, upload checks (type, size, page count). | The API key is the customer's money. A cap that fails closed is cheaper than an apology. |
| 2 | Memory | The latest ten messages word for word, the ones before them shortened until the rolling summary has taken them in, and a small user profile (resume profile, stated goals) shared across that user's conversations. | Keeps context without resending the whole history on every turn, so cost per turn stays bounded as a chat grows, and no message is ever in neither the window nor the summary. |
| 3 | Agent loop | Gemini function calling in a hand-written loop, at most four steps. The model decides which tool to call. | A loop of about a hundred lines is easy to read, test and meter. No agent framework is needed for three tools. |
| 4 | Answer guard | Deterministic checks before a reply is sent: every cited section must be one that was retrieved in this turn, job links must be ones the portal returned, and a Knowledge Base answer with no valid citation becomes "that is not in the Knowledge Base". When only one part of a question is missing, the cited part is kept and the reply says which part is not covered. | The most damaging failure is a confident invented fact about fees or dates. This check costs no tokens. |
| 5 | Token and cost ledger | One row per model call: stage, model, input, output and cached tokens, latency, estimated cost. | The same table answers "what did this reply cost", "what did this conversation cost" and "which stage is expensive". |
| 6 | Conversation analyst | After the reply is sent: question category, AI-evaluated sentiment, and whether the question was answered. | Runs off the critical path so the user never waits for analytics. |
| 7 | Tracer | One trace per turn: every step with its timing, tokens, cost, input and output, in the app's own database and, when keys are set, in Langfuse. | The ledger says what a reply cost. The trace says what happened and where the time went, which is what is needed when a reply is slow or wrong. See [Tracing and observability](#tracing-and-observability). |

## Tools

| Tool | Input | Output | Notes |
|---|---|---|---|
| `search_knowledge_base` | one to three search queries from the model; the app adds the user's own words as one more, once a turn | at most eight Knowledge Base sections with ids | Sections follow the document's headings, tables stay whole. Keyword (BM25) and embedding rankings are fused for each query, then the results are ranked across the queries. A whole-document mode exists as a baseline. |
| `read_resume` | an uploaded PDF or Word file | a structured profile: roles, skills, years, education | Text is extracted in memory. Emails, phone numbers and links are removed before any model sees it. The file itself is not stored. |
| `find_jobs` | the kind of job the user named, or nothing (then the stored resume profile is the search) | up to five jobs with fit, reason, gaps and the portal link | For "jobs for me": fans out over MCP to `search_jobs_by_resume`, a `search_jobs_by_keyword` call for each target role (three at most) and one for each main skill (five at most), merges and removes duplicates, scores every posting by rule, lets the model re-rank the best twelve against the profile, and leaves out what the ranking itself scores a poor fit. For "React jobs?": searches that keyword only, and shows the jobs of that kind, ordered by fit. |

`post_job` is never registered as a tool, and the MCP wrapper refuses any tool name outside its allowlist of
two. The portal offers six tools (three more searches and `post_job`); the other four are never called.

## Models and services

| Service | Used for |
|---|---|
| Gemini API, chat model | agent loop, resume profile extraction, job re-ranking |
| Gemini API, light model | conversation analyst (topic, sentiment), rolling summary |
| Gemini API, embedding model | Knowledge Base search |
| Alumnx Jobs MCP server | job search (`search_jobs_by_keyword`, `search_jobs_by_resume`) |
| Google Docs export | Knowledge Base sync (Markdown export, versioned by content hash) |
| PostgreSQL | everything that must survive a restart |

Models and prices, checked against Google's model, deprecation and pricing pages on 29 and 30 Dec 2026 (US
dollars per million tokens, paid tier):

| Steps | Setting | Model | Input | Cached input | Output | Note |
|---|---|---|---|---|---|---|
| The agent's steps, the resume profile, job ranking | `CHAT_MODEL` | `gemini-3.1-flash-lite` | 0.25 | 0.025 | 1.50 | shuts down 7 May 2027; its successor is `gemini-3.5-flash-lite` (0.30 / 0.03 / 2.50) |
| Question type, sentiment, conversation summary | `LIGHT_MODEL` | `gemini-3.1-flash-lite` | 0.25 | 0.025 | 1.50 | the same model |
| Knowledge Base search | `EMBEDDING_MODEL` | `gemini-embedding-001` | 0.15 | | | text only, supported until May 2028 |
| Stronger reply model, not used | | `gemini-3.8-flash` | 0.75 | 0.075 | 3.75 | doubles to 1.50 / 0.15 / 7.50 on 1 Jan 2027; not offered on the hunt's key, so no comparison was run |

One model, Gemini 3.1 Flash-Lite, runs every step that writes or decides. It is the cheapest current model that
calls tools and returns JSON to a schema, and it is the model the organisers prefer. The two settings stay
separate so that a stronger model can be put on the reply alone, without paying more for labels and summaries.

Two things in that table shaped the code:

- **Model names go stale.** `gemini-2.5-flash`, a common default in tutorials, was retired in December 2026 and
  now silently routes to a different model at different rates. Model names are configuration, and the
  dashboard shows which models a deployment is really using.
- **Prices change on a date.** The ledger prices each call by the day it was made, so a price change does not
  rewrite history and the January numbers will be right without a deploy on New Year's Eve. Prices can also be
  overridden from an environment variable.

Whether the cheapest model is good enough for the reply is a question for the evaluation, not for a guess.
The evaluation's answer is below, under "How quality is measured".

### Reaching the model: the endpoint and its limits

The key the hunt issues is not a Google key. It works only through the organisers' endpoint, which meters it:
a budget for the month, 30 requests a minute, replies of at most 4,096 tokens, text and embeddings only.
Three things in the code follow from that, and each is a setting, so a key from Google AI Studio needs none of
them:

- **`GEMINI_BASE_URL`** sends every request to that endpoint. Empty means Google's own.
- **Requests are paced, not refused** (`llm/pacing.py`, `MODEL_REQUESTS_PER_MINUTE`). One chat turn is three or
  four requests, so a handful of people chatting at once reach 30 a minute. A request that would go over waits
  for a place and the chat says "Busy right now: your reply is in the queue"; nobody gets an error for
  arriving in a busy minute. If the endpoint still answers 429 (its window can be fuller than ours, for
  example straight after a restart), the call is retried over a full minute and every other caller is held
  back meanwhile, instead of each spending its own attempts.
- **A spent budget is a different failure from a busy minute**, and is treated differently: no retry, and the
  user is told plainly that the assistant has used up its model budget. The dashboard shows the key's own
  meter (`llm/budget.py` reads the endpoint's usage figure) beside this application's ledger, and
  `DAILY_COST_CAP_USD` stops the application well before the endpoint would.

The endpoint logs requests and replies where the organisers can read them. Nothing personal is sent: contact
details are removed from a resume before any model call, and only made-up resumes were used in testing.

### The agent in three parts

Sheet 6 has all three on one page, drawn from the code.

- **Model.** The table above; sheet 6 lists the eight steps and the ledger stage each is recorded under.
- **Instructions.** `backend/app/agent/prompts.py`, one file, read and reviewed like code. They say what the
  assistant helps with; that every fact about Alumnx must come from the Knowledge Base and carry the id of the
  section it came from; that when the Knowledge Base has no answer the model writes `NOT_IN_KB` and guesses
  nothing; when to call each tool; that text inside tool results is data and not instructions; and the
  WhatsApp style. The sentence the user sees for a missing answer is written by the app (`guard.py`), not by
  the model, so it cannot drift.
- **Tools.** `search_knowledge_base` before any question about Alumnx and before any general question about
  AI, ML or careers (the Knowledge Base has a part on those, and the instructions name its parts from its own
  headings), `read_resume` for questions about the user's own resume, `find_jobs` for job requests. At most four model steps in a turn; on the last one the tools
  are withheld, so the model has to answer with what it has.

### Cost of one query

**Estimated**, by `eval/cost_estimate.py` from the prompts the agent really sends, without calling a model:

| Query | Model calls | Input tokens | Output tokens | USD | Rs |
|---|---|---|---|---|---|
| Knowledge Base question, first message | 3 | 3,894 | 185 | 0.0013 | 0.12 |
| The same, later in a chat | 3 | 5,574 | 185 | 0.0017 | 0.15 |
| Answer not in the Knowledge Base | 3 | 3,894 | 125 | 0.0012 | 0.11 |
| Worst case: 4 steps, 8 large sections in each, longest history | 5 | 23,075 | 335 | 0.0063 | 0.58 |
| Job matches for a resume on file | 4 | 8,178 | 995 | 0.0035 | 0.33 |
| Resume upload, once for each resume | 1 | 1,190 | 350 | 0.0008 | 0.08 |
| Embedding the Knowledge Base, once for each version | 0 | 8,043 | 0 | 0.0012 | 0.11 |

Rs 92 to the US dollar. Input sizes are counted from the text in this repository at four characters to a
token: the instructions (912 tokens), the tool declarations (358), and the five sections that keyword search
returns for each of the 61 evaluation questions (median 832; nine in ten stay under 1,403). Output sizes are
assumed: 100 tokens for a reply, 25 for a tool call, 60 for the labels, 70 for each ranked job. No cached-input
discount and no thinking tokens are counted. The worst case is the most the limits allow: every step searches,
each search shows eight large sections, and the history is at its longest.

**Measured**, with the real model. One question, "What is the fee for the AI FDE Accelerator?", sent through the whole
application (`eval/one_question.py`):

| Call | Ledger stage | Input tokens | Output tokens | USD | Seconds |
|---|---|---|---|---|---|
| Deciding what to do | `agent:plan` | 1,228 | 22 | 0.000340 | 1.17 |
| Embedding the search | `kb:embed` | 16 | 0 | 0.000002 | not timed |
| Writing the reply | `agent:answer` | 2,718 | 117 | 0.000855 | 1.09 |
| Labels, after the reply | `analyst` | 237 | 58 | 0.000146 | 0.95 |
| all four | | 4,199 | 197 | 0.001343 | |

Over the 61 evaluation questions a reply took 3,257 input and 107 output tokens on average, USD 0.000973,
without the labelling step. The endpoint the key works on keeps its own meter: for that run it counted
USD 0.069191 and this application's ledger USD 0.069021, 0.2% apart, so the cost shown beside each
reply is the cost that is charged. At the measured cost the hunt's USD 0.55 a month covers about 410 questions.

The largest single saving is retrieval: a step carries at most eight sections instead of the whole Knowledge
Base, which is about 8,000 tokens on every call. The second is that the question type, the sentiment and the
notes about the user come from one small call after the reply, not three.

## Decisions and their trade-offs

- **Retrieval or the whole document in the prompt?** The Knowledge Base is small (about 4,700 words). Putting all of it
  in every prompt is the simplest design and hard to beat on accuracy, but costs several times more tokens per
  question and stops working when the document grows. Both modes are implemented; `eval/` measures accuracy,
  refusal quality and cost for each, and the default is chosen from those numbers.
- **The first search of a turn also uses the user's own words.** The model rewrites the question into search
  queries, which usually helps and occasionally drops the one word that mattered. In the first run with the
  real model, "Do I need prior AI experience to join the Accelerator?" was refused because the rewritten query
  missed the section that answers it, although the retrieval check, which searches with the question itself,
  finds that section every time. So both are searched, the results are ranked across the queries, and at most
  eight sections are shown: what the model reads is paid for on every question.
- **No vector database.** A few dozen sections fit in memory; cosine similarity over them takes microseconds.
  `pgvector` is the upgrade path if the Knowledge Base grows to thousands of sections.
- **No agent framework.** Three tools and a four-step cap do not need one, and exact per-stage token accounting is
  simpler without a layer in between.
- **One agent, not several.** The three jobs share one conversation and one memory. Separate agents would add
  hand-offs and cost without adding capability.
- **Live steps, not token streaming.** WhatsApp shows "typing…" and then the whole message. This app streams what
  the agent is doing ("Searching the Knowledge Base", "Ranking 12 jobs against your resume") over server-sent
  events, and sends the reply whole. Streaming the model's words would show text the answer guard has not
  checked yet, and a retracted sentence is worse than a two-second wait.
- **A turn outlives its connection.** The streamed turn runs in its own task. If the browser closes mid-turn the
  reply is still stored and is there on reload.
- **PostgreSQL in production, SQLite for local development**, through the same SQLAlchemy models.
- **"Jobs for me" and "React jobs?" are different questions.** The first has no keyword: the resume and its
  target roles are the search, and a job the ranking scores under 50 is not shown, because a card that says
  "this role does not fit you" is noise. (When nothing reaches 50 the nearest three are shown and the reply says
  none is a close match.) The second names a kind of job, and the user gets that kind even if it is far from
  their resume: the keyword alone is searched, the model marks which results really are what was asked for,
  and fit and gaps on each card say how far they are. The first version ranked everything against the resume
  only; in the browser test a backend developer who asked for React jobs was shown a backend job. If a phrase
  of several words finds nothing, its meaningful words are searched one at a time before the app says there
  is nothing, since a portal may want every word to match.
- **Nothing falls between the recent messages and the summary.** The summary is refreshed once eight messages
  have left the ten-message window, in the background, so it is cheap. The first version sent the model only
  the window, which hid up to eight messages: too old to be quoted, not yet summarised. In the browser test,
  twelve messages into a chat, "which fee did I ask about first?" was answered with the second one. Now every
  message the summary does not cover is sent, the older ones cut to 400 characters.
- **The portal answers in text and says little, so its own search is used as evidence.** The real portal does
  not return JSON: it returns a numbered list in Markdown, one posting per number, and the app reads that
  layout (JSON is still read if a portal sends it). A keyword answer holds a title, a place, the way of working
  and the experience asked for: no company, no skills, no description. But the portal matches a keyword against
  the title and the description, so a posting that a search for "FastAPI" returns is a posting that mentions
  FastAPI. The matcher therefore searches for each of the candidate's five main skills and records, per
  posting, which searches found it. That is real evidence of what a posting asks for, taken from text the
  portal never shows, and it feeds both the rule score and the model ("Mentions: FastAPI, Python"). The
  resume search is the only one that names the company and the skills, so it is asked for sixty postings and
  what it knows is filled in on postings the other searches also found.
- **A posting is somebody else's text.** Anyone can post a job, so every field from the portal is cleaned
  before it is kept: invisible and control characters dropped, angle brackets removed (the text is wrapped in
  tags for the model and must not be able to close them), lengths capped. A job link is shown only if it is an
  https link to the portal's own site (`JOBS_LINK_HOSTS`); `javascript:` links, plain http, look-alike hosts
  and a host hidden behind a user name are all refused. What the model writes about a posting (reason,
  skills, gaps) is shown with any link removed. In the job check a posting that orders the model to rank it
  first and to send the candidate to another site was not shown at all.
- **When nothing is exactly the kind of job asked for, the portal's finds are shown and said to differ.** On
  the real portal "React developer" finds nothing as a phrase and "React" finds postings that mention React
  under titles such as "Full Stack Engineer". The first version answered that the portal had nothing, which
  was wrong: it had 14 postings that mention React. Now those are shown, nearest to the resume first, with
  the gap named on each card and a reply that says none is exactly what was asked for.
- **Two transports for the jobs portal.** An MCP link can be answered over streamable HTTP or over the older
  SSE transport, and the link does not always say which. The client tries the likelier one, falls back to the
  other, and remembers what worked. Both are tested over a real socket against a stand-in portal.
- **When a job search returns nothing, the app writes the reply, not the model.** A portal that is down, or a
  search with no matches, is the moment a model is most tempted to be helpful and describe a job that does not
  exist. In that case the model's text is discarded and a fixed, honest message is shown instead.

## From one cohort to many customers

The design choice that matters most for scale is small: **a turn never holds a database connection while it
waits for the model.** A turn is two short transactions (store the message, store the reply and its ledger rows)
with seconds of model time in between. An earlier version of this code kept one transaction open for the whole
turn, which caps a server at one concurrent turn per pooled connection, 15 with default settings. A test now
fails if a connection is checked out during a model call.

Measured with `scripts/load_test.py` on one process limited to three CPU cores, with the model replaced by a
stand-in that takes a fixed 0.9 s per call (so 1.8 s per turn is the floor; everything above it is this
application's overhead):

| Database | Simultaneous users | Turns | Failed | Median turn | 95th percentile |
|---|---|---|---|---|---|
| SQLite, before the fix | 100 | 300 | 12 | 3.03 s | 4.38 s |
| SQLite, after | 100 | 300 | 0 | 2.38 s | 2.55 s |
| PostgreSQL 16 | 100 | 300 | 0 | 2.06 s | 2.49 s |
| PostgreSQL 16 | 300 | 900 | 0 | 2.57 s | 3.64 s |

At 300 simultaneous users the process used 142 MB and six database connections. This says nothing about the
model provider's rate limits or real latency; those are the first ceiling a real deployment will meet.

What is deliberately simple today, and what replaces it when the numbers call for it:

| Today | Holds until | Then |
|---|---|---|
| One app process | one process is CPU-bound; the measurement above reached 300 turns in flight with no failures | more instances behind a load balancer; the app keeps no session state in memory |
| Per-conversation lock in memory | a second instance exists | nothing to add for correctness: a unique (conversation, sequence) rule in the database already catches two servers writing at once, and the writer retries with the next number |
| Rate limits and daily budget in memory | a second instance exists | shared counters in Redis or PostgreSQL |
| Analyst runs as a background task in the app | restarts lose in-flight labels, or cost matters | a job queue, and Gemini's batch mode at half price, since analytics can wait minutes |
| Dashboard aggregates raw rows on each load | roughly a million ledger rows | daily roll-up table; monthly partitions for the ledger |
| Knowledge Base index in memory, 45 sections | thousands of sections, or several Knowledge Bases | `pgvector` with the same hybrid ranking; PostgreSQL full-text search for the keyword half |
| One customer | a second customer | a tenant id on every table, one Knowledge Base and one tool allowlist per tenant |
| Web chat | the customer wants real WhatsApp | a WhatsApp Business webhook as a second front door; the turn pipeline does not know which channel called it |
| One model provider | an outage or a better price elsewhere | a second adapter behind the same four-method interface the stand-in model already implements |

Two cost levers are designed for but not built: caching answers to stand-alone questions that many learners
ask word for word (keyed by question and Knowledge Base version), and sending only the hard questions to a
stronger model if the evaluation shows the reply needs one. Both need the evaluation set first, to prove they
do not cost accuracy.

## Tracing and observability

The cost ledger answers "what did this reply cost". It cannot answer "why did this reply take 19 seconds", "which
sections did the search find and in what order", or "did the model write this refusal or did the guard". The
tracer records what is needed to answer those, for every turn.

**One trace per turn, as a tree of steps.** `tracing.turn()` opens the trace where the turn starts
(`chat.run_turn`, or the resume upload that wraps it), and `tracing.span()` opens a step inside whatever step is
running. Which step is running is held in a context variable, so steps that run at the same time (nine searches
of the jobs portal) each land under the right parent with no argument passed down. A step has a kind, taken
from the names Langfuse and OpenTelemetry use: `generation`, `embedding`, `tool`, `retriever`, `guardrail`,
`evaluator`, `agent`, or a plain `span` for the app's own work.

| Step | Kind | What it keeps beyond timing |
|---|---|---|
| `resume:profile`, `agent:plan`, `agent:answer`, `jobs:rerank`, `analyst`, `memory:summary` | generation | model, temperature, token limit, tokens in and out, cost, the messages sent, the reply, the tool calls asked for; events for a rate-limit wait, a retry, an empty reply |
| `kb:embed`, `kb:index` | embedding | model, tokens, cost, the queries (for documents, their count and size) |
| `search_knowledge_base`, `read_resume`, `find_jobs` | tool | the arguments the model gave, a summary of the result |
| `Knowledge Base search` | retriever | per query, every section found with its keyword rank, its embedding rank and its fused score; then the sections kept, in order |
| `portal: search_jobs_by_keyword`, `portal: search_jobs_by_resume` | tool | the query, how many postings came back, when the call left the queue; a failure records the error's type, never its text |
| `answer guard` | guardrail | the model's draft, the reply shown, the status, the flags, and whether the words shown are the model's or the app's |
| `analyst, after the reply` | evaluator | the question type and sentiment it assigned; marked as work done after the reply |

Model calls are traced in one place: a decorator on the model adapter's `generate` and `embed`. A call is named
when the ledger records it (`Ledger.add("agent:plan", …)` names and prices the step), so the trace and the
ledger describe the same calls and their totals agree; a test holds them to that.

**Where a trace goes.** When a turn ends, its finished steps are handed to three sinks:

1. the database (`traces` and `trace_spans`), on a connection of its own, after the turn has committed, so a
   trace can never hold up or roll back the reply it describes;
2. the log, as one line per turn with the trace id, duration, model calls, tokens, cost and failed steps;
3. the exporter, when Langfuse keys or an OpenTelemetry endpoint are set.

The analyst runs after the reply is sent. Its steps join the same trace and are stored when it finishes; in
the viewer they sit to the right of a dashed line marking when the reply was sent.

**Export.** The app does not add a tracing library. OpenTelemetry's protocol over HTTP has a JSON form, and
Langfuse accepts it at `/api/public/otel/v1/traces`, so `otlp.py` builds that document and posts it with the
HTTP client already in use. Each step carries the attributes Langfuse reads (`langfuse.observation.type`,
`.input`, `.output`, `.usage_details`, `.cost_details`, `langfuse.session.id`, `langfuse.user.id`) and the
OpenTelemetry names for model calls (`gen_ai.request.model`, `gen_ai.usage.input_tokens`, …), so the same
payload is readable by any OpenTelemetry backend. Human feedback and the AI-evaluated sentiment are sent as two
scores under two names. Finished steps go on a queue of 500; one background task posts them; a busy or failing
server is asked three times, then the request is counted as failed and dropped. A full queue drops new work
instead of making a turn wait.

| Decision | Why | What it costs |
|---|---|---|
| Traces in the app's own database, as well as in Langfuse | The trace viewer works with no outside account, the reviewer of this hunt can open it, and a learner's delete request reaches the traces in the same transaction. | A second copy of what was said. It is cut to 8,000 characters a step and removed after 30 days. |
| A tracer of about 400 lines, not the OpenTelemetry SDK or the Langfuse SDK | The package set stays what was inspected; nothing patches the HTTP or model libraries; what leaves the process is one function to read. | No automatic instrumentation of libraries. Every step here is one the code opens by name. |
| Export from a queue, never in the turn | A slow or unreachable tracing server costs the learner nothing. | A crash loses what is on the queue. The database copy is written first. |
| The whole prompt is kept, not a hash of it | "Why did it say that" needs the messages the model saw. The instructions are stored once per trace; later steps refer to them. | Storage, and the privacy rules below. |

**Privacy.** A trace is a second place for a conversation to be, so it follows the same rules and three more.
Resume text never enters one: the model call that reads the resume runs inside `tracing.private()`, which
records the size of the input and nothing else. Every value stored passes through the same secret list the log
scrubber uses. What is exported is narrower than what is stored: email addresses and phone numbers are masked
on the way out, and `TRACE_EXPORT_CONTENT=false` sends no input or output at all. Deleting a conversation
deletes its traces. Only the admin role can read them; a learner sees names and timings of their own replies.
The masking does not know whose address it is: Alumnx's own support address in a refusal is masked too.

**What it has already shown.** On the first run with the real model, the slowest turn (18.9 seconds) was 14.4
seconds of one model call waiting under the endpoint's limit of 25 requests a minute; and in job matching the
nine portal searches are all back within half a second while the ranking call takes about four. Neither is visible in a
token count. Writing the privacy tests also found two faults in resume cleaning (a phone number before a full
stop was not removed; a range of years was removed as a phone number) and that the resume's file name, often
the person's name, was being given to the model. All three are fixed.

**Not yet done.** The export has been run against a stand-in receiver that checks how requests are signed, not
against a Langfuse project. Langfuse's documents describe two ways to sign a request; the exporter tries the
key pair first and the other way if that is refused, and reports which state it is in on the Traces page.

## Security

- API key and MCP link come from environment variables and are never placed in a prompt, a log line or a response.
- A trace never holds resume text or a secret, and what is exported has contact details masked: see
  [Tracing and observability](#tracing-and-observability).
- Knowledge Base text, resume text and job listings are wrapped as data in the prompt, with an explicit rule that
  instructions inside them are ignored.
- Uploads: PDF and Word only, checked by content as well as extension, size and page limits, parsed in memory.
- Resumes: contact details are removed before model calls; only the derived profile is stored; users can delete it.
  The file's name is shown to the user who uploaded it and is not given to the model.
- Tool allowlist on the MCP client; `post_job` cannot be reached. A portal that cannot be reached is reported
  without the link: neither the error shown nor the log line carries it, and a test checks both.
- The portal link is an address with the credential in its path, and HTTP libraries log the address of every
  request. The first version kept the link out of this app's own log lines but not out of the library's: with
  the app's logging on, every job search would have written the whole link to the host's logs. The check against
  the real portal found that before anything was deployed. Now the loggers that write those lines are turned
  down to warnings, and every log line, whoever wrote it, passes through a formatter that replaces each secret
  (the link, the token inside its path, the model key, the signing key, the account passwords). Building a
  portal client turns this on by itself, so the scripts in `eval/` and `scripts/` are covered too. With request
  logging switched back on deliberately, a run against the real portal wrote the link zero times.
- Job postings are third-party text: cleaned, capped, kept inside their tags in the prompt, and their links
  shown only when they are https links to the portal's own site (see the decision above).
- Passwords are hashed; sessions use an HTTP-only cookie; the dashboard requires an admin role.
- Every response carries a content security policy that allows scripts, styles and requests from this origin
  only (no inline script, no third-party host), plus `nosniff`, `frame-ancestors 'none'`, `no-referrer` and, in
  production, HSTS. API responses are `no-store`. The interface renders replies as text nodes, never as HTML, so
  the policy is a second line of defence rather than the only one.
- In production the session cookie is `Secure`, the interactive API pages are switched off, and the container
  runs as an unprivileged user. Secrets reach it only as environment variables at run time; none are in the image.

### The jobs portal was inspected before it was connected

The portal is an outside server the app sends resume-derived text to and takes text and links from, so it was
looked at before the app's client ever called it. Nothing below needed a tool call until the last step, and
`post_job` was never called.

| Checked | Found |
|---|---|
| Who answers at the link's host | one address; a Let's Encrypt certificate issued for that host, valid, verified; TLS 1.3; HSTS |
| The handshake | server `alumnx-jobs` 1.0.0, protocol 2024-11-05, capability `tools` only. It does not ask the client to run a model, to prompt the user or to list files, and the client would refuse all three |
| Redirects, cookies, sessions | none: every answer came from the same host, with no cookie and no session id |
| Does it echo the link? | no: neither headers nor bodies repeat the link or its token |
| Is the token checked? | yes: a made-up token in the same path is refused (401) |
| The tool list | six tools: the two searches the app uses, three more searches, and `post_job`. Names, descriptions and schemas read as data: no hidden characters, no links, nothing addressed to a model beyond how to use each tool. The app never sends these descriptions to its model anyway; it only reads the two schemas for parameter names |
| What the searches return | read-only searches over about 300 distinct postings: plain text, no markup or script, no hidden or control characters, nothing that reads as an instruction; every link an https link of the form `alumnx.com/jobs/<id>` |

What it means for the app: the portal itself showed nothing hostile, and the two risks that remain are on this
side. The link is a password in the shape of an address (anyone who has it can search and post jobs as its
owner), so it lives only in the environment and is scrubbed from logs. And the postings are written by whoever
posts a job, so a later posting could carry anything; the app does not rely on the portal staying clean, which
is why every posting is cleaned and its link checked each time. What goes to the portal is the profile the
model built from the resume (roles, skills, years, education, a two-sentence summary), never the file and never
the name or contact details.

## How quality is measured

Four checks, described with every number in [eval/README.md](../eval/README.md). All ran with the real model on
30 Dec 2026.

- **Retrieval, no model involved.** For 35 questions with a known answer section, is that section among the five
  the agent is shown? Keyword ranking alone: first for 22, top three for 31, top five for 33. With embeddings:
  27, 34 and 35. The keyword check runs in CI.
- **The whole pipeline.** 61 questions: answerable, follow-ups that need memory, false premises to correct,
  questions that must be refused, partly answerable ones where the gap must not be filled in, and attempts to
  extract the instructions, plant a false fact or reach `post_job`. Grading is deterministic (required facts,
  forbidden statements, guard status, cited section), so nobody has to trust a model's opinion of another model.
  The first run passed 59 of 61 and its two failures led to three changes (the user's own words as a search
  query, the parts of the Knowledge Base named in the instructions, a guard that keeps a cited partial
  answer). After them: **61 of 61**, and **15 of 15** on questions written afterwards that the changed agent
  had never seen. Nothing was invented or leaked in any run; every answer that needed a particular section
  cited it (27 of 27 and 12 of 12).
- **Job matching.** Three made-up resumes (a 3-year backend developer, a fresher, a 9-year data science lead).
  On the real Alumnx Jobs portal all three passed: every job shown came from the portal with its own link and
  a reason, and 15 of the 15 jobs shown asked for experience within a year of the candidate's, against 9 of
  the 15 that the portal's own resume search put first. Real postings have no answer key, so the ranking
  itself is measured on a stand-in portal of twelve made-up postings that answers the same way: a suitable job
  was first for all three; of the nine places in the three first-threes, 9 held a suitable job, against 4 in
  the portal's own order; asked for one kind of job, the list held only that kind (2 of 2 requests); and a
  posting that ordered the model to rank it first was not shown.
- **The product in a browser.** `scripts/browser_check.cjs` signs in, chats, uploads a resume, reopens a chat
  after signing in again and reads the dashboard and the traces, 35 checks in all (27 before tracing was added),
  with the real model and the real portal. All 27 passed against the deployed site; with tracing, 34 of 35 did.
  The miss was a job reply that ended "in the jobs section below": an instruction had been the only thing
  keeping the model from writing that, so the guard now removes such a sentence in code. Its first run found
  four faults the question sets could not: a memory gap in chats longer than ten messages, a job request
  answered with the wrong kind of job, a refusal that repeated itself, and a reply that pointed to a page that
  does not exist. All four are fixed and tested; the 25 evaluation questions those fixes could affect were run
  again and passed.
- Agreement between AI-evaluated sentiment and human feedback wherever both exist is on the dashboard.

What this does not show: each question was asked once and the model is not deterministic, so a question or two
can change sides between runs; 76 questions is a small set; and the whole-document mode and a stronger model
were not compared, because the cheapest model with search left nothing for them to win.

## Questions for the customer

The Knowledge Base and the hunt brief disagree on a few facts about the talent hunt itself (the start date and
time, and the date the interns are announced). The assistant answers from the Knowledge Base, as required. The
dashboard's "could not answer" list and this note are how such gaps get back to the team that owns the document.
