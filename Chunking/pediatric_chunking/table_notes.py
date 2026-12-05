"""Split a clearly marked, oversized terminal note row into linked passages.

All passages from this table form one evidence group. No clinical inference is
used to select which qualification matters: consumers must expand the group.
"""

import re

from .prose import sentences, token_fragments
from .provenance import excerpt
from .render import Unit

DEFINITION = re.compile(r"(?<!\w)([*†‡§])\s*(?=[^\W\d_])", re.UNICODE)


def note_tail_fragments(document, unit, body, lines, parsed, fits, tokenizer):
    if not parsed or not parsed[-1][0] or any(parsed[-1][1:]):
        return None
    value = parsed[-1][0]
    definitions = list(DEFINITION.finditer(value))
    markers = [m[1] for m in definitions]
    if len(markers) < 2 or len(set(markers)) != len(markers):
        return None
    preceding = "".join(lines[:-1])
    if not all(marker in preceding for marker in markers):
        return None

    # Keep original document/pointers, trimming only this unit's body range.
    # A failed attempt is atomic: no partial table escapes this function.
    from .structured import row_fragments

    start = body.char_start + sum(len(line) for line in lines[:-1])
    trimmed = body.model_copy(update={"char_end": start})
    row_unit = Unit([trimmed if p is body else p for p in unit.spans], "table")
    rows = row_fragments(document, row_unit, trimmed, lines[:-1], parsed[:-1], fits)
    header_end = body.char_start + len(lines[0]) + len(lines[1])
    header = body.model_copy(update={"char_end": header_end, "role": "context"})
    outside = [p.model_copy(update={"role": "context"}) for p in unit.spans if p is not body]
    context = outside + [header]
    if not fits(context):
        raise ValueError("table note title/header context exceeds token limit")
    note = body.model_copy(update={"char_start": start})
    text = excerpt(document, note)
    boundaries = sorted({0, len(text)} | {m.start() for m in DEFINITION.finditer(text)})
    result, pending, flags = [], [], []

    def flush():
        nonlocal pending, flags
        if pending:
            result.append(Unit(context + pending, "table_note", flags=flags,
                               table_rows=[len(parsed) - 1, len(parsed)], table_columns=[0],
                               notes=["linked_table_notes"], table_group_key=body.json_pointer))
            pending, flags = [], []

    base_context = context
    for a, b in zip(boundaries, boundaries[1:]):
        if context != base_context:
            flush()
            context = base_context
        part = note.model_copy(update={"char_start": start + a, "char_end": start + b})
        # Prefer complete definitions. Only a definition that cannot fit on its
        # own is divided further at sentence/source-substring boundaries.
        if fits(context + [part]):
            pieces = [part]
        else:
            flush()
            label = DEFINITION.match(excerpt(document, part))
            if label:
                marker = part.model_copy(update={"char_end": part.char_start + label.end(), "role": "context"})
                context = base_context + [marker]
                part = part.model_copy(update={"char_start": marker.char_end})
            pieces = sentences(document, part)
        for piece in pieces:
            fallback = not fits(context + [piece])
            divisions = token_fragments(document, piece, context, fits, tokenizer) if fallback else [piece]
            for division in divisions:
                if pending and not fits(context + pending + [division]):
                    flush()
                pending.append(division)
                if fallback:
                    flags = ["token_fallback_review"]
    flush()
    for row in rows:
        row.notes = [*row.notes, "linked_table_notes"]
        row.table_group_key = body.json_pointer
    return rows + result
