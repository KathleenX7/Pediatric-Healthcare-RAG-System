"""The temporary exclusion must be explicit, reproducible, and PDF-only."""

import json
from copy import deepcopy

from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit, preview
from pediatric_chunking.cli import main


def table():
    return {"type": "table", "text": "| EN | FR |\n| --- | --- |\n| " + "Long content " * 600 + " | Texte. |"}


def test_only_pdf_tables_are_excluded_with_honest_coverage(document, configure, tokenizer):
    cfg = configure(include_pdf_tables=False)
    raw = document([table(), {"type": "paragraph", "text": "Retain PDF prose."},
                    {"type": "list", "text": "- Retain this instruction."}], document_type="pdf")
    original = deepcopy(raw)
    result = chunk_document(raw, cfg, tokenizer)
    assert raw == original and result.chunks
    assert not any(i.severity == "error" for i in result.issues)
    assert sum(i.code == "pdf_table_excluded" for i in result.issues) == 1
    assert not any(c.chunk_type == "table" for c in result.chunks)
    assert all(not p.json_pointer.startswith("/sections/0/blocks/0/") for c in result.chunks for p in c.source_spans)
    report = audit([raw], result.chunks, cfg, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1
    assert report["excluded_pdf_tables"] == 1 and report["excluded_source_characters"] > 0
    assert 0 < report["full_source_coverage"] < 1
    assert "PDF tables intentionally excluded: 1" in preview([raw], result.chunks, report)
    # Identical blocks on web pages stay within the normal coverage scope.
    raw["document_type"] = "web_page"
    result = chunk_document(raw, cfg, tokenizer)
    assert not any(i.code == "pdf_table_excluded" for i in result.issues)
    assert any(i.severity == "error" for i in result.issues)


def test_default_policy_still_includes_pdf_tables(document, config, tokenizer):
    raw = document([{"type": "table", "text": "| Item | Value |\n| --- | --- |\n| A | 1 |"}], document_type="pdf")
    result = chunk_document(raw, config, tokenizer)
    assert config.include_pdf_tables and result.chunks[0].chunk_type == "table"
    assert audit([raw], result.chunks, config, tokenizer)["excluded_pdf_tables"] == 0


def test_missing_retained_prose_is_still_an_error(document, configure, tokenizer):
    raw = document([table(), {"type": "paragraph", "text": "Required prose."}], document_type="pdf")
    report = audit([raw], [], configure(include_pdf_tables=False), tokenizer)
    assert not report["passed"] and report["source_coverage"] == 0
    assert [e["json_pointer"] for e in report["errors"] if e["code"] == "uncovered_source"] == ["/sections/0/blocks/1/text"]


def test_table_only_document_is_explicitly_empty_after_exclusion(document, configure, tokenizer):
    raw = document([table()], document_type="pdf")
    cfg = configure(include_pdf_tables=False)
    result = chunk_document(raw, cfg, tokenizer)
    assert not result.chunks and not any(i.severity == "error" for i in result.issues)
    assert any(i.code == "no_retained_text" for i in result.issues)
    report = audit([raw], [], cfg, tokenizer)
    assert report["source_characters"] == 0 and report["full_source_coverage"] == 0
    assert not report["passed"]  # A run with zero chunks is not useful for indexing.


def test_rules_for_excluded_tables_are_skipped_but_mixed_dependencies_block(document, configure, tokenizer):
    raw = document([table(), {"type": "paragraph", "text": "Retain PDF prose."}], document_type="pdf")
    rule = {"doc_id": raw["doc_id"], "document_version": "outdated", "section_id": "s0",
            "table_layouts": [{"block_index": 0}]}
    cfg = configure(include_pdf_tables=False, rules=[rule])
    result = chunk_document(raw, cfg, tokenizer)
    assert result.chunks and not any(i.severity == "error" for i in result.issues)
    for change in ({"group_blocks": [[0, 1]], "table_layouts": []},
                   {"target_block_indices": [1], "context_pointers": ["/sections/0/blocks/0/text"], "table_layouts": []}):
        cfg = configure(include_pdf_tables=False, rules=[{**rule, **change}])
        result = chunk_document(raw, cfg, tokenizer)
        assert not result.chunks and any(i.code == "invalid_context" for i in result.issues)


def test_exclusion_survives_saved_run_validation(tmp_path, document, config):
    root = config.root
    cfg = {**config.settings.model_dump(), "include_pdf_tables": False}
    config_file = tmp_path / "no-tables.json"
    config_file.write_text(json.dumps(cfg))
    source = tmp_path / "source.jsonl"
    raw = document([table(), {"type": "paragraph", "text": "Retain PDF prose."}], document_type="pdf")
    source.write_text(json.dumps(raw) + "\n")
    output = tmp_path / "run"
    assert main(["build", "--input", str(source), "--registry", str(root / "WebCrawler/source_registry.csv"),
                 "--config", str(config_file), "--output", str(output), "--offline", "--strict"]) == 0
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["settings"]["include_pdf_tables"] is False
    assert json.loads((output / "documents.jsonl").read_text()) == raw
    assert main(["validate", "--run", str(output), "--offline", "--strict"]) == 0
