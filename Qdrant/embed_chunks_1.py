"""Embed the 30-question corpus using four independent encoders."""

import argparse
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
CHUNKS = ROOT / "Chunks/30_questions_chunks.jsonl"
EXPORT_DIR = ROOT / "data/benchmark30/embeddings"
MODELS = {
    "embeddinggemma2": "google/embeddinggemma-2",
    "bge-m3": "BAAI/bge-m3",
    "qwen": "Qwen/Qwen3-Embedding-0.6B",
    "minilm": "sentence-transformers/all-MiniLM-L6-v2",
}


def read_chunks(path):
    with path.open(encoding="utf-8-sig") as stream:
        chunks = [json.loads(line) for line in stream if line.strip()]
    ids = {chunk["chunk_id"] for chunk in chunks}
    if not chunks or len(ids) != len(chunks):
        raise ValueError("Chunk corpus must be nonempty with unique chunk IDs")
    return chunks


def corpus_hash(chunks):
    payload = sorted(chunks, key=lambda chunk: chunk["chunk_id"])
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def metadata(chunk):
    title = chunk["document_title"]
    headings = [heading for heading in chunk["heading_path"] if heading != title]
    return "\n".join(filter(None, [" > ".join(headings), chunk.get("publisher"), chunk.get("document_type")]))


def passage(model, chunk, text):
    title = chunk["document_title"]
    body = "\n".join(filter(None, [metadata(chunk), text]))
    if model == "embeddinggemma2":
        return f"title: {title} | text: {body}"
    return f"{title}\n{body}"


@lru_cache(maxsize=1)
def encoder(model, device):
    from sentence_transformers import SentenceTransformer

    options = {}
    if model == "embeddinggemma2":
        options["config_kwargs"] = {"vision_config": None, "audio_config": None}
    return SentenceTransformer(MODELS[model], device=device, **options)


def query_vector(model, question, device):
    prefix = {
        "embeddinggemma2": "task: search result | query: ",
        "qwen": "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: ",
    }.get(model, "")
    return encoder(model, device).encode(
        prefix + question, prompt="", normalize_embeddings=True
    ).tolist()


def passage_windows(model, chunk, tokenizer, limit):
    text = chunk["text"]
    full = passage(model, chunk, text)

    def fits(value):
        return len(tokenizer(value, truncation=False, verbose=False)["input_ids"]) <= limit

    if fits(full):
        return [full]
    overhead = len(tokenizer(passage(model, chunk, ""), verbose=False)["input_ids"])
    budget = limit - overhead
    if budget < 1:
        raise ValueError(f"Metadata exceeds token limit for {chunk['chunk_id']}")
    offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True,
                        truncation=False, verbose=False)["offset_mapping"]
    windows = []
    start = index = 0
    while index < len(offsets):
        stop = min(index + budget, len(offsets))
        while stop > index:
            end = len(text) if stop == len(offsets) else offsets[stop][0]
            candidate = passage(model, chunk, text[start:end])
            if end > start and fits(candidate):
                break
            stop -= 1
        if stop == index:
            raise ValueError(f"No room for chunk text in {chunk['chunk_id']}")
        windows.append(candidate)
        start, index = end, stop
    if not windows:
        raise ValueError(f"Could not encode chunk {chunk['chunk_id']}")
    return windows


def embed(model, chunks, device, batch_size):
    import numpy as np

    loaded = encoder(model, device)
    batches = [passage_windows(model, chunk, loaded.tokenizer, loaded.max_seq_length)
               for chunk in chunks]
    vectors = loaded.encode(
        [window for group in batches for window in group], prompt="", normalize_embeddings=True,
        batch_size=batch_size, show_progress_bar=True,
    )
    points = []
    start = 0
    for chunk, windows in zip(chunks, batches, strict=True):
        end = start + len(windows)
        vector = vectors[start:end].mean(axis=0)
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm == 0:
            raise ValueError(f"Invalid embedding for {chunk['chunk_id']}")
        points.append({"chunk_id": chunk["chunk_id"], "vector": (vector / norm).tolist()})
        start = end
    return points


def write_export(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, allow_nan=False)
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=[*MODELS, "all"], default="all")
    parser.add_argument("--chunks", type=Path, default=CHUNKS)
    parser.add_argument("--output-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--device", help="Sentence Transformers device, e.g. cpu, mps, or cuda")
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    chunks = read_chunks(args.chunks)
    fingerprint = corpus_hash(chunks)
    for model in MODELS if args.model == "all" else (args.model,):
        vectors = embed(model, chunks, args.device, args.batch_size)
        path = args.output_dir / f"{model}.json"
        write_export(path, {"model": MODELS[model], "corpus_hash": fingerprint, "points": vectors})
        print(f"Wrote {len(vectors)} vectors to {path}")


if __name__ == "__main__":
    main()
