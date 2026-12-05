"""Shared loading and writing helpers for the chunk viewer build scripts."""
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EVAL = ROOT / "Eval_Questions"
TEMPLATES = HERE / "templates"
OUTPUT = HERE / "output"
QUESTIONS = EVAL / "questions_benchmark_300.csv"
POOLED_TOP10 = EVAL / "pooled_top10.csv"
POOLED_REVIEW = EVAL / "pooled_review.csv"
CHUNK_FILES = [ROOT / "Chunks" / "chunks_cps.jsonl", ROOT / "Chunks" / "chunks_hc.jsonl"]

csv.field_size_limit(10**9)


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:  # tolerate a BOM from Excel
        yield from csv.DictReader(f)


def load_json(value):
    try:
        return json.loads(value or "[]")
    except json.JSONDecodeError:
        return []


def read_rankings(path):
    """question_id -> [chunk_1, ..., chunk_10] from a *_top10.csv file."""
    return {row["question_id"]: [row[f"chunk_{i}"] for i in range(1, 11) if row.get(f"chunk_{i}")]
            for row in read_csv(path)}


def question_record(row):
    """Question text, gold source documents and supporting evidence from a benchmark-format row."""
    evidence = load_json(row.get("supporting_evidence"))
    sources = load_json(row.get("source_documents"))
    return {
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


def load_questions(qids=None):
    """Benchmark questions keyed by question_id."""
    return {row["question_id"]: question_record(row) for row in read_csv(QUESTIONS)
            if qids is None or row["question_id"] in qids}


def load_grades(qids=None):
    """'question_id|chunk_id' -> {"r": reviewed_relevance, "s": suggested_relevance}."""
    return {f'{row["question_id"]}|{row["chunk_id"]}': {
                "r": row.get("reviewed_relevance", "").strip(),
                "s": row.get("suggested_relevance", "").strip()}
            for row in read_csv(POOLED_REVIEW)
            if qids is None or row["question_id"] in qids}


def iter_chunks(chunk_files=None):
    for path in CHUNK_FILES if chunk_files is None else chunk_files:
        try:
            chunk_file = path.open()
        except FileNotFoundError:
            print(f"Warning: chunk file missing: {path}", file=sys.stderr)
            continue
        with chunk_file:
            for line in chunk_file:
                yield json.loads(line)


def chunk_record(c):
    """The chunk fields the viewers display."""
    return {
        "doc_id": c.get("doc_id"), "title": c.get("document_title"), "url": c.get("canonical_url"),
        "heading": " > ".join(c.get("heading_path") or []), "type": c.get("chunk_type"),
        "tokens": c.get("token_count"), "index": c.get("chunk_index"),
        "text": c.get("text") or c.get("embedding_text") or "",
    }


def load_chunks(chunk_ids, doc_ids=(), *, chunk_files=None):
    """Load the given chunks, plus every chunk of the given documents.

    Returns (chunks by id, chunk ids per document in document order, source URL per document).
    """
    doc_ids = set(doc_ids)
    chunks, doc_chunks, doc_urls = {}, {}, {}
    for c in iter_chunks(chunk_files):
        cid, doc = c["chunk_id"], c.get("doc_id")
        if doc and c.get("canonical_url"):
            doc_urls.setdefault(doc, c["canonical_url"])
        if doc in doc_ids:
            doc_chunks.setdefault(doc, []).append((c.get("chunk_index") or 0, cid))
        if doc in doc_ids or cid in chunk_ids:
            chunks[cid] = chunk_record(c)
    doc_chunks = {d: [cid for _, cid in sorted(v)] for d, v in doc_chunks.items()}
    return chunks, doc_chunks, doc_urls


def fill_source_urls(questions, doc_urls):
    """Fall back to the chunk files' URL for gold documents with no evidence URL."""
    for q in questions.values():
        for d in q["source_docs"]:
            d["url"] = d["url"] or doc_urls.get(d["id"])


def write_viewer(template_name, out, data):
    """Embed the data in a template and write the standalone viewer."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    html = (TEMPLATES / template_name).read_text()
    out.write_text(html.replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
    return out
