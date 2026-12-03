# Retrieval experiment runbook

Run the commands from the repository root. The order is **prepare chunks → embed with both models → upload → pool → review → score**. You can run a single search anytime after upload.

## 1. Set up the environment

Create the virtual environment if you do not already have one, then install the dependencies.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

The embedding and dense search commands may download model weights from Hugging Face on their first run.

## 2. Start with the header-aware chunks

Both models read [Chunks/chunks_cps.jsonl](Chunks/chunks_cps.jsonl) and [Chunks/chunks_hc.jsonl](Chunks/chunks_hc.jsonl) by default. If you refresh the corpus, follow the [crawler guide](WebCrawler/pediatric_crawler/README.md) to produce the extracted JSONL, then write each publisher’s header-aware chunks to the matching file. Pass `--input path/to/cps.jsonl path/to/hc.jsonl` to use different files.

## 3. Embed the chunks with both models

```bash
.venv/bin/python Embeddings/embed_medcpt.py
.venv/bin/python Embeddings/embed_embeddinggemma2.py
```

These commands write `Embeddings/embeddings_medcpt.json` and `Embeddings/embeddings_gemma.json`. Both use the same chunk IDs and text. [chunk_embedding.py](Embeddings/chunk_embedding.py) is shared code called by the two commands.

## 4. Upload the embeddings to local Qdrant

```bash
.venv/bin/python Qdrant/upload_embeddings.py
```

The uploader loads both exports into separate collections in `qdrant_data/`. The `medcpt` collection uses dot product and `embeddinggemma2` uses cosine similarity. Pass `medcpt` or `embeddinggemma2` as a positional argument to upload just one model.

## 5. Try a single search (optional)

```bash
.venv/bin/python Qdrant/search_chunks.py medcpt hybrid "What is acute otitis media?" --top-k 10
```

Choose `medcpt` or `embeddinggemma2`, then `dense`, `bm25`, or `hybrid`, then the quoted question. The command prints ranked chunks as JSON. The default is five results.

## 6. Run all six experiments and pool the results

```bash
.venv/bin/python Qdrant/run_experiments.py
```

Both model collections must contain identical chunks. CPS and Health Canada can have different chunk configuration hashes. Each publisher must use a single hash within an experiment.

This reads [questions_benchmark_300.csv](Eval_Questions/questions_benchmark_300.csv) and runs all three retrieval strategies for each model. For each question, it pools the six top-10 lists and deduplicates by chunk ID. The outputs are:

- `Eval_Questions/pooled_review.csv` contains the unique candidates in blinded order.
- `Eval_Questions/pooled_top10.csv` contains the pooled top 10 chunk IDs per question, ordered by reciprocal rank fusion.

The pooling command preserves existing output files. Use `--output-dir` for a new run if those CSVs already exist.

## 7. Review the pooled candidates

Open `pooled_review.csv` and fill in `reviewed_relevance` for every row. The `suggested_relevance` column can help when a candidate matches a source passage from the benchmark.

| Grade | Meaning |
| --- | --- |
| 0 | Irrelevant |
| 1 | Partially relevant or useful context |
| 2 | Directly relevant and supports answering the question or a required part of it |

Use the blinded review CSV during grading. Save the reviewed file as CSV with its headers intact.

## 8. Score the six experiments

```bash
.venv/bin/python Qdrant/score_experiments.py
```

The scorer reruns retrieval against the same questions and database, checks that the candidate pool matches the reviewed pool, and writes `Eval_Questions/experiment_metrics.csv`. Each experiment gets one row with Recall@10, MRR@10, and nDCG@10. Recall and MRR count grades 1 and 2 as relevant. nDCG gives grade 2 more weight. Questions with no relevant judged chunks are reported separately and excluded from the averages.

Step 8 also writes one ranked CSV per model and strategy beside the metrics file, such as `medcpt_dense_top10.csv`. Each lists the retrieved chunk IDs in order using the same columns as `pooled_top10.csv`. The pooled file shows the combined retrieval ranking. The reviewed grades in `pooled_review.csv` are the ground truth for scoring.

If you pooled into another directory, pass its reviewed CSV with `--judgments` and choose the metrics path with `--output`.

### Score only EmbeddingGemma 2 (optional)

```bash
.venv/bin/python Qdrant/score_gemma_experiments.py
```

This scores BM25, hybrid, and dense for even-numbered question IDs (Q002, Q004, and so on) using the reviewed pool. It writes the summary metrics and three top-10 ranking CSVs under `Eval_Questions/gemma_only/`. The reviewed pool can include chunks retrieved only by MedCPT. Every chunk retrieved by the Gemma runs still needs a reviewed grade.

## When to repeat steps

- **New question or retrieval strategy for a quick lookup** → run the search command.
- **New benchmark questions** → pool, review, and score again.
- **New corpus or chunking configuration** → prepare chunks, regenerate both embedding exports, upload, pool, review, and score again. Use a fresh directory with `--db-path` consistently for upload, search, pooling, and scoring. Uploading into an existing collection updates matching IDs and retains older points with different IDs.
