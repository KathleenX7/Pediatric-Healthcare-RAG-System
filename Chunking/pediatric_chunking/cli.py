"""Reproducible build, independent validation, and review commands."""

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version as package_version
from pathlib import Path

from pydantic import ValidationError

from . import __version__
from .audit import audit, preview
from .chunker import chunk_document
from .config import Config, ModelLock, RuntimeConfig, canonical, digest, load_config
from .io import atomic_run, read_jsonl, write_json, write_jsonl
from .models import Chunk, Document, Issue
from .provenance import document_version, read_registry
from .tokenizer import Tokenizer, TokenizerError, file_hash, prepare

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ["chunks.jsonl", "documents.jsonl", "issues.jsonl", "audit.json", "preview.html"]


def summary(report):
    coverage_label = "Included-text coverage" if report.get("excluded_pdf_tables") else "Source coverage"
    return (f"Documents: {report['documents']} | Chunks: {report['chunks']} | "
            f"Index eligible: {report['index_eligible_chunks']} | "
            f"{coverage_label}: {report['source_coverage']:.2%} | "
            + (f"Excluded PDF tables: {report['excluded_pdf_tables']} | Full-source coverage: {report['full_source_coverage']:.2%} | "
               if report.get("excluded_pdf_tables") else "") +
            f"Maximum tokens: {report['tokens']['max']} | Audit errors: {len(report['errors'])}")


