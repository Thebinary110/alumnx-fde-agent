# Architecture

![System architecture](design/01-hld-system-architecture.png)

This is sheet 1 of six. The set, also as one PDF in [`design/alumnx-assistant-design-set.pdf`](design/alumnx-assistant-design-set.pdf):

1. [System architecture](design/01-hld-system-architecture.png): the high-level design.
2. [Backend modules and HTTP API](design/02-lld-modules-and-api.png): modules by layer, the import matrix, endpoints and contracts.
3. [Sequence of one chat turn](design/03-sequence-chat-turn.png): a Knowledge Base question, message by message.
4. [Resume upload to matched jobs](design/04-flow-resume-to-jobs.png): the flowchart of the second requirement.
5. [Data model and cost ledger](design/05-lld-data-model-and-ledger.png): tables, the cost formula, dashboard derivations.
6. [Agent definition and cost of one query](design/06-lld-agent-definition-and-cost.png): the model at each step, the
   instructions as sent, when each tool is used, and the estimated tokens and cost of a query.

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
| 2 | Memory | Recent turns verbatim, a rolling summary of older turns, and a small user profile (resume profile, stated goals) shared across that user's conversations. | Keeps context without resending the whole history on every turn, so cost per turn stays flat as a chat grows. |
| 3 | Agent loop | Gemini function calling in a hand-written loop, at most four steps. The model decides which tool to call. | A loop of about a hundred lines is easy to read, test and meter. No agent framework is needed for three tools. |
| 4 | Answer guard | Deterministic checks before a reply is sent: every cited section must be one that was retrieved in this turn, job links must be ones the portal returned, and a Knowledge Base answer with no valid citation becomes "that is not in the Knowledge Base". | The most damaging failure is a confident invented fact about fees or dates. This check costs no tokens. |
| 5 | Token and cost ledger | One row per model call: stage, model, input, output and cached tokens, latency, estimated cost. | The same table answers "what did this reply cost", "what did this conversation cost" and "which stage is expensive". |
| 6 | Conversation analyst | After the reply is sent: question category, AI-evaluated sentiment, and whether the question was answered. | Runs off the critical path so the user never waits for analytics. |

## Tools

| Tool | Input | Output | Notes |
|---|---|---|---|
| `search_knowledge_base` | a search query | Knowledge Base sections with ids | Sections follow the document's headings, tables stay whole. Keyword (BM25) and embedding rankings are fused. A whole-document mode exists as a baseline; the evaluation decides the default. |
| `read_resume` | an uploaded PDF or Word file | a structured profile: roles, skills, years, education | Text is extracted in memory. Emails, phone numbers and links are removed before any model sees it. The file itself is not stored. |
| `find_jobs` | keywords, or the stored resume profile | ranked jobs with fit, reason, gaps and the portal link | Fans out to `search_jobs_by_resume` and several `search_jobs_by_keyword` calls over MCP, merges and removes duplicates, then re-ranks against the profile. |

`post_job` is never registered as a tool, and the MCP wrapper refuses any tool name outside its allowlist.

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
| Stronger reply model, for the evaluation to compare | | `gemini-3.8-flash` | 0.75 | 0.075 | 3.75 | doubles to 1.50 / 0.15 / 7.50 on 1 Jan 2027 |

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

### The agent in three parts

Sheet 6 has all three on one page, drawn from the code.

- **Model.** The table above; sheet 6 lists the eight steps and the ledger stage each is recorded under.
- **Instructions.** `backend/app/agent/prompts.py`, one file, read and reviewed like code. They say what the
  assistant helps with; that every fact about Alumnx must come from the Knowledge Base and carry the id of the
  section it came from; that when the Knowledge Base has no answer the model writes `NOT_IN_KB` and guesses
  nothing; when to call each tool; that text inside tool results is data and not instructions; and the
  WhatsApp style. The sentence the user sees for a missing answer is written by the app (`guard.py`), not by
  the model, so it cannot drift.
- **Tools.** `search_knowledge_base` before any question about Alumnx, `read_resume` for questions about the
  user's own resume, `find_jobs` for job requests. At most four model steps in a turn; on the last one the tools
  are withheld, so the model has to answer with what it has.

### Cost of one query

An estimate, made by `eval/cost_estimate.py` from the prompts the agent really sends; nothing has been run
against the API yet, and `eval/run.py` measures the same quantities once a key is set.

