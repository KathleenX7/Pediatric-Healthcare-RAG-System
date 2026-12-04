# Run the 30-question retrieval benchmark

Run these commands from the repository root. The inputs are the [176 chunks](30_questions_chunks.jsonl) and the [30 manually graded questions](30_Questions.csv). The [source documents](manual_benchmark_documents.jsonl) are also included for reference.

## Set up Python

If you already have the project environment with dependencies installed, go to step 1. Otherwise, create it and install the dependencies.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

The first embedding run downloads four model checkpoints from Hugging Face. Qdrant runs locally inside the scripts.

## 1. Embed the chunks

```bash
.venv/bin/python benchmark30/scripts/embed_chunks_1.py
```

This writes four embedding exports to `benchmark30/data/embeddings/`. The embedding input includes the document title, section headings, publisher, document type, and chunk text. If the input exceeds a model’s length limit, the script repeats the metadata in each window and combines the window vectors into one vector per chunk.

| Model flag | Checkpoint |
| --- | --- |
| `embeddinggemma2` | `google/embeddinggemma-2` |
| `bge-m3` | `BAAI/bge-m3` |
| `qwen` | `Qwen/Qwen3-Embedding-0.6B` |
| `minilm` | `sentence-transformers/all-MiniLM-L6-v2` |

Use `--model <flag>` to embed just one model. If you run into memory limits, lower `--batch-size` or use `--device cpu`.

## 2. Upload to Qdrant

```bash
.venv/bin/python benchmark30/scripts/upload_embeddings_2.py
```

This stores the vectors and full chunk metadata under `benchmark30/data/qdrant/`, with a separate collection per model. Use `--model <flag>` if you only embedded one model and want to try it first.

## 3. Try one search (optional)

```bash
.venv/bin/python benchmark30/scripts/retrieve_chunks_3.py --model bge-m3 --method hybrid "What is a human milk fortifier?"
```

This prints up to 10 ranked chunks as JSON. For dense search, use `--method dense` with a model flag. For the shared keyword search, use `--method bm25` and omit `--model`. Hybrid fuses the BM25 and dense rankings with reciprocal rank fusion, using up to 50 candidates per ranking.

## 4. Run one configuration on all 30 questions (optional)

```bash
.venv/bin/python benchmark30/scripts/evaluate_retrieval_4.py --model bge-m3 --method hybrid
```

This example writes `bge-m3_hybrid_metrics.csv` and `bge-m3_hybrid_rankings.csv` under `benchmark30/results/`. To run just the BM25 baseline, pass `--method bm25` without a model. Its files start with `none_bm25_`.

## 5. Run the full experiment matrix

```bash
.venv/bin/python benchmark30/scripts/run_matrix_5.py
```

Run this after steps 1 and 2. Steps 3 and 4 are optional. The matrix runs dense and hybrid for each of the four models and BM25 once.

- `benchmark30/results/experiment_metrics.csv` contains one row per configuration with Recall, MRR, and nDCG at 3, 5, and 10.
- `benchmark30/results/<model>_<method>_rankings.csv` lists each returned chunk ID in rank order, along with its score and manual relevance grade.
- Reruns replace matching output files. Use `--output-dir benchmark30/results_run2` to keep an earlier run.

## Read the results

All three metrics treat only grade **2** as relevant. The three questions with no grade-2 judgments still get rankings and are excluded from the averages. Blank relevance in the rankings means the hit has no manual judgment. These hits add zero gain and are counted in `unjudged_hits`. Review any unjudged hits before treating the metrics as final, add their grades to the question CSV, and rerun scoring.

If the chunk corpus changes, rerun step 1 and use a fresh Qdrant directory with `--db-path` in step 2 and every later command that uses dense or hybrid search. Check that the manual judgments still match the chunk IDs before scoring.
