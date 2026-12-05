# Pediatric Healthcare RAG System

## Abstract

**Healthcare professionals and consultants** rely on clinical guidelines, organizational policies, and government publications that are often distributed across multiple sources and updated as new research emerges, making it difficult to locate relevant information and stay up-to-date with evolving recommendations. This project aims to develop a **retrieval-augmented generation (RAG)** assistant that provides efficient, evidence-based access to current Canadian pediatric healthcare information.

Initially, we will develop a **Web Crawler** to collect **pediatric medical documents** from **authoritative Canadian medical sources**, including the Canadian Paediatric Society, Alberta Health Services, and Health Canada. Using our **Pediatric Healthcare RAG System**, collected documents will be parsed, cleaned, and divided into text chunks before being indexed using BM25 keyword search and embedding-based semantic search, combined through hybrid retrieval. Healthcare professionals and consultants will be able to submit pediatric healthcare questions through a Chat UI, receive evidence-based answers grounded in retrieved information, view supporting citations, and follow links to access the original medical documents. Users will be able to ask follow-up questions about previous responses, allowing them to explore pediatric healthcare topics in greater detail. Users will be able to view source information, including publication dates and issuing organizations, to assess the currency and credibility of retrieved evidence.

Using expert-reviewed **benchmark questions** and **evaluation framework**, the team will assess various metrics related to retrieval accuracy, answer correctness, citation support, and the handling of outdated or insufficient evidence. These evaluations will guide the development of a system that helps healthcare professionals efficiently access reliable, up-to-date information supported by authoritative sources.

## Setup

Use Python 3.12. From the repository root, create a virtual environment for crawling and running retrieval experiments, then install [the project dependencies](requirements.txt).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The first embedding run downloads the model checkpoints. Qdrant runs locally. For corpus preparation, use the separate chunking environment below because the chunker pins different dependency versions.

## Reproduce Benchmark30

Use the checked-in inputs to rerun the 30-question benchmark. The [Benchmark30 folder](benchmark30/) contains the [source document snapshot](benchmark30/manual_benchmark_documents.jsonl), the [176 benchmark chunks](benchmark30/30_questions_chunks.jsonl), and the [manually graded questions](benchmark30/30_Questions.csv). Starting from these files keeps the corpus and judgment IDs fixed.

For a fresh run, **no tracked files need to be deleted**. If you already have local data and want to rebuild it from scratch, move aside or remove only these generated directories and then run the commands below:

- `benchmark30/data/embeddings/` contains the embedding exports.
- `benchmark30/data/qdrant/` contains the local vector index.

Keep the three input files, scripts, and checked-in results. Use a separate output directory to preserve the saved baseline.

```bash
source .venv/bin/activate
python benchmark30/scripts/embed_chunks_1.py
python benchmark30/scripts/upload_embeddings_2.py
python benchmark30/scripts/run_matrix_5.py --output-dir benchmark30/results_rerun
```

The matrix runs a shared BM25 baseline and dense and hybrid search with each of four embedding models. It writes per-run rankings and a summary of Recall, MRR, and nDCG at 3, 5, and 10. See the [Benchmark30 runbook](benchmark30/RUNBOOK.md) for checkpoint names, individual searches, and scoring rules.

## Build a corpus from crawler output

### 1. Crawl and select documents

Use the [WebCrawler guide](WebCrawler/pediatric_crawler/README.md) for spider settings and filters. Run Scrapy from `WebCrawler/`. For example, these commands collect small samples from Health Canada and the Canadian Paediatric Society.

```bash
source .venv/bin/activate
(
  cd WebCrawler
  mkdir -p data/extracted
  scrapy crawl health_canada -a only=/en/health-canada/ \
    -O data/extracted/hc_sample.jsonl -s CLOSESPIDER_ITEMCOUNT=5
  scrapy crawl cps -a source_id=CPS_DOCUMENTS \
    -O data/extracted/cps_sample.jsonl -s CLOSESPIDER_ITEMCOUNT=5
)
```

Keep the crawler exports under `WebCrawler/data/extracted/`. Choose the documents you want by `doc_id` or `canonical_url`, then copy each selected **complete document record** into `WebCrawler/data/extracted/selected_documents.jsonl`, one JSON object per line. Preserve the normalized source metadata and sections. The checked-in Benchmark30 document snapshot is an example of this curated file.

### 2. Chunk the selected documents

Use [the Chunking guide](Chunking/README.md) to turn the selected document JSONL into header-aware chunks. Run these commands from the repository root. Choose a fresh output directory for each build.

```bash
python3.12 -m venv .venv/chunking
.venv/chunking/bin/python -m pip install -r Chunking/requirements.lock.txt
.venv/chunking/bin/python -m pip install --no-deps --no-build-isolation -e ./Chunking
.venv/chunking/bin/python -m pediatric_chunking prepare

.venv/chunking/bin/python -m pediatric_chunking build \
  --input WebCrawler/data/extracted/selected_documents.jsonl \
  --registry WebCrawler/source_registry.csv \
  --config Chunking/configs/structure_400.json \
  --output data/chunking/corpus-run-01 \
  --offline --strict
```

The experiment input is `data/chunking/corpus-run-01/chunks.jsonl`. The same folder holds the chunking audit and HTML preview.

### 3. Run experiments on the new corpus

Keep the new chunk JSONL in its chunking output folder and pass it as `--chunks` to the benchmark scripts. Use a separate embeddings directory and Qdrant database for the new corpus. For the example below, save your questions and judgments to `WebCrawler/data/extracted/selected_questions.csv` in the same format as the [Benchmark30 question file](benchmark30/30_Questions.csv), using IDs from the new chunk file.

```bash
source .venv/bin/activate
python benchmark30/scripts/embed_chunks_1.py \
  --chunks data/chunking/corpus-run-01/chunks.jsonl \
  --output-dir benchmark30/data/corpus-run-01/embeddings
python benchmark30/scripts/upload_embeddings_2.py \
  --chunks data/chunking/corpus-run-01/chunks.jsonl \
  --embeddings-dir benchmark30/data/corpus-run-01/embeddings \
  --db-path benchmark30/data/corpus-run-01/qdrant
python benchmark30/scripts/run_matrix_5.py \
  --chunks data/chunking/corpus-run-01/chunks.jsonl \
  --db-path benchmark30/data/corpus-run-01/qdrant \
  --questions WebCrawler/data/extracted/selected_questions.csv \
  --output-dir benchmark30/results_corpus_run_01
```

The default paths for the published benchmark are `benchmark30/manual_benchmark_documents.jsonl` for the curated source snapshot and `benchmark30/30_questions_chunks.jsonl` for the matching chunks. Use the published files together with their original judgments when reproducing Benchmark30. If re-chunking changes the IDs, update the judgments before evaluating the new corpus.

## Inspect chunks and retrieval results

Use the [Chunk Viewer guide](Chunk_Viewer/README.md) after preparing candidate lists or running retrieval. The viewer combines a question or ranking CSV with its matching chunk JSONL to build a standalone HTML page. Open it in a browser to inspect the chunks for each question.

```bash
python Chunk_Viewer/build_manual_viewer.py \
  --input benchmark30/results_rerun/embeddinggemma2_dense_rankings.csv \
  --chunks benchmark30/30_questions_chunks.jsonl \
  --out Chunk_Viewer/output/benchmark30_gemma_dense_rerun.html
```
