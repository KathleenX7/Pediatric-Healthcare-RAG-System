"""General policies must preserve relationships, not merely source coverage."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit
from pediatric_chunking.context import Rule, rule_target_hash
from pediatric_chunking.provenance import document_version, excerpt

CASES = json.loads((Path(__file__).parent / "fixtures/pdf_layout_tables.json").read_text())


def test_real_parallel_pdf_cell_splits_without_document_specific_rule(document, config, tokenizer):
    raw = document([deepcopy(CASES[0]["block"])], doc_id="new-source:unseen-table")
    original = deepcopy(raw)
    result = chunk_document(raw, config, tokenizer)
    assert raw == original
    assert len(result.chunks) > 1
    assert not any(i.severity == "error" for i in result.issues)
    assert all(c.processing_notes == ["automatic_table_text_cells"] for c in result.chunks)
    assert {tuple(c.table_columns) for c in result.chunks} == {(0,), (1,)}
    for c in result.chunks:
        assert c.page_start == c.page_end == 3
        assert c.token_count <= 500 and c.table_rows == [0, 1]
        assert ("| EN |" if c.table_columns == [0] else "| FR |") in c.text
        # No body fragment from the opposite language cell is mixed in.
        for p in c.source_spans:
            if p.role == "body":
                assert p.json_pointer.endswith("/text")
                assert excerpt(raw, p) in CASES[0]["block"]["text"]
    report = audit([raw], result.chunks, config, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1
    assert report["automatic_table_text_cell_chunks"] == len(result.chunks)


def test_malformed_continuation_header_still_requires_review(document, config, tokenizer):
    raw = document([deepcopy(CASES[1]["block"])])
    result = chunk_document(raw, config, tokenizer)
    assert not result.chunks
    assert any(i.code == "blocked_unit" and "header/context" in i.message for i in result.issues)


def test_unbreakable_text_cell_sentence_keeps_review_gate(document, configure, tokenizer):
    raw = document([{"type": "table", "text": "| EN | FR |\n| --- | --- |\n| "
                     + "Required qualification " * 200 + ": | Texte bref. |"}])
    cfg = configure(target_tokens=60, max_tokens=80, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and all(c.token_count <= 80 for c in result.chunks)
    assert any(i.code == "token_fallback_review" for i in result.issues)
    assert not any(c.index_eligible for c in result.chunks)
    assert audit([raw], result.chunks, cfg, tokenizer)["source_coverage"] == 1


def test_adaptive_cells_preserve_escaped_pipes_empty_cells_and_source_order(document, configure, tokenizer):
    sentence = "Preserve this description with its escaped \\| symbol and full sentence. "
    raw = document([{"type": "table", "text": "| EN | FR |\n| --- | --- |\n| " + sentence * 35
                     + " | |\n| Short closing statement. | Fin. |"}])
    cfg = configure(target_tokens=90, max_tokens=110, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert not any(i.severity == "error" for i in result.issues)
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]
    parts = [p for c in result.chunks if c.table_rows == [0, 1] and c.table_columns == [0]
             for p in c.source_spans if p.role == "body"]
    assert [p.char_start for p in parts] == sorted(p.char_start for p in parts)
    assert "".join(excerpt(raw, p) for p in parts).strip() == (sentence * 35).strip()


def test_keyed_prose_cells_repeat_row_label_caption_and_footnotes(document, configure, tokenizer):
    text = "Keep this complete instruction and its qualification together. " * 35
    raw = document([{"type": "table", "caption": "Instructions for the specified population.",
                     "text": "| Condition | Instructions |\n| --- | --- |\n| Group A | " + text + " |",
                     "footnotes": ["Apply only under the stated conditions."]}])
    cfg = configure(target_tokens=90, max_tokens=110, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 1 and not any(i.severity == "error" for i in result.issues)
    for c in result.chunks:
        assert c.table_columns == [0, 1] and c.table_rows == [0, 1]
        assert "Group A" in c.text and "specified population" in c.text
        assert "Apply only under the stated conditions." in c.text
        assert c.token_count <= 110
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


def test_text_cell_fallback_does_not_detach_group_scope(document, configure, tokenizer):
    raw = document([{"type": "table", "text": "| Condition | Instructions |\n| --- | --- |\n"
                     "| Only for the restricted population | |\n| Group A | "
                     + "Keep this complete instruction and its qualification together. " * 100 + " |"}])
    result = chunk_document(raw, configure(target_tokens=90, max_tokens=110, overlap_tokens=0), tokenizer)
    assert not result.chunks and any(i.code == "blocked_unit" for i in result.issues)


def test_numeric_column_projection_keeps_identifier_units_and_values(document, configure, tokenizer):
    headers = ["Nutrient", "Units"] + [f"Measurement at time point {i}" for i in range(7)]
    rows = [[f"Nutrient {r}", "mg"] + [f"{r + 1}.{i + 1}" for i in range(7)] for r in range(3)]
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    raw = document([{"type": "table", "text": "\n".join(lines), "footnotes": ["Retain this qualification."]}])
    cfg = configure(target_tokens=70, max_tokens=90, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    assert {tuple(c.table_columns) for c in result.chunks} == {(0, 1, i) for i in range(2, 9)}
    for c in result.chunks:
        assert c.processing_notes == ["automatic_table_columns"]
        assert "Retain this qualification." in c.text
        i = c.table_columns[-1]
        for row in rows[c.table_rows[0]:c.table_rows[1]]:
            assert "| " + " | ".join([row[0], row[1], row[i]]) + " |" in c.text
    report = audit([raw], result.chunks, cfg, tokenizer)
    assert report["passed"] and report["automatic_table_column_chunks"] == len(result.chunks)


@pytest.mark.parametrize("headers,row", [
    (["Item", "Lower confidence bound", "Upper confidence bound"], ["A", "1", "2"]),
    (["Item", "Value", "Value"], ["A", "1", "2"]),
    (["", "Value A", "Value B"], ["A", "1", "2"]),
    (["Item", "Value A", "Value B"], ["A", "1 2 3 4 5 6 7 8", "10"]),
])
def test_ambiguous_matrices_are_not_automatically_projected(headers, row, document, configure, tokenizer):
    # Make repeated footnotes consume enough context that full-row splitting fails.
    # Even then, an ambiguous table must not be made to fit by guessing labels.
    raw = document([{"type": "table", "text": "| " + " | ".join(headers) + " |\n| --- | --- | --- |\n| "
                     + " | ".join(row) + " |", "footnotes": ["Required scope. " * 50]}])
    cfg = configure(target_tokens=40, max_tokens=60, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert not result.chunks and any(i.code == "blocked_unit" for i in result.issues)


def scoped_config(raw, configure):
    rule = {"doc_id": raw["doc_id"], "document_version": document_version(raw), "section_id": "s0",
            "target_block_indices": [1], "context_pointers": ["/sections/0/blocks/0/text"]}
    rule["target_sha256"] = rule_target_hash(raw, Rule.model_validate(rule))
    return configure(rules=[rule])


def test_scoped_rule_ignores_unrelated_changes_but_checks_all_dependencies(document, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Required qualification."},
                    {"type": "table", "text": "| Item | Value |\n| --- | --- |\n| A | 1 |"},
                    {"type": "paragraph", "text": "Unrelated evidence."}])
    cfg = scoped_config(raw, configure)
    raw["sections"][0]["blocks"][2]["text"] += " Updated."
    raw["updated_at"] = "2026-11-18"
    result = chunk_document(raw, cfg, tokenizer)
    assert not any(i.severity == "error" for i in result.issues)
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]
    for change in ("table", "context", "heading"):
        changed = deepcopy(raw)
        if change == "heading":
            changed["title"] = "New title"
            changed["sections"][0]["heading_path"] = ["New title"]
        else:
            changed["sections"][0]["blocks"][1 if change == "table" else 0]["text"] += " Changed."
        result = chunk_document(changed, cfg, tokenizer)
        assert any(i.code == "invalid_context" and "stale" in i.message for i in result.issues)


def test_stale_rule_does_not_skip_unrelated_sections(document, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Required qualification."},
                    {"type": "table", "text": "| Item | Value |\n| --- | --- |\n| A | 1 |"}])
    cfg = scoped_config(raw, configure)
    raw["sections"][0]["blocks"][1]["text"] += "\n| B | 2 |"
    raw["sections"].append({"section_id": "s1", "order": 1, "level": 1,
                            "heading": "Other", "heading_path": [raw["title"]], "parent_section_id": None,
                            "blocks": [{"type": "paragraph", "text": "Unaffected evidence."}]})
    result = chunk_document(raw, cfg, tokenizer)
    assert any(i.code == "invalid_context" for i in result.issues)
    assert result.chunks and {c.section_id for c in result.chunks} == {"s1"}
    assert not any(c.index_eligible for c in result.chunks)
