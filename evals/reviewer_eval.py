"""Phase 3 (part 2): Reviewer classification eval.

The Reviewer is effectively a binary classifier: given a task + draft it should
output "PASS" for a solid, specific, factual report, or actionable feedback
(i.e. NOT "PASS") for a weak one. This eval measures that decision against a
labelled dataset and reports accuracy.

Unlike the report evaluators, this calls the real ``reviewer_node`` (which uses
the system model, ``@openai/gpt-5-mini``) as the *target*, and grades its output
with a simple deterministic comparison — no judge model needed.

Usage:
    python evals/reviewer_eval.py            # full dataset
    python evals/reviewer_eval.py --limit 2  # cheap smoke
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from multi_agent_company import reviewer_node  # noqa: E402  (also runs load_env_local)

from langsmith import Client, evaluate  # noqa: E402

DATASET_NAME = "reviewer-classification"
DATASET_FILE = Path(__file__).resolve().parent / "datasets" / "reviewer_cases.jsonl"


def _predict_label(feedback: str) -> str:
    """Map raw Reviewer feedback to a PASS/REVISE label (mirrors the Supervisor)."""
    return "PASS" if (feedback or "").strip().upper().startswith("PASS") else "REVISE"


def run_reviewer(inputs: dict) -> dict:
    """Target: run the real Reviewer node on one (task, draft) case."""
    state = {"task": inputs["task"], "draft": inputs["draft"], "loop_count": 0}
    result = reviewer_node(state)
    feedback = result.get("feedback", "")
    return {"feedback": feedback, "predicted": _predict_label(feedback)}


def reviewer_correct(outputs: dict, reference_outputs: dict) -> dict:
    """Deterministic: did the Reviewer's PASS/REVISE match the expected label?"""
    predicted = (outputs or {}).get("predicted")
    expected = (reference_outputs or {}).get("label")
    return {"key": "reviewer_correct", "score": predicted == expected}


def _load_examples() -> list[dict]:
    with DATASET_FILE.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def ensure_dataset(client: Client) -> None:
    if client.has_dataset(dataset_name=DATASET_NAME):
        print(f"Dataset '{DATASET_NAME}' already exists; reusing it.")
        return
    rows = _load_examples()
    dataset = client.create_dataset(DATASET_NAME)
    client.create_examples(
        dataset_id=dataset.id,
        inputs=[{"task": r["task"], "draft": r["draft"]} for r in rows],
        outputs=[{"label": r["label"]} for r in rows],
    )
    print(f"Created dataset '{DATASET_NAME}' with {len(rows)} examples.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-concurrency", type=int, default=2)
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help="Also save results to this local path (.csv or .json).",
    )
    args = parser.parse_args()

    client = Client()
    ensure_dataset(client)

    if args.limit is not None:
        data = list(client.list_examples(dataset_name=DATASET_NAME))[: args.limit]
        print(f"Running on {len(data)} example(s) (limited).")
    else:
        data = DATASET_NAME
        print("Running on the full dataset.")

    results = evaluate(
        run_reviewer,
        data=data,
        evaluators=[reviewer_correct],
        experiment_prefix="reviewer-classification",
        max_concurrency=args.max_concurrency,
        metadata={"kind": "reviewer-classification"},
    )
    print("\nEvaluation submitted. View results in LangSmith.")
    print(results)

    if args.out:
        from evals.save import save_results

        save_results(results, args.out)


if __name__ == "__main__":
    main()
