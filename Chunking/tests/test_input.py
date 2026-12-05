import pytest
from pydantic import ValidationError

from pediatric_chunking.config import Config
from pediatric_chunking.io import read_jsonl
from pediatric_chunking.models import Document
from pediatric_chunking import chunk_document


def test_jsonl_reader_reports_physical_line_and_continues_for_diagnostics(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text('\n{"record_type":"document"}\n\nBAD\n[]\n{"ok":true}\n')
    records = list(read_jsonl(path))
    assert [line for line, _, _ in records] == [2, 4, 5, 6]
    assert records[1][1] is None and f"{path}:4:" in records[1][2]
    assert "one JSON object per line" in records[2][2]
    assert records[3][1] == {"ok": True}


@pytest.mark.parametrize("change", [
    {"schema_version": "2.0"}, {"extraction_success": "true"},
    {"sections": [{"section_id": "s0", "order": 1, "level": 1, "heading": "A",
                   "heading_path": ["Test guidance"], "parent_section_id": None, "blocks": []}]}])
def test_invalid_contract_fails(document, change):
    with pytest.raises(ValidationError):
        Document.model_validate(document([], **change))


def test_unknown_blocks_and_invalid_parents_fail(document):
    raw = document([{"type": "unknown", "text": "do not silently drop me"}])
    with pytest.raises(ValidationError):
        Document.model_validate(raw)
    raw["sections"][0]["blocks"] = []
    raw["sections"][0]["parent_section_id"] = "missing"
    with pytest.raises(ValidationError):
        Document.model_validate(raw)


def test_scope_permission_and_extraction_are_distinct(document, configure, tokenizer):
    config = configure(source_allowlist=["HC_PEDIATRIC"])
    for field, value, code in [("source_id", "CPS_DOCUMENTS", "source_out_of_scope"),
                                ("permission_status", "metadata_only", "ineligible_document"),
                                ("extraction_success", False, "ineligible_document")]:
        result = chunk_document(document([{"type": "paragraph", "text": "Evidence."}], **{field: value}), config, tokenizer)
        assert not result.chunks
        assert result.issues[0].code == code


@pytest.mark.parametrize("values", [{"target_tokens": 501}, {"overlap_tokens": 400}, {"source_allowlist": []}])
def test_invalid_config_is_rejected(values):
    with pytest.raises(ValidationError):
        Config(**values)
