"""Current crawler contract, retaining original source fields and link targets."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit
from pediatric_chunking.models import Document
from pediatric_chunking.provenance import excerpt


@pytest.mark.parametrize("text", [None, "Image evidence. " * 600])
def test_img_text_preserves_exact_source_and_does_not_mutate_input(text, document, config, tokenizer):
    raw = document([
        {"type": "image", "image_id": "img1", "image_url": "https://example.org/image.png",
         "img_text": text, "text_description": None, "alt_text": None},
        {"type": "paragraph", "text": "Nearby evidence."},
    ])
    original = deepcopy(raw)
    Document.model_validate(raw)
    result = chunk_document(raw, config, tokenizer)
    assert not any(i.severity == "error" for i in result.issues)
    assert raw == original
    assert audit([raw], result.chunks, config, tokenizer)["passed"]
    parts = [p for c in result.chunks for p in c.source_spans if p.json_pointer.endswith("/img_text")]
    if text:
        assert "".join(excerpt(raw, p) for p in parts) == text
    else:
        assert not parts


def test_duplicate_image_fields_are_covered_without_repeating_evidence(document, config, tokenizer):
    raw = document([{"type": "image", "image_id": "img1", "image_url": "https://example.org/image.png",
                     "text": "Image evidence.", "img_text": "Image evidence."}])
    result = chunk_document(raw, config, tokenizer)
    assert result.chunks[0].text == "Image evidence."
    assert audit([raw], result.chunks, config, tokenizer)["source_coverage"] == 1


@pytest.mark.parametrize("label", ["Related guideline", "https://example.org/guideline.pdf"])
def test_document_links_keep_label_url_and_linked_identity(label, document, config, tokenizer):
    block = {"type": "document_link", "text": label,
             "url": "https://example.org/guideline.pdf", "linked_doc_id": "pdf:guideline:1234"}
    raw = document([block])
    Document.model_validate(raw)
    result = chunk_document(raw, config, tokenizer)
    chunk = result.chunks[0]
    assert chunk.chunk_type == "document_link"
    assert chunk.links == [{k: block[k] for k in ("text", "url", "linked_doc_id")}]
    assert chunk.text.count(block["url"]) == 1
    assert label in chunk.text
    assert audit([raw], result.chunks, config, tokenizer)["passed"]


@pytest.mark.parametrize("block", [
    {"type": "paragraph"},
    {"type": "paragraph", "text": None},
    {"type": "image", "image_id": "i", "image_url": "https://example.org/i", "img_text": 7},
    {"type": "document_link", "text": "Guideline"},
])
def test_new_contract_still_rejects_malformed_blocks(block, document):
    with pytest.raises(ValidationError):
        Document.model_validate(document([block]))


@pytest.mark.parametrize("language", [None, "en", "fr", "und"])
def test_language_is_metadata_not_a_chunking_gate(language, document, config, tokenizer):
    raw = document([{"type": "paragraph", "text": "Les recommandations sont importantes. " * 150}], language=language)
    original = deepcopy(raw)
    result = chunk_document(raw, config, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    assert raw == original
    assert all(c.language == language and c.token_count <= config.max_tokens for c in result.chunks)
    report = audit([raw], result.chunks, config, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1


def test_null_language_does_not_hide_missing_source_coverage(document, config, tokenizer):
    raw = document([{"type": "paragraph", "text": "Required evidence."}], language=None)
    report = audit([raw], [], config, tokenizer)
    assert not report["passed"] and report["source_coverage"] == 0
    assert any(e["code"] == "uncovered_source" for e in report["errors"])
