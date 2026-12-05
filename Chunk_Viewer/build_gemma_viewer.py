"""Build a standalone HTML viewer comparing the runs in a results folder (default: gemma_only).

Every <model>_<strategy>_top10.csv in the folder becomes a selectable run, alongside
pooled_top10.csv. Chunks are graded from pooled_review.csv, and each question also lists
every chunk of its gold source document(s).

Requires Python 3.9 or later.
Usage: python3 Chunk_Viewer/build_gemma_viewer.py [--runs-dir DIR] [--out FILE]
Output: Chunk_Viewer/output/gemma_viewer.html (open in a browser)
"""
import argparse
from pathlib import Path

from common import (EVAL, OUTPUT, POOLED_TOP10, fill_source_urls, load_chunks, load_grades,
                    load_questions, read_csv, read_rankings, write_viewer)

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--runs-dir", type=Path, default=EVAL / "gemma_only")
parser.add_argument("--out", type=Path, default=OUTPUT / "gemma_viewer.html")
args = parser.parse_args()

# Runs: one per <model>_<strategy>_top10.csv, plus the pooled top 10.
runs = []
for path in sorted(args.runs_dir.glob("*_top10.csv")):
    model, _, strategy = path.stem[: -len("_top10")].rpartition("_")
    runs.append({"key": path.stem, "model": model, "strategy": strategy,
                 "label": f"{model} · {strategy}", "rankings": read_rankings(path)})
if not runs:
    raise SystemExit(f"No *_top10.csv files in {args.runs_dir}")
# Sort by model, then by strategy: bm25, dense, hybrid, then other strategies alphabetically.
order = {"bm25": 0, "dense": 1, "hybrid": 2}
runs.sort(key=lambda r: (r["model"], order.get(r["strategy"], 9), r["strategy"]))
runs.append({"key": "pooled", "model": "pooled", "strategy": "pooled", "label": "Pooled top 10",
             "rankings": read_rankings(POOLED_TOP10)})

# Per-run metrics, keyed to run key.
metrics_path = args.runs_dir / "experiment_metrics.csv"
metrics = ({f'{row["model"]}_{row["strategy"]}_top10': row for row in read_csv(metrics_path)}
           if metrics_path.exists() else {})

# Only the questions the folder's runs cover, in question-id order.
qids = sorted({q for r in runs[:-1] for q in r["rankings"]})
questions = load_questions(set(qids))
grades = load_grades(set(qids))

# Chunks needed: everything any run retrieved, plus every chunk of each gold document.
gold_docs = {d["id"] for q in questions.values() for d in q["source_docs"]}
needed = {c for r in runs for q in qids for c in r["rankings"].get(q, [])}
chunks, doc_chunks, doc_urls = load_chunks(needed, gold_docs)
fill_source_urls(questions, doc_urls)

data = {
    "qids": qids, "questions": questions, "grades": grades, "chunks": chunks, "docChunks": doc_chunks,
    # The template displays the model as part of the run label.
    "runs": [{k: r[k] for k in ("key", "label", "strategy", "rankings")} | {"metrics": metrics.get(r["key"])}
             for r in runs],
}
out = write_viewer("gemma_template.html", args.out, data)
print(f"Wrote {out} ({len(qids)} questions, {len(runs)} runs, {len(chunks)} chunks, "
      f"{len(gold_docs)} gold docs, {len(needed - chunks.keys())} retrieved chunks missing from chunk files)")
