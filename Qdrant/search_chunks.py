"""Retrieve chunks from local Qdrant with dense, BM25, or hybrid search."""

import argparse
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from qdrant_client import QdrantClient, models

from upload_embeddings import DIMENSIONS, EXPORTS, ROOT


@lru_cache(maxsize=1)
def load_gemma_encoder(article_encoder):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(
        article_encoder, config_kwargs={"vision_config": None, "audio_config": None},
    )

def encode_query(model, article_encoder, question):
    if model == "medcpt":
        import torch
        from transformers import AutoModel, AutoTokenizer

        checkpoint = "ncbi/MedCPT-Query-Encoder"
        tokenizer = AutoTokenizer.from_pretrained(checkpoint)
        encoder = AutoModel.from_pretrained(checkpoint).eval()
        inputs = tokenizer(question, max_length=64, truncation=True, return_tensors="pt")
        with torch.inference_mode():
            return encoder(**inputs).last_hidden_state[0, 0].tolist()

    encoder = load_gemma_encoder(article_encoder)
    text = f"task: search result | query: {question}"
    if len(encoder.tokenizer(text, truncation=False)["input_ids"]) > encoder.max_seq_length:
        raise ValueError("Question exceeds EmbeddingGemma 2's token limit.")
    return encoder.encode(text, prompt="", normalize_embeddings=True).tolist()


def tokenize(text):
    return re.findall(r"[^\W_]+", text.casefold())


def bm25_search(client, collection, point_filter, question, limit):
    documents = []
    frequency = Counter()
    offset = None
    while True:
        points, offset = client.scroll(
            collection, scroll_filter=point_filter, offset=offset, limit=256,
            with_payload=True, with_vectors=False,
        )
        for point in points:
            payload = point.payload or {}
            # Use the same title and raw chunk text across both collections.
            terms = Counter(tokenize(
                f"{payload.get('document_title') or ''} {payload.get('text') or ''}"
            ))
            documents.append((point.id, payload, terms, sum(terms.values())))
            frequency.update(terms.keys())
        if offset is None:
            break

    count = len(documents)
    query_terms = sorted(set(tokenize(question)) & frequency.keys())
    if not query_terms:
        return []
    average_length = sum(length for _, _, _, length in documents) / count
    idf = {term: math.log1p((count - frequency[term] + 0.5) / (frequency[term] + 0.5))
           for term in query_terms}
    k1, b = 1.2, 0.75
    hits = []
    for point_id, payload, terms, length in documents:
        norm = k1 * (1 - b + b * length / average_length)
        score = math.fsum(
            idf[term] * terms[term] * (k1 + 1) / (terms[term] + norm)
            for term in query_terms if term in terms
        )
        if score > 0:
            hits.append((point_id, score, payload))
    return sorted(hits, key=lambda hit: (-hit[1], hit[2]["chunk_id"]))[:limit]


def fuse_rankings(rankings, limit):
    scores = Counter()
    payloads = {}
    for ranking in rankings:
        for rank, (point_id, _, payload) in enumerate(ranking, 1):
            scores[point_id] += 1 / (60 + rank)
            payloads[point_id] = payload
    ordered = sorted(scores, key=lambda point_id: (-scores[point_id], payloads[point_id]["chunk_id"]))
    return [(point_id, scores[point_id], payloads[point_id]) for point_id in ordered[:limit]]


def hybrid_depth(top_k):
    return max(50, top_k)


def search(client, model, strategy, question, top_k):
    _, article_encoder, distance = EXPORTS[model]
    if not client.collection_exists(model):
        raise ValueError(f"Collection {model!r} is missing. Run Qdrant/upload_embeddings.py first.")
    point_filter = models.Filter(must=[models.FieldCondition(
        key="embedding_model", match=models.MatchValue(value=article_encoder),
    )])
    if not client.count(model, count_filter=point_filter, exact=True).count:
        raise ValueError(f"Collection {model!r} has no points from {article_encoder}.")
    if strategy == "bm25":
        return bm25_search(client, model, point_filter, question, top_k)

    vectors = client.get_collection(model).config.params.vectors
    if not isinstance(vectors, models.VectorParams) or (
        vectors.size != DIMENSIONS or vectors.distance != distance
    ):
        raise ValueError(f"Collection {model!r} has an incompatible vector configuration.")
    query = encode_query(model, article_encoder, question)
    if len(query) != DIMENSIONS or not all(math.isfinite(value) for value in query):
        raise ValueError(f"Expected {DIMENSIONS} finite values in the query embedding.")

    depth = hybrid_depth(top_k) if strategy == "hybrid" else top_k
    points = client.query_points(
        model, query=query, query_filter=point_filter, limit=depth,
        with_payload=True, with_vectors=False,
    ).points
    dense_hits = [(point.id, point.score, point.payload or {}) for point in points]
    if strategy == "dense":
        return dense_hits
    lexical_hits = bm25_search(client, model, point_filter, question, depth)
    return fuse_rankings((dense_hits, lexical_hits), top_k)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=EXPORTS)
    parser.add_argument("strategy", choices=("dense", "bm25", "hybrid"))
    parser.add_argument("question")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--db-path", type=Path, default=ROOT / "qdrant_data")
    args = parser.parse_args()
    question = args.question.strip()
    if not question or args.top_k < 1:
        parser.error("Provide a nonempty question and a positive --top-k.")
    if not args.db_path.is_dir():
        parser.error(f"Database not found at {args.db_path}. Run Qdrant/upload_embeddings.py first.")

    client = QdrantClient(path=str(args.db_path))
    try:
        hits = search(client, args.model, args.strategy, question, args.top_k)
    except ValueError as error:
        parser.error(str(error))
    finally:
        client.close()

    print(json.dumps({
        "question": question,
        "model": args.model,
        "strategy": args.strategy,
        "top_k": args.top_k,
        "results": [
            {**payload, "rank": rank, "score": score}
            for rank, (_, score, payload) in enumerate(hits, 1)
        ],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
