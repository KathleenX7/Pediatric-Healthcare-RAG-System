"""Pool the top ten results of six retrieval runs over the same indexed chunks."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient

from search_chunks import fuse_rankings, hybrid_depth, search, tokenize
from upload_embeddings import EXPORTS, ROOT

TOP_K = 10
TOP_K_FIELDS = ("question_id", *(f"chunk_{rank}" for rank in range(1, TOP_K + 1)))
MODELS = ("embeddinggemma2", "medcpt")
EXPERIMENTS = tuple(
    (model, strategy)
    for model in MODELS
    for strategy in ("bm25", "hybrid", "dense")
)
EVAL_DIR = ROOT / "Eval_Questions"


def read_questions(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        seen = set()
        for row in csv.DictReader(stream):
            question_id = row["question_id"].strip()
            question = row["question"].strip()
            if not question_id or not question or question_id in seen:
                raise ValueError(f"Missing question or missing/duplicate ID: {question_id!r}")
            seen.add(question_id)
            yield question_id, question, json.loads(row["supporting_evidence"])


def collection_corpus(client, collection):
    """Compare source text and chunking provenance across the model collections."""
    corpus = {}
    offset = None
    while True:
        points, offset = client.scroll(collection, limit=256, offset=offset, with_payload=True)
        for point in points:
            p = point.payload
            chunk_id = p["chunk_id"]
            if chunk_id in corpus or p["embedding_model"] != EXPORTS[collection][1]:
                raise ValueError(f"Duplicate chunk or wrong embedding model in {collection}: {chunk_id}")
            corpus[chunk_id] = (
                p["doc_id"], p["text"], p.get("document_title"),
                p.get("publisher") or "(unknown publisher)", p.get("chunk_config_hash"),
            )
        if offset is None:
            return corpus


def check_corpus(client, model_names=MODELS):
    for model in model_names:
        if not client.collection_exists(model):
            raise ValueError(f"Missing collection {model!r}. Run Qdrant/upload_embeddings.py first.")
    corpus = collection_corpus(client, model_names[0])
    if not corpus:
        raise ValueError(f"Collection {model_names[0]!r} contains no chunks.")
    if any(collection_corpus(client, model) != corpus for model in model_names[1:]):
        raise ValueError("Upload the same chunk corpus to both collections before comparing runs.")
    config_hashes = defaultdict(set)
    for _, _, _, publisher, config_hash in corpus.values():
        config_hashes[publisher].add(config_hash)
    for publisher, hashes in config_hashes.items():
        if len(hashes) > 1:
            raise ValueError(f"The collections contain multiple chunking configurations for {publisher}.")


def experiment_rankings(client, question, model_names=MODELS):
    rankings = {}
    for model in model_names:
        depth = hybrid_depth(TOP_K)
        lexical = search(client, model, "bm25", question, depth)
        dense = search(client, model, "dense", question, depth)
        hybrid = fuse_rankings((dense, lexical), TOP_K)
        for strategy, ranking in (
            ("bm25", lexical[:TOP_K]), ("hybrid", hybrid), ("dense", dense[:TOP_K])
        ):
            # Align runs by source chunk ID, independently of database point IDs.
            rankings[model, strategy] = [(p["chunk_id"], score, p) for _, score, p in ranking]
    return rankings


def pool(client, question):
    rankings = experiment_rankings(client, question)
    return fuse_rankings(rankings.values(), TOP_K * len(rankings))


def suggest_grade(payload, evidence):
    """Transfer known passage grades when the full normalized passage is in the chunk."""
    chunk_text = " " + " ".join(tokenize(payload["text"])) + " "
    matching = []
    for item in evidence:
        if item["document_id"] == payload["doc_id"]:
            passage = " ".join(tokenize(item["supporting_passage"]))
            if passage and f" {passage} " in chunk_text:
                matching.append(item["relevance_grade"])
    return max(matching, default="")


def ranked_chunk_row(question_id, ranking):
    chunk_ids = [chunk_id for chunk_id, _, _ in ranking[:TOP_K]]
    return [question_id, *chunk_ids, *[""] * (TOP_K - len(chunk_ids))]


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Enter final judgments in pooled_review.csv under reviewed_relevance "
            "(0 = irrelevant, 1 = partial/context, 2 = direct). "
            "A blank suggested_relevance means a reviewer still needs to assess the chunk."
        ),
    )
    parser.add_argument("--questions", type=Path, default=EVAL_DIR / "questions_benchmark_300.csv")
    parser.add_argument("--db-path", type=Path, default=ROOT / "qdrant_data")
    parser.add_argument("--output-dir", type=Path, default=EVAL_DIR)
    parser.add_argument("--limit", type=int, help="Run only the first N questions for a smoke test.")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive.")
    if not args.db_path.is_dir():
        parser.error(f"Database not found at {args.db_path}. Run Qdrant/upload_embeddings.py first.")

    review_path = args.output_dir / "pooled_review.csv"
    rankings_path = args.output_dir / "pooled_top10.csv"
    if review_path.exists() or rankings_path.exists():
        parser.error("Output CSV already exists. Choose a different --output-dir to preserve it.")

    review_rows, ranked_rows = [], []
    client = QdrantClient(path=str(args.db_path))
    try:
        questions = list(read_questions(args.questions))[:args.limit]
        if not questions:
            raise ValueError("No questions found.")
        check_corpus(client)
        for number, (question_id, question, evidence) in enumerate(questions, 1):
            pooled = pool(client, question)
            ranked_rows.append(ranked_chunk_row(question_id, pooled))

            # Blind review order hides both source-system attribution and pool rank.
            for chunk_id, _, p in sorted(pooled, key=lambda hit: uuid5(
                NAMESPACE_URL, f"{question_id}/{hit[0]}"
            )):
                review_rows.append([
                    question_id, question, chunk_id, p["doc_id"], p.get("document_title", ""),
                    p.get("canonical_url", ""), p["text"], suggest_grade(p, evidence), "",
                ])
            if number % 25 == 0:
                print(f"Pooled {number}/{len(questions)} questions.", flush=True)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    finally:
        client.close()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(review_path, (
        "question_id", "question", "chunk_id", "document_id", "document_title",
        "source_url", "chunk_text", "suggested_relevance", "reviewed_relevance",
    ), review_rows)
    write_csv(rankings_path, TOP_K_FIELDS, ranked_rows)
    print(f"Wrote {len(review_rows)} review candidates and {len(ranked_rows)} top-ten rankings.")


if __name__ == "__main__":
    main()
