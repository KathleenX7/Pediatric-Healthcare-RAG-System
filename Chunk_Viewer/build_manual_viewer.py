"""Build a standalone HTML viewer for candidate or ranked chunks in a CSV file.

Accepts the original manual review format or one row per question and chunk.
Shows gold source chunks when the input identifies gold documents.

Usage: python3 Chunk_Viewer/build_manual_viewer.py [--input CSV] [--chunks JSONL] [--out FILE]
Output: Chunk_Viewer/output/manual_viewer.html (open in a browser)
"""
import argparse
import re
from pathlib import Path

from common import HERE, OUTPUT, chunk_record, fill_source_urls, load_chunks, question_record, read_csv, write_viewer

CHUNKS_COLUMN = "Header-Aware Chunks"
CHUNK_ID = re.compile(r"^[0-9a-f]{64}$", re.MULTILINE)

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--input", type=Path, default=HERE / "inputs" / "Manual_experiments.csv")
parser.add_argument("--chunks", type=Path, action="append", metavar="JSONL",
                    help="Chunk text and metadata keyed by chunk_id. Repeat for multiple files.")
parser.add_argument("--out", type=Path, default=OUTPUT / "manual_viewer.html")
args = parser.parse_args()

rows = list(read_csv(args.input))
if not rows or not {"question_id", "question"} <= rows[0].keys():
    parser.error(f"{args.input} needs data rows and question_id and question columns")

columns = rows[0].keys()
legacy = CHUNKS_COLUMN in columns
if not legacy and "chunk_id" not in columns:
    parser.error(f"{args.input} needs a chunk_id or {CHUNKS_COLUMN!r} column")
rank_column = next((column for column in ("rank", "candidate_rank") if column in columns), None)

questions, candidates, ranked_rows, inline_chunks = {}, {}, {}, {}
for row_number, row in enumerate(rows, 1):
    qid = row["question_id"]
    if qid not in questions:
        questions[qid] = question_record(row)
    if legacy:
        # Chunk IDs sit on their own line, each followed by that chunk's text.
        candidates[qid] = list(dict.fromkeys(CHUNK_ID.findall(row[CHUNKS_COLUMN] or "")))
        continue

    cid = row["chunk_id"]
    if not qid or not cid:
        parser.error(f"{args.input}, data row {row_number} needs a question_id and chunk_id")
    rank = row_number
    if rank_column:
        try:
            rank = int(row[rank_column])
            if rank < 1:
                raise ValueError
        except (TypeError, ValueError):
            parser.error(f"{args.input}, data row {row_number}: {rank_column} must be a positive integer")
    ranked_rows.setdefault(qid, []).append((rank, cid))
    if row.get("chunk_text") and cid not in inline_chunks:
        inline_chunks[cid] = chunk_record({
            "document_title": row.get("document_title"),
            "canonical_url": row.get("source_url"),
            "heading_path": [row["section"]] if row.get("section") else [],
            "text": row["chunk_text"],
        })

if not legacy:
    candidates = {qid: list(dict.fromkeys(cid for _, cid in sorted(items, key=lambda item: item[0])))
                  for qid, items in ranked_rows.items()}
qids = list(questions)

gold_docs = {d["id"] for q in questions.values() for d in q["source_docs"]}
needed = {cid for ids in candidates.values() for cid in ids}
chunks, doc_chunks, doc_urls = load_chunks(needed, gold_docs, chunk_files=args.chunks)
chunks = {**inline_chunks, **chunks}
fill_source_urls(questions, doc_urls)

out = write_viewer("manual_template.html", args.out, {
    "qids": qids, "questions": questions, "candidates": candidates,
    "chunks": chunks, "docChunks": doc_chunks,
    "ranked": not legacy and rank_column is not None,
})
print(f"Wrote {out} ({len(qids)} questions, {len(needed)} candidate chunks, {len(gold_docs)} gold docs, "
      f"{len(needed - chunks.keys())} candidate chunks missing text and metadata)")
