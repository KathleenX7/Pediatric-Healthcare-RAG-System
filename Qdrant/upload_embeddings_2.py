"""Upload benchmark vectors to one local Qdrant collection per model."""

import argparse
import json
import math
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from embed_chunks_1 import CHUNKS, EXPORT_DIR, MODELS, ROOT, corpus_hash, read_chunks

DB_PATH = ROOT / "data/benchmark30/qdrant"


def collection_name(model):
    return f"benchmark30_{model.replace('-', '_')}"


def load_export(path, model, chunks):
    export = json.loads(path.read_text(encoding="utf-8"))
    if export["model"] != MODELS[model] or export["corpus_hash"] != corpus_hash(chunks):
        raise ValueError(f"{path} was produced for a different model or chunk corpus")
    entries = export["points"]
    vectors = {entry["chunk_id"]: entry["vector"] for entry in entries}
    if len(vectors) != len(entries) or vectors.keys() != {c["chunk_id"] for c in chunks}:
        raise ValueError(f"{path} does not contain exactly one vector per corpus chunk")
    size = len(next(iter(vectors.values())))
    if not size or any(len(v) != size or not all(map(math.isfinite, v)) for v in vectors.values()):
        raise ValueError(f"{path} has inconsistent or invalid vectors")
    return vectors, size


def upload(client, model, chunks, vectors, size):
    from qdrant_client import models

    name = collection_name(model)
    params = models.VectorParams(size=size, distance=models.Distance.COSINE)
    fingerprint = corpus_hash(chunks)
    if not client.collection_exists(name):
        client.create_collection(name, vectors_config=params)
    else:
        current = client.get_collection(name).config.params.vectors
        if not isinstance(current, models.VectorParams) or (current.size, current.distance) != (size, params.distance):
            raise ValueError(f"{name} has incompatible vector settings. Use a fresh --db-path.")
        valid_payload = models.Filter(must=[
            models.FieldCondition(key="benchmark_corpus_hash", match=models.MatchValue(value=fingerprint)),
            models.FieldCondition(key="embedding_model", match=models.MatchValue(value=MODELS[model])),
        ])
        if client.count(name, exact=True).count != client.count(name, count_filter=valid_payload, exact=True).count:
            raise ValueError(f"{name} contains a different corpus. Use a fresh --db-path.")
    for start in range(0, len(chunks), 64):
        points = [
            models.PointStruct(
                id=str(uuid5(NAMESPACE_URL, chunk["chunk_id"])),
                vector=vectors[chunk["chunk_id"]],
                payload={**chunk, "embedding_model": MODELS[model], "benchmark_corpus_hash": fingerprint},
            )
            for chunk in chunks[start:start + 64]
        ]
        client.upsert(name, points=points, wait=True)
    if client.count(name, exact=True).count != len(chunks):
        raise ValueError(f"{name} does not contain the expected number of chunks")
    print(f"{name}: {len(chunks)} chunks")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=[*MODELS, "all"], default="all")
    parser.add_argument("--chunks", type=Path, default=CHUNKS)
    parser.add_argument("--embeddings-dir", type=Path, default=EXPORT_DIR)
    parser.add_argument("--db-path", type=Path, default=DB_PATH)
    args = parser.parse_args()
    from qdrant_client import QdrantClient

    chunks = read_chunks(args.chunks)
    names = MODELS if args.model == "all" else (args.model,)
    exports = {model: load_export(args.embeddings_dir / f"{model}.json", model, chunks) for model in names}
    client = QdrantClient(path=str(args.db_path))
    try:
        for model, (vectors, size) in exports.items():
            upload(client, model, chunks, vectors, size)
    finally:
        client.close()


if __name__ == "__main__":
    main()
