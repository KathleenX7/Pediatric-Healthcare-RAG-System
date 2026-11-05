from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit


def test_real_tokenizer_includes_heading_prefix_and_special_tokens(document, config, tokenizer):
    raw = document([{"type": "paragraph", "text": "Use 10 mg/kg/day; 1.73 m^2. Café."}])
    chunk = chunk_document(raw, config, tokenizer).chunks[0]
    assert chunk.text == raw["sections"][0]["blocks"][0]["text"]
    assert chunk.embedding_text.startswith("Test guidance\n\n")
    assert chunk.token_count == tokenizer.count(chunk.embedding_text)
    assert chunk.token_count > tokenizer.count(chunk.text)
    assert audit([raw], [chunk], config, tokenizer)["passed"]


def test_long_prose_has_full_coverage_bounded_overlap_and_forward_progress(document, configure, tokenizer):
    cfg = configure(target_tokens=65, max_tokens=95, overlap_tokens=20)
    text = "Dr. Smith recorded 1.5 mg/kg/day. Repeat the assessment at the specified interval. " * 35
    raw = document([{"type": "paragraph", "text": text}])
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 2
    assert not [i for i in result.issues if i.severity == "error"]
    report = audit([raw], result.chunks, cfg, tokenizer)
    assert report["source_coverage"] == 1 and report["passed"]
    assert all(c.token_count <= 95 for c in result.chunks)
    assert any(p.role == "overlap" for c in result.chunks for p in c.source_spans)
    ends = [max(p.char_end for p in c.source_spans if p.role == "body") for c in result.chunks]
    assert all(a < b for a, b in zip(ends, ends[1:]))
    for chunk in result.chunks:
        copied = [p for p in chunk.source_spans if p.role == "overlap"]
        copied_text = "".join(text[p.char_start:p.char_end] for p in copied)
        assert not copied or tokenizer.count(copied_text) <= 20


def test_section_boundaries_short_sections_and_empty_parent(document, config, tokenizer):
    raw = document([])
    raw["sections"] = [
        {"section_id": "s0", "order": 0, "level": 2, "heading": "Parent", "heading_path": [raw["title"], "Parent"], "parent_section_id": None, "blocks": []},
        {"section_id": "s1", "order": 1, "level": 3, "heading": "A", "heading_path": [raw["title"], "Parent", "A"], "parent_section_id": "s0", "blocks": [{"type": "paragraph", "text": "First."}]},
        {"section_id": "s2", "order": 2, "level": 3, "heading": "B", "heading_path": [raw["title"], "Parent", "B"], "parent_section_id": "s0", "blocks": [{"type": "paragraph", "text": "Second."}]}]
    result = chunk_document(raw, config, tokenizer)
    assert [c.section_id for c in result.chunks] == ["s1", "s2"]
    assert all(c.parent_section_id == "s0" and c.previous_chunk_id is None for c in result.chunks)
    assert audit([raw], result.chunks, config, tokenizer)["passed"]


def test_token_fallback_preserves_unicode_and_blocks_indexing(document, configure, tokenizer):
    cfg = configure(target_tokens=30, max_tokens=45, overlap_tokens=0)
    raw = document([{"type": "paragraph", "text": "Café Δ 1.5 mg/kg/day " * 60}])
    result = chunk_document(raw, cfg, tokenizer)
    assert len(result.chunks) > 1
    assert any(i.code == "token_fallback_review" for i in result.issues)
    assert not any(c.index_eligible for c in result.chunks)
    assert audit([raw], result.chunks, cfg, tokenizer)["source_coverage"] == 1
    assert "�" not in "".join(c.text for c in result.chunks)


def test_heading_over_budget_is_explicit(document, configure, tokenizer):
    cfg = configure(target_tokens=10, max_tokens=12, overlap_tokens=0)
    raw = document([{"type": "paragraph", "text": "Evidence."}])
    raw["sections"][0]["heading_path"].append("Very long heading " * 30)
    result = chunk_document(raw, cfg, tokenizer)
    assert not result.chunks and result.issues[0].code == "heading_over_budget"


def test_fixed_prose_is_a_separate_strategy_with_same_structured_rules(document, configure, tokenizer):
    cfg = configure(strategy="fixed_prose", target_tokens=45, max_tokens=70, overlap_tokens=0)
    raw = document([{"type": "paragraph", "text": "Exact source words with no punctuation " * 70}])
    result = chunk_document(raw, cfg, tokenizer)
    assert all(c.token_count <= 45 for c in result.chunks)
    assert not any(i.severity == "error" for i in result.issues)
    assert audit([raw], result.chunks, cfg, tokenizer)["passed"]
