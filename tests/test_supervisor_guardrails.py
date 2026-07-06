"""Deterministic guardrail tests for ``supervisor_node``.

These cover the branches that return BEFORE any LLM call, so they need no
mocking. They lock down the two safety properties that matter most for a
multi-agent loop: the graph always terminates, and the Researcher (Tavily)
never runs more than ``MAX_RESEARCH`` times.
"""

import multi_agent_company as company


def _base_state(**overrides):
    """A fully-populated ResearchState with sensible defaults, overridable."""
    state = {
        "task": "write a market analysis report",
        "research_data": "",
        "draft": "",
        "feedback": "",
        "loop_count": 0,
        "research_count": 0,
        "next_node": "",
    }
    state.update(overrides)
    return state


def test_finish_when_review_passed():
    """Reviewer says PASS -> finish immediately, never route to a worker."""
    state = _base_state(
        feedback="PASS",
        research_data="some gathered data",
        draft="a completed draft",
        research_count=1,
    )
    assert company.supervisor_node(state) == {"next_node": "FINISH"}


def test_finish_when_max_revisions_reached():
    """Revision cap hit -> force finish to prevent a Writer<->Reviewer loop."""
    state = _base_state(
        feedback="the draft still needs work",
        loop_count=company.MAX_REVISIONS,
        research_data="some gathered data",
        draft="a completed draft",
        research_count=1,
    )
    assert company.supervisor_node(state) == {"next_node": "FINISH"}


def test_route_to_researcher_when_no_data_and_budget_left():
    """No research yet and budget remains -> go research first."""
    state = _base_state(research_count=0)  # below MAX_RESEARCH
    assert company.supervisor_node(state) == {"next_node": "Researcher"}


def test_skip_researcher_when_budget_exhausted():
    """No data but Tavily budget spent -> go straight to Writer (no overspend)."""
    state = _base_state(research_count=company.MAX_RESEARCH)
    assert company.supervisor_node(state) == {"next_node": "Writer"}
