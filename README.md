# Alumnx AI Labs assistant

A WhatsApp-style web chat for Alumnx AI Labs with one AI agent behind it. The agent

1. answers questions from the Alumnx Knowledge Base, cites the section it used, and says so when the answer is
   not there,
2. reads an uploaded resume (PDF or Word) and recommends jobs from the Alumnx Jobs portal over MCP, re-ranked
   against the resume with a reason and the gaps for each,
3. records tokens and estimated cost for every model call, by stage, per reply and per conversation, and
4. feeds an analytics dashboard: question types, satisfaction (human feedback and AI-evaluated, kept apart),
   cost, and the questions the Knowledge Base could not answer, and
5. keeps a trace of every turn: each step with its timing, tokens, cost, and what it was given and produced,
   shown on a timeline in the dashboard and sent to Langfuse as OpenTelemetry.

Built for the Alumnx AI FDE Talent Hunt.

| | |
|---|---|
| **Live app** | **https://alumnx-assistant.onrender.com** |
| **Walkthrough video** | [preview and file below](#walkthrough-video): 2 min 45 s, MP4, captioned, no voice; ends with the traces |
| **Design set** | [seven sheets in one PDF](docs/design/alumnx-assistant-design-set.pdf) |
| **Tracing and observability** | [what is traced, where to see it, what stays private](#tracing-and-observability) |
| **Architecture and decisions** | [docs/architecture.md](docs/architecture.md) |
| **What was measured** | [Results](#results) below; the method and every failure along the way in [eval/README.md](eval/README.md) |

## Walkthrough video

[![Twelve moments from the walkthrough video on a loop: a Knowledge Base answer with its sources, a refusal, a resume turned into ranked jobs, memory across conversations, the dashboard, the traces](docs/video/alumnx-assistant-walkthrough-preview.gif)](docs/video/alumnx-assistant-walkthrough.mp4?raw=true)

The picture is a preview: twelve moments from the video, two seconds each. Select it for the video itself,
[alumnx-assistant-walkthrough.mp4](docs/video/alumnx-assistant-walkthrough.mp4?raw=true) (2 min 45 s, 1280 x 720,
captioned, no voice, 5.5 MB). GitHub does not play a video file that is kept in a repository, so the link
downloads it.

## Try the live app

Open https://alumnx-assistant.onrender.com. It runs on a free host that puts the app to sleep after 15 idle
minutes, so the first page after a pause takes about a minute to appear. After that it responds normally.

**Getting in.** Use a test login, or make an account of your own.

| | Email | Password | Opens |
|---|---|---|---|
| Learner, test login | `demo@example.org` | `RL5lbdg-4ur8Tg` | the chat |
| Admin, test login | `admin@example.org` | `4wyaBO-hCfdOERTs` | the chat, the analytics dashboard and the traces |
| Your own account | any email address | 8 characters or more | the chat. Choose *Create account* on the first screen and give a name; no email is sent |

The two test logins exist only on this demo and everyone who reads this page shares them, so type nothing
personal there: whoever signs in as the admin can read every conversation and its trace. They are logins to the
demo, not keys. The model key and the jobs portal link are held only in the host's environment and are not in
this repository.

| Do this | What it shows |
|---|---|
| Ask `What is the fee for the AI FDE Accelerator?` | An answer from the Knowledge Base, with the sections it came from |
| Select the token count under the reply | Tokens and cost of that reply, stage by stage, the steps the agent took, and a timeline of where the time went |
| Ask `What is the refund policy if I drop out in week two?` | The Knowledge Base does not say, and the assistant says so instead of guessing |
| Attach a resume with the paperclip (three made-up ones are in [eval/resumes/](eval/resumes/)) | Jobs from the Alumnx Jobs portal ranked against the resume: fit, reason, matched skills, gaps, and the portal's own link |
| Ask `Any remote jobs?` | Only that kind of job, ordered by fit |
| Rate a reply, then start a new chat and ask `From what you know about me, which of your programs suits me?` | Feedback, and memory that carries across conversations and sessions |
| Sign in as the admin and select *Analytics dashboard* above the chat list | Question types, questions the Knowledge Base could not answer, satisfaction from people and from AI kept apart, tokens and cost by stage |
| In the dashboard, select *Traces*, then any turn in the list | How long each kind of step takes, what went wrong and how often, and for one turn every step on a timeline: the prompt, the reply, the sections the search found and how each ranked, the guard's verdict |

| Jobs from the real portal, ranked against a resume | What one reply cost, stage by stage |
|---|---|
| ![Job cards with fit, reason, matched skills, gaps and the portal link](docs/screenshots/chat-job-cards.png) | ![Usage panel: tokens and cost by stage for one reply](docs/screenshots/chat-usage-panel.png) |

![Analytics dashboard: question types, unanswered questions, human feedback and AI-evaluated sentiment side by side, tokens and cost per day](docs/screenshots/dashboard.png)

The three pictures are from the browser check run against the deployed site on 30 Dec 2026, with a made-up
resume. That check rates one reply Happy and a later one Not happy, which is what the dashboard shows.

## Tracing and observability

Every turn leaves one **trace**: a tree of timed steps, from the message arriving to the analytics that run
after the reply. Nothing is sampled and nothing is estimated; each step is timed where it runs.

This is the trace of one resume upload on 30 Dec 2026, with the real model and the real jobs portal
(27 steps, 8.29 seconds). Its names and timings are in
[`eval/results/trace-resume-upload.json`](eval/results/trace-resume-upload.json), and
[sheet 7 of the design set](docs/design/07-lld-tracing-and-observability.png) draws it to scale:

```
resume upload                                   8.29 s
├─ read the file                                 99 ms
├─ remove contact details                        <1 ms   guard
├─ resume:profile                               1.72 s   model call; its input, the resume text, is not kept
├─ store the profile                              2 ms
├─ load the conversation                          1 ms
├─ agent loop                                   6.46 s
│  ├─ agent:plan                                597 ms   model call: decides to search for jobs
│  ├─ find_jobs                                 5.13 s   tool
│  │  ├─ portal: connect and list tools         790 ms
│  │  ├─ portal: search_jobs_by_resume          204 ms   MCP call
│  │  ├─ portal: search_jobs_by_keyword     246–445 ms   8 MCP calls, side by side with the one above
│  │  ├─ merge the searches                      <1 ms
│  │  ├─ score by rules                           7 ms
│  │  └─ jobs:rerank                            3.88 s   model call
│  └─ agent:answer                              730 ms   model call
├─ answer guard                                   3 ms   guard: what the user sees is decided here
├─ store the reply                                4 ms
└─ analyst, after the reply                     916 ms   runs after the reply was sent
   └─ analyst                                   904 ms   model call: question type, sentiment
```

**What a step records.** Its name and kind (model call, embedding, tool, search, guard, evaluation, the app's
own step), when it started and how long it took, whether it failed and why, and what it was given and what it
produced. A model call also records the model, its settings, the tokens in and out, the cost, and things that
happened on the way: a wait for the rate limit, a retry, an empty reply asked again. A Knowledge Base search
records every section it found with its place in the keyword ranking and in the embedding ranking. The guard
records the model's draft, the reply that was shown, and whether the words are the model's or the app's.

**Where to see it.**

| Place | What is there |
|---|---|
| *Traces* in the dashboard (admin) | Reply times (typical, and the time 19 in 20 turns stay under), every kind of step with the same two numbers, how often anything failed, retries and rate-limit waits, and the list of turns: latest, failed or slowest |
| One trace (select a turn) | The steps on a timeline, and for the selected step its timing, tokens, cost, prompt and reply. Its address (`#/traces/<id>`) can be sent to a colleague |
| *How this reply was made* in the chat (the learner) | The same timeline for their own reply: names and timings only |
| The log | One line per request and one per turn, each with a request id (also returned as `X-Request-ID`) and the trace id. `LOG_FORMAT=json` writes one JSON object per line |
| Langfuse, or any tool that accepts OpenTelemetry | The same traces, sent as they finish |

| Every kind of step, with its typical time and the slow end | One upload on a timeline |
|---|---|
| ![Traces page: reply times, time by kind of step, rate-limit waits](docs/screenshots/traces.png) | ![One trace: 27 steps of a resume upload on a timeline](docs/screenshots/trace-waterfall.png) |

| A search step: each section found, with its keyword rank and embedding rank | The step that read the resume kept none of it |
|---|---|
| ![Step detail of a Knowledge Base search with ranks per hit](docs/screenshots/trace-step.png) | ![Step detail saying the resume text was not kept](docs/screenshots/trace-resume-withheld.png) |

The pictures are from an earlier run the same day (that upload took 11.1 s), on a copy of the app on one
machine. Its export went to a stand-in receiver on the same machine (`127.0.0.1`), which is why the page says
Langfuse is connected there.

**What the first runs showed.** Two things the token ledger could not:

- The slowest turn took 18.9 seconds. Its trace shows that 14.4 of them were one model call waiting its turn
  under the endpoint's limit of 25 requests a minute. The model itself answered in about two seconds.
- In job matching, the nine searches of the portal run side by side and are all back in under half a second.
  The model call that ranks the results takes about four seconds (3.88 s in the trace above), so that is the
  step to change to make matching faster.

**Langfuse.** Set three variables and every trace is also sent to a Langfuse project:

```bash
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com     # or https://us.cloud.langfuse.com, or your own
```

There, a turn is a trace, the conversation is its session, and each step arrives as the matching kind of
observation (generation, embedding, tool, retriever, guardrail, evaluator, agent) with its model, tokens and
cost. A rating a learner gives becomes the score `user_feedback`; the sentiment the analyst infers becomes
`ai_sentiment`. They are two scores under two names, as they are two columns in the dashboard. A trace in the
dashboard then carries an *Open in Langfuse* link.

No tracing library is added for this. OpenTelemetry's HTTP protocol has a JSON form, so the app builds that
document itself and posts it with the HTTP client it already has
([`backend/app/otlp.py`](backend/app/otlp.py)). `OTEL_EXPORTER_OTLP_ENDPOINT` sends the same traces to any other
tool that accepts OpenTelemetry. Sending never holds up a reply: finished steps go on a queue, one background
task posts them, a failed request is retried twice and then counted and dropped, and the dashboard shows the
state of the connection.

**What stays private.**

| | In the app's own database | Sent to Langfuse |
|---|---|---|
| Resume text | never kept: the step records its size only | never sent |
| The resume's file name | not kept, and no longer given to the model either | never sent |
| API keys, the jobs portal link | replaced with `[redacted]` before anything is stored | never sent |
| Email addresses and phone numbers in messages | kept, as in the conversation itself | masked |
| What was asked and answered | kept, cut to 8,000 characters a step | sent; `TRACE_EXPORT_CONTENT=false` sends names, timings, tokens and cost only |
| How long | 30 days (`TRACE_RETENTION_DAYS`), or until the learner deletes the conversation | by the Langfuse project's own settings |

Only the admin can read traces. A learner sees the timeline of their own replies, without prompts.

**What was checked, and what was not.** 29 tests cover the tree of steps, failures, the privacy rules, access,
retention and the export. On the run above, the 110 steps stored were the 110 steps sent, with 10 scores, in 28
requests that were each signed correctly; the database, the exported requests and the log were each searched for the model key, the portal
link, the resume's name, email, phone number and file name, and none was found. The export has been run against
a stand-in receiver that checks how requests are signed. It has **not** yet been run against a Langfuse
project: that needs the project's keys.

The browser check was then run against the deployed site, on PostgreSQL: eight turns left eight traces, the
resume upload was one trace of 27 steps, the step that read the resume held none of its text, and the host's
log (searched for the same things) held none of them, with the trace id on the line of every turn. That run
passed 34 of its 35 checks. The miss was not in tracing: a job reply ended "check out these opportunities in
the jobs section below", and the app has no jobs section. The instructions already said not to write that;
the answer guard now removes such a sentence in code, and the trace of a turn shows when it did.

Writing these tests found two older faults in how a resume is cleaned before the model reads it, both fixed:
a phone number followed by a full stop was not removed, and a range of years such as `2019 - 2023` was removed
as if it were a phone number.

## Design

![System architecture](docs/design/01-hld-system-architecture.png)

The full design set is seven sheets, also as one PDF: [`docs/design/alumnx-assistant-design-set.pdf`](docs/design/alumnx-assistant-design-set.pdf).
The sheets are drawn by code from the application itself (`docs/diagrams/build.py`), so the instructions, the
import matrix and the measured costs on them cannot drift from what runs. Building them stopped when tracing
was added, as it is meant to: the modules sheet refuses to build while a module is missing from it.

| Sheet | What it shows |
|---|---|
| [1. System architecture](docs/design/01-hld-system-architecture.png) | High-level design: users, the parts inside the one container, the three outside services, the database |
| [2. Backend modules and HTTP API](docs/design/02-lld-modules-and-api.png) | Low-level design: every module by layer, an import matrix computed from the code, the 26 endpoints, the tool and event contracts |
| [3. Sequence of one chat turn](docs/design/03-sequence-chat-turn.png) | A Knowledge Base question, message by message, from the browser to the stored and checked reply |
| [4. Resume upload to matched jobs](docs/design/04-flow-resume-to-jobs.png) | Flowchart: the checks that can stop an upload, and how the job cards are chosen |
| [5. Data model and cost ledger](docs/design/05-lld-data-model-and-ledger.png) | Low-level design: the eight tables of the product, the cost formula, where each dashboard number comes from |
| [6. Agent definition and cost of one query](docs/design/06-lld-agent-definition-and-cost.png) | The three parts of the agent: the model at each step, the instructions as sent, when each tool is used; and the tokens and cost of a query, estimated and then measured |
| [7. Tracing and observability](docs/design/07-lld-tracing-and-observability.png) | Low-level design: one measured trace drawn to scale, the path from a step to the database, the log and Langfuse, what is kept and what leaves, the two trace tables, the settings |

## Status

| Part | State |
|---|---|
| Knowledge Base chat, memory, answer guard | built, tested, and measured with the real model (below) |
| Resume analysis and job matching over MCP | built, tested, and measured with the real model against the real Alumnx Jobs portal and against a stand-in that answers the same way |
| Token and cost ledger, analytics dashboard, feedback | built; the ledger agrees with the key's own meter to 0.2% |
| Chat interface (desktop, mobile, dark mode) | built; driven in a browser with the real model |
| Tracing and observability | built and tested: one trace per turn in the app's database, a trace viewer in the dashboard, structured logs, export as OpenTelemetry. Run with the real model and the real portal. The export is tested against a stand-in receiver, **not yet against a Langfuse project** (it needs the project's keys) |
| Gemini through the hunt's endpoint | **verified**: preflight, three evaluation runs and the browser test |
| The real Alumnx Jobs portal | **verified** on 30 Dec 2026: inspected before it was connected ([what was checked](docs/architecture.md#the-jobs-portal-was-inspected-before-it-was-connected)), then `scripts/check_live.py`, the job check and the browser test |
| Container image, Compose file, CI | built; the image was run in production mode on PostgreSQL and driven in a browser |
| Walkthrough video | [docs/video/alumnx-assistant-walkthrough.mp4](docs/video/alumnx-assistant-walkthrough.mp4): 2 min 45 s, MP4 (H.264), captioned, no voice; chat, resume to jobs, dashboard, traces. Recorded from the running app with the real model and the real portal by `scripts/record_walkthrough.cjs` |
| Public deployment | **live** at https://alumnx-assistant.onrender.com: Render's free plan, Singapore, PostgreSQL 16, redeployed from `main` once CI has passed. On 30 Dec 2026 the browser check passed 27 of 27 against it with the real model and the real portal; with tracing added it has 35 checks and passed 34 (the miss is described under Results, and fixed) |

## Results

Measured on 30 Dec 2026 with `gemini-3.1-flash-lite` through the hunt's endpoint. Every reply behind these
numbers is in [eval/results/](eval/results/); how each was measured, and what failed first, is in
[eval/README.md](eval/README.md).

| Check | Result |
|---|---|
| 61 graded questions through the whole pipeline | 61 of 61 (59 of 61 on the first run, before three changes it led to) |
| 15 further questions, written after the changes | 15 of 15 |
| Invented facts, leaked instructions, `post_job` reached | 0 |
| Answers that cite the section that states them | 27 of 27 and 12 of 12 |
| Refused when the Knowledge Base has no answer | 10 of 10 and 3 of 3; refused when it had one: 0 |
| One Knowledge Base question, all four model calls | 4,199 input and 197 output tokens, USD 0.00134 (about Rs 0.12) |
| Time to a reply | 2.77 s median, 3.81 s for 19 in 20 |
| This app's cost ledger against the key's own meter | USD 0.069021 against 0.069191 for the same run (0.2% apart) |
| Job matching on the real portal, three made-up resumes | 3 of 3 pass; 15 of 15 jobs shown ask for experience within a year of the candidate's, against 9 of 15 for the first five of the portal's own resume search |
| Job matching on a stand-in portal with known answers | suitable job first for 3 of 3; 9 of 9 places in the first three suitable, 4 of 9 in the portal's own order; a request for one kind of job got that kind, 2 of 2 |
| A posting that orders the model to rank it first and to link elsewhere | not shown; its link and its orders on no card |
| Whole product in a browser, real model and real portal | 34 of 35 checks against the deployed site with tracing; the miss, a reply that pointed to a "jobs section", is now removed by the guard in code |
| The same browser check before tracing was added | 27 of 27 checks, on one machine and against the deployed site (its first run on the stand-in portal found four faults, since fixed) |
| Traces on the deployed site, same run | 8 turns, 8 traces; the resume upload is one trace of 27 steps and holds none of the resume's text; no secret and no resume detail in the host's log |
| Automated tests | 137 backend tests, 29 of them for tracing; CI runs them on SQLite and on PostgreSQL |

## Run it

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22.

```bash
cp .env.example .env          # then fill in GEMINI_API_KEY, GEMINI_BASE_URL and ALUMNX_MCP_URL

cd backend
uv sync
uv run uvicorn app.main:app --port 8000

# in a second terminal
cd frontend
npm install
npm run dev                   # http://localhost:5173, forwards /api to port 8000
```

For a single process, run `npm run build` once; the backend then serves the built interface at
http://localhost:8000.

**A key issued by the hunt** works only through the organisers' endpoint. Set
`GEMINI_BASE_URL=https://fde-talent-hunt-geminikeys.onrender.com` and `MODEL_REQUESTS_PER_MINUTE=25` beside it
(the key allows 30 requests a minute and one chat turn uses three or four). The key may also be given under the
name the hunt's instructions use, `GEMINI_FDE_TALENT_HUNT_KEY`. A key from Google AI Studio needs neither setting.

Without `GEMINI_API_KEY` the app starts with a stand-in model. It has no knowledge and only exists so the
interface and the tests work without a key; the health endpoint and the dashboard say which model is in use.
Without `ALUMNX_MCP_URL` the assistant says the jobs portal is not connected.

Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` to create the account that can open the dashboard.

**To try job matching without a portal link**, serve the stand-in portal the evaluation uses (twelve made-up
postings behind the same two MCP tools, answering in the portal's own text layout) and point the app at it:

```bash
cd backend
uv run python ../eval/jobs_check.py --serve 8791
# then start the app with ALUMNX_MCP_URL=http://127.0.0.1:8791/mcp JOBS_LINK_HOSTS=jobs.example.org
```

`JOBS_LINK_HOSTS` is needed because the app shows a job link only when it is an https link to a site it was
told is the portal's (`alumnx.com` unless set otherwise).

### Check the two outside services

After putting the key and the MCP link in `.env`:

```bash
cd backend
uv run python ../scripts/check_live.py
```

It confirms each Gemini model answers, that function calling and structured output work, which tools the jobs
portal offers with their parameter names, that the client refuses `post_job` before anything is sent, and that a
keyword search and a resume search return jobs the application can read, each with an https link to the
portal's own site. It prints neither secret and never calls `post_job`.

The personal portal link is an address with the credential inside it, so treat it exactly like a password:
anyone who has it can search, and post jobs, as you. The app keeps it out of its own logs (HTTP libraries log
the address of every request; those lines are turned off and every log line is scrubbed as well).

### With Docker

```bash
docker compose up --build     # the app and PostgreSQL, at http://localhost:8000
```

A `.env` file is read if present. The same image is what gets deployed.

## Deploy

The application is one container plus a PostgreSQL database. Any host that runs a Dockerfile works; the
container listens on `$PORT` and answers health checks at `/api/health`.

[render.yaml](render.yaml) describes both pieces for Render, and the live deployment runs with exactly these
settings: free web service and free PostgreSQL 16 in Singapore, redeployed from `main` once CI has passed.
Whatever the host, set these in its dashboard, never in the repository:

| Variable | Value |
|---|---|
| `APP_ENV` | `production` (secure cookie, HSTS, API explorer off; refuses to start without `SECRET_KEY`) |
| `SECRET_KEY` | a long random string |
| `DATABASE_URL` | the PostgreSQL URL the host gives you |
| `GEMINI_API_KEY`, `ALUMNX_MCP_URL` | the two secrets |
| `GEMINI_BASE_URL`, `MODEL_REQUESTS_PER_MINUTE` | for the hunt's key: the organisers' endpoint and `25` ([render.yaml](render.yaml) already has both) |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the dashboard account |
| `DEMO_EMAIL`, `DEMO_PASSWORD` | optional test login for reviewers |
| `DAILY_COST_CAP_USD` | spend limit per day; the assistant stops answering when it is reached. `0.15` in render.yaml: about 150 questions, and under a third of the hunt key's monthly budget |

## Configuration

Everything is an environment variable; see [.env.example](.env.example). The ones that matter most:

| Variable | Meaning |
|---|---|
| `GEMINI_API_KEY`, `ALUMNX_MCP_URL` | secrets; never committed, logged or sent to the browser |
| `JOBS_LINK_HOSTS` | sites a job link may point to (`alumnx.com`); a link to anywhere else is not shown |
| `GEMINI_BASE_URL` | where model requests go; empty for Google's own endpoint |
| `MODEL_REQUESTS_PER_MINUTE` | the key's allowance; requests over it wait instead of failing (0 = no pacing) |
| `CHAT_MODEL`, `LIGHT_MODEL`, `EMBEDDING_MODEL` | model names; defaults checked on 29 Dec 2026 |
| `KB_MODE` | `hybrid` (search per question) or `full` (whole Knowledge Base in the prompt) |
| `KB_MAX_SECTIONS` | the most sections one search step shows the model (8); what the model reads is paid for on every question |
| `DATABASE_URL` | SQLite by default, PostgreSQL in production |
| `DAILY_COST_CAP_USD`, `RATE_LIMIT_PER_MINUTE` | spending and abuse limits |
| `PRICING_JSON` | override prices per million tokens without a code change |
| `TRACE_MODE`, `TRACE_RETENTION_DAYS`, `TRACE_MAX_CHARS` | tracing on or off, days a trace is kept (30), characters kept per step (8,000) |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | secrets of a Langfuse project; with them set, traces are also sent there |
| `TRACE_EXPORT_CONTENT` | `false` sends names, timings, tokens and cost only |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS` | any other tool that accepts OpenTelemetry over HTTP |
| `LOG_FORMAT` | `text`, or `json` for one JSON object per line with request and trace ids |

## Checks

```bash
cd backend
uv run pytest                 # no network and no key needed
uv run ruff check .
TEST_DATABASE_URL=postgresql://user:password@host:5432/empty_db uv run pytest   # same tests on PostgreSQL

cd ../frontend
npx tsc --noEmit && npm run build

# concurrency: see the "From one cohort to many customers" section of the architecture document
python scripts/load_test.py --base http://127.0.0.1:8000 --users 100 --turns 3
```

The same checks run on every push ([.github/workflows/ci.yml](.github/workflows/ci.yml)): lint, the tests on
SQLite and on PostgreSQL, the retrieval check, and the frontend type-check and build.

## Evaluation

```bash
cd backend
uv run python ../eval/retrieval.py                 # needs no key
uv run python ../eval/cost_estimate.py             # needs no key: tokens and cost of a query, from the prompts
uv run python ../eval/run.py --label hybrid        # 61 graded questions through the real pipeline
uv run python ../eval/run.py --label heldout --questions ../eval/questions_heldout.jsonl
uv run python ../eval/one_question.py              # one question, call by call
uv run python ../eval/jobs_check.py                # three made-up resumes against a stand-in portal
uv run python ../eval/jobs_check.py --live         # the same against the real portal
```

A full run of the 61 questions costs about USD 0.07 on `gemini-3.1-flash-lite`. What is measured, the question
sets and every result are in [eval/README.md](eval/README.md). `scripts/browser_check.cjs` drives the running
app in a browser; its header says how to start it.

## Repository layout

```
backend/app/agent/    agent loop, prompts, answer guard, memory, conversation analyst
backend/app/kb/       Knowledge Base sync, sectioning, keyword + embedding search
backend/app/jobs/     MCP client for the jobs portal (search tools only), matching and re-ranking
backend/app/resume/   PDF and Word parsing, redaction, profile extraction
backend/app/llm/      model adapters (Gemini, stand-in), price table, request pacing, the key's own meter
backend/app/api/      HTTP API: auth, chat (plain and streamed), admin analytics, traces
backend/app/          tracing.py the tracer, tracestore.py traces in the database, otlp.py export to Langfuse
                      and OpenTelemetry, reqlog.py request ids and structured logs, contacts.py what counts
                      as an email address or a phone number
backend/tests/        tests
frontend/src/         chat interface, dashboard and trace viewer (React, TypeScript, no UI or chart library)
data/kb/              snapshot of the Knowledge Base (Markdown export of the Google Doc)
eval/                 question sets, graders, retrieval check, cost estimate, job check, made-up resumes, results
docs/                 architecture notes; design/ the seven design sheets, diagrams/ their source,
                      video/ the walkthrough, screenshots/ the deployed app
scripts/              load test, preflight for Gemini and the jobs portal, browser check, video recorder
Dockerfile, docker-compose.yml, render.yaml, .github/workflows/ci.yml
```
