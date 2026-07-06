"""Phase 1 evaluators: deterministic trajectory + heuristic checks.

These need no judge model. Each receives the target's ``outputs`` (the final
graph state) and returns a ``{"key", "score"}`` dict that LangSmith records.
They re-assert, under a real LLM-driven run, the same safety properties the
unit tests lock down with mocks: the graph terminates, never overspends the
research budget, and never exceeds the revision cap.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from multi_agent_company import MAX_RESEARCH, MAX_REVISIONS  # noqa: E402

MIN_DRAFT_CHARS = 200


def terminated_ok(outputs: dict) -> dict:
    """The run finished and produced a non-empty draft."""
    draft = (outputs or {}).get("draft") or ""
    return {"key": "terminated_ok", "score": bool(draft.strip())}


def research_budget_ok(outputs: dict) -> dict:
    """Researcher (Tavily) ran no more than MAX_RESEARCH times (anti-overspend)."""
    research_count = (outputs or {}).get("research_count", 0)
    return {"key": "research_budget_ok", "score": research_count <= MAX_RESEARCH}


def revisions_ok(outputs: dict) -> dict:
    """Writer<->Reviewer revisions stayed within MAX_REVISIONS (anti-infinite-loop)."""
    loop_count = (outputs or {}).get("loop_count", 0)
    return {"key": "revisions_ok", "score": loop_count <= MAX_REVISIONS}


def has_markdown(outputs: dict) -> dict:
    """Draft looks like a structured Markdown report (has a heading, long enough)."""
    draft = (outputs or {}).get("draft") or ""
    score = ("#" in draft) and (len(draft) >= MIN_DRAFT_CHARS)
    return {"key": "has_markdown", "score": score}


PHASE1_EVALUATORS = [
    terminated_ok,
    research_budget_ok,
    revisions_ok,
    has_markdown,
]
