"""Section-first, block-aware chunking. All final sizes include rendered context."""

from . import __version__
from .config import digest
from .context import section_rules, validate_document_rules
from .models import Chunk, ChunkingResult, Document, Issue
from .prose import overlap_suffix, split_prose
from .provenance import document_version, status
from .render import Unit, embedding, evidence, merge
from .selection import included_rules, skip_pdf_table
from .structured import legacy_image_units, list_fragments, source_unit, table_fragments


def chunk_document(document, config, tokenizer):
    Document.model_validate(document)
    result = ChunkingResult()
    doc_id = document["doc_id"]
    version = document_version(document)
    doc_status = status(document)
    if document["source_id"] not in config.source_allowlist:
        result.issues.append(Issue(severity="info", code="source_out_of_scope", message="source is not enabled", doc_id=doc_id))
        return result
    if document["permission_status"] != "approved_full_text" or not document["extraction_success"]:
        result.issues.append(Issue(severity="error", code="ineligible_document", message="full-text permission and successful extraction required", doc_id=doc_id))
        return result
    try:
        rules = included_rules(document, config.rules, config)
        validate_document_rules(document, version, rules)
    except (ValueError, KeyError, IndexError) as error:
        result.issues.append(Issue(severity="error", code="invalid_context", message=str(error), doc_id=doc_id))
        return result
    skipped_tables = 0
    for si, section in enumerate(document["sections"]):
        for bi, block in enumerate(section["blocks"]):
            if skip_pdf_table(document, block, config):
                skipped_tables += 1
                result.issues.append(Issue(severity="info", code="pdf_table_excluded",
                    message="PDF table intentionally excluded by include_pdf_tables=false; outside coverage scope",
                    doc_id=doc_id, section_id=section["section_id"], json_pointer=f"/sections/{si}/blocks/{bi}"))
    if doc_status == "archived":
        result.issues.append(Issue(severity="info", code="archived_document", message="archived content retained; index eligibility follows include_archived", doc_id=doc_id))

    for section_index, section in enumerate(document["sections"]):
        def count(parts):
            return tokenizer.count(embedding(document, section, parts, config))

        def fits(parts):
            return count(parts) <= min(config.max_tokens, tokenizer.limit)

        if (section["blocks"] and all(skip_pdf_table(document, b, config) for b in section["blocks"])
                and not legacy_image_units(document, section["section_id"])):
            continue
        if not fits([]):
            result.issues.append(Issue(severity="error", code="heading_over_budget", message="heading/prefix alone exceeds input limit", doc_id=doc_id, section_id=section["section_id"]))
            continue
        try:
            contexts, groups, grouped, layouts = section_rules(document, section, version, rules)
            units = []
            for block_index, block in enumerate(section["blocks"]):
                if skip_pdf_table(document, block, config):
                    continue
                if block_index in grouped and block_index not in groups:
                    continue
                indices = groups.get(block_index, [block_index])
                selected = [source_unit(document, section_index, i) for i in indices]
                if block_index in groups:
                    for selected_unit in selected:
                        if selected_unit.kind == "table":
                            table_fragments(document, selected_unit, lambda _: True)
                unit = merge(selected)
                attached = [p for i in indices for p in contexts.get(i, [])]
                unit.spans = attached + unit.spans
                if block_index in groups:
                    unit.kind = "group"
                if unit.spans:
                    units.append(unit)
            units.extend(u for u in legacy_image_units(document, section["section_id"]) if u.spans)
        except (ValueError, KeyError, TypeError) as error:
            result.issues.append(Issue(severity="error", code="invalid_context", message=str(error), doc_id=doc_id, section_id=section["section_id"]))
            continue

        packed, pending = [], []

        def flush():
            nonlocal pending
            if pending:
                packed.append(merge(pending))
                pending = []

        def add_prose(unit):
            nonlocal pending
            if pending and count(merge(pending + [unit]).spans) > config.target_tokens:
                previous = merge(pending)
                flush()
                overlap = overlap_suffix(document, previous, tokenizer, config.overlap_tokens)
                if overlap and fits(overlap + unit.spans) and unit.kind == "prose":
                    unit = Unit(overlap + unit.spans, unit.kind, unit.image_ids, flags=unit.flags, notes=unit.notes)
            pending.append(unit)

        for unit in units:
            try:
                if unit.kind == "table":
                    flush()
                    block_index = int(next(p.json_pointer for p in unit.spans if p.role == "body").split("/")[4])
                    packed.extend(table_fragments(document, unit, fits, layouts.get(block_index), tokenizer))
                elif unit.kind == "list":
                    flush()
                    packed.extend(list_fragments(document, unit, fits))
                elif unit.kind in {"callout", "group", "document_link"}:
                    flush()
                    if not fits(unit.spans):
                        raise ValueError(f"indivisible {unit.kind} exceeds token budget")
                    packed.append(unit)
                else:
                    fixed = config.strategy == "fixed_prose"
                    threshold = config.target_tokens if fixed else config.max_tokens
                    if count(unit.spans) <= threshold:
                        add_prose(unit)
                    else:
                        flush()
                        limit = lambda parts: count(parts) <= (config.target_tokens if fixed else config.max_tokens)
                        for fragment in split_prose(document, unit, limit, tokenizer, fixed=fixed):
                            add_prose(fragment)
            except (ValueError, KeyError) as error:
                flush()
                result.issues.append(Issue(severity="error", code="blocked_unit", message=str(error), doc_id=doc_id,
                                           section_id=section["section_id"], json_pointer=unit.spans[0].json_pointer))
        flush()

        for index, unit in enumerate(packed):
            text = evidence(document, unit.spans)
            if not text.strip():
                continue
            final_input = embedding(document, section, unit.spans, config)
            token_count = tokenizer.count(final_input)
            if token_count > config.max_tokens:
                raise ValueError("internal error: final rendered chunk exceeds token budget")
            review = sorted(set(unit.flags))
            if review:
                result.issues.append(Issue(severity="error", code="token_fallback_review", message=f"a source sentence plus heading/context exceeded the {config.max_tokens}-token ceiling; emitted fragment is {token_count} tokens and needs qualification review", doc_id=doc_id, section_id=section["section_id"], json_pointer=next(p.json_pointer for p in unit.spans if p.role == "body")))
            if "image_token_fallback" in unit.notes:
                result.issues.append(Issue(severity="info", code="image_token_fallback", message=f"supplied image text split by token-safe source offsets; emitted {token_count} tokens within the {config.max_tokens}-token ceiling", doc_id=doc_id, section_id=section["section_id"], json_pointer=next(p.json_pointer for p in unit.spans if p.role == "body")))
            identity = {"doc_id": doc_id, "version": version, "chunker": __version__,
                        "config": config.config_hash, "tokenizer": tokenizer.fingerprint,
                        "spans": [p.model_dump() for p in unit.spans], "text": text}
            associated = list(dict.fromkeys(unit.image_ids + [b["image_id"] for b in section["blocks"] if b["type"] == "image"]
                                           + [i["image_id"] for i in document.get("images", []) if i.get("section_id") == section["section_id"]]))
            block_indices = {int(p.json_pointer.split("/")[4]) for p in unit.spans if p.json_pointer.startswith(f"/sections/{section_index}/blocks/")}
            links = [link for i in sorted(block_indices) for link in section["blocks"][i].get("links", [])]
            for i in sorted(block_indices):
                block = section["blocks"][i]
                if block["type"] == "document_link":
                    links.append({key: block[key] for key in ("text", "url", "linked_doc_id")
                                  if isinstance(block.get(key), str)})
            pages = [section["blocks"][i]["page"] for i in block_indices
                     if type(section["blocks"][i].get("page")) is int]
            result.chunks.append(Chunk(
                chunk_id=digest(identity), doc_id=doc_id, document_version=version,
                source_content_sha256=document["content_sha256"], chunker_version=__version__,
                chunk_config_hash=config.config_hash, source_id=document["source_id"], publisher=document["publisher"],
                canonical_url=document["canonical_url"], document_title=document["title"],
                document_type=document["document_type"], language=document["language"],
                **{key: document.get(key) for key in ["published_at", "published_at_on_page", "updated_at", "reaffirmed_at", "retrieved_at"]},
                section_id=section["section_id"], section_key=f"{doc_id}:{version}:{section['section_id']}",
                parent_section_id=section["parent_section_id"], heading_path=section["heading_path"],
                chunk_index=index, chunk_type=unit.kind, text=text, embedding_text=final_input,
                token_count=token_count, content_sha256=digest(text), source_spans=unit.spans,
                table_rows=unit.table_rows, table_columns=unit.table_columns,
                table_group_id=(digest({"doc_id": doc_id, "version": version,
                                        "config": config.config_hash, "table": unit.table_group_key})
                                if unit.table_group_key else None),
                image_ids=associated, links=links, processing_notes=unit.notes,
                page_start=min(pages) if pages else None, page_end=max(pages) if pages else None,
                permission_status=document["permission_status"], document_status=doc_status,
                index_eligible=not review and (doc_status in {"current", "unverified"} or
                                               doc_status == "archived" and config.include_archived),
                review_flags=review))
            if token_count < config.min_tokens_warning:
                result.issues.append(Issue(severity="info", code="short_chunk", message=f"intact section/block chunk has {token_count} tokens", doc_id=doc_id, section_id=section["section_id"]))
        section_chunks = [c for c in result.chunks if c.section_id == section["section_id"]]
        for index, chunk in enumerate(section_chunks):
            chunk.previous_chunk_id = section_chunks[index - 1].chunk_id if index else None
            chunk.next_chunk_id = section_chunks[index + 1].chunk_id if index + 1 < len(section_chunks) else None

    # Cyclic references are intentional: retrieving any member requires all
    # table passages, including shared restrictions and complete note definitions.
    groups = {}
    for chunk in result.chunks:
        if chunk.table_group_id:
            groups.setdefault(chunk.table_group_id, []).append(chunk)
    for members in groups.values():
        for chunk in members:
            chunk.required_context_chunk_ids = [other.chunk_id for other in members if other is not chunk]

    if any(issue.severity == "error" for issue in result.issues):
        for chunk in result.chunks:
            chunk.index_eligible = False
    if not result.chunks and not any(i.severity == "error" for i in result.issues):
        result.issues.append(Issue(severity="info" if skipped_tables else "error",
                                  code="no_retained_text" if skipped_tables else "empty_document",
                                  message="no meaningful text units after configured exclusions" if skipped_tables else "no meaningful text units",
                                  doc_id=doc_id))
    return result
