"""Streaming input with locations, canonical JSONL, and atomic run directories."""

import json
import os
import tempfile
from pathlib import Path

from .config import canonical


def read_jsonl(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise ValueError("expected one JSON object per line")
            except (ValueError, json.JSONDecodeError) as error:
                yield line_number, None, f"{path}:{line_number}: {error}"
                continue
            yield line_number, value, None


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_jsonl(path, records):
    with Path(path).open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            value = record.model_dump() if hasattr(record, "model_dump") else record
            stream.write(canonical(value) + "\n")


def atomic_run(output, artifacts):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError(f"output already exists; choose a new run directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".chunking-", dir=output.parent) as temporary:
        staging = Path(temporary) / "run"
        staging.mkdir()
        artifacts(staging)
        if output.exists():
            raise ValueError("output was created concurrently; refusing to overwrite")
        os.rename(staging, output)
