"""Checkpoint resume demo.

Proves that LangGraph checkpointing lets a crashed run resume from its last
saved checkpoint instead of starting over.

Flow:
  1. Run the graph but force the Writer to crash the first time it runs.
  2. Inspect the persisted state: it stopped *before* the Writer, yet the
     Researcher's work (research_data / research_count) is already saved.
  3. Resume with the SAME thread_id and input=None -> the graph continues from
     the last checkpoint, runs the Writer, and finishes WITHOUT re-researching.

Run:  python experiments/checkpoint_resume_demo.py
"""
import sys
from pathlib import Path
from uuid import uuid4

# Make the repo root importable when run as `python experiments/...`.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import multi_agent_company as m  # noqa: E402  (also loads .env.local)

app = m.app
# A fresh thread_id so the demo never collides with previous runs.
config = {"configurable": {"thread_id": f"resume-demo-{uuid4()}"}}

initial_state = {
    "task": "Write a brief market analysis of the Meta Quest 3 VR headset.",
    "research_data": "",
    "draft": "",
    "feedback": "",
    "loop_count": 0,
    "research_count": 0,
}


def banner(text):
    print("\n" + "=" * 60 + f"\n{text}\n" + "=" * 60)


# ---- 1. First run: crash inside the Writer -------------------------------
banner("RUN 1 — crashing the Writer mid-run")
m.CRASH_WRITER_ONCE = True
try:
    app.invoke(initial_state, config)
    print("❌ Unexpected: the run completed without crashing.")
except RuntimeError as e:
    print(f"💥 Caught the simulated crash: {e}")

# ---- 2. Inspect the persisted checkpoint ---------------------------------
banner("STATE AFTER CRASH (read back from checkpoints.sqlite)")
snap = app.get_state(config)
print(f"next (what would run on resume): {snap.next}")
print(f"research already done?  research_count = {snap.values.get('research_count')}")
print(f"research_data saved?    {bool(snap.values.get('research_data'))}")
print(f"draft written yet?      {bool(snap.values.get('draft'))}  (expected: False)")

# ---- 3. Resume from the last checkpoint ----------------------------------
banner("RUN 2 — resume with the SAME thread_id (input=None)")
# CRASH_WRITER_ONCE was auto-reset to False inside the node, so no crash now.
final_state = app.invoke(None, config)

banner("RESULT")
print(f"research_count (should be UNCHANGED = no re-research): {final_state.get('research_count')}")
print(f"final draft length: {len(final_state.get('draft', ''))} chars")
print("\n--- draft preview ---")
print((final_state.get("draft") or "")[:300])
