# Alumnx AI Labs assistant

A WhatsApp-style web chat for Alumnx AI Labs with one AI agent behind it. The agent

1. answers questions from the Alumnx Knowledge Base and says so when the answer is not there,
2. reads an uploaded resume and recommends jobs from the Alumnx Jobs portal (over MCP),
3. records tokens and estimated cost for every model call, and
4. feeds an analytics dashboard: question types, sentiment, feedback, cost.

Built for the Alumnx AI FDE Talent Hunt.

## Status

| Part | State |
|---|---|
| Architecture | [docs/architecture.md](docs/architecture.md) |
| Knowledge Base chat, memory, token and cost tracking | in progress |
| Resume analysis and job recommendations | planned |
| Analytics dashboard, feedback and sentiment | planned |
| Evaluation | planned |

![Agent architecture](docs/architecture.png)

## Repository layout

```
data/kb/     snapshot of the Knowledge Base (Markdown export of the Google Doc)
docs/        architecture, diagram source
```

Run instructions will be added with the first runnable version.
