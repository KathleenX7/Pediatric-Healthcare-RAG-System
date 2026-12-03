"""Oversized note rows are represented completely, with enforceable links."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit, preview
from pediatric_chunking.cli import main
from pediatric_chunking.retrieval_context import expand_required_context

CASE = json.loads((Path(__file__).parent / "fixtures/cps_complex_blocks.json").read_text())[0]


def antiviral(document):
    raw = document([deepcopy(CASE["block"])])
    return raw


def test_real_773_token_note_row_is_complete_linked_and_bounded(document, config, tokenizer):
    raw = antiviral(document)
    original = deepcopy(raw)
    result = chunk_document(raw, config, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    assert raw == original
    assert all(c.index_eligible and c.token_count <= 500 for c in result.chunks)
    notes = [c for c in result.chunks if c.chunk_type == "table_note"]
    assert len(notes) >= 2
    groups = {c.table_group_id for c in result.chunks}
    assert len(groups) == 1 and None not in groups
    for c in result.chunks:
        assert set(c.required_context_chunk_ids) == {other.chunk_id for other in result.chunks if other is not c}
        expanded = expand_required_context(result.chunks, [c.chunk_id])
        assert expanded[0] == c  # Preserve the retrieved hit's rank.
        assert expanded[1:] == [other for other in result.chunks if other is not c]
    text = "\n".join(c.text for c in notes)
    for marker in ("*Oseltamivir", "†Weight-based", "‡Current", "§Zanamivir"):
        assert marker in text
    report = audit([raw], result.chunks, config, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1
    assert report["table_note_chunks"] == len(notes) and report["linked_table_groups"] == 1
    assert "Required table context" in preview([raw], result.chunks, report)


def test_generic_long_definition_repeats_marker_and_preserves_sentences(document, configure, tokenizer):
    raw = document([{"type": "table", "text": "| Item | Value |\n| --- | --- |\n| Group*† | 1 |\n| "
                    "Shared scope. *" + "Complete first qualification. " * 150
                    + "†" + "Complete second qualification. " * 20 + " | |"}])
    cfg = configure(target_tokens=90, max_tokens=120, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    first_notes = [c for c in result.chunks if "Complete first qualification" in c.text]
    assert len(first_notes) >= 2 and all("*" in c.text for c in first_notes)
    assert all(c.token_count <= 120 for c in result.chunks)
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]


def test_sentence_that_cannot_fit_still_gets_bounded_fragments_and_review(document, configure, tokenizer):
    raw = document([{"type": "table", "text": "| Item | Value |\n| --- | --- |\n| Group*† | 1 |\n| "
                    "*" + "Required qualification " * 300 + ". †Other complete note. | |"}])
    cfg = configure(target_tokens=70, max_tokens=90, overlap_tokens=0)
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and all(c.token_count <= 90 for c in result.chunks)
    assert any(i.code == "token_fallback_review" for i in result.issues)
    assert not any(c.index_eligible for c in result.chunks)
    assert audit([raw], result.chunks, cfg, tokenizer)["source_coverage"] == 1


@pytest.mark.parametrize("edit", ["missing_definition_reference", "duplicate_definition"])
def test_unclear_note_markers_are_not_guessed(edit, document, config, tokenizer):
    raw = antiviral(document)
    if edit == "missing_definition_reference":
        # Definition marker no longer appears on any source data row.
        raw["sections"][0]["blocks"][0]["text"] = raw["sections"][0]["blocks"][0]["text"].replace("Zanamivir§", "Zanamivir")
    else:
        raw["sections"][0]["blocks"][0]["text"] = raw["sections"][0]["blocks"][0]["text"].replace(
            "§Zanamivir", "§Duplicate definition. §Zanamivir")
    result = chunk_document(raw, config, tokenizer)
    assert any(i.code == "blocked_unit" for i in result.issues)


def test_missing_context_and_tampered_links_are_detected(document, config, tokenizer):
    raw = antiviral(document)
    result = chunk_document(raw, config, tokenizer)
    chunks = result.chunks
    with pytest.raises(ValueError, match="missing"):
        expand_required_context(chunks[:-1], [chunks[0].chunk_id])
    changed = deepcopy(chunks)
    changed[0].required_context_chunk_ids = []
    assert not audit([raw], changed, config, tokenizer)["passed"]
    changed = deepcopy(chunks)
    changed[-1].table_group_id = "wrong-group"
    with pytest.raises(ValueError, match="outside"):
        expand_required_context(changed, [changed[0].chunk_id])


def test_group_links_are_stable_and_distinct_across_documents(document, config, tokenizer):
    raw = antiviral(document)
    first = chunk_document(raw, config, tokenizer).chunks
    assert first == chunk_document(deepcopy(raw), config, tokenizer).chunks
    second_raw = deepcopy(raw)
    second_raw["doc_id"] = "another-document"
    second = chunk_document(second_raw, config, tokenizer).chunks
    assert first[0].table_group_id != second[0].table_group_id
    assert expand_required_context(first + second, [first[0].chunk_id]) == first


def test_linked_note_run_round_trips_build_and_validation(tmp_path, document, config):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(antiviral(document)) + "\n")
    run = tmp_path / "run"
    root = config.root
    assert main(["build", "--input", str(source), "--registry", str(root / "WebCrawler/source_registry.csv"),
                 "--config", str(root / "Chunking/configs/structure_400.json"), "--output", str(run), "--offline", "--strict"]) == 0
    assert main(["validate", "--run", str(run), "--offline", "--strict"]) == 0