def build(args):
    start = time.monotonic()
    config = load_config(args.config, args.project_root)
    tokenizer = Tokenizer(config)  # build is always local-only; prepare is explicit
    registry = read_registry(args.registry)
    output = Path(args.output)
    if output.exists():
        raise ValueError("output already exists; choose a fresh run name")
    documents, excluded, conflicts, issues = {}, {}, set(), []
    counters = Counter()
    inputs = []
    for input_path in args.input:
        inputs.append({"path": str(Path(input_path).resolve()), "sha256": file_hash(input_path)})
        for line, raw, error in read_jsonl(input_path):
            counters["input_records"] += 1
            if error:
                issues.append(Issue(severity="error", code="malformed_jsonl", message=error, file=str(input_path), line=line))
                counters["rejected_records"] += 1
                continue
            if raw.get("record_type") != "document":
                counters["non_document_records"] += 1
                continue
            record_id = raw.get("doc_id") if isinstance(raw.get("doc_id"), str) else None
            source_id = raw.get("source_id")
            # Malformed routing metadata is an input error, not an intentional
            # source exclusion. Full document validation follows scope filtering.
            if not isinstance(source_id, str) or not source_id.strip():
                counters["rejected_records"] += 1
                issues.append(Issue(severity="error", code="invalid_document",
                                    message="source_id must be a non-blank string",
                                    file=str(input_path), line=line, doc_id=record_id,
                                    json_pointer="/source_id"))
                continue
            if source_id not in config.source_allowlist:
                counters["out_of_scope_records"] += 1
                issues.append(Issue(severity="info", code="source_out_of_scope", message="source is not enabled for this run", file=str(input_path), line=line, doc_id=record_id))
                continue
            try:
                Document.model_validate(raw)
            except ValidationError as error:
                counters["rejected_records"] += 1
                issues.append(Issue(severity="error", code="invalid_document", message=str(error), file=str(input_path), line=line, doc_id=record_id))
                continue
            doc_id = raw["doc_id"]
            entry = registry.get(raw["source_id"])
            if (not entry or entry["permission_status"] != "approved_full_text"
                    or raw["permission_status"] != "approved_full_text"):
                counters["rejected_records"] += 1
                excluded[doc_id] = {"document_version": document_version(raw), "reason": "permission_not_approved", "chunk_ids": [], "eligible_chunk_ids": []}
                issues.append(Issue(severity="error", code="permission_not_approved", message="both source snapshot and current registry must approve full text", doc_id=doc_id, file=str(input_path), line=line))
                continue
            if doc_id in documents:
                previous = documents[doc_id]
                comparable = lambda value: {k: v for k, v in value.items() if k != "retrieved_at"}
                if comparable(raw) != comparable(previous):
                    conflicts.add(doc_id)
                    issues.append(Issue(severity="error", code="conflicting_document_versions", message="same doc_id has conflicting records; provide one explicit version", doc_id=doc_id, file=str(input_path), line=line))
                else:
                    counters["duplicate_records"] += 1
                    documents[doc_id] = max([previous, raw], key=canonical)
            else:
                documents[doc_id] = raw
    for doc_id in conflicts:
        raw = documents.pop(doc_id)
        excluded[doc_id] = {"document_version": document_version(raw), "reason": "conflicting_versions", "chunk_ids": [], "eligible_chunk_ids": []}
    ordered = [documents[key] for key in sorted(documents)]
    chunks = []
    for document in ordered:
        result = chunk_document(document, config, tokenizer)
        issues.extend(result.issues)
        entry = registry[document["source_id"]]
        for chunk in result.chunks:
            chunk.registry_permission_status = entry["permission_status"]
            chunk.permission_evidence = entry.get("permission_evidence") or None
        chunks.extend(result.chunks)
    report = audit(ordered, chunks, config, tokenizer)
    for error in report["errors"]:
        issues.append(Issue(severity="error", code=error["code"], message=canonical(error), doc_id=error.get("doc_id")))
    ready = report["passed"] and not any(i.severity == "error" for i in issues)
    if not ready:
        for chunk in chunks:
            chunk.index_eligible = False
        report["index_eligible_chunks"] = 0
    report.update({"record_counts": dict(counters), "issue_counts": dict(Counter(i.severity for i in issues)),
                   "elapsed_seconds": round(time.monotonic() - start, 6), "ready": ready})
    document_sets = dict(excluded)
    for document in ordered:
        selected = [c for c in chunks if c.doc_id == document["doc_id"]]
        document_sets[document["doc_id"]] = {
            "document_version": document_version(document), "source_id": document["source_id"],
            "chunk_ids": [c.chunk_id for c in selected],
            "eligible_chunk_ids": [c.chunk_id for c in selected if c.index_eligible]}
    manifest = {"manifest_version": "1.0", "status": "ready" if ready else "needs_review",
                "chunker_version": __version__, "input_scope": args.input_scope,
                "created_at": datetime.now(timezone.utc).isoformat(), "inputs": inputs,
                "corpus_fingerprint": digest({k: v["document_version"] for k, v in document_sets.items()}),
                "settings": config.settings.model_dump(), "effective_config": config.effective,
                "config_hash": config.config_hash, "model": config.model.model_dump(),
                "context_rules": config.rules, "tokenizer_fingerprint": tokenizer.fingerprint,
                "tokenizer_receipt": tokenizer.receipt, "encoder_limit": tokenizer.limit,
                "registry": registry, "registry_sha256": file_hash(args.registry),
                "document_sets": document_sets, "record_counts": dict(counters),
                "dependencies": {name: package_version(name) for name in ["pydantic", "transformers", "tokenizers", "pysbd"]}}

    def artifacts(directory):
        write_jsonl(directory / "chunks.jsonl", chunks)
        write_jsonl(directory / "documents.jsonl", ordered)
        write_jsonl(directory / "issues.jsonl", issues)
        write_json(directory / "audit.json", report)
        (directory / "preview.html").write_text(preview(ordered, chunks, report), encoding="utf-8")
        manifest["artifacts"] = {name: file_hash(directory / name) for name in ARTIFACTS}
        write_json(directory / "manifest.json", manifest)

    atomic_run(output, artifacts)
    print(summary(report))
    print(f"Manifest: {output / 'manifest.json'} ({manifest['status']})")
    print(f"Preview: {output / 'preview.html'}")
    blocking = [i for i in issues if i.severity == "error"]
    for issue in blocking[:10]:
        location = " | ".join(value for value in (issue.doc_id, issue.section_id, issue.json_pointer) if value)
        print(f"ERROR {issue.code}{' [' + location + ']' if location else ''}: {issue.message}", file=sys.stderr)
    if len(blocking) > 10:
        print(f"{len(blocking) - 10} additional errors are recorded in {output / 'issues.jsonl'}", file=sys.stderr)
    return 1 if args.strict and not ready else 0


def read_records(path):
    values = []
    for _, value, error in read_jsonl(path):
        if error:
            raise ValueError(error)
        values.append(value)
    return values


