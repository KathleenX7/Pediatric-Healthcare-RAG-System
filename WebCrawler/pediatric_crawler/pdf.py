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
    _pdf_cell,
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


def _join_table_fragments(items):
    """Join aligned tables across page breaks before rendering their headers."""
    result = []
    previous = None
    for item in items:
        if item["type"] != "table":
            result.append(item)
            previous = None
            continue

        columns = item["columns"]
        if (
            previous is not None
            and item["page_order"] == previous["page_order"] + 1
            and previous["bottom_gap"] <= previous["page_height"] * 0.20
            and item["y"] <= item["page_height"] * 0.15
            and len(item["rows"][0]) == len(previous["rows"][0])
            and len(columns) == len(previous["columns"])
            and all(abs(a - b) <= 3 for a, b in zip(columns, previous["columns"]))
        ):
            table = result[-1]
            rows = item["rows"]
            repeated_header = rows[0] == table["rows"][0]
            last = table["rows"][-1]
            first = rows[0]
            tall_row = item["first_row_height"] >= 40
            # An unfinished cell can identify a split across all columns.
            split_row = (
                tall_row and previous["last_row_height"] >= 40
                and len(table["rows"]) > 1
                and any(
                    left and right and (
                        left.endswith((",", "-"))
                        or (left[-1].isalnum() and not right[0].isupper())
                    )
                    for left, right in zip(last, first)
                )
            )
            if repeated_header:
                rows = rows[1:]
            elif split_row:
                table["rows"][-1] = [
                    " ".join(filter(None, (left, right)))
                    for left, right in zip(last, first)
                ]
                rows = rows[1:]
            elif tall_row and len(rows) == 1:
                # A standalone panel can have the same grid as the prior
                # table. Require continuation evidence for a single tall row.
                result.append(item)
                previous = item
                continue
            table["rows"].extend(rows)
            table["block"]["page_end"] = item["block"]["page"]
        else:
            result.append(item)
        previous = item

    for item in result:
        if item["type"] == "table":
            rows = item["rows"]
            lines = ["| " + " | ".join(row) + " |" for row in rows]
            lines.insert(1, "|" + " --- |" * len(rows[0]))
            item["block"]["text"] = "\n".join(lines)
    return result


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
                if tables:
                    # Use the drawn grid for accurate page-break geometry
                    # when it agrees with layout detection on the table count.
                    ruled_tables = page.find_tables(use_layout=False).tables
                    if len(ruled_tables) == len(tables):
                        tables = ruled_tables
            except Exception:
                tables = []
            table_rects = []

            for table in tables:
                try:
                    layout_rows = table.rows
                    rows = [[_pdf_cell(page, cell) for cell in row.cells]
                            for row in layout_rows]
                    row_indexes = [index for index, row in enumerate(rows) if any(row)]
                    if not row_indexes:
                        continue
                    rows = [rows[index] for index in row_indexes]
                    width = max(map(len, rows))
                    rows = [row + [""] * (width - len(row)) for row in rows]
                    first_row = layout_rows[row_indexes[0]]
                    last_row = layout_rows[row_indexes[-1]]
                    columns = sorted({x for cell in table.cells
                                      for x in (cell[0], cell[2])})
                    items.append({
                        "type": "table", "page_order": page_index,
                        "y": table.bbox[1], "x": table.bbox[0],
                        "rows": rows, "columns": columns,
                        "page_height": page.cropbox.height,
                        "bottom_gap": page.cropbox.height - table.bbox[3],
                        "first_row_height": first_row.bbox[3] - first_row.bbox[1],
                        "last_row_height": last_row.bbox[3] - last_row.bbox[1],
                        "block": {"type": "table", "page": page_number,
                                  "extraction_method": "pdf_layout"},
                    })
                    table_rects.append(pymupdf.Rect(table.bbox))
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
        sections = _build_sections(_join_table_fragments(items), title)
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
