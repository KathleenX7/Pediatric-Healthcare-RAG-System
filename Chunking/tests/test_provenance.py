from copy import deepcopy

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit
from pediatric_chunking.provenance import document_version


def test_ids_are_stable_but_change_with_source_metadata_config_and_actual_text(document, config, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Source evidence."}])
    original = chunk_document(raw, config, tokenizer).chunks[0]
    assert original.chunk_id == chunk_document(raw, config, tokenizer).chunks[0].chunk_id
    refreshed = deepcopy(raw)
    refreshed["retrieved_at"] = "2026-11-06T00:00:00+00:00"
    assert chunk_document(refreshed, config, tokenizer).chunks[0].chunk_id == original.chunk_id
    changed = deepcopy(raw)
    changed["updated_at"] = "2026-11-06"
    assert chunk_document(changed, config, tokenizer).chunks[0].chunk_id != original.chunk_id
    changed = deepcopy(raw)
    changed["sections"][0]["blocks"][0]["text"] = "Changed source; upstream hash accidentally stayed unchanged."
    assert document_version(changed) != original.document_version
    assert chunk_document(raw, configure(overlap_tokens=0), tokenizer).chunks[0].chunk_id != original.chunk_id


def test_archived_is_retained_but_not_current_and_status_policy_is_explicit(document, config, configure, tokenizer):
    raw = document([{"type": "paragraph", "text": "Historical evidence."}])
    raw["title"] = "ARCHIVED - Test guidance"
    raw["sections"][0]["heading_path"] = [raw["title"]]
    result = chunk_document(raw, config, tokenizer)
    assert result.chunks and result.chunks[0].document_status == "archived"
    assert not result.chunks[0].index_eligible
    assert chunk_document(raw, configure(include_archived=True), tokenizer).chunks[0].index_eligible
    assert audit([raw], result.chunks, config, tokenizer)["passed"]


def test_independent_audit_detects_tampering_missing_chunks_and_invalid_offsets(document, configure, tokenizer):
    cfg = configure(target_tokens=60, max_tokens=80, overlap_tokens=0)
    raw = document([{"type": "paragraph", "text": "Read the original source carefully. " * 70}])
    chunks = chunk_document(raw, cfg, tokenizer).chunks
    assert audit([raw], chunks, cfg, tokenizer)["passed"]
    missing = audit([raw], chunks[:-1], cfg, tokenizer)
    assert not missing["passed"] and missing["source_coverage"] < 1
    corrupted = [c.model_copy(deep=True) for c in chunks]
    corrupted[0].embedding_text += " Invented evidence."
    report = audit([raw], corrupted, cfg, tokenizer)
    assert any("renderer" in e.get("message", "") for e in report["errors"])
    corrupted[0].source_spans[0].char_end = 100000
    assert not audit([raw], corrupted, cfg, tokenizer)["passed"]


def test_explicit_legacy_images_preserve_source_pointers_without_fake_position(document, config, tokenizer):
    raw = document([{"type": "paragraph", "text": "Source."}])
    raw["images"] = [{"image_id": "legacy-image", "section_id": "s0", "image_url": "https://example.org/a.png", "alt_text": "A cradle", "caption": None, "text_description": "Publisher text description."}]
    result = chunk_document(raw, config, tokenizer)
    assert any(p.json_pointer == "/images/0/text_description" for c in result.chunks for p in c.source_spans)
    assert audit([raw], result.chunks, config, tokenizer)["passed"]
