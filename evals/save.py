"""Helper to persist LangSmith eval results to a local file.

Used by both eval runners so the save behaviour stays consistent. Supports
``.csv`` and ``.json`` (inferred from the path suffix). This is additive: the
results are still uploaded to LangSmith regardless.
"""

import json
from pathlib import Path


def save_results(results, out_path: str) -> None:
    """Save an ``ExperimentResults`` object to ``out_path`` (.csv or .json)."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    df = results.to_pandas()
    if path.suffix == ".csv":
        df.to_csv(path, index=False)
    elif path.suffix == ".json":
        # Use the stdlib json encoder rather than pandas' ujson: ujson's
        # force_ascii=False path crashes on stray control bytes (e.g. 0x88)
        # that can appear in LLM-generated text. ``default=str`` guards against
        # any non-serializable cell values.
        records = df.to_dict(orient="records")
        path.write_text(
            json.dumps(records, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
    else:
        raise ValueError(f"Unsupported --out extension '{path.suffix}'. Use .csv or .json.")

    print(f"Saved {len(df)} rows to {path}")
