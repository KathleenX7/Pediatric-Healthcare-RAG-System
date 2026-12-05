"""Minimized source examples from the 435-document Health Canada export.

Fixtures retain the original table/description text and source URLs. Synthetic
document wrappers keep these regressions small and independent of the local,
untracked full corpus. Version bindings are recomputed for those wrappers.
"""

import json
import re
from copy import deepcopy
from pathlib import Path

import pytest

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit
from pediatric_chunking.provenance import document_version, excerpt
from pediatric_chunking.table_layout import pipe_positions

FIXTURES = Path(__file__).parent / "fixtures"
TABLES = json.loads((FIXTURES / "hc_large_tables.json").read_text())
IMAGE = json.loads((FIXTURES / "hc_long_image.json").read_text())["image"]


def layout_config(raw, layout, configure):
    return configure(rules=[{
        "doc_id": raw["doc_id"], "document_version": document_version(raw),
        "section_id": raw["sections"][0]["section_id"],
        "table_layouts": [{**layout, "block_index": 0}],
    }])


@pytest.mark.parametrize("index", range(4))
def test_real_failing_tables_preserve_all_source_cells_with_reviewed_layout(index, document, config, configure, tokenizer):
    case = TABLES[index]
    raw = document([deepcopy(case["block"])], doc_id=f"hc:test:large-table-{index}",
                   title=case["heading_path"][0], canonical_url=case["source_url"])
    raw["sections"][0].update(heading_path=case["heading_path"], section_id=case["section_id"])
    # First reproduce the original failure; the default policy remains strict.
    before = chunk_document(raw, config, tokenizer)
    assert any(i.code == "blocked_unit" for i in before.issues)
    cfg = layout_config(raw, case["layout"], configure)
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    report = audit([raw], result.chunks, cfg, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1
    assert max(c.token_count for c in result.chunks) <= 500
    assert all(c.table_columns and c.table_columns[0] == 0 for c in result.chunks)
    # Check actual row/column pairings, not only character coverage. Every source
    # row projected onto a group must appear exactly as its original cell values.
    lines = case["block"]["text"].splitlines()
    groups = {tuple(c.table_columns) for c in result.chunks}
    for columns in groups:
        matching = [c for c in result.chunks if tuple(c.table_columns) == columns]
        for line in lines:
            pipes = pipe_positions(line)
            projected = "|" + "".join(line[pipes[col] + 1:pipes[col + 1] + 1] for col in columns)
            assert any(projected in c.text for c in matching), projected
    if "column_groups" in case["layout"]:
        assert groups == {tuple(group) for group in case["layout"]["column_groups"]}
    if case["layout"].get("footnotes") == "referenced":
        for chunk in result.chunks:
            selected = {p.json_pointer for p in chunk.source_spans if "/footnotes/" in p.json_pointer}
            for global_index in case["layout"]["always_footnote_indices"]:
                assert f"/sections/0/blocks/0/footnotes/{global_index}" in selected
            context = "\n".join(excerpt(raw, p) for p in chunk.source_spans if "/footnotes/" not in p.json_pointer)
            for marker in re.findall(r"\[(\d+)\]", context):
                assert any(f"Footnote {marker}:" in excerpt(raw, p)
                           for p in chunk.source_spans if "/footnotes/" in p.json_pointer)


@pytest.mark.parametrize("inline", [False, True])
def test_real_long_image_description_uses_nonblocking_token_fallback(inline, document, config, tokenizer):
    image = deepcopy(IMAGE)
    image["section_id"] = "s0"
    if inline:
        raw = document([{**image, "type": "image", "text": image["text_description"], "text_description": None}])
    else:
        raw = document([])
        raw["images"] = [image]
    result = chunk_document(raw, config, tokenizer)
    assert any(i.code == "image_token_fallback" and i.severity == "info" for i in result.issues)
    assert not any(i.severity == "error" for i in result.issues)
    assert all(c.index_eligible and not c.review_flags for c in result.chunks)
    assert any("image_token_fallback" in c.processing_notes for c in result.chunks)
    assert audit([raw], result.chunks, config, tokenizer)["passed"]


def test_same_long_content_as_prose_still_requires_review(document, config, tokenizer):
    raw = document([{"type": "paragraph", "text": IMAGE["text_description"]}])
    result = chunk_document(raw, config, tokenizer)
    assert any(i.code == "token_fallback_review" for i in result.issues)
    assert not any(c.index_eligible for c in result.chunks)
    assert audit([raw], result.chunks, config, tokenizer)["source_coverage"] == 1


@pytest.mark.parametrize("layout", [
    {"column_groups": [[0, 1]]},  # Would lose an entire column.
    {"column_groups": [[1, 2], [0]]},  # Would detach values from their row key.
    {"header_lines": 100},
    {"footer_rows": [5]},
    {"footer_rows": [-1]},
])
def test_invalid_layout_never_silently_discards_table_data(layout, document, configure, tokenizer):
    raw = document([{"type": "table", "text": "| Item | A | B |\n| --- | --- | --- |\n| Row | 1 | 2 |"}])
    result = chunk_document(raw, layout_config(raw, layout, configure), tokenizer)
    assert not result.chunks and any(i.severity == "error" for i in result.issues)


def test_unknown_footnote_reference_blocks_instead_of_omitting_qualification(document, configure, tokenizer):
    raw = document([{"type": "table", "text": "| Item | Value |\n| --- | --- |\n| Condition[2] | 1.5 |",
                     "footnotes": ["Table 1 Footnote 1: Global scope."]}])
    cfg = layout_config(raw, {"footnotes": "referenced"}, configure)
    result = chunk_document(raw, cfg, tokenizer)
    assert not result.chunks and any("no mapped definition" in i.message for i in result.issues)


def test_confidence_intervals_are_not_footnote_markers(document, configure, tokenizer):
    raw = document([{"type": "table", "caption": "Table 1[1]",
                     "text": "| Item | Value |\n| --- | --- |\n| Rate | 12.5 [11.0-14.0] |",
                     "footnotes": ["Table 1 Footnote 1: Global scope.", "Unmarked qualification."]}])
    cfg = layout_config(raw, {"footnotes": "referenced"}, configure)
    result = chunk_document(raw, cfg, tokenizer)
    assert not any(i.severity == "error" for i in result.issues)
    assert "Unmarked qualification." in result.chunks[0].text
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]
