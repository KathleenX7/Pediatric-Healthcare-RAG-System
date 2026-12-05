# Chunk Viewer

Browser viewers for inspecting retrieval results: which chunks each run returned for a question, how they were graded, and how they compare with the gold evidence.

Each viewer is a single standalone HTML file with its data embedded. No server or install is needed. Build an HTML page before opening it for the first time. The examples write to `Chunk_Viewer/output/`.

## Viewers

| File | Shows | Built by |
|---|---|---|
| `output/review_viewer.html` | Every judged chunk per question (`pooled_review.csv`), 11–37 per question, marked with its pooled top-10 rank | `build_review_viewer.py` |
| `output/gemma_viewer.html` | The Gemma BM25 / dense / hybrid runs and the pooled top 10, for the 150 questions in `Eval_Questions/gemma_only/` | `build_gemma_viewer.py` |
| `output/manual_viewer.html` | The 30 manual-review questions in `Manual_experiments.csv`: each question's candidate chunks and every chunk of its gold source article. Reads only that CSV and the chunk files (no pooled review, rankings or grades), so nothing biases the review | `build_manual_viewer.py` |

The builders embed the viewer data in the layouts under `templates/`. `common.py` holds the shared loading code.

## Opening a viewer

```bash
open Chunk_Viewer/output/benchmark30_gemma_dense.html
```

Or double-click the file in Finder. VS Code opens HTML as source, so use **Reveal in Finder** from the Explorer sidebar.

To jump to a question, add its ID to the end of the address, for example `benchmark30_gemma_dense.html#Q007`.

## What's on each page

All viewers share the same layout:

- **Sidebar:** every question, filterable by ID or text. ←/→ (or `k`/`j`) move between questions.
- **Header:** the question, with category, gold source links, and supporting evidence when supplied by the input.
- **Chunk cards:** document title, section headings, chunk type, token count, source link and full text. Click a chunk ID to copy it.
- **Grade badge** (review and Gemma viewers): `reviewed_relevance` from `pooled_review.csv`: **2** direct (green), **1** partial (yellow), **0** irrelevant (grey). Hover to see `suggested_relevance`.
- **Gold doc:** a green left edge and badge mean the chunk comes from one of the question's gold source documents. This only means the document matches, not that the chunk answers the question.
- **Tools:** grid / list layout, expand full text, and highlight terms across all chunks.

Extras per viewer:

- **Review viewer:** each card shows its pooled top-10 rank, or "not top 10" (top-10 cards are blue). You can sort by grade, by rank or by the blind file order, and filter by grade or by in / out of the top 10.
- **Gemma viewer:** tabs switch between runs. Each card lists the chunk's rank in the other runs. It also shows each run's overall metrics and per-question nDCG@10 (same formula as `Qdrant/score_experiments.py`). There are two more tabs:
  - **Compare side by side:** the runs as columns. Hover a chunk to outline it in the other columns.
  - **Gold source doc chunks:** every chunk of the gold document(s) in order, with a filter for relevant chunks a run missed.
- **Manual viewer:** a **Candidate chunks** tab in rank or file order and a **Gold source doc chunks** tab that marks which article chunks are candidates when the input supplies gold source documents.

## Building

The viewer builders require Python 3.9 or later and use only the standard library.

Build from the repo root and refresh the browser after rebuilding. For Benchmark30, use the commands in [View Benchmark30 or a custom CSV](#view-benchmark30-or-a-custom-csv). The default commands below use the legacy inputs listed under [Inputs](#inputs). This checkout does not include the `Eval_Questions/` and `Chunks/` inputs needed for full legacy builds.

```bash
python3 Chunk_Viewer/build_review_viewer.py
python3 Chunk_Viewer/build_gemma_viewer.py
python3 Chunk_Viewer/build_manual_viewer.py   # --input <csv> for another file
```

`build_gemma_viewer.py` picks up every `<model>_<strategy>_top10.csv` in its folder as a tab. To build it for another results folder:

```bash
python3 Chunk_Viewer/build_gemma_viewer.py --runs-dir Eval_Questions/<folder> --out Chunk_Viewer/output/<name>.html
```

### View Benchmark30 or a custom CSV

Use the manual viewer builder to inspect the candidate set or one retrieval run. Open the generated HTML in a browser.

```bash
python3 Chunk_Viewer/build_manual_viewer.py \
  --input benchmark30/30_Questions.csv \
  --chunks benchmark30/30_questions_chunks.jsonl \
  --out Chunk_Viewer/output/benchmark30_candidates.html

python3 Chunk_Viewer/build_manual_viewer.py \
  --input benchmark30/results/embeddinggemma2_dense_rankings.csv \
  --chunks benchmark30/30_questions_chunks.jsonl \
  --out Chunk_Viewer/output/benchmark30_gemma_dense.html
```

A custom CSV needs one row per question and chunk, with `question_id`, `question`, and `chunk_id` columns. Use `rank` or `candidate_rank` for positive integer positions within a question. Without either column, chunks appear in file order. The first occurrence of each question sets its place in the sidebar.

You can supply `chunk_text` directly in the CSV, with optional `document_title`, `section`, and `source_url` columns. Use `--chunks` to supply a JSONL file with one chunk object per line, keyed by `chunk_id`. The viewer reads `text` (or `embedding_text`) and metadata such as `document_title`, `heading_path`, and `canonical_url`. Matching JSONL records take precedence over inline text. The manual viewer leaves retrieval scores and relevance grades out of the display.

### Inputs

| File | Used for |
|---|---|
| `Eval_Questions/questions_benchmark_300.csv` | Question text, category, gold source documents and evidence |
| `Eval_Questions/pooled_top10.csv` | Fused top-10 rankings (rank badges and the gemma viewer's pooled tab) |
| `Eval_Questions/pooled_review.csv` | Relevance grades (and the chunk list for the review viewer) |
| `Eval_Questions/gemma_only/*_top10.csv`, `experiment_metrics.csv` | Gemma run rankings and metrics |
| `Chunk_Viewer/inputs/Manual_experiments.csv` | Manual-review questions and candidate chunk IDs (`Header-Aware Chunks` column) |
| `Chunks/chunks_cps.jsonl`, `Chunks/chunks_hc.jsonl` | Chunk text and metadata |

Chunks are matched by `chunk_id`. If the chunks are regenerated with a different chunker version or config, their IDs change, so the rankings and grades must be regenerated with them.
