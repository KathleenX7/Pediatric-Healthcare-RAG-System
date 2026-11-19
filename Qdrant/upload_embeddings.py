"""Load exported chunk vectors into separate collections in local Qdrant."""

import argparse
import json
import math
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient, models

ROOT = Path(__file__).resolve().parents[1]
DIMENSIONS = 768
EXPORTS = {
    "medcpt": ("embeddings_medcpt.json", "ncbi/MedCPT-Article-Encoder", models.Distance.DOT),
    "embeddinggemma2": (
        "embeddings_gemma.json", "google/embeddinggemma-2", models.Distance.COSINE,
    ),
}


def load_points(path, model_name):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["model"] != model_name or data["dimensions"] != DIMENSIONS:
        raise ValueError(f"{path} must contain {DIMENSIONS}-dimensional vectors from {model_name}")

    points = []
    chunk_ids = set()
    for item in data["embeddings"]:
        chunk_id = item["chunk_id"]
        if not isinstance(chunk_id, str) or not chunk_id.strip() or chunk_id in chunk_ids:
            raise ValueError(f"{path} contains a missing or duplicate chunk ID: {chunk_id!r}")
        chunk_ids.add(chunk_id)
        vector = item["vector"]
        if len(vector) != DIMENSIONS or not all(math.isfinite(value) for value in vector):
            raise ValueError(f"{path} contains an invalid vector for {chunk_id}")
        points.append(models.PointStruct(
            id=str(uuid5(NAMESPACE_URL, chunk_id)),
            vector=vector,
            payload={
                **item["metadata"],
                "chunk_id": chunk_id,
                "text": item["text"],
                "embedding_text": item["embedding_text"],
                "embedding_model": model_name,
                "input_truncated": item["input_truncated"],
            },
        ))
    if not points:
        raise ValueError(f"No embeddings found in {path}")
    return points


def upload(client, collection, distance, points):
    if client.collection_exists(collection):
        vectors = client.get_collection(collection).config.params.vectors
        if not isinstance(vectors, models.VectorParams) or (
            vectors.size != DIMENSIONS or vectors.distance != distance
        ):
            raise ValueError(f"Collection {collection!r} has an incompatible vector configuration")
    else:
        client.create_collection(
            collection_name=collection,
            vectors_config=models.VectorParams(size=DIMENSIONS, distance=distance),
        )

    for start in range(0, len(points), 128):
        client.upsert(collection_name=collection, points=points[start:start + 128], wait=True)
    total = client.count(collection_name=collection, exact=True).count
    print(f"{collection}: upserted {len(points)} chunks, {total} total points")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", nargs="?", choices=("both", *EXPORTS), default="both")
    parser.add_argument("--embeddings-dir", type=Path, default=ROOT / "Embeddings")
    parser.add_argument("--db-path", type=Path, default=ROOT / "qdrant_data")
    args = parser.parse_args()
    collections = EXPORTS if args.model == "both" else (args.model,)

    try:
        pending = []
        for collection in collections:
            filename, model_name, distance = EXPORTS[collection]
            path = args.embeddings_dir / filename
            pending.append((collection, distance, load_points(path, model_name)))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))

    client = QdrantClient(path=str(args.db_path))
    try:
        for collection, distance, points in pending:
            upload(client, collection, distance, points)
    finally:
        client.close()


if __name__ == "__main__":
    main()
