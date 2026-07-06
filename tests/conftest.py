"""Shared pytest setup.

This runs BEFORE the test modules are imported, which matters because
``multi_agent_company`` has import-time side effects: it loads ``.env.local``,
raises if the Portkey keys are missing, and constructs the LLM / tools / graph.

We therefore:
  1. Make the repo root importable so ``import multi_agent_company`` works.
  2. Inject fake secrets so module import never fails and no real API is hit.
     ``load_env_local()`` only fills vars that aren't already set, so these
     fakes take precedence over ``.env.local``.
  3. Disable LangSmith tracing so unit tests never emit runs to the project.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("PORTKEY_API_KEY", "test-portkey-key")
os.environ.setdefault("PORTKEY_BASE_URL", "https://example.test/v1")
os.environ.setdefault("PORTKEY_MODEL", "@openai/gpt-5-mini")
os.environ.setdefault("TAVILY_API_KEY", "test-tavily-key")

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