def load_run(path, root):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("chunker_version") != __version__:
        raise ValueError(f"run uses chunker {manifest.get('chunker_version')}; current version is {__version__}. Rebuild into a fresh output directory to validate with current policies.")
    if set(manifest["artifacts"]) != set(ARTIFACTS):
        raise ValueError("manifest artifact inventory is incomplete")
    for name in ARTIFACTS:
        if file_hash(path / name) != manifest["artifacts"][name]:
            raise ValueError(f"run artifact integrity failure: {name}")
    config = RuntimeConfig(Config.model_validate(manifest["settings"]),
                           ModelLock.model_validate(manifest["model"]), manifest["context_rules"], root)
    if config.effective != manifest["effective_config"] or config.config_hash != manifest["config_hash"]:
        raise ValueError("saved effective config does not match its fingerprint")
    tokenizer = Tokenizer(config)
    if tokenizer.fingerprint != manifest["tokenizer_fingerprint"] or tokenizer.receipt != manifest["tokenizer_receipt"]:
        raise ValueError("tokenizer differs from the one used to build this run")
    documents = read_records(path / "documents.jsonl")
    for document in documents:
        Document.model_validate(document)
    if len({d["doc_id"] for d in documents}) != len(documents):
        raise ValueError("run snapshots contain duplicate document IDs")
    chunks = [Chunk.model_validate(raw) for raw in read_records(path / "chunks.jsonl")]
    issues = [Issue.model_validate(raw) for raw in read_records(path / "issues.jsonl")]
    report = audit(documents, chunks, config, tokenizer)
    sets = manifest["document_sets"]
    if digest({key: value["document_version"] for key, value in sets.items()}) != manifest["corpus_fingerprint"]:
        raise ValueError("corpus fingerprint does not match the document sets")
    for document in documents:
        selected = [c for c in chunks if c.doc_id == document["doc_id"]]
        expected = sets[document["doc_id"]]
        if (expected["document_version"] != document_version(document)
                or expected["chunk_ids"] != [c.chunk_id for c in selected]
                or expected["eligible_chunk_ids"] != [c.chunk_id for c in selected if c.index_eligible]):
            report["errors"].append({"code": "manifest_document_set", "doc_id": document["doc_id"]})
        entry = manifest["registry"].get(document["source_id"], {})
        for chunk in selected:
            if (chunk.registry_permission_status != entry.get("permission_status")
                    or entry.get("permission_status") != "approved_full_text"
                    or chunk.permission_evidence != (entry.get("permission_evidence") or None)
                    or chunk.permission_status != "approved_full_text"
                    or chunk.source_id not in config.source_allowlist):
                report["errors"].append({"code": "eligibility_metadata", "chunk_id": chunk.chunk_id})
    if any(i.severity == "error" for i in issues):
        report["errors"].append({"code": "unresolved_build_issues"})
    report["passed"] = report["passed"] and not report["errors"] and manifest["status"] == "ready"
    return manifest, documents, chunks, report


def parser():
    result = argparse.ArgumentParser(description="Health Canada structure-aware JSONL chunking")
    sub = result.add_subparsers(dest="command", required=True)
    prepare_command = sub.add_parser("prepare", help="download pinned tokenizer/config only; no encoder weights")
    prepare_command.add_argument("--config", default="Chunking/configs/structure_400.json")
    prepare_command.add_argument("--project-root", default=str(PROJECT_ROOT))
    build_command = sub.add_parser("build", help="build auditable JSONL chunks from local crawler output")
    build_command.add_argument("--input", action="append", required=True)
    build_command.add_argument("--registry", required=True)
    build_command.add_argument("--config", default="Chunking/configs/structure_400.json")
    build_command.add_argument("--output", required=True)
    build_command.add_argument("--project-root", default=str(PROJECT_ROOT))
    build_command.add_argument("--input-scope", choices=["incremental", "full_snapshot"], default="incremental")
    build_command.add_argument("--offline", action="store_true", help="build is always offline; retained for explicitness")
    build_command.add_argument("--strict", action="store_true", help="exit 1 if the run needs review")
    for name in ("validate", "inspect"):
        command = sub.add_parser(name)
        command.add_argument("--run", required=True)
        command.add_argument("--project-root", default=str(PROJECT_ROOT))
        command.add_argument("--offline", action="store_true")
        command.add_argument("--strict", action="store_true")
        if name == "inspect":
            command.add_argument("--preview", action="store_true", help="regenerate the escaped static HTML preview")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "prepare":
            config = load_config(args.config, args.project_root)
            tokenizer = prepare(config)
            print(f"Prepared {config.model.model_id}@{config.model.revision}; encoder limit: {tokenizer.limit}")
            return 0
        if args.command == "build":
            return build(args)
        manifest, documents, chunks, report = load_run(args.run, args.project_root)
        print(summary(report))
        print(f"Saved status: {manifest['status']} | Validation: {'PASS' if report['passed'] else 'FAIL'}")
        if args.command == "inspect" and args.preview:
            path = Path(args.run) / "preview.html"
            path.write_text(preview(documents, chunks, report), encoding="utf-8")
            print(f"Preview: {path.resolve()}")
        for error in report["errors"][:10]:
            print(canonical(error), file=sys.stderr)
        return 0 if report["passed"] else 1
    except TokenizerError as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        # Corrupt run data is a failed validation; wrong paths are setup errors.
        return 1 if args.command in {"validate", "inspect"} and not isinstance(error, OSError) else 2


if __name__ == "__main__":
    raise SystemExit(main())
