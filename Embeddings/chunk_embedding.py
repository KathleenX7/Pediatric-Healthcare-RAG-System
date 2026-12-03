"""Shared JSONL input and vector export for the two embedding commands."""

import argparse
import json
import math
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
CHUNKS_DIR = DIRECTORY.parent / "Chunks"
INPUTS = (CHUNKS_DIR / "chunks_cps.jsonl", CHUNKS_DIR / "chunks_hc.jsonl")
DIMENSIONS = 768


def load_chunks(paths, limit):
    chunks = []
    ids = set()
    for path in paths:
        with path.open(encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if not isinstance(chunk, dict):
                    raise ValueError(f"{path}:{line_number}: expected a chunk object")
                chunk_id = chunk.get("chunk_id")
                if not isinstance(chunk_id, str) or not chunk_id.strip() or chunk_id in ids:
                    raise ValueError(f"{path}:{line_number}: missing or duplicate chunk ID")
                if not isinstance(chunk.get("text"), str) or not chunk["text"].strip():
                    raise ValueError(f"{path}:{line_number}: missing chunk text")
                ids.add(chunk_id)
                chunks.append(chunk)
                if len(chunks) == limit:
                    return chunks
    if not chunks:
        raise ValueError("No chunks in the input files")
    return chunks


def run(model_name, output_name, embed):
    parser = argparse.ArgumentParser(description=f"Embed document chunks with {model_name}.")
    parser.add_argument(
        "--input", type=Path, nargs="+", default=INPUTS,
        help="JSONL input files (defaults to chunks_cps.jsonl and chunks_hc.jsonl).",
    )
    parser.add_argument("--output", type=Path, default=DIRECTORY / output_name)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--limit", type=int, help="Embed the first N chunks for a smoke test.")
    args = parser.parse_args()
    if args.batch_size < 1 or (args.limit is not None and args.limit < 1):
        parser.error("--batch-size and --limit must be positive")
    if args.output.resolve() in {path.resolve() for path in args.input}:
        parser.error("--output must differ from --input")

    chunks = load_chunks(args.input, args.limit)
    entries = []
    truncated_count = 0
    for chunk, (embedding_input, vector, truncated) in zip(
        chunks, embed(chunks, args.batch_size), strict=True
    ):
        if len(vector) != DIMENSIONS or not all(math.isfinite(value) for value in vector):
            raise ValueError(f"Invalid embedding for {chunk['chunk_id']}")
        entries.append({
            "chunk_id": chunk["chunk_id"],
            "text": chunk["text"],
            "embedding_text": embedding_input,
            "vector": vector,
            "metadata": {
                key: value for key, value in chunk.items()
                if key not in {"chunk_id", "text", "embedding_text"}
            },
            "input_truncated": truncated,
        })
        truncated_count += truncated

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as stream:
        json.dump({"model": model_name, "dimensions": DIMENSIONS, "embeddings": entries},
                  stream, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    print(f"Saved {len(entries)} embeddings to {args.output}. Truncated inputs: {truncated_count}.")
