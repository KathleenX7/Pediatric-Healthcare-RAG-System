"""Build a standalone HTML viewer comparing the runs in a results folder (default: gemma_only).

Every <model>_<strategy>_top10.csv in the folder becomes a selectable run, alongside
pooled_top10.csv. Chunks are graded from pooled_review.csv, and each question also lists
every chunk of its gold source document(s).

Usage: python3 Chunk_Viewer/build_gemma_viewer.py [--runs-dir DIR] [--out FILE]
Output: Chunk_Viewer/gemma_viewer.html (open in a browser)
"""
import argparse
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EVAL = ROOT / "Eval_Questions"
CHUNK_FILES = [ROOT / "Chunks" / "chunks_cps.jsonl", ROOT / "Chunks" / "chunks_hc.jsonl"]
TEMPLATE = HERE / "gemma_template.html"

csv.field_size_limit(10**9)


def load_json(value):
    try:
        return json.loads(value or "[]")
    except json.JSONDecodeError:
        return []


def read_rankings(path):
    with open(path, newline="") as f:
        return {row["question_id"]: [row[f"chunk_{i}"] for i in range(1, 11) if row.get(f"chunk_{i}")]
                for row in csv.DictReader(f)}


parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--runs-dir", type=Path, default=EVAL / "gemma_only")
parser.add_argument("--out", type=Path, default=HERE / "gemma_viewer.html")
args = parser.parse_args()

# Runs: one per <model>_<strategy>_top10.csv, plus the pooled top 10.
runs = []
for path in sorted(args.runs_dir.glob("*_top10.csv")):
    model, _, strategy = path.stem[: -len("_top10")].rpartition("_")
    runs.append({"key": path.stem, "model": model, "strategy": strategy,
                 "label": f"{model} · {strategy}", "rankings": read_rankings(path)})
order = {"bm25": 0, "dense": 1, "hybrid": 2}
runs.sort(key=lambda r: (r["model"], order.get(r["strategy"], 9), r["strategy"]))
if not runs:
    raise SystemExit(f"No *_top10.csv files in {args.runs_dir}")
pooled = read_rankings(EVAL / "pooled_top10.csv")
runs.append({"key": "pooled", "model": "pooled", "strategy": "pooled", "label": "Pooled top 10",
             "rankings": pooled})

# Per-run metrics, keyed to run key.
metrics = {}
metrics_path = args.runs_dir / "experiment_metrics.csv"
if metrics_path.exists():
    with open(metrics_path, newline="") as f:
        for row in csv.DictReader(f):
            metrics[f'{row["model"]}_{row["strategy"]}_top10'] = row

# Only the questions the folder's runs cover, in question-id order.
qids = sorted({q for r in runs[:-1] for q in r["rankings"]})

questions = {}
with open(EVAL / "questions_benchmark_300.csv", newline="") as f:
    for row in csv.DictReader(f):
        if row["question_id"] not in qids:
            continue
        evidence = load_json(row.get("supporting_evidence"))
        sources = load_json(row.get("source_documents"))
        questions[row["question_id"]] = {
            "question": row["question"],
            "category": row.get("primary_category", ""),
            "answerable": row.get("answerable", ""),
            "source_docs": [
                {"id": s.get("document_id"), "title": s.get("document_title"),
                 "url": next((e.get("source_url") for e in evidence
                              if e.get("document_id") == s.get("document_id") and e.get("source_url")), None)}
                for s in sources
            ],
            "evidence": [
                {"doc": e.get("document_title"), "section": e.get("section"),
                 "passage": e.get("supporting_passage"), "grade": e.get("relevance_grade")}
                for e in evidence
            ],
        }

grades = {}
with open(EVAL / "pooled_review.csv", newline="") as f:
    for row in csv.DictReader(f):
        if row["question_id"] in questions:
            grades[f'{row["question_id"]}|{row["chunk_id"]}'] = {
                "r": row.get("reviewed_relevance", "").strip(),
                "s": row.get("suggested_relevance", "").strip(),
            }

# Chunks needed: everything any run retrieved, plus every chunk of each gold document.
gold_docs = {d["id"] for q in questions.values() for d in q["source_docs"]}
needed = {c for r in runs for q in qids for c in r["rankings"].get(q, [])}
chunks, doc_chunks, doc_urls = {}, {}, {}
for path in CHUNK_FILES:
    if not path.exists():
        continue
    with open(path) as f:
        for line in f:
            c = json.loads(line)
            cid, doc = c["chunk_id"], c.get("doc_id")
            if doc and c.get("canonical_url"):
                doc_urls.setdefault(doc, c["canonical_url"])
            in_gold = doc in gold_docs
            if in_gold:
                doc_chunks.setdefault(doc, []).append((c.get("chunk_index") or 0, cid))
            if in_gold or cid in needed:
                chunks[cid] = {
                    "doc_id": doc, "title": c.get("document_title"), "url": c.get("canonical_url"),
                    "heading": " > ".join(c.get("heading_path") or []), "type": c.get("chunk_type"),
                    "tokens": c.get("token_count"), "index": c.get("chunk_index"),
                    "text": c.get("text") or c.get("embedding_text") or "",
                }
doc_chunks = {d: [cid for _, cid in sorted(v)] for d, v in doc_chunks.items()}

for q in questions.values():
    for d in q["source_docs"]:
        d["url"] = d["url"] or doc_urls.get(d["id"])

data = {
    "qids": qids, "questions": questions, "grades": grades, "chunks": chunks, "docChunks": doc_chunks,
    "runs": [{k: r[k] for k in ("key", "label", "strategy", "rankings")} | {"metrics": metrics.get(r["key"])}
             for r in runs],
}
args.out.write_text(TEMPLATE.read_text().replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
missing = needed - chunks.keys()
print(f"Wrote {args.out} ({len(qids)} questions, {len(runs)} runs, {len(chunks)} chunks, "
      f"{len(gold_docs)} gold docs, {len(missing)} retrieved chunks missing from chunk files)")
