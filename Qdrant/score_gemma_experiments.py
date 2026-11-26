"""Score EmbeddingGemma 2 BM25, hybrid, and dense retrieval at multiple cutoffs for even-numbered questions."""

import re

from score_experiments import EVAL_DIR, main

METRICS = (
    ("recall", 1), ("recall", 3), ("recall", 5), ("recall", 10),
    ("mrr", 3), ("mrr", 5), ("mrr", 10),
    ("ndcg", 3), ("ndcg", 5), ("ndcg", 10),
)

def is_even_question(question_id):
    match = re.search(r"[0-9]+$", question_id)
    if match is None:
        raise ValueError(f"Question ID has no numeric suffix: {question_id!r}")
    return int(match.group()) % 2 == 0


if __name__ == "__main__":
    main(
        model_names=("embeddinggemma2",),
        metric_specs=METRICS,
        question_filter=is_even_question,
        default_output=EVAL_DIR / "gemma_only" / "experiment_metrics.csv",
        description=__doc__,
    )
