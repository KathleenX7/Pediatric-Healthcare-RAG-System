"""Build a standalone HTML viewer for every judged chunk in pooled_review.csv.

Usage: python3 Chunk_Viewer/build_review_viewer.py
Output: Chunk_Viewer/review_viewer.html (open in a browser)
"""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REVIEW = ROOT / "Eval_Questions" / "pooled_review.csv"
POOLED = ROOT / "Eval_Questions" / "pooled_top10.csv"
QUESTIONS = ROOT / "Eval_Questions" / "questions_benchmark_300.csv"
CHUNK_FILES = [ROOT / "Chunks" / "chunks_cps.jsonl", ROOT / "Chunks" / "chunks_hc.jsonl"]
TEMPLATE = HERE / "review_template.html"
OUT = HERE / "review_viewer.html"

csv.field_size_limit(10**9)


def load_json(value):
    try:
        return json.loads(value or "[]")
    except json.JSONDecodeError:
        return []


# Questions in pooled_review.csv order, each with its judged chunks in file order.
order, review = [], {}
with open(REVIEW, newline="") as f:
    for row in csv.DictReader(f):
        qid = row["question_id"]
        if qid not in review:
            order.append(qid)
            review[qid] = []
        review[qid].append({
            "id": row["chunk_id"],
            "reviewed": row.get("reviewed_relevance", "").strip(),
            "suggested": row.get("suggested_relevance", "").strip(),
            "text": row.get("chunk_text", ""),
            "doc_id": row.get("document_id"),
            "title": row.get("document_title"),
            "url": row.get("source_url"),
        })

# Fused top-10 rank, so the viewer can show which judged chunks made the pooled top 10.
top_rank = {}
if POOLED.exists():
    with open(POOLED, newline="") as f:
        for row in csv.DictReader(f):
            for i in range(1, 11):
                if row.get(f"chunk_{i}"):
                    top_rank[f'{row["question_id"]}|{row[f"chunk_{i}"]}'] = i

questions = {}
with open(QUESTIONS, newline="") as f:
    for row in csv.DictReader(f):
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

# Heading path, chunk type and token count from the chunk files.
needed = {c["id"] for chunks in review.values() for c in chunks}
meta, doc_urls = {}, {}
for path in CHUNK_FILES:
    if not path.exists():
        continue
    with open(path) as f:
        for line in f:
            c = json.loads(line)
            if c.get("doc_id") and c.get("canonical_url"):
                doc_urls.setdefault(c["doc_id"], c["canonical_url"])
            if c["chunk_id"] in needed:
                meta[c["chunk_id"]] = {
                    "heading": " > ".join(c.get("heading_path") or []),
                    "type": c.get("chunk_type"),
                    "tokens": c.get("token_count"),
                }

for q in questions.values():
    for d in q["source_docs"]:
        d["url"] = d["url"] or doc_urls.get(d["id"])

for qid, chunks in review.items():
    for c in chunks:
        c.update(meta.get(c["id"], {}))
        c["top_rank"] = top_rank.get(f"{qid}|{c['id']}")
        c["url"] = c["url"] or doc_urls.get(c["doc_id"])

data = {"order": order, "review": review, "questions": questions}
OUT.write_text(TEMPLATE.read_text().replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
print(f"Wrote {OUT} ({len(order)} questions, {sum(map(len, review.values()))} judged chunks, "
      f"{len(needed - meta.keys())} without chunk-file metadata)")
