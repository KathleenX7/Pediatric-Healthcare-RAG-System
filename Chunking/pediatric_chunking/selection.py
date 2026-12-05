"""Explicit content exclusions shared by chunking and coverage checks."""

from .context import Rule


def skip_pdf_table(document, block, config):
    return (not config.include_pdf_tables and document["document_type"] == "pdf"
            and block["type"] == "table")


def included_rules(document, rules, config):
    if config.include_pdf_tables or document["document_type"] != "pdf":
        return rules
    sections = {s["section_id"]: s for s in document["sections"]}
    result = []
    for raw in rules:
        rule = Rule.model_validate(raw)
        if rule.doc_id != document["doc_id"]:
            result.append(raw)
            continue
        section = sections.get(rule.section_id)
        if section is None:
            result.append(raw)  # Normal validation will report the missing section.
            continue
        targets = set(rule.target_block_indices + [i for group in rule.group_blocks for i in group]
                      + [layout.block_index for layout in rule.table_layouts])
        skipped = {i for i, b in enumerate(section["blocks"]) if skip_pdf_table(document, b, config)}
        if targets and targets <= skipped:
            continue
        if targets & skipped:
            raise ValueError("PDF-table exclusion conflicts with a rule grouping tables and retained content")
        for pointer in rule.context_pointers:
            parts = pointer.split("/")
            if len(parts) >= 5 and parts[1] == "sections" and parts[3] == "blocks":
                si, bi = int(parts[2]), int(parts[4])
                if si >= 0 and bi >= 0 and skip_pdf_table(document, document["sections"][si]["blocks"][bi], config):
                    raise ValueError("retained content requires context from an excluded PDF table")
        result.append(raw)
    return result
