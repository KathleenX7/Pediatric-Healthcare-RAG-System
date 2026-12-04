"""Return up to ten ranked chunks for a question."""

import argparse
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from embed_chunks_1 import CHUNKS, MODELS, corpus_hash, passage, query_vector, read_chunks
from upload_embeddings_2 import DB_PATH, collection_name

METHODS = ("bm25", "dense", "hybrid")
TOP_K = 10
CANDIDATE_DEPTH = 50
RRF_K = 60


def tokenize(text):
    return re.findall(r"[^\W_]+", text.casefold())


class Retriever:
    def __init__(self, chunks, client=None, device=None):
        self.chunks = {chunk["chunk_id"]: chunk for chunk in chunks}
        self.client = client
        self.device = device
        self.fingerprint = corpus_hash(chunks)
        self.verified = set()
        self.terms = {key: Counter(tokenize(passage(None, chunk, chunk["text"])))
                      for key, chunk in self.chunks.items()}
        self.lengths = {key: sum(terms.values()) for key, terms in self.terms.items()}
        self.average_length = sum(self.lengths.values()) / len(chunks)
        self.frequencies = Counter(word for terms in self.terms.values() for word in terms)

    @lru_cache(maxsize=128)
    def bm25(self, question):
        count = len(self.chunks)
        query = sorted(set(tokenize(question)) & self.frequencies.keys())
        idf = {word: math.log1p((count - self.frequencies[word] + 0.5)
                                / (self.frequencies[word] + 0.5)) for word in query}
        hits = []
        for key, terms in self.terms.items():
            norm = 1.2 * (0.25 + 0.75 * self.lengths[key] / self.average_length)
            score = math.fsum(idf[word] * terms[word] * 2.2 / (terms[word] + norm)
                              for word in query if word in terms)
            if score > 0:
                hits.append((key, score))
        return sorted(hits, key=lambda hit: (-hit[1], hit[0]))[:CANDIDATE_DEPTH]

    def verify_collection(self, model):
        if model in self.verified:
            return
        from qdrant_client import models

        name = collection_name(model)
        if not self.client.collection_exists(name):
            raise ValueError(f"Missing {name}. Run upload_embeddings_2.py first.")
        expected = models.Filter(must=[
            models.FieldCondition(key="benchmark_corpus_hash", match=models.MatchValue(value=self.fingerprint)),
            models.FieldCondition(key="embedding_model", match=models.MatchValue(value=MODELS[model])),
        ])
        total = self.client.count(name, exact=True).count
        valid = self.client.count(name, count_filter=expected, exact=True).count
        if total != len(self.chunks) or valid != total:
            raise ValueError(f"{name} does not match the chunk corpus. Rerun steps 1 and 2.")
        self.verified.add(model)

    @lru_cache(maxsize=128)
    def dense(self, model, question):
        self.verify_collection(model)
        hits = self.client.query_points(
            collection_name(model), query=query_vector(model, question, self.device),
            limit=CANDIDATE_DEPTH, with_payload=["chunk_id"], with_vectors=False,
        ).points
        return sorted(((point.payload["chunk_id"], point.score) for point in hits),
                      key=lambda hit: (-hit[1], hit[0]))

    def search(self, model, method, question):
        if method == "bm25":
            return self.bm25(question)[:TOP_K]
        dense = self.dense(model, question)
        if method == "dense":
            return dense[:TOP_K]
        fused = Counter()
        for ranking in (self.bm25(question), dense):
            for rank, (key, _) in enumerate(ranking, 1):
                fused[key] += 1 / (RRF_K + rank)
        return sorted(fused.items(), key=lambda hit: (-hit[1], hit[0]))[:TOP_K]


def experiment_model(parser, model, method):
    if method == "bm25":
        if model not in (None, "none"):
            parser.error("BM25 uses the shared corpus. Omit --model or use --model none.")
        return None
    if model not in MODELS:
        parser.error("Specify an embedding model for dense or hybrid retrieval.")
    return model


def add_search_args(parser):
    parser.add_argument("--chunks", type=Path, default=CHUNKS)
    parser.add_argument("--db-path", type=Path, default=DB_PATH)
    parser.add_argument("--device")


def open_database(path):
    from qdrant_client import QdrantClient

    if not path.is_dir():
        raise ValueError(f"Database missing at {path}. Run upload_embeddings_2.py first.")
    return QdrantClient(path=str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=str.lower, choices=[*MODELS, "none"])
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("question")
    add_search_args(parser)
    args = parser.parse_args()
    model = experiment_model(parser, args.model, args.method)
    if not args.question.strip():
        parser.error("Question must not be blank")
    client = None
    try:
        chunks = read_chunks(args.chunks)
        client = open_database(args.db_path) if model else None
        retriever = Retriever(chunks, client, args.device)
        hits = retriever.search(model, args.method, args.question)
        print(json.dumps([{"rank": rank, "score": score, **retriever.chunks[key]}
                          for rank, (key, score) in enumerate(hits, 1)], ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    main()