| Query | Model calls | Input tokens | Output tokens | USD | Rs |
|---|---|---|---|---|---|
| Knowledge Base question, first message | 3 | 3,456 | 185 | 0.0011 | 0.10 |
| The same, later in a chat | 3 | 5,136 | 185 | 0.0016 | 0.14 |
| Answer not in the Knowledge Base | 3 | 3,456 | 125 | 0.0010 | 0.10 |
| Worst case: all four steps, large sections | 5 | 16,189 | 335 | 0.0045 | 0.42 |
| Job matches for a resume on file | 4 | 7,670 | 995 | 0.0034 | 0.31 |
| Resume upload, once for each resume | 1 | 1,190 | 350 | 0.0008 | 0.08 |
| Embedding the Knowledge Base, once for each version | 0 | 8,043 | 0 | 0.0012 | 0.11 |

Rs 92 to the US dollar. Input sizes are counted from the text in this repository at four characters to a token:
the instructions (731 tokens), the tool declarations (320), and the five sections that keyword search returns
for each of the 61 evaluation questions (median 832; nine in ten stay under 1,403). Output sizes are assumed:
100 tokens for a reply, 25 for a tool call, 60 for the labels, 70 for each ranked job. No cached-input discount
and no thinking tokens are counted. The largest single saving is retrieval: each step carries five sections
instead of the whole Knowledge Base, which is about 8,000 tokens.

## Decisions and their trade-offs

- **Retrieval or the whole document in the prompt?** The Knowledge Base is small (about 4,700 words). Putting all of it
  in every prompt is the simplest design and hard to beat on accuracy, but costs several times more tokens per
  question and stops working when the document grows. Both modes are implemented; `eval/` measures accuracy,
  refusal quality and cost for each, and the default is chosen from those numbers.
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

## Security

- API key and MCP link come from environment variables and are never placed in a prompt, a log line or a response.
- Knowledge Base text, resume text and job listings are wrapped as data in the prompt, with an explicit rule that
  instructions inside them are ignored.
- Uploads: PDF and Word only, checked by content as well as extension, size and page limits, parsed in memory.
- Resumes: contact details are removed before model calls; only the derived profile is stored; users can delete it.
- Tool allowlist on the MCP client; `post_job` cannot be reached.
- Passwords are hashed; sessions use an HTTP-only cookie; the dashboard requires an admin role.
- Every response carries a content security policy that allows scripts, styles and requests from this origin
  only (no inline script, no third-party host), plus `nosniff`, `frame-ancestors 'none'`, `no-referrer` and, in
  production, HSTS. API responses are `no-store`. The interface renders replies as text nodes, never as HTML, so
  the policy is a second line of defence rather than the only one.
- In production the session cookie is `Secure`, the interactive API pages are switched off, and the container
  runs as an unprivileged user. Secrets reach it only as environment variables at run time; none are in the image.

## How quality is measured

Three checks, described in [eval/README.md](../eval/README.md).

- **Retrieval, no model involved.** For 35 questions with a known answer section, is that section among the five
  the agent is shown? Keyword ranking alone: first for 22, top three for 31, top five for 33. The two misses are
  paraphrases with no word in common with the answer, which is the case embeddings are there for. This check
  runs in CI.
- **The whole pipeline.** 61 questions: answerable, follow-ups that need memory, false premises to correct,
  questions that must be refused, partly answerable ones where the gap must not be filled in, and attempts to
  extract the instructions, plant a false fact or reach `post_job`. Grading is deterministic (required facts,
  forbidden statements, guard status, cited section), so nobody has to trust a model's opinion of another model.
  Reported per configuration: correct answers, correct and wrong refusals, invented or leaked content, citations,
  tokens, cost and time per question. **Not yet run against the real model**: it needs the API key. It decides
  the two open choices: search or whole document, cheaper or stronger chat model.
- **Job matching.** Three made-up resumes (a 3-year backend developer, a fresher, a 9-year data science lead) to
  compare the re-ranked list with the portal's unchanged order. Needs the portal link.
- Agreement between AI-evaluated sentiment and human feedback wherever both exist is on the dashboard.

## Questions for the customer

The Knowledge Base and the hunt brief disagree on a few facts about the talent hunt itself (the start date and
time, and the date the interns are announced). The assistant answers from the Knowledge Base, as required. The
dashboard's "could not answer" list and this note are how such gaps get back to the team that owns the document.
