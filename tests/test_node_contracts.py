"""State-contract tests for the worker nodes (Writer / Reviewer / Researcher).

Each node is a thin wrapper around an LLM or agent call, so we mock that call
to keep the tests fast, free and deterministic. We assert on the *contract*:
the exact dict shape each node returns and how it updates the running counters
(``loop_count`` / ``research_count``). We deliberately do NOT assert on the
natural-language content the model would produce.

Note: the real ``llm`` is a Pydantic ``ChatOpenAI`` model, which forbids setting
an arbitrary ``invoke`` attribute on the instance. So instead of patching a
method, we swap the whole module-level object for a MagicMock. The node
functions resolve ``llm`` / ``researcher_agent`` as module globals at call time,
so replacing the module attribute takes effect.
"""

from unittest.mock import MagicMock

import multi_agent_company as company


def _fake_message(content):
    """A stand-in for an LLM/agent message exposing ``.content``."""
    msg = MagicMock()
    msg.content = content
    return msg


def _fake_llm(content):
    """A MagicMock LLM whose ``.invoke(...)`` returns a message with content."""
    llm = MagicMock()
    llm.invoke.return_value = _fake_message(content)
    return llm


def _fake_agent(content):
    """A MagicMock agent whose ``.invoke(...)`` returns a messages payload."""
    agent = MagicMock()
    agent.invoke.return_value = {"messages": [_fake_message(content)]}
    return agent


# --------------------------------------------------------------------------- #
# Writer
# --------------------------------------------------------------------------- #
def test_writer_returns_draft(monkeypatch):
    monkeypatch.setattr(company, "llm", _fake_llm("# Report body"))
    out = company.writer_node(
        {"task": "analyze X", "research_data": "facts about X", "feedback": ""}
    )
    assert out == {"draft": "# Report body"}


def test_writer_works_without_feedback_key(monkeypatch):
    """Writer reads state.get('feedback', 'None'), so a missing key is fine."""
    monkeypatch.setattr(company, "llm", _fake_llm("draft text"))
    out = company.writer_node({"task": "t", "research_data": "d"})
    assert out == {"draft": "draft text"}


# --------------------------------------------------------------------------- #
# Reviewer
# --------------------------------------------------------------------------- #
def test_reviewer_returns_feedback_and_increments_loop(monkeypatch):
    monkeypatch.setattr(company, "llm", _fake_llm("needs more data"))
    out = company.reviewer_node({"task": "t", "draft": "d", "loop_count": 0})
    assert out == {"feedback": "needs more data", "loop_count": 1}


def test_reviewer_increments_from_existing_loop_count(monkeypatch):
    monkeypatch.setattr(company, "llm", _fake_llm("PASS"))
    out = company.reviewer_node({"task": "t", "draft": "d", "loop_count": 1})
    assert out["loop_count"] == 2


def test_reviewer_defaults_loop_count_when_missing(monkeypatch):
    """loop_count uses .get(..., 0), so a missing key still increments to 1."""
    monkeypatch.setattr(company, "llm", _fake_llm("PASS"))
    out = company.reviewer_node({"task": "t", "draft": "d"})
    assert out["loop_count"] == 1


# --------------------------------------------------------------------------- #
# Researcher
# --------------------------------------------------------------------------- #
def test_researcher_returns_data_and_increments_count(monkeypatch):
    monkeypatch.setattr(company, "researcher_agent", _fake_agent("gathered facts"))
    out = company.researcher_node({"task": "t", "research_count": 0})
    assert out == {"research_data": "gathered facts", "research_count": 1}


def test_researcher_increments_from_existing_count(monkeypatch):
    monkeypatch.setattr(company, "researcher_agent", _fake_agent("more facts"))
    out = company.researcher_node({"task": "t", "research_count": 1})
    assert out["research_count"] == 2


def test_researcher_defaults_count_when_missing(monkeypatch):
    """research_count uses .get(..., 0), so a missing key increments to 1."""
    monkeypatch.setattr(company, "researcher_agent", _fake_agent("facts"))
    out = company.researcher_node({"task": "t"})
    assert out["research_count"] == 1


def test_researcher_appends_feedback_to_query(monkeypatch):
    """When feedback is present it must be folded into the search query."""
    captured = {}

    def fake_invoke(payload):
        captured["query"] = payload["messages"][0].content
        return {"messages": [_fake_message("facts")]}

    agent = MagicMock()
    agent.invoke.side_effect = fake_invoke
    monkeypatch.setattr(company, "researcher_agent", agent)

    company.researcher_node(
        {
            "task": "research the iPhone",
            "feedback": "focus on battery life",
            "research_count": 0,
        }
    )
    assert "research the iPhone" in captured["query"]
    assert "focus on battery life" in captured["query"]
