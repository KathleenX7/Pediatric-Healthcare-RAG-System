"""Run one retrieval configuration against the manually judged questions."""

import argparse
import csv
import math
from pathlib import Path

from embed_chunks_1 import MODELS, ROOT, read_chunks
from retrieve_chunks_3 import METHODS, Retriever, add_search_args, experiment_model, open_database

QUESTIONS = ROOT / "WebCrawler/exp_docs/30_Questions.csv"
RESULTS = ROOT / "Eval_Questions/benchmark30"
CUTOFFS = (3, 5, 10)
METRICS = ("recall", "mrr", "ndcg")


def read_judgments(path, chunks):
    known = {chunk["chunk_id"] for chunk in chunks}
    questions, judgments = {}, {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            qid, question = row["question_id"].strip(), row["question"].strip()
            chunk_id, grade = row["chunk_id"].strip(), row["relevance"].strip()
            # The manual export uses two equivalent phrasings for Q018.
            if qid == "Q018" and question == (
                "What growth or maturity outcomes at birth does Health Canada "
                "associate with cannabis exposure during pregnancy?"
            ):
                question = "What growth or maturity outcomes at birth are associated with cannabis exposure during pregnancy?"
            if not qid or not question or questions.setdefault(qid, question) != question:
                raise ValueError(f"Missing or inconsistent question for {qid!r}")
            grades = judgments.setdefault(qid, {})
            if chunk_id not in known or chunk_id in grades or grade not in {"0", "1", "2"}:
                raise ValueError(f"{qid}: unknown or duplicate chunk or invalid relevance for {chunk_id}")
            grades[chunk_id] = int(grade)
    if not questions:
        raise ValueError(f"No questions in {path}")
    return questions, judgments


def question_metrics(ranking, grades, cutoff):
    gold_count = sum(grade == 2 for grade in grades.values())
    if not gold_count:
        return None
    relevant_ranks = [rank for rank, chunk_id in enumerate(ranking[:cutoff], 1) if grades.get(chunk_id) == 2]
    dcg = math.fsum(1 / math.log2(rank + 1) for rank in relevant_ranks)
    ideal = math.fsum(1 / math.log2(rank + 1) for rank in range(1, min(gold_count, cutoff) + 1))
    return len(relevant_ranks) / gold_count, 1 / relevant_ranks[0] if relevant_ranks else 0, dcg / ideal


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run_experiment(retriever, questions, judgments, model, method, output_dir):
    metrics = {f"{metric}_at_{k}": [] for metric in METRICS for k in CUTOFFS}
    rows = []
    no_gold = unjudged = retrieved = 0
    for qid, question in questions.items():
        hits = retriever.search(model, method, question)
        ranking = [key for key, _ in hits]
        grades = judgments[qid]
        retrieved += len(ranking)
        unjudged += sum(key not in grades for key in ranking)
        for rank, (key, score) in enumerate(hits, 1):
            chunk = retriever.chunks[key]
            rows.append(dict(question_id=qid, question=question, rank=rank, chunk_id=key,
                             score=score, relevance=grades.get(key, ""),
                             document_title=chunk["document_title"], source_url=chunk["canonical_url"]))
        if not hits:
            rows.append(dict(question_id=qid, question=question))
        for k in CUTOFFS:
            scores = question_metrics(ranking, grades, k)
            if scores is None:
                no_gold += k == CUTOFFS[0]
                continue
            for metric, score in zip(METRICS, scores, strict=True):
                metrics[f"{metric}_at_{k}"].append(score)
    model_label = model or "none"
    stem = f"{model_label}_{method}"
    path = output_dir / f"{stem}_rankings.csv"
    write_csv(path, ("question_id", "question", "rank", "chunk_id", "score", "relevance",
                     "document_title", "source_url"), rows)
    summary = {
        "embedding_model": model_label, "checkpoint": MODELS.get(model, ""), "retrieval_method": method,
        **{metric: f"{math.fsum(values) / len(values):.8f}" if values else ""
           for metric, values in metrics.items()},
        "questions_total": len(questions), "questions_scored": len(questions) - no_gold,
        "questions_without_grade_2": no_gold, "retrieved_hits": retrieved, "unjudged_hits": unjudged,
    }
    print(f"Wrote {path} ({unjudged} of {retrieved} hits unjudged)")
    return summary


def add_evaluation_args(parser):
    add_search_args(parser)
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--output-dir", type=Path, default=RESULTS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=str.lower, choices=[*MODELS, "none"])
    parser.add_argument("--method", choices=METHODS, required=True)
    add_evaluation_args(parser)
    args = parser.parse_args()
    model = experiment_model(parser, args.model, args.method)
    client = None
    try:
        chunks = read_chunks(args.chunks)
        questions, judgments = read_judgments(args.questions, chunks)
        client = open_database(args.db_path) if model else None
        rows = run_experiment(Retriever(chunks, client, args.device), questions, judgments,
                              model, args.method, args.output_dir)
        path = args.output_dir / f"{model or 'none'}_{args.method}_metrics.csv"
        write_csv(path, rows.keys(), [rows])
        print(f"Wrote {path}")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    main()
