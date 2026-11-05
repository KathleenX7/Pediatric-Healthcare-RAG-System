
"""Parse linked PDF responses into the shared JSONL document schema.

Uses embedded PDF text; scanned-only PDFs require a separate OCR pass.
"""
import hashlib
import json
from datetime import datetime, timezone

import pymupdf

from pediatric_crawler.normalize import clean_pdf_text, make_pdf_doc_id, normalize_pdf_url

MAX_PDF_BYTES = 25 * 1024 * 1024


def extract_pdf_document(pdf_bytes, url, source, *, requested_url=None,
                         title_hint=None, language=None, dates=None):
    """Return a document record, or None for invalid/unreadable PDFs."""
    if not pdf_bytes or len(pdf_bytes) > MAX_PDF_BYTES:
        return None
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return None
    canonical_url = normalize_pdf_url(url)
    with doc:
        if doc.needs_pass or doc.page_count == 0:
            return None
        metadata = doc.metadata or {}
        title = clean_pdf_text(metadata.get("title") or "")

        if not title or title.lower() in {
            "untitled", "document", "microsoft word"
        }:
            title = title_hint or canonical_url.rsplit("/", 1)[-1]
        doc_id = make_pdf_doc_id(canonical_url)
        sections = [{
            "section_id": "s0", "order": 0, "level": 1,
            "heading": "Document content", "heading_path": [title],
            "parent_section_id": None, "blocks": [],
        }]
        blocks = sections[0]["blocks"]
        for page_index, page in enumerate(doc):
            page_num = page_index + 1
            try:
                tables = page.find_tables().tables
            except Exception:
                tables = []
            boxes = [pymupdf.Rect(t.bbox) for t in tables]
            items = []
            for table in tables:
                try:
                    rows = table.extract() or []
                    rows = [[clean_pdf_text(cell or "").replace("|", "\\|") for cell in row] for row in rows]
                    rows = [row for row in rows if any(row)]
                    if not rows:
                        continue
                    width = max(map(len, rows))
                    rows = [row + [""] * (width - len(row)) for row in rows]
                    lines = ["| " + " | ".join(row) + " |" for row in rows]
                    lines.insert(1, "|" + " --- |" * width)
                    items.append((table.bbox[1], {"type": "table", "text": "\n".join(lines),
                                                   "page": page_num, "extraction_method": "pdf_layout"}))
                except Exception:
                    continue
            for raw in page.get_text("blocks", sort=True):
                if len(raw) < 7 or raw[6] != 0:
                    continue
                x0, y0, x1, y1, text = raw[:5]
                rect = pymupdf.Rect(x0, y0, x1, y1)
                if any(rect.intersects(box) for box in boxes):
                    continue
                cleaned = clean_pdf_text(text)
                if cleaned:
                    items.append((y0, {"type": "paragraph", "text": cleaned,
                                       "page": page_num, "extraction_method": "pdf_text"}))
            blocks.extend(block for _, block in sorted(items, key=lambda item: item[0]))
        if not blocks:
            return None
        dates = dates or {}
        content = json.dumps({"sections": sections, "references": []},
                             ensure_ascii=False, sort_keys=True)
        return {
            "record_type": "document", "doc_id": doc_id,
            "source_id": source["source_id"], "publisher": source["publisher"],
            "title": title, "canonical_url": canonical_url,
            "requested_url": requested_url or url, "document_type": "pdf",
            "language": language, "published_at": None,
            "published_at_on_page": None, "updated_at": None,
            "reaffirmed_at": None,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "permission_status": source["permission_status"],
            "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "extraction_method": "pymupdf", "extraction_success": True,
            "schema_version": "1.0", "page_count": doc.page_count,
            "references": [], "sections": sections,
        }
