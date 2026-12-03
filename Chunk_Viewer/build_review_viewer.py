"""Build a standalone HTML viewer for every judged chunk in pooled_review.csv.

Usage: python3 Chunk_Viewer/build_review_viewer.py
Output: Chunk_Viewer/output/review_viewer.html (open in a browser)
"""
from common import (OUTPUT, POOLED_REVIEW, POOLED_TOP10, fill_source_urls, load_chunks,
                    load_questions, read_csv, read_rankings, write_viewer)

# Questions in pooled_review.csv order, each with its judged chunks in file order.
order, review = [], {}
for row in read_csv(POOLED_REVIEW):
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
top_rank = {f"{qid}|{cid}": rank
            for qid, ids in (read_rankings(POOLED_TOP10) if POOLED_TOP10.exists() else {}).items()
            for rank, cid in enumerate(ids, 1)}

questions = load_questions()
needed = {c["id"] for chunks in review.values() for c in chunks}
chunks, _, doc_urls = load_chunks(needed)
fill_source_urls(questions, doc_urls)

# Heading path, chunk type and token count come from the chunk files.
for qid, judged in review.items():
    for c in judged:
        meta = chunks.get(c["id"], {})
        c.update({k: meta.get(k) for k in ("heading", "type", "tokens")})
        c["top_rank"] = top_rank.get(f"{qid}|{c['id']}")
        c["url"] = c["url"] or doc_urls.get(c["doc_id"])

out = write_viewer("review_template.html", OUTPUT / "review_viewer.html",
                   {"order": order, "review": review, "questions": questions})
print(f"Wrote {out} ({len(order)} questions, {sum(map(len, review.values()))} judged chunks, "
      f"{len(needed - chunks.keys())} without chunk-file metadata)")
