import os
import re
from datetime import datetime
from pathlib import Path
from typing import TypedDict, Literal
from pydantic import BaseModel, Field
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_openai import ChatOpenAI
from langchain_tavily import TavilySearch
from langgraph.graph import StateGraph, END
from langchain.agents import create_agent
import sqlite3
from langgraph.checkpoint.sqlite import SqliteSaver
# (InMemorySaver alternative: from langgraph.checkpoint.memory import InMemorySaver)
from langgraph.types import interrupt, Command

# ==========================================
# 0. Load local secrets from .env.local
# ==========================================
def load_env_local(path: str = ".env.local") -> None:
    """Minimal .env loader so we don't need an extra dependency.

    Only sets variables that aren't already present in the environment,
    letting real environment variables take precedence.
    """
    env_path = Path(__file__).resolve().parent / path
    if not env_path.exists():
        return
    for raw_line in env_path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env_local()

# ==========================================
# 1. Define Global State (The Company's Shared Blackboard)
# ==========================================
class ResearchState(TypedDict):
    task: str                  # The user's initial request
    research_data: str         # Data gathered by the researcher
    draft: str                 # The draft written by the writer
    feedback: str              # Revision feedback from the reviewer
    loop_count: int            # Track revisions to prevent infinite loops
    research_count: int        # How many times the Researcher (Tavily) has run
    next_node: str             # Routing decision produced by the Supervisor

# Hard cap on Writer<->Reviewer revision cycles (prevents infinite loops).
MAX_REVISIONS = 2
# Hard cap on how many times the Researcher may run (protects Tavily credits).
MAX_RESEARCH = 1

# ==========================================
# 2. Initialize LLM and Tools
# ==========================================
# Route requests through the Portkey LLM gateway defined in .env.local.
# The gateway is OpenAI-compatible, so we use ChatOpenAI pointed at it and
# authenticate with the Portkey key via the `x-portkey-api-key` header.
# Model slugs use Portkey's provider-prefixed format, e.g. "@openai/gpt-5-mini".
portkey_api_key = os.environ.get("PORTKEY_API_KEY")
portkey_base_url = os.environ.get("PORTKEY_BASE_URL")
portkey_model = os.environ.get("PORTKEY_MODEL", "@openai/gpt-5-mini")
if not portkey_api_key or not portkey_base_url:
    raise RuntimeError(
        "Missing PORTKEY_API_KEY / PORTKEY_BASE_URL. "
        "Set them in .env.local next to this script."
    )

llm = ChatOpenAI(
    model=portkey_model,
    base_url=portkey_base_url,
    api_key=portkey_api_key,
    default_headers={"x-portkey-api-key": portkey_api_key},
)
search_tool = TavilySearch(max_results=3)

# ==========================================
# 3. Define the Nodes (The Virtual Employees)
# ==========================================

# --- Node A: Researcher ---
# Use the official prebuilt method to create an Agent equipped with tools and a thinking loop

# backup 
# researcher_agent = create_agent(
#     llm, 
#     tools=[search_tool],
#     system_prompt="You are a top-tier researcher. Use the search tool to find the latest facts. Summarize all core data points concisely. Do not add conversational filler."
# )

researcher_agent = create_agent(
    llm,
    tools=[search_tool],
    system_prompt="you are a top-tier researcher. User the search tool to find the latest facts. Summarize all core data points concisely. Do not add conversational filler."
)

def researcher_node(state: ResearchState):
    print("🕵️‍♂️ [Researcher] Scouring the web for data...")
    # Combine the initial task with any potential feedback from the reviewer for a better search query
    query = state["task"]
    if state.get("feedback"):
        query += f"\nPay special attention to gathering data for this feedback: {state['feedback']}"
        
    result = researcher_agent.invoke({"messages": [HumanMessage(content=query)]})
    # Extract the Agent's final summarized response and store it in the state
    return {
        "research_data": result["messages"][-1].content,
        "research_count": state.get("research_count", 0) + 1,
    }

# Demo hook: when True, the Writer raises once to simulate a mid-run crash.
# Used by experiments/checkpoint_resume_demo.py; stays False for normal runs/evals.
CRASH_WRITER_ONCE = False

