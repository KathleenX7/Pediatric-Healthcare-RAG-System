"""Independently verify source coverage, exact rendering, identity, and budgets."""

import math
import statistics
from collections import Counter, defaultdict
from html import escape

from . import __version__
from .config import digest
from .provenance import chunk_identity, document_version, excerpt, resolve, status
from .render import embedding, evidence
from .selection import skip_pdf_table
from .structured import legacy_image_units, source_unit


def union(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def inventory(document, config=None):
    expected = defaultdict(list)
    for section_index, section in enumerate(document["sections"]):
        units = [source_unit(document, section_index, i) for i, block in enumerate(section["blocks"])
                 if config is None or not skip_pdf_table(document, block, config)]
        units += legacy_image_units(document, section["section_id"])
        for unit in units:
            for part in unit.spans:
                expected[part.json_pointer].append((part.char_start, part.char_end))
    return {pointer: union(intervals) for pointer, intervals in expected.items()}


def audit(documents, chunks, config, tokenizer):
    errors = []
    docs = {d["doc_id"]: d for d in documents}
    ids = [c.chunk_id for c in chunks]
    table_groups = defaultdict(set)
    for chunk in chunks:
        if chunk.table_group_id:
            table_groups[chunk.table_group_id].add(chunk.chunk_id)
    if len(ids) != len(set(ids)):
        errors.append({"code": "duplicate_chunk_id", "message": "chunk IDs must be unique"})
    covered = defaultdict(lambda: defaultdict(list))
    groups = defaultdict(list)
    all_characters = 0
    for chunk in chunks:
        def fail(message):
            errors.append({"code": "invalid_chunk", "chunk_id": chunk.chunk_id, "message": message})

        try:
            required = chunk.required_context_chunk_ids
            expected = table_groups[chunk.table_group_id] - {chunk.chunk_id} if chunk.table_group_id else set()
            if len(set(required)) != len(required) or set(required) != expected:
                fail("missing or invalid required table context links")
            document = docs[chunk.doc_id]
            sections = {s["section_id"]: (i, s) for i, s in enumerate(document["sections"])}
            section_index, section = sections[chunk.section_id]
            if chunk.document_version != document_version(document):
                fail("document version mismatch")
            if chunk.chunker_version != __version__ or chunk.chunk_config_hash != config.config_hash:
                fail("chunker/config mismatch")
            if chunk_identity(chunk, tokenizer.fingerprint) != chunk.chunk_id:
                fail("chunk identity mismatch")
            if chunk.content_sha256 != digest(chunk.text) or not chunk.text.strip():
                fail("empty or incorrectly hashed evidence")
            if chunk.text != evidence(document, chunk.source_spans):
                fail("text does not match original source spans")
            if chunk.embedding_text != embedding(document, section, chunk.source_spans, config):
                fail("embedding input differs from shared renderer")
            actual = tokenizer.count(chunk.embedding_text)
            if chunk.token_count != actual or actual > min(config.max_tokens, tokenizer.limit):
                fail("complete embedding input token limit/count failure")
            for key, source_key in [("document_title", "title"), ("canonical_url", "canonical_url"),
                                    ("source_id", "source_id"), ("publisher", "publisher"),
                                    ("language", "language"), ("document_type", "document_type"),
                                    ("source_content_sha256", "content_sha256")]:
                if getattr(chunk, key) != document[source_key]:
                    fail(f"citation metadata mismatch: {key}")
            for key in ("published_at", "published_at_on_page", "updated_at", "reaffirmed_at", "retrieved_at"):
                if getattr(chunk, key) != document.get(key):
                    fail(f"source date mismatch: {key}")
            if (chunk.heading_path != section["heading_path"] or chunk.parent_section_id != section["parent_section_id"]
                    or chunk.section_key != f"{chunk.doc_id}:{chunk.document_version}:{chunk.section_id}"):
                fail("section provenance mismatch")
            if chunk.document_status != status(document):
                fail("document status mismatch")
            if chunk.document_status == "archived" and chunk.index_eligible and not config.include_archived:
                fail("archived content unexpectedly eligible")
            if chunk.review_flags and chunk.index_eligible:
                fail("unreviewed forced split marked eligible")
            for part in chunk.source_spans:
                value = excerpt(document, part)
                if part.role in {"body", "overlap", "alias"} and part.json_pointer.startswith("/sections/"):
                    if int(part.json_pointer.split("/")[2]) != section_index:
                        fail("body/overlap crosses section boundary")
                if part.json_pointer.startswith("/images/"):
                    image = document["images"][int(part.json_pointer.split("/")[2])]
                    if image["section_id"] != section["section_id"]:
                        fail("legacy image crosses section boundary")
                covered[chunk.doc_id][part.json_pointer].append((part.char_start, part.char_end))
                all_characters += sum(not c.isspace() for c in value)
            groups[(chunk.doc_id, chunk.section_id)].append(chunk)
        except (KeyError, IndexError, TypeError, ValueError) as error:
            fail(str(error))
    for group in groups.values():
        for index, chunk in enumerate(group):
            if chunk.chunk_index != index:
                errors.append({"code": "chunk_order", "chunk_id": chunk.chunk_id})
            previous = group[index - 1].chunk_id if index else None
            following = group[index + 1].chunk_id if index + 1 < len(group) else None
            if (chunk.previous_chunk_id, chunk.next_chunk_id) != (previous, following):
                errors.append({"code": "invalid_neighbor", "chunk_id": chunk.chunk_id})
    # In addition to independent coverage/render checks, replay the policy. This
    # detects dropped repeated headers/conditions even if another chunk covers
    # those source characters and someone has updated the artifact checksums.
    from .chunker import chunk_document

    for document in documents:
        expected_chunks = chunk_document(document, config, tokenizer).chunks
        actual_chunks = [c for c in chunks if c.doc_id == document["doc_id"]]
        excluded = {"registry_permission_status", "permission_evidence", "index_eligible"}
        if ([c.model_dump(exclude=excluded) for c in expected_chunks]
                != [c.model_dump(exclude=excluded) for c in actual_chunks]):
            errors.append({"code": "chunk_policy_mismatch", "doc_id": document["doc_id"],
                           "message": "saved chunks differ from the source/config structure and context policy"})
    total, found, excluded_characters = 0, 0, 0
    for document in documents:
        all_fields = inventory(document)
        included_fields = inventory(document, config)
        for pointer in all_fields.keys() - included_fields.keys():
            value = resolve(document, pointer)
            excluded_characters += sum(sum(not c.isspace() for c in value[a:b]) for a, b in all_fields[pointer])
        for pointer, intervals in included_fields.items():
            value = resolve(document, pointer)
            available = union(covered[document["doc_id"]].get(pointer, []))
            for start, end in intervals:
                required = sum(not c.isspace() for c in value[start:end])
                retained = sum(sum(not c.isspace() for c in value[max(start, a):min(end, b)])
                               for a, b in available if max(start, a) < min(end, b))
                total += required
                found += retained
                if retained != required:
                    errors.append({"code": "uncovered_source", "doc_id": document["doc_id"],
                                   "json_pointer": pointer, "missing_characters": required - retained})
    lengths = sorted(c.token_count for c in chunks)
    block_types = Counter(b["type"] for d in documents for s in d["sections"] for b in s["blocks"])
    return {"documents": len(documents), "sections": sum(len(d["sections"]) for d in documents),
            "source_block_types": dict(block_types), "chunks": len(chunks),
            "chunks_by_type": dict(Counter(c.chunk_type for c in chunks)),
            "chunks_by_document": dict(Counter(c.doc_id for c in chunks)),
            "index_eligible_chunks": sum(c.index_eligible for c in chunks),
            "tokens": {"min": min(lengths, default=0), "median": statistics.median(lengths) if lengths else 0,
                       "p95": lengths[max(0, math.ceil(len(lengths) * .95) - 1)] if lengths else 0,
                       "max": max(lengths, default=0)},
            "short_chunks": sum(c.token_count < config.min_tokens_warning for c in chunks),
            "forced_split_chunks": sum(bool(c.review_flags) for c in chunks),
            "image_token_fallback_chunks": sum("image_token_fallback" in c.processing_notes for c in chunks),
            "reviewed_table_chunks": sum("reviewed_table_layout" in c.processing_notes for c in chunks),
            "automatic_table_column_chunks": sum("automatic_table_columns" in c.processing_notes for c in chunks),
            "automatic_table_text_cell_chunks": sum("automatic_table_text_cells" in c.processing_notes for c in chunks),
            "automatic_table_checklist_chunks": sum("automatic_table_checklist" in c.processing_notes for c in chunks),
            "automatic_table_case_record_chunks": sum("automatic_table_case_records" in c.processing_notes for c in chunks),
            "nested_list_split_chunks": sum("nested_list_split" in c.processing_notes for c in chunks),
            "linked_table_groups": len(table_groups),
            "table_note_chunks": sum(c.chunk_type == "table_note" for c in chunks),
            "source_characters": total, "covered_source_characters": found,
            "excluded_pdf_tables": sum(skip_pdf_table(d, b, config) for d in documents for s in d["sections"] for b in s["blocks"]),
            "excluded_source_characters": excluded_characters,
            "source_characters_before_exclusions": total + excluded_characters,
            "full_source_coverage": found / (total + excluded_characters) if total + excluded_characters else 1.0,
            "coverage_scope": "all_selected_text" if config.include_pdf_tables else "PDF tables excluded",
            "source_coverage": found / total if total else 1.0,
            "repeated_source_characters": max(0, all_characters - found),
            "errors": errors, "passed": not errors and bool(chunks)}


def preview(documents, chunks, report):
    parts = ["<!doctype html><html lang='en'><meta charset='utf-8'><title>Chunking audit</title>",
             "<style>body{font:16px system-ui;margin:2rem;max-width:1600px}pre{white-space:pre-wrap;overflow-wrap:anywhere}",
             ".columns{display:grid;grid-template-columns:1fr 1fr;gap:2rem}article{border:1px solid #ccc;padding:1rem;margin-bottom:1rem}",
             ".context,.overlap{background:#fff0bd}.alias{color:#666}.tag{font-size:.85rem;color:#345}a{color:#1255ac}",
             "@media(max-width:850px){.columns{grid-template-columns:1fr}}</style>",
             f"<h1>Chunking audit</h1><p>{report['chunks']} chunks · coverage {report['source_coverage']:.1%} · maximum {report['tokens']['max']} tokens</p>"]
    if report.get("excluded_pdf_tables"):
        parts.append(f"<p><strong>PDF tables intentionally excluded: {report['excluded_pdf_tables']}.</strong> "
                     f"Coverage above measures included text only. Full-source coverage: {report['full_source_coverage']:.1%}. "
                     "Original tables remain visible below but have no chunks.</p>")
    for document in documents:
        parts.append(f"<h2>{escape(document['title'])}</h2><p><a href='{escape(document['canonical_url'], quote=True)}'>Original source</a></p>")
        for section_index, section in enumerate(document["sections"]):
            parts.append(f"<h3>{escape(' > '.join(section['heading_path']))}</h3><div class='columns'><div><h4>Original section</h4>")
            units = [source_unit(document, section_index, i) for i in range(len(section["blocks"]))]
            units += legacy_image_units(document, section["section_id"])
            parts.append("<pre>" + escape("\n\n".join(evidence(document, u.spans) for u in units)) + "</pre></div><div><h4>Chunks</h4>")
            for chunk in chunks:
                if chunk.doc_id != document["doc_id"] or chunk.section_id != section["section_id"]:
                    continue
                layout = f" · original columns {chunk.table_columns}" if chunk.table_columns is not None else ""
                notes = " · " + ", ".join(chunk.processing_notes) if chunk.processing_notes else ""
                parts.append(f"<article id='{chunk.chunk_id}'><div class='tag'>{chunk.chunk_id[:12]} · {chunk.chunk_type} · {chunk.token_count} tokens · index eligible: {chunk.index_eligible}{escape(layout + notes)}</div><pre>{escape(chunk.embedding_text)}</pre>")
                if chunk.required_context_chunk_ids:
                    links = " · ".join(f"<a href='#{other}'>{escape(other[:12])}</a>" for other in chunk.required_context_chunk_ids)
                    parts.append(f"<p><strong>Required table context:</strong> {links}</p>")
                parts.append("<details><summary>Source spans and repeated context</summary>")
                for part in chunk.source_spans:
                    label = f"{part.json_pointer}[{part.char_start}:{part.char_end}] ({part.role})"
                    parts.append(f"<div class='{part.role}'><code>{escape(label)}</code><pre>{escape(excerpt(document, part))}</pre></div>")
                parts.append("</details></article>")
            parts.append("</div></div>")
    parts.append("</html>")
    return "\n".join(parts)
