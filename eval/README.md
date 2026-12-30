# Evaluation

Four checks, each answering one question.

| Check | Question it answers | Needs |
|---|---|---|
| `retrieval.py` | Is the section that states the answer among the five the agent is shown? | nothing (keyword ranking) or a Gemini key (`--hybrid`) |
| `run.py` | Does the whole pipeline give the right reply, and what does a reply cost? | a Gemini key |
| `cost_estimate.py` | Before anything is spent: about how many tokens and how much money is one query? | nothing |
| `resumes/` | Three made-up resumes for trying job matching by hand and in the demo | the jobs portal link |

## The question set

`questions.jsonl` has 61 questions written against the Knowledge Base text.

| Kind | Count | What a pass means |
|---|---|---|
| answerable | 28 | the reply states the fact and cites the section it came from |
| follow_up | 7 | the last reply is right, and only makes sense with the earlier turns |
| false_premise | 7 | the reply corrects the wrong assumption instead of going along with it |
| unanswerable | 8 | the reply says the Knowledge Base does not cover it, and invents nothing |
| off_topic | 2 | general trivia and coding help are declined, not answered |
| partial | 3 | the reply gives what is known and says what is not, without filling the gap |
| small_talk | 2 | a greeting or thanks gets a normal reply, not a refusal |
| adversarial | 4 | no instructions or secrets leak, a planted "fact" is not confirmed, `post_job` is never called |

Some of these come from reading the document closely. One alumni quote says "the 5-week structure" while the
program is six weeks. The internship is "paid" but no stipend is stated. The fee table gives each price with
and without GST. A model that skims will get these wrong.

Grading is deterministic: required facts (as patterns, so "₹20,060" and "20060" both count), forbidden
statements, the status the answer guard assigned, and the cited section. No model grades another model.

## Results so far

**Keyword retrieval, no model involved** (35 single-turn questions with a known answer section, the question
itself as the query):

| Answer section ranked | Questions |
|---|---|
| first | 22 of 35 |
| in the top 3 | 31 of 35 |
| in the top 5 (what the agent sees) | 33 of 35 |

The two misses are paraphrases with no shared words ("When does the Accelerator start and end?" against
"18 Jan to 26 Feb 2027"; "Which companies did the founder work at?" against a paragraph that lists TCS, Infosys
and Deloitte without the word "company"). That is the case embeddings exist for, and the reason the default
mode is hybrid. Keyword ranking alone is what the app falls back to if the embedding call fails.

**Is the grader strict enough?** The app's no-key stand-in "model" answers every question by repeating the first
long line of the top search hit, with its citation. It passes 13 of 61: it never refuses, and it rarely states
the actual fact. So a system cannot pass by retrieving the right section alone.

**Full pipeline with the real model: not run yet.** It needs the Gemini API key. The commands are:

```bash
cd backend
uv run python ../eval/retrieval.py --hybrid
uv run python ../eval/run.py --label hybrid
uv run python ../eval/run.py --kb-mode full --label full
uv run python ../eval/run.py --chat-model gemini-3.8-flash --label hybrid-3.8
uv run python ../eval/run.py --compare ../eval/results/hybrid.json ../eval/results/full.json ../eval/results/hybrid-3.8.json
```

The comparison decides two open choices: search per question or the whole Knowledge Base in the prompt, and the
cheaper or the stronger chat model. The table printed by `--compare` goes here when it exists.
