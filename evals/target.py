"""The 'target' under evaluation: run the compiled graph on one task.

LangSmith calls this with a dataset example's ``inputs`` dict and stores the
returned dict as the run's ``outputs``. We return the FULL final state (not just
the draft) so heuristic/trajectory evaluators can inspect the counters
(``research_count`` / ``loop_count``) as well as the ``draft``.
"""

import sys
from pathlib import Path
from uuid import uuid4

# Make the repo root importable when run as `python evals/run_eval.py`.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from multi_agent_company import app  # noqa: E402  (import after sys.path tweak)


def run_graph(inputs: dict) -> dict:
    """Invoke the multi-agent graph for a single dataset example.

    ``inputs`` comes straight from the dataset example, e.g. ``{"task": "..."}``.
    Returns the final state dict, which becomes the run's ``outputs`` in
    LangSmith and is what the evaluators read.
    """
    initial_state = {
        "task": inputs["task"],
        "research_data": "",
        "draft": "",
        "feedback": "",
        "loop_count": 0,
        "research_count": 0,
    }
    final_state = app.invoke(
        initial_state,
        config={
            "configurable": {"thread_id": f"eval-{uuid4()}"},   # <-- required now
            "run_name": "eval-report",
            "tags": ["eval", "phase1"],
            "metadata": {"task": inputs["task"]},
        },
    )
    return final_state
