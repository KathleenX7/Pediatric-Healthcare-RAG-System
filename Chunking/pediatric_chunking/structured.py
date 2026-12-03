"""Source units and structural splitting of normalized lists and Markdown tables."""

import re

from .provenance import excerpt, span
from .render import Unit


def field_parts(document, base, block):
    parts = []
    fields = ["lead_in", "caption", "text"]
    if block["type"] == "image":
        fields = ["caption", "text", "img_text", "text_description"]
        if not any((block.get(f) or "").strip() for f in ("text", "img_text", "text_description")):
            fields.append("alt_text")
    elif block["type"] == "document_link":
        fields = ["text", "url"]
    rendered = set()
    for name in fields:
        value = block.get(name)
        if isinstance(value, str) and value.strip():
            role = "alias" if block["type"] in {"image", "document_link"} and value in rendered else "body"
            parts.append(span(document, base + "/" + name, role=role))
            rendered.add(value)
    for index, value in enumerate(block.get("footnotes", [])):
        if value.strip():
            parts.append(span(document, f"{base}/footnotes/{index}"))
    return parts


def source_unit(document, section_index, block_index):
    block = document["sections"][section_index]["blocks"][block_index]
    parts = field_parts(document, f"/sections/{section_index}/blocks/{block_index}", block)
    kind = {"paragraph": "prose", "image": "image_text"}.get(block["type"], block["type"])
    image_ids = [block["image_id"]] if block["type"] == "image" else []
    return Unit(parts, kind, image_ids)


def legacy_image_units(document, section_id):
    """Explicit compatibility path; never pretend to know original block position."""
    result = []
    for index, image in enumerate(document.get("images", [])):
        if image.get("section_id") != section_id:
            continue
        block = {**image, "type": "image", "text": image.get("text", "")}
        parts = field_parts(document, f"/images/{index}", block)
        result.append(Unit(parts, "image_text", [image["image_id"]]))
    return result


def contextual(part):
    return part.model_copy(update={"role": "context"})


def cells(line):
    """Split only unescaped pipes, accounting for even/odd backslash runs."""
    value = line.strip()
    if not value.startswith("|") or not value.endswith("|"):
        raise ValueError("table rows must use the crawler's outer-pipe Markdown format")
    value = value[1:-1]
    result, start, slashes = [], 0, 0
    for index, char in enumerate(value):
        if char == "|" and slashes % 2 == 0:
            result.append(value[start:index].strip())
            start = index + 1
        slashes = slashes + 1 if char == "\\" else 0
    result.append(value[start:].strip())
    return result


def table_fragments(document, unit, fits, layout=None, tokenizer=None):
    body = next((p for p in unit.spans if p.json_pointer.endswith("/text") and p.role == "body"), None)
    if body is None:
        raise ValueError("table has no Markdown text")
    text = excerpt(document, body)
    lines = text.splitlines(keepends=True)
    if len(lines) < 2:
        raise ValueError("table requires header and separator")
    header = cells(lines[0])
    separators = cells(lines[1])
    if len(header) != len(separators) or not all(re.fullmatch(r":?-{3,}:?", c) for c in separators):
        raise ValueError("invalid table header separator")
    parsed = [cells(line) for line in lines[2:]]
    if any(len(row) != len(header) for row in parsed):
        raise ValueError("table row width differs from header width")
    if layout is not None:
        from .table_layout import layout_fragments

        return layout_fragments(document, unit, body, lines, fits, layout)
    if fits(unit.spans):
        unit.table_rows = [0, len(parsed)]
        return [unit]
    try:
        return row_fragments(document, unit, body, lines, parsed, fits)
    except ValueError as original:
        if tokenizer is not None:
            from .adaptive_tables import automatic_fragments

            automatic = automatic_fragments(document, unit, body, lines, parsed, fits, tokenizer)
            if automatic is not None:
                return automatic
        raise ValueError(f"{original}; automatic splitting needs clear headers and row/column relationships; "
                         "review extraction or supply a reviewed layout") from original


def row_fragments(document, unit, body, lines, parsed, fits):
    """Conventional whole-row splitting, attempted before adaptive fallbacks."""
    if not parsed:
        raise ValueError("table header/context exceeds the complete token limit")
    starts, offset = [], 0
    for line in lines:
        starts.append(offset)
        offset += len(line)
    header_part = body.model_copy(update={"char_end": body.char_start + starts[2], "role": "context"})
    before = [contextual(p) for p in unit.spans[:unit.spans.index(body)]]
    after = [contextual(p) for p in unit.spans[unit.spans.index(body) + 1:]]
    if not fits(before + [header_part] + after):
        raise ValueError("table header/context exceeds the complete token limit (possible PDF continuation header)")
    groups, current, first_row, subgroups = [], [], 0, []

    def assembled(rows):
        return before + [header_part] + subgroups + rows + after

    def flush(end_row):
        nonlocal current
        if current:
            groups.append(Unit(assembled(current), "table", table_rows=[first_row, end_row]))
            current = []

    for index, row in enumerate(parsed):
        start = starts[index + 2]
        part = body.model_copy(update={"char_start": body.char_start + start,
                                       "char_end": body.char_start + start + len(lines[index + 2])})
        is_subgroup = len(row) > 1 and bool(row[0]) and all(not c for c in row[1:])
        if is_subgroup:
            had_rows = bool(current)
            flush(index)
            if had_rows:
                subgroups = []
            subgroups.append(contextual(part))
            # A trailing subgroup is still source content, never silently dropped.
            if index == len(parsed) - 1:
                if not fits(assembled([])):
                    raise ValueError("table subgroup/context exceeds token limit")
                groups.append(Unit(assembled([]), "table", table_rows=[index, index + 1]))
            continue
        if current and not fits(assembled(current + [part])):
            flush(index)
        if not current:
            first_row = index
        if not fits(assembled(current + [part])):
            raise ValueError("table header, complete row, caption and footnotes cannot fit together")
        current.append(part)
    flush(len(parsed))
    return groups


def list_fragments(document, unit, fits):
    try:
        return whole_list_fragments(document, unit, fits)
    except ValueError:
        from .nested_lists import nested_fragments

        return nested_fragments(document, unit, fits)


def whole_list_fragments(document, unit, fits):
    if fits(unit.spans):
        return [unit]
    body = next((p for p in unit.spans if p.json_pointer.endswith("/text") and p.role == "body"), None)
    if body is None:
        raise ValueError("list has no text")
    text = excerpt(document, body)
    markers = list(re.finditer(r"(?m)^(?:[-+*]|\d+[.)])\s+", text))
    if not markers or text[:markers[0].start()].strip():
        raise ValueError("oversized list requires recognizable top-level item boundaries")
    starts = [0, *[m.start() for m in markers[1:]], len(text)]
    context = [contextual(p) for p in unit.spans if p is not body]
    result, current = [], []
    for start, end in zip(starts, starts[1:]):
        part = body.model_copy(update={"char_start": body.char_start + start,
                                       "char_end": body.char_start + end})
        if current and not fits(context + current + [part]):
            result.append(Unit(context + current, "list"))
            current = []
        if not fits(context + current + [part]):
            raise ValueError("a complete list item/subtree and its conditions cannot fit")
        current.append(part)
    if current:
        result.append(Unit(context + current, "list"))
    return result