# --- Node B: Writer ---
def writer_node(state: ResearchState):
    global CRASH_WRITER_ONCE
    if CRASH_WRITER_ONCE:
        CRASH_WRITER_ONCE = False  # only crash the first time we reach the Writer
        raise RuntimeError("💥 Simulated Writer crash (checkpoint-resume demo)")
    print("✍️ [Writer] Drafting the report based on the gathered data...")
    prompt = f"""You are a Senior Business Analyst.
    Task: {state['task']}
    
    You MUST write the report STRICTLY based on the following research data. Do not hallucinate or invent any facts:
    <research_data>
    {state['research_data']}
    </research_data>
    
    Historical Review Feedback (if provided, you MUST address these points in your revision):
    <feedback>
    {state.get('feedback', 'None')}
    </feedback>
    
    Please use professional Markdown formatting to output a clear and well-structured report.
    """
    response = llm.invoke([SystemMessage(content=prompt)])
    return {"draft": response.content}

# --- Node C: Reviewer ---
def reviewer_node(state: ResearchState):
    print("🧐 [Reviewer] Inspecting the draft for quality and accuracy...")
    prompt = f"""You are a strict Quality Assurance Inspector.
    Original Task: {state['task']}
    
    Current Draft:
    {state['draft']}
    
    Please check if the draft completes the original task and contains specific, factual data.
    If it is acceptable and high-quality, output ONLY the word "PASS".
    If it is unacceptable, output specific and actionable revision feedback.
    """
    response = llm.invoke([SystemMessage(content=prompt)])
    
    return {
        "feedback": response.content,
        "loop_count": state.get("loop_count", 0) + 1
    }

# --- Node D: Supervisor ---
# Pydantic schema so the LLM is forced to emit exactly one of the valid routes.
class RouterOutput(BaseModel):
    next_node: Literal["Researcher", "Writer", "Reviewer", "FINISH"] = Field(
        description="Decide which worker should receive the task next."
    )

def supervisor_node(state: ResearchState):
    """LLM-based router with deterministic safety guardrails.

    The LLM makes the routing decision (once, stored in state), but hard-coded
    guardrails override it to guarantee the graph always terminates and the
    Researcher/Tavily tool cannot be called more than MAX_RESEARCH times.
    """
    print("\n👨‍💼 [Supervisor] Reviewing progress and routing the task...")

    feedback = (state.get("feedback") or "").strip()
    has_passed = feedback.upper().startswith("PASS")
    loop_count = state.get("loop_count", 0)
    research_count = state.get("research_count", 0)

    # --- Guardrails: these take precedence over the LLM to prevent runaway loops ---
    if has_passed or loop_count >= MAX_REVISIONS:
        print("   -> [Guardrail] Review passed or max revisions reached.")
        return {"next_node": "FINISH"}
    if not state.get("research_data"):
        # Research hasn't happened yet, but never exceed the Tavily budget.
        decision = "Researcher" if research_count < MAX_RESEARCH else "Writer"
        print(f"   -> [Guardrail] {decision}")
        return {"next_node": decision}

    # --- Otherwise, let the LLM decide who works next ---
    can_research = research_count < MAX_RESEARCH
    progress = (
        f"Task Goal: {state['task']}\n"
        f"Is Research Data populated?: {'Yes' if state.get('research_data') else 'No'}\n"
        f"Is Draft populated?: {'Yes' if state.get('draft') else 'No'}\n"
        f"Reviewer Feedback: {feedback or 'Not reviewed yet'}\n"
        f"Revision rounds so far: {loop_count} (max {MAX_REVISIONS})\n"
        f"Research runs used: {research_count} (max {MAX_RESEARCH})\n"
    )
    research_rule = (
        '- If the feedback needs genuinely new facts AND research budget remains, route to "Researcher".\n'
        if can_research
        else '- The research budget is exhausted; NEVER route to "Researcher". Route to "Writer" instead.\n'
    )
    prompt = f"""You are a Project Manager. Read the progress and decide who works next.
    - If 'Draft' is No, route to "Writer".
    - If 'Reviewer Feedback' is "PASS", route to "FINISH".
    {research_rule}    - If the feedback is minor/stylistic, route to "Writer" to revise.
    - After the Writer produces a draft it will automatically go to the Reviewer, so do not route to "Reviewer" yourself.

    Current Progress:
    {progress}
    """

    structured_llm = llm.with_structured_output(RouterOutput)
    decision = structured_llm.invoke([SystemMessage(content=prompt)]).next_node

    # Final safety net: never let the LLM exceed the research budget.
    if decision == "Researcher" and not can_research:
        decision = "Writer"

    print(f"   -> Routing task to: {decision}")
    return {"next_node": decision}


def human_gate(state: ResearchState, config):
    # Off by default -> pass-through. Enabled only when the caller opts in.
    if not config["configurable"].get("human_review", False):
        return {}

    decision = interrupt({
        "draft": state["draft"],
        "reviewer_feedback": state.get("feedback", ""),
        "instructions": "Type 'approve' to finish, or enter revision feedback.",
    })

    text = (decision or "").strip()
    if text.lower() == "approve":
        return {"feedback": "PASS"}
    # Human feedback -> Supervisor will route back to the Writer.
    # NOTE: do NOT bump loop_count here (the Reviewer already owns that counter).
    return {"feedback": text}


