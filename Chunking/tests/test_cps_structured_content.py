"""Actual CPS failures and scope-preserving structural splitting regressions."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit
from pediatric_chunking.provenance import document_version, excerpt
from pediatric_chunking.structured import cells

CASES = json.loads((Path(__file__).parent / "fixtures/cps_complex_blocks.json").read_text())


def source_case(index, document):
    case = CASES[index]
    raw = document([deepcopy(case["block"])], doc_id=f"test:cps:{index}",
                   title=case["heading_path"][0], canonical_url=case["source_url"])
    raw["sections"][0]["heading_path"] = case["heading_path"]
    return raw


@pytest.mark.parametrize("index", [1, 2, 3, 4, 5, 7])
def test_actual_boxes_cases_and_lists_chunk_without_site_specific_rules(index, document, config, tokenizer):
    raw = source_case(index, document)
    original = deepcopy(raw)
    result = chunk_document(raw, config, tokenizer)
    assert raw == original and result.chunks
    assert not any(i.severity == "error" for i in result.issues)
    assert all(c.token_count <= 500 for c in result.chunks)
    report = audit([raw], result.chunks, config, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1


def test_real_numbered_checklist_keeps_each_item_and_definitions(document, config, tokenizer):
    raw = source_case(2, document)
    result = chunk_document(raw, config, tokenizer)
    lines = raw["sections"][0]["blocks"][0]["text"].splitlines()
    assert len(result.chunks) == 7
    for i, chunk in enumerate(result.chunks, 1):
        assert f"{i}. " in chunk.text
        assert "ADHD Attention-deficit hyperactivity disorder" in chunk.text
        assert "automatic_table_checklist" in chunk.processing_notes
    # Item 1 came from the Markdown header, but is still evidence, not silently
    # lost or used as a qualification on unrelated items.
    assert sum(cells(lines[0])[0] in c.text for c in result.chunks) == 1


def test_real_case_records_keep_correct_patient_and_alias_only_identical_content(document, config, tokenizer):
    raw = source_case(3, document)
    result = chunk_document(raw, config, tokenizer)
    assert len(result.chunks) == 4
    for chunk in result.chunks:
        assert ("Patient Case 1" in chunk.text) != ("Patient Case 2" in chunk.text)
        assert "AN Anorexia nervosa" in chunk.text
        assert "TGW determination" in chunk.text or "Setting the TGW" in chunk.text
        assert "automatic_table_case_records" in chunk.processing_notes
        rendered_values = [excerpt(raw, p) for p in chunk.source_spans if p.role != "alias"]
        for p in chunk.source_spans:
            value = excerpt(raw, p)
            if p.role == "alias" and len(value) > 100:
                assert value in rendered_values


def test_question_box_repeats_all_definitions_and_keeps_question_with_answer(document, config, tokenizer):
    raw = source_case(7, document)
    result = chunk_document(raw, config, tokenizer)
    footer = cells(raw["sections"][0]["blocks"][0]["text"].splitlines()[-1])[0]
    for chunk in result.chunks:
        assert footer in chunk.text
        assert "?" in chunk.text
    assert any("Confirmed:" in c.text and "How are infants classified?" in c.text for c in result.chunks)
    assert any("Probable§:" in c.text and "How are infants classified?" in c.text for c in result.chunks)


def test_reviewed_study_columns_retain_comparator_exposure_and_glossary(document, config, configure, tokenizer):
    raw = source_case(6, document)
    rule = next(r for r in config.rules if r["doc_id"] == CASES[6]["doc_id"])
    layout = {**rule["table_layouts"][0], "block_index": 0}
    cfg = configure(rules=[{"doc_id": raw["doc_id"], "document_version": document_version(raw),
                            "section_id": "s0", "table_layouts": [layout]}])
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    lines = raw["sections"][0]["blocks"][0]["text"].splitlines()
    for chunk in result.chunks:
        assert chunk.table_columns in [[0, 1, 2, 3, 4], [0, 1, 2, 3, 5], [0, 1, 2, 3, 6]]
        assert "ASD Atrial septal defect" in chunk.text
        for i in range(*chunk.table_rows):
            row = cells(lines[i + 2])
            for col in chunk.table_columns:
                assert row[col] in chunk.text
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


def test_long_dosing_notes_split_into_complete_linked_context(document, config, tokenizer):
    raw = source_case(0, document)
    result = chunk_document(raw, config, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    assert any(c.chunk_type == "table_note" for c in result.chunks)
    assert all(c.required_context_chunk_ids for c in result.chunks)
    assert audit([raw], result.chunks, config, tokenizer)["passed"]


def test_deep_list_repeats_all_ancestors_and_external_conditions(document, configure, tokenizer):
    text = "- ONLY UNDER CONDITION A:\n  - WHEN CONDITION B:\n"
    text += "".join(f"    - Instruction {i} applies with its complete restriction.\n" for i in range(20))
    raw = document([{"type": "list", "lead_in": "Required external scope.", "text": text}])
    cfg = configure(target_tokens=60, max_tokens=80, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 1 and not any(i.severity == "error" for i in result.issues)
    for chunk in result.chunks:
        assert all(s in chunk.text for s in ["ONLY UNDER CONDITION A", "WHEN CONDITION B", "Required external scope"])
        assert chunk.token_count <= 80
    for i in range(20):
        assert sum(f"Instruction {i} applies" in c.text for c in result.chunks) == 1
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


@pytest.mark.parametrize("text", [
    "- " + "Required scope " * 100 + ":\n  - Small child.\n",
    "- Required scope:\n  - " + "Long complete child. " * 100 + "\nUnmarked parent qualification.\n",
])
def test_unfit_parent_or_ambiguous_tail_cannot_be_silently_discarded(text, document, configure, tokenizer):
    raw = document([{"type": "list", "text": text}])
    result = chunk_document(raw, configure(target_tokens=60, max_tokens=80, overlap_tokens=0), tokenizer)
    assert not result.chunks and any(i.code == "blocked_unit" for i in result.issues)
