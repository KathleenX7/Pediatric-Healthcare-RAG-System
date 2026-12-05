"""Resolve source fields and derive content identities independently of run time."""

import csv
import re

from .config import digest
from .models import SourceSpan


def resolve(document, pointer):
    value = document
    for key in pointer.split("/")[1:]:
        key = key.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not key.isdecimal():
                raise ValueError("JSON pointer array indices must be nonnegative integers")
            value = value[int(key)]
        else:
            value = value[key]
    return value


def span(document, pointer, start=0, end=None, role="body"):
    value = resolve(document, pointer)
    if not isinstance(value, str):
        raise ValueError(f"source pointer is not text: {pointer}")
    return SourceSpan(json_pointer=pointer, char_start=start,
                      char_end=len(value) if end is None else end, role=role)


def excerpt(document, part):
    value = resolve(document, part.json_pointer)
    if not isinstance(value, str) or part.char_end > len(value):
        raise ValueError(f"invalid source span: {part}")
    return value[part.char_start:part.char_end]


def document_version(document):
    # Rehash actual payload as well: an upstream stale hash must not hide edits.
    fields = ["doc_id", "source_id", "content_sha256", "title", "canonical_url", "language",
              "document_type", "published_at", "published_at_on_page", "updated_at",
              "reaffirmed_at", "sections", "images", "references"]
    return digest({key: document.get(key) for key in fields})


def chunk_identity(chunk, tokenizer_fingerprint):
    return digest({"doc_id": chunk.doc_id, "version": chunk.document_version,
                   "chunker": chunk.chunker_version, "config": chunk.chunk_config_hash,
                   "tokenizer": tokenizer_fingerprint,
                   "spans": [p.model_dump() for p in chunk.source_spans], "text": chunk.text})


def status(document):
    explicit = document.get("document_status")
    if explicit in {"archived", "retired", "superseded", "current", "unverified"}:
        return explicit
    return "archived" if re.match(r"^ARCHIVED\b", document["title"], re.I) else "unverified"


def read_registry(path):
    with open(path, encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if any(not r.get("source_id") or not r.get("permission_status") for r in rows):
        raise ValueError("registry needs source_id and permission_status")
    result = {r["source_id"]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError("duplicate source_id in registry")
    return result
