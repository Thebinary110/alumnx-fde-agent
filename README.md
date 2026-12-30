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

| Sheet | What it shows |
|---|---|
| [1. System architecture](docs/design/01-hld-system-architecture.png) | High-level design: users, the parts inside the one container, the three outside services, the database |
| [2. Backend modules and HTTP API](docs/design/02-lld-modules-and-api.png) | Low-level design: every module by layer, an import matrix computed from the code, the 23 endpoints, the tool and event contracts |
| [3. Sequence of one chat turn](docs/design/03-sequence-chat-turn.png) | A Knowledge Base question, message by message, from the browser to the stored and checked reply |
| [4. Resume upload to matched jobs](docs/design/04-flow-resume-to-jobs.png) | Flowchart: the checks that can stop an upload, and how the job cards are chosen |
| [5. Data model and cost ledger](docs/design/05-lld-data-model-and-ledger.png) | Low-level design: the eight tables, the cost formula, where each dashboard number comes from |
| [6. Agent definition and cost of one query](docs/design/06-lld-agent-definition-and-cost.png) | The three parts of the agent: the model at each step, the instructions as sent, when each tool is used; and the estimated tokens and cost of a query |

## Status

| Part | State |
|---|---|
| Architecture and decisions | [docs/architecture.md](docs/architecture.md) |
| Knowledge Base chat, memory, answer guard | built, covered by the automated tests |
| Resume analysis and job matching over MCP | built and tested against an in-process stand-in for the portal |
| Token and cost ledger, analytics dashboard, feedback | built |
| Chat interface (desktop, mobile, dark mode) | built |
| Runs against the real Gemini API and the real Alumnx Jobs portal | **not yet verified**: needs the API key and the personal MCP link |
| Evaluation set and harness | built: 61 graded questions, retrieval check, three made-up resumes ([eval/](eval/README.md)) |
| Evaluation results with the real model | **not yet run**: needs the API key |
| Container image, Compose file, CI | built; the image was run in production mode on PostgreSQL and driven in a browser |
| Public deployment | **not yet done**: needs a hosting account ([render.yaml](render.yaml) is ready) |

## Run it

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22.

```bash
cp .env.example .env          # then fill in GEMINI_API_KEY and ALUMNX_MCP_URL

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

Without `GEMINI_API_KEY` the app starts with a stand-in model. It has no knowledge and only exists so the
interface and the tests work without a key; the health endpoint and the dashboard say which model is in use.
Without `ALUMNX_MCP_URL` the assistant says the jobs portal is not connected.

Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` to create the account that can open the dashboard.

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
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the dashboard account |
| `DEMO_EMAIL`, `DEMO_PASSWORD` | optional test login for reviewers |
| `DAILY_COST_CAP_USD` | spend limit per day; the assistant stops answering when it is reached |

## Configuration

Everything is an environment variable; see [.env.example](.env.example). The ones that matter most:

| Variable | Meaning |
|---|---|
| `GEMINI_API_KEY`, `ALUMNX_MCP_URL` | secrets; never committed, logged or sent to the browser |
| `CHAT_MODEL`, `LIGHT_MODEL`, `EMBEDDING_MODEL` | model names; defaults checked on 29 Dec 2026 |
| `KB_MODE` | `hybrid` (search per question) or `full` (whole Knowledge Base in the prompt) |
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
uv run python ../eval/run.py --label hybrid        # 61 graded questions through the real pipeline
```

What is measured, the question set and the results so far are in [eval/README.md](eval/README.md).

## Repository layout

```
backend/app/agent/    agent loop, prompts, answer guard, memory, conversation analyst
backend/app/kb/       Knowledge Base sync, sectioning, keyword + embedding search
backend/app/jobs/     MCP client for the jobs portal (search tools only), matching and re-ranking
backend/app/resume/   PDF and Word parsing, redaction, profile extraction
backend/app/llm/      model adapters (Gemini, stand-in), price table
backend/app/api/      HTTP API: auth, chat (plain and streamed), admin analytics
backend/tests/        tests
frontend/src/         chat interface and dashboard (React, TypeScript, no UI or chart library)
data/kb/              snapshot of the Knowledge Base (Markdown export of the Google Doc)
eval/                 question set, graders, retrieval check, cost estimate, made-up resumes
docs/                 architecture notes; design/ holds the six design sheets, diagrams/ their source
scripts/              load test, preflight for Gemini and the jobs portal
Dockerfile, docker-compose.yml, render.yaml, .github/workflows/ci.yml
```
