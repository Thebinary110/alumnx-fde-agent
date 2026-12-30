# Alumnx AI Labs assistant

A WhatsApp-style web chat for Alumnx AI Labs with one AI agent behind it. The agent

1. answers questions from the Alumnx Knowledge Base, cites the section it used, and says so when the answer is
   not there,
2. reads an uploaded resume (PDF or Word) and recommends jobs from the Alumnx Jobs portal over MCP, re-ranked
   against the resume with a reason and the gaps for each,
3. records tokens and estimated cost for every model call, by stage, per reply and per conversation, and
4. feeds an analytics dashboard: question types, satisfaction (human feedback and AI-evaluated, kept apart),
   cost, and the questions the Knowledge Base could not answer.

Built for the Alumnx AI FDE Talent Hunt.

![System architecture](docs/design/01-hld-system-architecture.png)

The full design set is six sheets, also as one PDF: [`docs/design/alumnx-assistant-design-set.pdf`](docs/design/alumnx-assistant-design-set.pdf).
The sheets are drawn by code from the application itself (`docs/diagrams/build.py`), so the instructions, the
import matrix and the measured costs on them cannot drift from what runs.

| Sheet | What it shows |
|---|---|
| [1. System architecture](docs/design/01-hld-system-architecture.png) | High-level design: users, the parts inside the one container, the three outside services, the database |
| [2. Backend modules and HTTP API](docs/design/02-lld-modules-and-api.png) | Low-level design: every module by layer, an import matrix computed from the code, the 23 endpoints, the tool and event contracts |
| [3. Sequence of one chat turn](docs/design/03-sequence-chat-turn.png) | A Knowledge Base question, message by message, from the browser to the stored and checked reply |
| [4. Resume upload to matched jobs](docs/design/04-flow-resume-to-jobs.png) | Flowchart: the checks that can stop an upload, and how the job cards are chosen |
| [5. Data model and cost ledger](docs/design/05-lld-data-model-and-ledger.png) | Low-level design: the eight tables, the cost formula, where each dashboard number comes from |
| [6. Agent definition and cost of one query](docs/design/06-lld-agent-definition-and-cost.png) | The three parts of the agent: the model at each step, the instructions as sent, when each tool is used; and the tokens and cost of a query, estimated and then measured |

## Status

| Part | State |
|---|---|
| Architecture and decisions | [docs/architecture.md](docs/architecture.md) |
| Knowledge Base chat, memory, answer guard | built, tested, and measured with the real model (below) |
| Resume analysis and job matching over MCP | built, tested, and measured with the real model against a stand-in portal |
| Token and cost ledger, analytics dashboard, feedback | built; the ledger agrees with the key's own meter to 0.2% |
| Chat interface (desktop, mobile, dark mode) | built; driven in a browser with the real model |
| Gemini through the hunt's endpoint | **verified**: preflight, three evaluation runs and the browser test |
| The real Alumnx Jobs portal | **not yet verified**: needs the personal MCP link. The client speaks both MCP transports and `scripts/check_live.py` checks the portal in one command |
| Container image, Compose file, CI | built; the image was run in production mode on PostgreSQL and driven in a browser |
| Public deployment | **not yet done**: needs a hosting account ([render.yaml](render.yaml) is ready) |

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
| Job matching, three made-up resumes, stand-in portal | suitable job first for 3 of 3; 9 of 9 places in the first three suitable, 4 of 9 in the portal's own order |
| Whole product in a browser with the real model | 25 of 25 checks, after fixing the four faults its first run found |
| Automated tests | 88 backend tests; CI runs them on SQLite and on PostgreSQL |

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
postings behind the same two MCP tools) and point the app at it:

```bash
cd backend
uv run python ../eval/jobs_check.py --serve 8791        # then ALUMNX_MCP_URL=http://127.0.0.1:8791/mcp
```

### Check the two outside services

After putting the key and the MCP link in `.env`:

```bash
cd backend
uv run python ../scripts/check_live.py
```

It confirms each Gemini model answers, that function calling and structured output work, which tools the jobs
portal offers with their parameter names, and that one keyword search returns jobs the application can read. It
prints neither secret and never calls `post_job`.

### With Docker

```bash
docker compose up --build     # the app and PostgreSQL, at http://localhost:8000
```

A `.env` file is read if present. The same image is what gets deployed.

## Deploy

The application is one container plus a PostgreSQL database. Any host that runs a Dockerfile works; the
container listens on `$PORT` and answers health checks at `/api/health`.

[render.yaml](render.yaml) describes both pieces for Render. Whatever the host, set these in its dashboard, never
in the repository:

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
| `GEMINI_BASE_URL` | where model requests go; empty for Google's own endpoint |
| `MODEL_REQUESTS_PER_MINUTE` | the key's allowance; requests over it wait instead of failing (0 = no pacing) |
| `CHAT_MODEL`, `LIGHT_MODEL`, `EMBEDDING_MODEL` | model names; defaults checked on 29 Dec 2026 |
| `KB_MODE` | `hybrid` (search per question) or `full` (whole Knowledge Base in the prompt) |
| `KB_MAX_SECTIONS` | the most sections one search step shows the model (8); what the model reads is paid for on every question |
| `DATABASE_URL` | SQLite by default, PostgreSQL in production |
| `DAILY_COST_CAP_USD`, `RATE_LIMIT_PER_MINUTE` | spending and abuse limits |
| `PRICING_JSON` | override prices per million tokens without a code change |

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
backend/app/api/      HTTP API: auth, chat (plain and streamed), admin analytics
backend/tests/        tests
frontend/src/         chat interface and dashboard (React, TypeScript, no UI or chart library)
data/kb/              snapshot of the Knowledge Base (Markdown export of the Google Doc)
eval/                 question sets, graders, retrieval check, cost estimate, job check, made-up resumes, results
docs/                 architecture notes; design/ holds the six design sheets, diagrams/ their source
scripts/              load test, preflight for Gemini and the jobs portal, browser check
Dockerfile, docker-compose.yml, render.yaml, .github/workflows/ci.yml
```
