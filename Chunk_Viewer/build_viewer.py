"""Build a standalone HTML viewer for comparing pooled top-10 chunks per question.

Usage: python3 Chunk_Viewer/build_viewer.py
Output: Chunk_Viewer/chunk_viewer.html (open in a browser)
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POOLED = ROOT / "Eval_Questions" / "pooled_top10.csv"
REVIEW = ROOT / "Eval_Questions" / "pooled_review.csv"
QUESTIONS = ROOT / "Eval_Questions" / "questions_benchmark_300.csv"
CHUNK_FILES = [ROOT / "Chunks" / "chunks_cps.jsonl", ROOT / "Chunks" / "chunks_hc.jsonl"]
OUT = Path(__file__).resolve().parent / "chunk_viewer.html"
TEMPLATE = Path(__file__).resolve().parent / "template.html"

csv.field_size_limit(10**9)

pooled = []
needed = set()
with open(POOLED, newline="") as f:
    for row in csv.DictReader(f):
        ids = [row[f"chunk_{i}"] for i in range(1, 11) if row.get(f"chunk_{i}")]
        pooled.append({"qid": row["question_id"], "chunks": ids})
        needed.update(ids)

questions = {}
with open(QUESTIONS, newline="") as f:
    for row in csv.DictReader(f):
        try:
            evidence = json.loads(row.get("supporting_evidence") or "[]")
        except json.JSONDecodeError:
            evidence = []
        try:
            sources = json.loads(row.get("source_documents") or "[]")
        except json.JSONDecodeError:
            sources = []
        questions[row["question_id"]] = {
            "question": row["question"],
            "category": row.get("primary_category", ""),
            "answerable": row.get("answerable", ""),
            "source_doc_ids": [s.get("document_id") for s in sources],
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

chunks = {}
doc_urls = {}
for path in CHUNK_FILES:
  if not path.exists():
    continue
  with open(path) as f:
    for line in f:
        c = json.loads(line)
        if c.get("doc_id") and c.get("canonical_url"):
            doc_urls.setdefault(c["doc_id"], c["canonical_url"])
        if c["chunk_id"] in needed:
            chunks[c["chunk_id"]] = {
                "doc_id": c.get("doc_id"),
                "title": c.get("document_title"),
                "url": c.get("canonical_url"),
                "heading": " > ".join(c.get("heading_path") or []),
                "type": c.get("chunk_type"),
                "tokens": c.get("token_count"),
                "text": c.get("text") or c.get("embedding_text") or "",
            }

for q in questions.values():
    for d in q["source_docs"]:
        d["url"] = d["url"] or doc_urls.get(d["id"])

missing = needed - chunks.keys()
grades = {}
if REVIEW.exists():
    with open(REVIEW, newline="") as f:
        for row in csv.DictReader(f):
            grades[f'{row["question_id"]}|{row["chunk_id"]}'] = {
                "reviewed": row.get("reviewed_relevance", "").strip(),
                "suggested": row.get("suggested_relevance", "").strip(),
            }

data = {"pooled": pooled, "questions": questions, "chunks": chunks, "grades": grades}
html = TEMPLATE.read_text().replace("__DATA__", json.dumps(data).replace("</", "<\\/"))
OUT.write_text(html)
print(f"Wrote {OUT} ({len(pooled)} questions, {len(chunks)} chunks, {len(missing)} missing)")
