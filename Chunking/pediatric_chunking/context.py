"""Explicit, version-bound source scope and indivisible-block annotations."""

from pydantic import BaseModel, ConfigDict, Field

from .provenance import span


class Rule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    doc_id: str
    document_version: str
    section_id: str
    target_block_indices: list[int] = Field(default_factory=list)
    context_pointers: list[str] = Field(default_factory=list)
    group_blocks: list[list[int]] = Field(default_factory=list)


def validate_document_rules(document, version, rules):
    section_ids = {s["section_id"] for s in document["sections"]}
    for raw in rules:
        rule = Rule.model_validate(raw)
        if rule.doc_id != document["doc_id"]:
            continue
        if rule.document_version != version:
            raise ValueError("context annotation is stale for this document version")
        if rule.section_id not in section_ids:
            raise ValueError("context annotation targets an unknown section")


def section_rules(document, section, version, rules):
    contexts, groups, occupied = {}, {}, set()
    for raw in rules:
        rule = Rule.model_validate(raw)
        if rule.doc_id != document["doc_id"]:
            continue
        if rule.document_version != version:
            raise ValueError("context annotation is stale for this document version")
        if rule.section_id != section["section_id"]:
            continue
        count = len(section["blocks"])
        for index in rule.target_block_indices:
            if not 0 <= index < count:
                raise ValueError("context target block index is outside section")
            parts = [span(document, pointer, role="context") for pointer in rule.context_pointers]
            if any(not p.json_pointer.startswith("/sections/") for p in parts):
                raise ValueError("context must reference source section fields")
            contexts.setdefault(index, []).extend(parts)
        for indices in rule.group_blocks:
            if (not indices or indices != list(range(indices[0], indices[-1] + 1))
                    or indices[0] < 0 or indices[-1] >= count or occupied.intersection(indices)):
                raise ValueError("block groups must be nonoverlapping consecutive section indices")
            groups[indices[0]] = indices
            occupied.update(indices)
    return contexts, groups, occupied
