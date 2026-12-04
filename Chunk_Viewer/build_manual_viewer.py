"""Build a standalone HTML viewer for the manual review questions in Manual_experiements.csv.

Shows each question's candidate chunks (the "Header-Aware Chunks" column) and every chunk
of its gold source document(s). Reads only the input CSV and the chunk files: no pooled
review, rankings, grades or other evaluation data, so nothing can bias the manual review.

Usage: python3 Chunk_Viewer/build_manual_viewer.py [--input CSV] [--out FILE]
Output: Chunk_Viewer/output/manual_viewer.html (open in a browser)
"""
import argparse
import re
from pathlib import Path

from common import HERE, OUTPUT, fill_source_urls, load_chunks, question_record, read_csv, write_viewer

CHUNKS_COLUMN = "Header-Aware Chunks"
CHUNK_ID = re.compile(r"^[0-9a-f]{64}$", re.MULTILINE)

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--input", type=Path, default=HERE / "inputs" / "Manual_experiements.csv")
parser.add_argument("--out", type=Path, default=OUTPUT / "manual_viewer.html")
args = parser.parse_args()

rows = list(read_csv(args.input))
if not rows or CHUNKS_COLUMN not in rows[0]:
    raise SystemExit(f"{args.input} needs a {CHUNKS_COLUMN!r} column")

qids, questions, candidates = [], {}, {}
for row in rows:
    qid = row["question_id"]
    qids.append(qid)
    questions[qid] = question_record(row)
    # Chunk IDs sit on their own line, each followed by that chunk's text.
    candidates[qid] = list(dict.fromkeys(CHUNK_ID.findall(row[CHUNKS_COLUMN] or "")))

gold_docs = {d["id"] for q in questions.values() for d in q["source_docs"]}
needed = {cid for ids in candidates.values() for cid in ids}
chunks, doc_chunks, doc_urls = load_chunks(needed, gold_docs)
fill_source_urls(questions, doc_urls)

out = write_viewer("manual_template.html", args.out, {
    "qids": qids, "questions": questions, "candidates": candidates,
    "chunks": chunks, "docChunks": doc_chunks,
})
print(f"Wrote {out} ({len(qids)} questions, {len(needed)} candidate chunks, {len(gold_docs)} gold docs, "
      f"{len(needed - chunks.keys())} candidate chunks missing from chunk files)")
