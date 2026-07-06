"""Phase 1 eval runner (LangSmith).

Usage:
    python evals/run_eval.py            # run on the whole dataset
    python evals/run_eval.py --limit 2  # run on only the first 2 examples (cheap smoke)

This uploads/reuses a LangSmith dataset built from ``datasets/reports.jsonl``,
runs the compiled graph on each example, and scores each run with the
deterministic Phase 1 evaluators. Results land in your LangSmith project
(APAC region, per ``.env.local``).

NOTE: this makes REAL calls to the model gateway and Tavily for every example,
so it costs money/credits. Start with a small ``--limit``.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Importing the app also runs load_env_local(), configuring LangSmith + gateway.
from evals.target import run_graph  # noqa: E402
from evals.evaluators import PHASE1_EVALUATORS  # noqa: E402

from langsmith import Client, evaluate  # noqa: E402

DATASET_NAME = "multi-agent-reports"
DATASET_FILE = Path(__file__).resolve().parent / "datasets" / "reports.jsonl"


def _load_examples() -> list[dict]:
    with DATASET_FILE.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def ensure_dataset(client: Client) -> None:
    """Create the dataset from the jsonl file if it doesn't already exist."""
    if client.has_dataset(dataset_name=DATASET_NAME):
        print(f"Dataset '{DATASET_NAME}' already exists; reusing it.")
        return

    rows = _load_examples()
    dataset = client.create_dataset(DATASET_NAME)
    client.create_examples(
        dataset_id=dataset.id,
        inputs=[{"task": r["task"]} for r in rows],
        outputs=[{"must_mention": r.get("must_mention", [])} for r in rows],
    )
    print(f"Created dataset '{DATASET_NAME}' with {len(rows)} examples.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Only evaluate the first N dataset examples (to limit cost).",
    )
    parser.add_argument("--max-concurrency", type=int, default=2)
    parser.add_argument(
        "--judge",
        action="store_true",
        help="Also run the Phase 2 faithfulness LLM-judge (uses JUDGE_MODEL; extra cost).",
    )
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help="Also save results to this local path (.csv or .json).",
    )
    args = parser.parse_args()

    client = Client()
    ensure_dataset(client)

    # Optionally restrict to the first N examples to keep the smoke run cheap.
    if args.limit is not None:
        examples = list(client.list_examples(dataset_name=DATASET_NAME))[: args.limit]
        data = examples
        print(f"Running on {len(examples)} example(s) (limited).")
    else:
        data = DATASET_NAME
        print("Running on the full dataset.")

    evaluators = list(PHASE1_EVALUATORS)
    prefix = "phase1-heuristics"
    kind = "trajectory+heuristic"
    if args.judge:
        # Imported lazily so a Phase 1 run never needs the judge model configured.
        from evals.llm_judge import PHASE2_EVALUATORS, PHASE3_EVALUATORS, JUDGE_MODEL

        evaluators += PHASE2_EVALUATORS + PHASE3_EVALUATORS
        prefix = "phase3-quality"
        kind = "trajectory+heuristic+faithfulness+relevance+completeness"
        print(f"LLM judges enabled (JUDGE_MODEL={JUDGE_MODEL}).")

    results = evaluate(
        run_graph,
        data=data,
        evaluators=evaluators,
        experiment_prefix=prefix,
        max_concurrency=args.max_concurrency,
        metadata={"kind": kind},
    )
    print("\nEvaluation submitted. View results in LangSmith.")
    print(results)

    if args.out:
        from evals.save import save_results

        save_results(results, args.out)


if __name__ == "__main__":
    main()
