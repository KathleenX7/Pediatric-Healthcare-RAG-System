import json
from pathlib import Path

import pytest

from pediatric_chunking.cli import main
from pediatric_chunking.config import canonical
from pediatric_chunking.tokenizer import file_hash

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "WebCrawler/source_registry.csv"
CONFIG = ROOT / "Chunking/configs/structure_400.json"


def build(path, output, registry=REGISTRY):
    return main(["build", "--input", str(path), "--registry", str(registry), "--config", str(CONFIG),
                 "--output", str(output), "--offline", "--strict"])


def test_cli_build_validate_inspect_and_determinism(tmp_path, document):
    path = tmp_path / "source.jsonl"
    raw = document([{"type": "paragraph", "text": "Source evidence. Keep qualifications."}])
    path.write_text(json.dumps(raw) + "\n")
    first, second = tmp_path / "first", tmp_path / "second"
    assert build(path, first) == 0
    assert build(path, second) == 0
    assert (first / "chunks.jsonl").read_bytes() == (second / "chunks.jsonl").read_bytes()
    assert json.loads((first / "documents.jsonl").read_text())["extension_metadata"] == {"keep": True}
    assert main(["validate", "--run", str(first), "--offline", "--strict"]) == 0
    assert main(["inspect", "--run", str(first), "--preview"]) == 0
    assert main(["validate", "--run", str(first)]) == 0
    assert (first / "preview.html").exists()
    assert build(path, first) == 2  # no accidental overwrite


def test_malformed_input_leaves_diagnostics_but_cannot_publish_ready(tmp_path, document):
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(document([{"type": "paragraph", "text": "Evidence."}])) + "\nBAD\n")
    output = tmp_path / "run"
    assert build(path, output) == 1
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["status"] == "needs_review"
    issues = [json.loads(line) for line in (output / "issues.jsonl").read_text().splitlines()]
    assert any(i["code"] == "malformed_jsonl" and i["line"] == 2 for i in issues)
    assert not any(json.loads(line)["index_eligible"] for line in (output / "chunks.jsonl").read_text().splitlines())
    assert main(["validate", "--run", str(output), "--strict"]) == 1


def test_invalid_document_identifier_is_a_data_error_not_a_setup_error(tmp_path, document):
    raw = document([{"type": "paragraph", "text": "Evidence."}], doc_id=123)
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(raw) + "\n")
    assert build(path, tmp_path / "run") == 1


@pytest.mark.parametrize("source_fields", [
    pytest.param({}, id="missing"),
    pytest.param({"source_id": None}, id="null"),
    pytest.param({"source_id": 123}, id="number"),
    pytest.param({"source_id": True}, id="boolean"),
    pytest.param({"source_id": []}, id="list"),
    pytest.param({"source_id": {}}, id="object"),
    pytest.param({"source_id": ""}, id="empty"),
    pytest.param({"source_id": " \t\n"}, id="whitespace"),
])
def test_malformed_source_id_blocks_ready_run_even_with_valid_document(tmp_path, document, source_fields):
    valid = document([{"type": "paragraph", "text": "Valid source evidence."}])
    malformed = {**valid, "doc_id": "hc:malformed-source"}
    malformed.pop("source_id")
    malformed.update(source_fields)
    path = tmp_path / "source.jsonl"
    path.write_text("\n" + json.dumps(valid) + "\n" + json.dumps(malformed) + "\n")
    output = tmp_path / "run"

    assert build(path, output) == 1
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["status"] == "needs_review"
    assert manifest["record_counts"]["rejected_records"] == 1
    assert manifest["record_counts"].get("out_of_scope_records", 0) == 0
    issues = [json.loads(line) for line in (output / "issues.jsonl").read_text().splitlines()]
    errors = [issue for issue in issues if issue["severity"] == "error"]
    assert len(errors) == 1
    assert errors[0]["code"] == "invalid_document" and "source_id" in errors[0]["message"]
    assert errors[0]["file"] == str(path) and errors[0]["line"] == 3
    assert errors[0]["doc_id"] == malformed["doc_id"]
    assert errors[0]["json_pointer"] == "/source_id"
    assert not any(i["code"] == "source_out_of_scope" for i in issues)
    chunks = [json.loads(line) for line in (output / "chunks.jsonl").read_text().splitlines()]
    assert chunks and all(c["doc_id"] == valid["doc_id"] and not c["index_eligible"] for c in chunks)


