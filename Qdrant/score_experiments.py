"""Score the six retrieval runs against finalized pooled chunk judgments."""

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

from qdrant_client import QdrantClient

from run_experiments import (
    EVAL_DIR, EXPERIMENTS, MODELS, TOP_K, TOP_K_FIELDS, check_corpus, experiment_rankings,
    ranked_chunk_row, read_questions, write_csv,
)
from upload_embeddings import ROOT


def read_judgments(path, questions, *, skipped_ids=()):
    judgments = defaultdict(dict)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"question_id", "question", "chunk_id", "reviewed_relevance"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(f"{path} must contain the pooled review columns.")
        for row in reader:
            qid = row["question_id"].strip()
            if qid in skipped_ids:
                continue
            if qid not in questions:
                raise ValueError(f"{path}:{reader.line_num}: unknown question ID {qid!r}.")
            chunk_id = row["chunk_id"].strip()
            grade = row["reviewed_relevance"].strip()
            if row["question"].strip() != questions[qid]:
                raise ValueError(f"{path}:{reader.line_num}: question text differs for {qid}.")
            if not chunk_id or chunk_id in judgments[qid]:
                raise ValueError(f"{path}:{reader.line_num}: missing or duplicate chunk for {qid}.")
            if grade not in {"0", "1", "2"}:
                raise ValueError(f"{path}:{reader.line_num}: set reviewed_relevance to 0, 1, or 2.")
            judgments[qid][chunk_id] = int(grade)
    return judgments


def dcg(grades):
    return math.fsum((2**grade - 1) / math.log2(rank + 1)
                     for rank, grade in enumerate(grades, 1))


def question_metrics(ranking, judgments, cutoff=TOP_K):
    """Score direct answers for Recall and MRR, with graded gains for nDCG."""
    direct_answers = sum(grade == 2 for grade in judgments.values())
    if not direct_answers:
        return None
    grades = [judgments[chunk_id] for chunk_id in ranking[:cutoff]]
    ideal = sorted(judgments.values(), reverse=True)[:cutoff]
    first = next((rank for rank, grade in enumerate(grades, 1) if grade == 2), None)
    recall = sum(grade == 2 for grade in grades) / direct_answers
    return recall, 1 / first if first else 0, dcg(grades) / dcg(ideal)


STANDARD_METRICS = (("recall", 10), ("mrr", 10), ("ndcg", 10))
METRIC_INDEX = {"recall": 0, "mrr": 1, "ndcg": 2}


def evaluate(client, questions, judgments, model_names=MODELS, metric_specs=STANDARD_METRICS):
    experiments = [experiment for experiment in EXPERIMENTS if experiment[0] in model_names]
    metrics = {experiment: [] for experiment in experiments}
    ranked_rows = {experiment: [] for experiment in experiments}
    cutoffs = sorted({cutoff for _, cutoff in metric_specs})
    for number, (qid, question) in enumerate(questions.items(), 1):
        runs = experiment_rankings(client, question, model_names)
        gold = judgments.get(qid, {})
        pooled_ids = {chunk_id for ranking in runs.values() for chunk_id, _, _ in ranking}
        if pooled_ids - gold.keys() or (model_names == MODELS and gold.keys() - pooled_ids):
            missing = len(pooled_ids - gold.keys())
            extra = len(gold.keys() - pooled_ids)
            raise ValueError(
                f"{qid}: current pool differs from reviewed pool "
                f"({missing} unjudged, {extra} absent from current pool). "
                "Use the same questions and Qdrant snapshot as the pooling run."
            )
        for experiment, ranking in runs.items():
            ranked_row = ranked_chunk_row(qid, ranking)
            ranked_rows[experiment].append(ranked_row)
            chunk_ids = [chunk_id for chunk_id, _, _ in ranking[:TOP_K]]
            scores = {cutoff: question_metrics(chunk_ids, gold, cutoff) for cutoff in cutoffs}
            if scores[cutoffs[0]] is not None:
                metrics[experiment].append([
                    scores[cutoff][METRIC_INDEX[metric]] for metric, cutoff in metric_specs
                ])
        if number % 25 == 0:
            print(f"Scored {number}/{len(questions)} questions.", flush=True)

    rows = []
    for index, ((model, strategy), scores) in enumerate(metrics.items(), 1):
        means = [f"{math.fsum(values) / len(scores):.8f}" for values in zip(*scores)]
        rows.append([
            index, "Header Aware Chunking", model, strategy,
            *(means or [""] * len(metric_specs)), len(scores), len(questions) - len(scores),
        ])
    return rows, ranked_rows


def main(*, model_names=MODELS, metric_specs=STANDARD_METRICS,
         default_output=EVAL_DIR / "experiment_metrics.csv", description=__doc__,
         question_filter=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--questions", type=Path, default=EVAL_DIR / "questions_benchmark_300.csv")
    parser.add_argument("--judgments", type=Path, default=EVAL_DIR / "pooled_review.csv")
    parser.add_argument("--db-path", type=Path, default=ROOT / "qdrant_data")
    parser.add_argument("--output", type=Path, default=default_output)
    args = parser.parse_args()
    ranking_paths = {
        (model, strategy): args.output.parent / f"{model}_{strategy}_top10.csv"
        for model, strategy in EXPERIMENTS if model in model_names
    }
    outputs = {path.resolve() for path in (args.output, *ranking_paths.values())}
    if len(outputs) != len(ranking_paths) + 1:
        parser.error("Metrics and ranking CSVs must have distinct paths.")
    if outputs & {args.questions.resolve(), args.judgments.resolve()}:
        parser.error("Output CSVs must differ from the input CSVs.")

    try:
        benchmark = list(read_questions(args.questions))
        questions = {
            qid: question for qid, question, _ in benchmark
            if question_filter is None or question_filter(qid)
        }
        skipped_ids = {qid for qid, _, _ in benchmark} - questions.keys()
        if not questions:
            raise ValueError("No benchmark questions found.")
        judgments = read_judgments(args.judgments, questions, skipped_ids=skipped_ids)
        if not args.db_path.is_dir():
            raise ValueError(f"Database not found at {args.db_path}. Run Qdrant/upload_embeddings.py first.")
        client = QdrantClient(path=str(args.db_path))
        try:
            check_corpus(client, model_names)
            rows, ranked_rows = evaluate(client, questions, judgments, model_names, metric_specs)
        finally:
            client.close()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_csv(args.output, (
            "experiment_id", "chunking", "model", "strategy",
            *(f"{metric}_at_{cutoff}" for metric, cutoff in metric_specs),
            "questions_scored", "questions_without_relevant_chunks",
        ), rows)
        for experiment, path in ranking_paths.items():
            write_csv(path, TOP_K_FIELDS, ranked_rows[experiment])
            print(f"Wrote {path}")
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    for _, _, model, strategy, *values, count, excluded in rows:
        labels = {"recall": "Recall", "mrr": "MRR", "ndcg": "nDCG"}
        summary = " ".join(f"{labels[metric]}@{cutoff}={value or 'N/A'}"
                           for (metric, cutoff), value in zip(metric_specs, values, strict=True))
        print(f"{model:16} {strategy:6} {summary} "
              f"({count} scored, {excluded} with no grade-2 judgments)")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
