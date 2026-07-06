# Multi-Agent Company (LangGraph)

A small **multi-agent "company"** built with [LangGraph](https://github.com/langchain-ai/langgraph): a Supervisor routes work between a Researcher, a Writer, and a Reviewer that loop until a market-analysis report passes quality review.

The focus is on the parts most agent demos skip — **guardrails, tests, tracing, and a real evaluation suite** — not just the happy path.

## Architecture

![Graph](graph.png)

- **Supervisor** — LLM router with deterministic safety guardrails. Decides who works next and guarantees the graph always terminates.
- **Researcher** — a tool-using agent (Tavily web search) that gathers facts.
- **Writer** — drafts the report *strictly* from the gathered research data.
- **Reviewer** — QA gate: outputs `PASS`, or actionable feedback that sends the draft back for revision.

Two hard limits keep runs bounded (and cheap):

| Guardrail | Purpose |
| --- | --- |
| `MAX_RESEARCH` | Cap Researcher/Tavily calls — prevents API overspend |
| `MAX_REVISIONS` | Cap Writer↔Reviewer cycles — prevents infinite loops |

### Tracing (LangSmith)

Every run is traced end-to-end in LangSmith. The waterfall below shows the full
trajectory — `Supervisor → Researcher → Writer → Reviewer` — looping through a
revision and then **stopping exactly at 2 revisions** because the `MAX_REVISIONS`
guardrail forces `FINISH` (final output: `feedback = PASS`, `next_node = FINISH`).

![LangSmith run trace](LangSmith_Screenshot.png)

Drilling into the Researcher span shows its internal ReAct loop issuing **multiple
Tavily web searches** (different queries for sales, launch date, shipments, etc.)
before summarizing — all counted as a single research run against `MAX_RESEARCH`.

![LangSmith Researcher web-search trace](LangSmith_websearch_Screenshot.png)

## Quickstart

```bash
# 1. Install
pip install -r requirements.txt

# 2. Configure secrets
cp .env.local.example .env.local   # then fill in your keys

# 3. Run
python multi_agent_company.py
```

This runs the full pipeline on a sample task and prints the final report. It also
saves the graph diagram to `graph.png`.

## Configuration

All config comes from `.env.local` (git-ignored). See `.env.local.example` for the
full list. Key variables:

- `PORTKEY_API_KEY` / `PORTKEY_BASE_URL` / `PORTKEY_MODEL` — OpenAI-compatible LLM gateway.
- `TAVILY_API_KEY` — web search.
- `LANGSMITH_*` — tracing + evals (set `LANGSMITH_ENDPOINT` to your region's API URL).
- `JUDGE_MODEL` — a stronger model used as the LLM-as-judge in evals.

## Tests

Fast, deterministic unit tests that mock the LLM — no network, no cost:

```bash
python -m pytest tests/ -v
```

- `tests/test_supervisor_guardrails.py` — the routing guardrails (always terminates, never overspends).
- `tests/test_node_contracts.py` — each node's input→output contract and counter updates.

## Evaluation

A staged eval suite that runs the system on real inputs and scores quality. Results
upload to LangSmith and can be saved locally with `--out`.

![LangSmith evaluation results](LangSmith_eval_judge.png)

Staged experiments in LangSmith: deterministic guardrail checks
(`research_budget_ok`, `revisions_ok`, `terminated_ok`) hold at **1.00** across all
runs — confirming the graph always terminates and never overspends its Tavily
budget — while the LLM-as-judge scores (faithfulness, relevance, completeness)
track report quality.

```bash
# Report quality: trajectory + heuristics only (cheap)
python evals/run_eval.py --limit 1

# Add the LLM-as-judge stages (faithfulness, relevance, completeness)
python evals/run_eval.py --judge --out evals/results/reports.json

# Reviewer classification accuracy (PASS vs REVISE)
python evals/reviewer_eval.py --out evals/results/reviewer.json
```

| Stage | Evaluators | Judge model? |
| --- | --- | --- |
| Trajectory + heuristic | terminated, research budget, revision cap, markdown | No |
| Faithfulness | hallucination check vs. research data | Yes |
| Quality | relevance, completeness | Yes |
| Reviewer classification | PASS/REVISE accuracy | No |

The judge runs on a **stronger/different model** (`JUDGE_MODEL`) than the system under
test to avoid self-grading bias.

## Project structure

```
multi_agent_company.py     # the graph: state, nodes, guardrails, wiring
tests/                     # fast unit tests (mocked LLM)
evals/
├── target.py              # wraps app.invoke as the eval target
├── evaluators.py          # deterministic trajectory/heuristic evaluators
├── llm_judge.py           # LLM-as-judge: faithfulness, relevance, completeness
├── reviewer_eval.py       # Reviewer PASS/REVISE classification eval
├── save.py                # export results to CSV/JSON
└── datasets/              # eval datasets (jsonl)
```

## Design notes

- **State is a `TypedDict`, not a Pydantic model** — LangGraph merges partial dict
  updates from each node, so a plain dict fits the merge semantics with no runtime
  validation overhead. Pydantic is reserved for the LLM router's structured output.
- **The Supervisor decides once, guardrails override** — the LLM makes a routing
  suggestion, but hard-coded guardrails have the final say to guarantee termination
  and budget safety.
- **Tests vs. evals are separate** — `tests/` is fast/free/deterministic (mocked LLM);
  `evals/` makes real calls and measures quality. Keep them apart in CI.