# ==========================================
# 4. Orchestrate the Graph (Build the Pipeline)
# ==========================================
workflow = StateGraph(ResearchState)

# Add the employee nodes to the graph
workflow.add_node("Researcher", researcher_node)
workflow.add_node("Writer", writer_node)
workflow.add_node("Reviewer", reviewer_node)
workflow.add_node("HumanGate", human_gate)
workflow.add_node("Supervisor", supervisor_node)

# Set the Entry Point: The task always goes to the Supervisor first
workflow.set_entry_point("Supervisor")

# Add Conditional Edges for the Supervisor (The Router)
# Read the decision the Supervisor already stored in state; do NOT re-run it.
workflow.add_conditional_edges(
    "Supervisor",
    lambda state: state["next_node"],
    {
        "Researcher": "Researcher",
        "Writer": "Writer",
        "Reviewer": "Reviewer",
        "FINISH": END
    }
)

# Standard Edges: Where do employees go after they finish their task?
workflow.add_edge("Researcher", "Supervisor") # Go back to boss after researching
workflow.add_edge("Writer", "Reviewer")       # Send directly to QA after writing

# The Reviewer goes back to the Supervisor. 
# (The Supervisor will read the Reviewer's feedback and route to FINISH or back to work)
# workflow.add_edge("Reviewer", "Supervisor")

workflow.add_edge("Reviewer", "HumanGate")
workflow.add_edge("HumanGate", "Supervisor")

# Compile the Graph
_conn = sqlite3.connect(
    Path(__file__).resolve().parent / "checkpoints.sqlite",
    check_same_thread=False,
)
checkpointer = SqliteSaver(_conn)
app = workflow.compile(checkpointer=checkpointer)


# ==========================================
# 4b. Save the final report to a Markdown file
# ==========================================
def save_report(task: str, draft: str, out_dir: str = "reports") -> Path:
    """Write the final report to reports/<slug>-<timestamp>.md and return the path.

    The file gets a small header (task + generation time) so it's self-contained.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", task.lower()).strip("-")[:50] or "report"
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = Path(__file__).resolve().parent / out_dir / f"{slug}-{timestamp}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    header = f"> **Task:** {task}\n> **Generated:** {datetime.now():%Y-%m-%d %H:%M}\n\n---\n\n"
    out_path.write_text(header + (draft or ""), encoding="utf-8")
    return out_path


# ==========================================
# 5. Run the Application
# ==========================================
if __name__ == "__main__":
    print("🚀 Multi-Agent Company Starting Up!")
    
    graph = app.get_graph()
    png_bytes = graph.draw_mermaid_png()
    with open("graph.png", "wb") as f:
        f.write(png_bytes)
    print("🖼️ Graph diagram saved to: graph.png")
    print(graph.draw_mermaid())
    
    # Define the initial request
    initial_state = {
        "task": "Analyze market reception of a niche open-source developer tool for LLM observability.",
        "research_data": "",
        "draft": "",
        "feedback": "",
        "loop_count": 0,
        "research_count": 0
    }
    
    # Trigger the workflow
    # final_state = app.invoke(initial_state)

    config = {
        "configurable": {
            "thread_id": "llm-observability-report",
            "human_review": True,  # <-- enable human review for final approval
        },
        "run_name": "LLM-observability-report",
        "tags": ["demo", "llm-observability"],
        "metadata": {"task": initial_state["task"]}
    }
    result = app.invoke(initial_state, config)
    while "__interrupt__" in result:
        payload = result["__interrupt__"][0].value
        print("\n----- DRAFT FOR REVIEW -----")
        print(payload["draft"][:2000])
        print("QA feedback:", payload["reviewer_feedback"])
        answer = input(payload["instructions"] + " ")
        result = app.invoke(Command(resume=answer), config)
    
    final_state = result

    snapshot = app.get_state(config)
    print("Resumable?  next =", snapshot.next)   # () means finished
    print("Persisted counters:", {k: snapshot.values.get(k) for k in ("loop_count", "research_count")})

    print("\n🕓 Checkpoint history (newest first):")
    for st in app.get_state_history(config):
        print(f"  step={st.metadata.get('step'):>2}  next={st.next}")

    report_path = save_report(initial_state["task"], final_state["draft"])
    print(f"\n📝 Report saved to: {report_path}")