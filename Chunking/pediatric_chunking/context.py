"""Explicit, version-bound source scope and indivisible-block annotations."""

from pydantic import BaseModel, ConfigDict, Field

from .config import digest
from .provenance import resolve, span


class TableLayout(BaseModel):
    """Reviewed, version-bound exceptions for known wide/footnote-heavy tables."""

    model_config = ConfigDict(strict=True, extra="forbid")
    block_index: int = Field(ge=0)
    column_groups: list[list[int]] = Field(default_factory=list)
    header_lines: int = Field(default=2, ge=2)
    subgroup_rows: list[int] | None = None
    footnotes: str = Field(default="all", pattern=r"^(all|referenced)$")
    always_footnote_indices: list[int] = Field(default_factory=list)
    footer_rows: list[int] = Field(default_factory=list)


class Rule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    doc_id: str
    document_version: str
    target_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    section_id: str
    target_block_indices: list[int] = Field(default_factory=list)
    context_pointers: list[str] = Field(default_factory=list)
    group_blocks: list[list[int]] = Field(default_factory=list)
    table_layouts: list[TableLayout] = Field(default_factory=list)


def rule_target_hash(document, rule):
    """Bind only reviewed inputs, including headings and all referenced context.

    Indices remain explicit: moving a table requires review rather than fuzzy
    matching. Legacy rules without this hash retain whole-document validation.
    """
    section = next((s for s in document["sections"] if s["section_id"] == rule.section_id), None)
    if section is None:
        raise ValueError("context annotation targets an unknown section")
    indices = sorted(set(rule.target_block_indices + [i for group in rule.group_blocks for i in group]
                         + [layout.block_index for layout in rule.table_layouts]))
    if not indices or any(i >= len(section["blocks"]) or i < 0 for i in indices):
        raise ValueError("scoped context annotation requires valid target blocks")
    return digest({"section_id": rule.section_id, "heading_path": section["heading_path"],
                   "blocks": {str(i): section["blocks"][i] for i in indices},
                   "context": {p: resolve(document, p) for p in rule.context_pointers}})


def validate_binding(document, version, rule):
    if rule.target_sha256 is not None:
        if rule_target_hash(document, rule) != rule.target_sha256:
            raise ValueError("context annotation is stale for its target table/blocks or referenced context")
    elif rule.document_version != version:
        raise ValueError("context annotation is stale for this document version")


def validate_document_rules(document, version, rules):
    section_ids = {s["section_id"] for s in document["sections"]}
    for raw in rules:
        rule = Rule.model_validate(raw)
        if rule.doc_id != document["doc_id"]:
            continue
        if rule.section_id not in section_ids:
            raise ValueError("context annotation targets an unknown section")
        # Binding is checked in the target section so unrelated sections can
        # still be inspected when an annotation needs review.


def section_rules(document, section, version, rules):
    contexts, groups, occupied, layouts = {}, {}, set(), {}
    for raw in rules:
        rule = Rule.model_validate(raw)
        if rule.doc_id != document["doc_id"]:
            continue
        if rule.section_id != section["section_id"]:
            continue
        validate_binding(document, version, rule)
        count = len(section["blocks"])
        for layout in rule.table_layouts:
            index = layout.block_index
            if index >= count or section["blocks"][index]["type"] != "table":
                raise ValueError("table layout must target a table block")
            if index in layouts:
                raise ValueError("duplicate table layout for one block")
            layouts[index] = layout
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
    if any(index in occupied for index in layouts):
        raise ValueError("table layouts cannot split an explicitly indivisible block group")
    return contexts, groups, occupied, layouts
