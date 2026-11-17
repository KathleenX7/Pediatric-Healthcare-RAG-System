"""Extract linked PDFs into the shared document JSONL schema.

Text-based PDFs only; scanned pages require a separate OCR pipeline.
"""
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone

import pymupdf

from pediatric_crawler.normalize import (
    clean_pdf_text,
    make_pdf_doc_id,
    normalize_pdf_url,
)

MAX_PDF_BYTES = 25 * 1024 * 1024


def _text_items(page):
    """Extract layout text blocks and their predominant typography."""
    result = []
    for block in page.get_text("dict", sort=True).get("blocks", []):
        if "lines" not in block:
            continue
        lines = []
        sizes = Counter()
        bold_chars = 0
        total_chars = 0
        for line in block["lines"]:
            spans = line.get("spans", [])
            line_text = clean_pdf_text("".join(s.get("text", "") for s in spans))
            if line_text:
                lines.append(line_text)
            for span in spans:
                raw = span.get("text", "")
                count = len(raw.strip())
                if not count:
                    continue
                size = round(span.get("size", 0), 1)
                if size:
                    sizes[size] += count
                total_chars += count
                if (span.get("flags", 0) & 16) or "bold" in span.get("font", "").lower():
                    bold_chars += count
        if not lines:
            continue
        result.append({
            "type": "paragraph",
            "text": "\n".join(lines),
            "bbox": block["bbox"],
            "font_size": sizes.most_common(1)[0][0] if sizes else 0,
            "font_counts": sizes,
            "bold": bool(total_chars and bold_chars / total_chars >= 0.7),
        })
    return result


def _body_size(items):
    """Estimate body font from character-weighted frequencies across the PDF."""
    sizes = Counter()
    for item in items:
        if item["type"] == "paragraph":
            sizes.update(item["font_counts"])
    return sizes.most_common(1)[0][0] if sizes else 0


def _heading_level(item, body_size, title):
    text = " ".join(item["text"].split())
    size = item["font_size"]
    if not body_size or not size or not text:
        return None
    if text.casefold() == title.strip().casefold():
        return None
    if len(text) > 110 or len(text.split()) > 14 or text.count("\n") > 1:
        return None
    if re.fullmatch(r"(?:\d+|[ivxlcdm]+)", text, flags=re.I):
        return None
    if re.match(r"^(?:https?://|www\.)", text, flags=re.I):
        return None
    if size >= body_size * 1.35:
        return 1
    if size >= body_size * 1.15:
        return 2
    if item["bold"] and size >= body_size * 0.98:
        return 3
    return None


def _build_sections(items, title):
    body_size = _body_size(items)
    sections = []
    path = []
    current = None

    def open_section(heading, level):
        nonlocal current, path
        # A document may start at a visual H2/H3; do not invent parents.
        level = min(level, len(path) + 1)
        path = path[:level - 1]
        parent = path[-1]["section_id"] if path else None
        current = {
            "section_id": f"s{len(sections)}",
            "order": len(sections),
            "level": level,
            "heading": heading,
            "heading_path": [title] + [s["heading"] for s in path] + [heading],
            "parent_section_id": parent,
            "blocks": [],
        }
        sections.append(current)
        path.append(current)

    for item in items:
        level = _heading_level(item, body_size, title) if item["type"] == "paragraph" else None
        if level is not None:
            open_section(" ".join(item["text"].split()), level)
            continue
        if current is None:
            open_section("Document content", 1)
        current["blocks"].append(item["block"])

    return sections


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
        if not title or title.lower() in {"untitled", "document", "microsoft word"}:
            title = title_hint or canonical_url.rsplit("/", 1)[-1]
        doc_id = make_pdf_doc_id(canonical_url)

        items = []
        for page_index, page in enumerate(doc):
            page_number = page_index + 1
            try:
                tables = page.find_tables().tables
            except Exception:
                tables = []
            table_rects = [pymupdf.Rect(t.bbox) for t in tables]

            for table in tables:
                try:
                    rows = table.extract() or []
                    rows = [[clean_pdf_text(cell or "").replace("|", "\\|")
                             for cell in row] for row in rows]
                    rows = [row for row in rows if any(row)]
                    if not rows:
                        continue
                    width = max(map(len, rows))
                    rows = [row + [""] * (width - len(row)) for row in rows]
                    lines = ["| " + " | ".join(row) + " |" for row in rows]
                    lines.insert(1, "|" + " --- |" * width)
                    items.append({
                        "type": "table", "page_order": page_index,
                        "y": table.bbox[1], "x": table.bbox[0],
                        "block": {"type": "table", "text": "\n".join(lines),
                                  "page": page_number, "extraction_method": "pdf_layout"},
                    })
                except Exception:
                    continue

            for item in _text_items(page):
                rect = pymupdf.Rect(item["bbox"])
                if any(rect.intersects(box) for box in table_rects):
                    continue
                item.update({
                    "page_order": page_index, "y": item["bbox"][1],
                    "x": item["bbox"][0],
                    "block": {"type": "paragraph", "text": item["text"],
                              "page": page_number, "extraction_method": "pdf_text"},
                })
                items.append(item)

        items.sort(key=lambda item: (item["page_order"], item["y"], item["x"]))
        sections = _build_sections(items, title)
        if not any(section["blocks"] for section in sections):
            return None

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