@pytest.mark.parametrize("record,counter,expected_issue", [
    ({"record_type": "document", "doc_id": "other-source", "source_id": "OTHER_SOURCE"},
     "out_of_scope_records", "source_out_of_scope"),
    ({"record_type": "metadata"}, "non_document_records", None),
])
def test_intentional_scope_exclusions_still_allow_ready_run(tmp_path, document, record, counter, expected_issue):
    valid = document([{"type": "paragraph", "text": "Valid source evidence."}])
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(valid) + "\n" + json.dumps(record) + "\n")
    output = tmp_path / "run"
    assert build(path, output) == 0
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["status"] == "ready" and manifest["record_counts"][counter] == 1
    assert manifest["record_counts"].get("rejected_records", 0) == 0
    issues = [json.loads(line) for line in (output / "issues.jsonl").read_text().splitlines()]
    assert not any(i["severity"] == "error" for i in issues)
    if expected_issue:
        assert any(i["code"] == expected_issue and i["severity"] == "info" for i in issues)


def test_duplicate_records_and_conflicting_versions_are_different(tmp_path, document):
    raw = document([{"type": "paragraph", "text": "Evidence."}])
    path = tmp_path / "source.jsonl"
    path.write_text((json.dumps(raw) + "\n") * 2)
    output = tmp_path / "duplicates"
    assert build(path, output) == 0
    assert json.loads((output / "manifest.json").read_text())["record_counts"]["duplicate_records"] == 1
    raw["updated_at"] = "2026-11-06"
    with path.open("a") as stream:
        stream.write(json.dumps(raw) + "\n")
    assert build(path, tmp_path / "conflicts") == 1


def test_revoked_registry_permissions_fail_and_record_empty_replacement_set(tmp_path, document):
    raw = document([{"type": "paragraph", "text": "Evidence."}])
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(raw) + "\n")
    registry = tmp_path / "registry.csv"
    registry.write_text("source_id,permission_status\nHC_PEDIATRIC,prohibited\n")
    output = tmp_path / "run"
    assert build(path, output, registry) == 1
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["document_sets"][raw["doc_id"]]["eligible_chunk_ids"] == []
    assert manifest["input_scope"] == "incremental"


def test_validate_detects_artifact_tampering(tmp_path, document):
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(document([{"type": "paragraph", "text": "Evidence."}])) + "\n")
    output = tmp_path / "run"
    assert build(path, output) == 0
    with (output / "chunks.jsonl").open("a") as stream:
        stream.write("{}\n")
    assert main(["validate", "--run", str(output), "--strict"]) == 1


def test_rehashed_tampering_still_fails_source_validation(tmp_path, document):
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(document([{"type": "paragraph", "text": "Evidence."}])) + "\n")
    output = tmp_path / "run"
    assert build(path, output) == 0
    chunks = output / "chunks.jsonl"
    raw = json.loads(chunks.read_text())
    raw["embedding_text"] += " Invented evidence."
    chunks.write_text(canonical(raw) + "\n")
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["artifacts"]["chunks.jsonl"] = file_hash(chunks)
    manifest_path.write_text(json.dumps(manifest))
    assert main(["validate", "--run", str(output), "--strict"]) == 1


def test_validate_missing_prepared_environment_is_exit_two(tmp_path, document):
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(document([{"type": "paragraph", "text": "Evidence."}])) + "\n")
    output = tmp_path / "run"
    assert build(path, output) == 0
    assert main(["validate", "--run", str(output), "--project-root", str(tmp_path / "empty-root")]) == 2


def test_older_policy_runs_get_a_clear_rebuild_message(tmp_path, document, capsys):
    path = tmp_path / "source.jsonl"
    path.write_text(json.dumps(document([{"type": "paragraph", "text": "Evidence."}])) + "\n")
    output = tmp_path / "run"
    assert build(path, output) == 0
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["chunker_version"] = "0.1.0"
    manifest_path.write_text(json.dumps(manifest))
    assert main(["validate", "--run", str(output), "--strict"]) == 1
    assert "Rebuild into a fresh output directory" in capsys.readouterr().err
