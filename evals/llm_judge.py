"""Phase 2 evaluator: faithfulness (hallucination) via an LLM judge.

The judge is given the RESEARCH_DATA the Writer was told to rely on and the
REPORT it produced, and scores how well the report sticks to that data. This
directly checks the Writer's core contract ("write STRICTLY based on the
research data. Do not hallucinate").

The judge runs on a *stronger / different* model than the system under test
(``@openai/gpt-5-mini``) to avoid self-grading bias. Configure it via the
``JUDGE_MODEL`` env var (routed through the same Portkey gateway).
"""

import os
import sys
from pathlib import Path

from pydantic import BaseModel, Field
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_openai import ChatOpenAI

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Importing this also runs load_env_local() and exposes the gateway creds.
from multi_agent_company import portkey_api_key, portkey_base_url  # noqa: E402

# Default to a stronger model than the system-under-test; override in .env.local.
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "@openai/gpt-5")


class FaithfulnessGrade(BaseModel):
    """Structured verdict from the faithfulness judge."""

    score: float = Field(
        description=(
            "Faithfulness from 0.0 to 1.0. 1.0 = every specific factual claim in "
            "the report is supported by the research data; 0.0 = most specific "
            "claims are unsupported/invented."
        )
    )
    unsupported_claims: list[str] = Field(
        default_factory=list,
        description="Specific factual claims in the report NOT supported by the research data.",
    )
    reasoning: str = Field(description="Brief justification for the score.")


class RelevanceGrade(BaseModel):
    """Structured verdict on how well the report addresses the task."""

    score: float = Field(
        description=(
            "Relevance from 0.0 to 1.0. 1.0 = the report directly and fully "
            "addresses the requested task; 0.0 = off-topic or ignores the task."
        )
    )
    reasoning: str = Field(description="Brief justification for the score.")


class CompletenessGrade(BaseModel):
    """Structured verdict on coverage of the required key points."""

    covered: list[str] = Field(
        default_factory=list,
        description="Required key points that the report meaningfully covers.",
    )
    missing: list[str] = Field(
        default_factory=list,
        description="Required key points that the report fails to cover.",
    )
    reasoning: str = Field(description="Brief justification.")


_base_judge_llm = None
_judges: dict = {}


def _get_judge(schema):
    """Lazily build (and cache) a structured-output judge LLM for ``schema``."""
    global _base_judge_llm
    if schema not in _judges:
        if _base_judge_llm is None:
            _base_judge_llm = ChatOpenAI(
                model=JUDGE_MODEL,
                base_url=portkey_base_url,
                api_key=portkey_api_key,
                default_headers={"x-portkey-api-key": portkey_api_key},
            )
        _judges[schema] = _base_judge_llm.with_structured_output(schema)
    return _judges[schema]


_SYSTEM = (
    "You are a strict fact-checking judge. You are given RESEARCH_DATA (the ONLY "
    "allowed source of facts) and a REPORT that was supposed to be written "
    "strictly from that data.\n\n"
    "Your job: find specific factual claims in the REPORT that are NOT supported "
    "by the RESEARCH_DATA (i.e. hallucinations). Focus on concrete facts: numbers, "
    "prices, dates, named events, quotes, statistics. Do NOT penalize section "
    "headings, generic framing, or reasonable summarization of the data.\n\n"
    "Score faithfulness from 0.0 to 1.0:\n"
    "  1.0 = every specific factual claim is supported by the research data\n"
    "  0.5 = a mix of supported and unsupported claims\n"
    "  0.0 = most specific claims are invented / unsupported\n"
)


def faithfulness(outputs: dict) -> dict:
    """LLM-judge evaluator: is the report grounded in the research data?

    Reads ``research_data`` and ``draft`` from the target's final state.
    Returns a LangSmith result dict with a float score in [0, 1].
    """
    research_data = (outputs or {}).get("research_data") or ""
    draft = (outputs or {}).get("draft") or ""

    if not draft.strip():
        return {"key": "faithfulness", "score": 0.0, "comment": "Empty draft."}
    if not research_data.strip():
        return {
            "key": "faithfulness",
            "score": 0.0,
            "comment": "No research_data to ground the report against.",
        }

    human = (
        f"<RESEARCH_DATA>\n{research_data}\n</RESEARCH_DATA>\n\n"
        f"<REPORT>\n{draft}\n</REPORT>\n\n"
        "Grade the report's faithfulness to the research data."
    )
    grade: FaithfulnessGrade = _get_judge(FaithfulnessGrade).invoke(
        [SystemMessage(content=_SYSTEM), HumanMessage(content=human)]
    )

    comment = grade.reasoning
    if grade.unsupported_claims:
        comment += " | Unsupported: " + "; ".join(grade.unsupported_claims[:5])

    return {"key": "faithfulness", "score": float(grade.score), "comment": comment}


_RELEVANCE_SYSTEM = (
    "You are grading whether a REPORT addresses the requested TASK. Judge topical "
    "relevance and whether it answers what was asked — NOT factual accuracy or "
    "formatting. Score relevance from 0.0 (off-topic) to 1.0 (fully on-topic and "
    "responsive to the task)."
)


def relevance(inputs: dict, outputs: dict) -> dict:
    """LLM-judge evaluator: does the report actually address the task?"""
    task = (inputs or {}).get("task") or ""
    draft = (outputs or {}).get("draft") or ""
    if not draft.strip():
        return {"key": "relevance", "score": 0.0, "comment": "Empty draft."}

    human = (
        f"<TASK>\n{task}\n</TASK>\n\n<REPORT>\n{draft}\n</REPORT>\n\n"
        "Grade how well the report addresses the task."
    )
    grade: RelevanceGrade = _get_judge(RelevanceGrade).invoke(
        [SystemMessage(content=_RELEVANCE_SYSTEM), HumanMessage(content=human)]
    )
    return {"key": "relevance", "score": float(grade.score), "comment": grade.reasoning}


_COMPLETENESS_SYSTEM = (
    "You are checking whether a REPORT meaningfully covers a list of REQUIRED "
    "KEY POINTS. A point counts as covered if the report addresses it in "
    "substance (not necessarily the exact wording). Return which points are "
    "covered and which are missing."
)


def completeness(outputs: dict, reference_outputs: dict) -> dict:
    """LLM-judge evaluator: does the report cover the required key points?

    Score = fraction of ``must_mention`` points the judge deems covered.
    """
    must_mention = (reference_outputs or {}).get("must_mention") or []
    draft = (outputs or {}).get("draft") or ""

    if not must_mention:
        return {"key": "completeness", "score": None, "comment": "No reference key points."}
    if not draft.strip():
        return {"key": "completeness", "score": 0.0, "comment": "Empty draft."}

    human = (
        f"<REQUIRED_KEY_POINTS>\n{must_mention}\n</REQUIRED_KEY_POINTS>\n\n"
        f"<REPORT>\n{draft}\n</REPORT>\n\n"
        "Which required key points are covered vs missing?"
    )
    grade: CompletenessGrade = _get_judge(CompletenessGrade).invoke(
        [SystemMessage(content=_COMPLETENESS_SYSTEM), HumanMessage(content=human)]
    )
    score = len(grade.covered) / len(must_mention)
    score = max(0.0, min(1.0, score))  # clamp in case the judge over-counts
    comment = grade.reasoning
    if grade.missing:
        comment += " | Missing: " + "; ".join(grade.missing[:5])
    return {"key": "completeness", "score": score, "comment": comment}


PHASE2_EVALUATORS = [faithfulness]
PHASE3_EVALUATORS = [relevance, completeness]
