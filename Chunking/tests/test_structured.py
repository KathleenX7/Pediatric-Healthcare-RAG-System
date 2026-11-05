import pytest

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit, preview
from pediatric_chunking.provenance import document_version


def test_large_table_repeats_caption_headers_subgroup_and_footnotes(document, configure, tokenizer):
    cfg = configure(target_tokens=100, max_tokens=120, overlap_tokens=0)
    header = "| Age | Weight kg | Dose mg/kg/day |\n| --- | --- | --- |\n"
    subgroup = "| Group A | | |\n"
    rows = [f"| {i} months | {i}.5 | {i}.25 |\n" for i in range(24)]
    raw = document([{"type": "table", "caption": "Table 1. Test concentration 80 mg/mL", "text": header + subgroup + "".join(rows), "footnotes": ["* Preserve this restriction."]}])
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 1
    assert not [i for i in result.issues if i.severity == "error"]
    for chunk in result.chunks:
        assert header in chunk.text and subgroup in chunk.text
        assert "80 mg/mL" in chunk.text and "* Preserve this restriction." in chunk.text
        assert chunk.table_rows is not None and chunk.token_count <= 120
        assert not any(p.role == "overlap" for p in chunk.source_spans)
    for row in rows:
        assert sum(row.strip() in chunk.text for chunk in result.chunks) == 1
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


def test_escaped_pipes_survive_and_malformed_table_is_never_prose(document, config, tokenizer):
    raw = document([{"type": "table", "caption": None, "text": "| A | B |\n| --- | --- |\n| a\\|b | 1.25 |"}])
    result = chunk_document(raw, config, tokenizer)
    assert r"a\|b" in result.chunks[0].text
    raw["sections"][0]["blocks"][0]["text"] = "| A | B |\n| --- | --- |\n| missing |"
    result = chunk_document(raw, config, tokenizer)
    assert not result.chunks and any(i.code == "blocked_unit" for i in result.issues)


def test_consecutive_table_group_labels_are_not_lost(document, configure, tokenizer):
    cfg = configure(target_tokens=70, max_tokens=90, overlap_tokens=0)
    text = "| Age | Dose |\n| --- | --- |\n| Population A | |\n| Required scope | |\n"
    text += "".join(f"| {i} months | {i}.5 mg/kg/day |\n" for i in range(20))
    raw = document([{"type": "table", "text": text}])
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 1
    assert all("Population A" in c.text and "Required scope" in c.text for c in result.chunks)
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


def test_impossible_row_is_blocked_without_partial_table_output(document, configure, tokenizer):
    cfg = configure(target_tokens=30, max_tokens=45, overlap_tokens=0)
    raw = document([{"type": "table", "text": "| Dose | Warning |\n| --- | --- |\n| 1.5 mg | " + "Required caveat " * 100 + "|", "footnotes": ["Do not omit."]}])
    result = chunk_document(raw, cfg, tokenizer)
    assert not result.chunks
    assert any("complete row" in i.message for i in result.issues)


def test_long_ordered_list_keeps_conditions_numbers_and_nested_subtrees(document, configure, tokenizer):
    cfg = configure(target_tokens=90, max_tokens=100, overlap_tokens=0)
    items = [f"{i}. Parent instruction {i}.\n  - Nested condition {i}; retain 1.5 mg/kg/day.\n" for i in range(1, 18)]
    raw = document([{"type": "list", "lead_in": "Only for children in the specified group:", "text": "".join(items)}])
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 1
    assert all("Only for children in the specified group:" in c.text for c in result.chunks)
    for item in items:
        assert sum(item in c.text for c in result.chunks) == 1
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


def test_callout_is_intact_and_oversize_requires_review(document, config, configure, tokenizer):
    raw = document([{"type": "callout", "text": "Warning\nDo not:\n- omit the restriction"}])
    assert chunk_document(raw, config, tokenizer).chunks[0].text == raw["sections"][0]["blocks"][0]["text"]
    raw["sections"][0]["blocks"][0]["text"] *= 60
    result = chunk_document(raw, configure(target_tokens=30, max_tokens=45, overlap_tokens=0), tokenizer)
    assert not result.chunks and any(i.code == "blocked_unit" for i in result.issues)


def test_inline_image_text_is_used_without_quality_gate_and_html_is_escaped(document, config, tokenizer):
    raw = document([{"type": "image", "image_id": "image-1", "image_url": "https://example.org/image.png", "text": "tn?\n<script>alert('test')</script>", "alt_text": "Description automatically generated"}, {"type": "paragraph", "text": "Nearby source evidence."}])
    result = chunk_document(raw, config, tokenizer)
    assert len(result.chunks) == 1
    assert "tn?" in result.chunks[0].text
    assert result.chunks[0].image_ids == ["image-1"]
    assert result.chunks[0].index_eligible
    assert not [i for i in result.issues if i.severity == "error"]
    report = audit([raw], result.chunks, config, tokenizer)
    html = preview([raw], result.chunks, report)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert report["source_coverage"] == 1


def test_context_is_source_backed_versioned_and_repeated(document, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Scope: only the defined age group."}, {"type": "list", "lead_in": "Apply these conditions:", "text": "".join(f"- Instruction {i} with an important restriction.\n" for i in range(30))}])
    rule = {"doc_id": raw["doc_id"], "document_version": document_version(raw), "section_id": "s0", "target_block_indices": [1], "context_pointers": ["/sections/0/blocks/0/text"]}
    cfg = configure(target_tokens=80, max_tokens=100, overlap_tokens=0, rules=[rule])
    result = chunk_document(raw, cfg, tokenizer)
    lists = [c for c in result.chunks if c.chunk_type == "list"]
    assert len(lists) > 1
    assert all("Scope: only the defined age group." in c.text for c in lists)
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]
    raw["sections"][0]["blocks"][0]["text"] += " Changed."
    changed = chunk_document(raw, cfg, tokenizer)
    assert any(i.code == "invalid_context" and "stale" in i.message for i in changed.issues)


def test_indivisible_block_group_is_not_split(document, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Recommendation. " * 20}, {"type": "paragraph", "text": "Required exception. " * 20}])
    rule = {"doc_id": raw["doc_id"], "document_version": document_version(raw), "section_id": "s0", "group_blocks": [[0, 1]]}
    result = chunk_document(raw, configure(target_tokens=30, max_tokens=50, overlap_tokens=0, rules=[rule]), tokenizer)
    assert not result.chunks and any("indivisible group" in i.message for i in result.issues)


@pytest.mark.parametrize("change", [
    {"section_id": "missing"},
    {"context_pointers": ["/sections/-1/blocks/0/text"]},
])
def test_invalid_annotation_targets_fail_visibly(document, configure, tokenizer, change):
    raw = document([{"type": "paragraph", "text": "Evidence."}])
    rule = {"doc_id": raw["doc_id"], "document_version": document_version(raw), "section_id": "s0", "target_block_indices": [0], "context_pointers": ["/sections/0/blocks/0/text"], **change}
    result = chunk_document(raw, configure(rules=[rule]), tokenizer)
    assert not result.chunks and any(i.code == "invalid_context" for i in result.issues)


def test_single_block_can_be_explicitly_protected_from_prose_splitting(document, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Required linked instruction. " * 100}])
    rule = {"doc_id": raw["doc_id"], "document_version": document_version(raw), "section_id": "s0", "group_blocks": [[0]]}
    cfg = configure(target_tokens=30, max_tokens=50, overlap_tokens=0, rules=[rule])
    result = chunk_document(raw, cfg, tokenizer)
    assert not result.chunks and any("indivisible group" in i.message for i in result.issues)
