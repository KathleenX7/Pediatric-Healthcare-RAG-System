"""Recognize explicit prose boxes, numbered checklists, and case records.

These are structural patterns, not document/site-specific exceptions. Missing
headers or clinical relationships are never reconstructed from guesses.
"""

import re

from .render import Unit
from .table_layout import pipe_positions


def glossary(row):
    return (bool(row[0]) and not any(row[1:]) and row[0].count(";") >= 2
            and bool(re.match(r"[A-Z][A-Za-z/]*\s+[A-Z][a-z]", row[0])))


def footer_rows(rows):
    result = []
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        if glossary(row) or (not any(row[1:]) and re.match(r"^(?:[*†‡§]|Footnote\s+\d+:)", row[0])):
            result.insert(0, i)
        else:
            break
    return result


def panel_fragments(document, unit, body, lines, parsed, fits, tokenizer):
    from .adaptive_tables import text_cell_fragments
    from .structured import cells

    header = cells(lines[0])
    if (len(header) == 1 and re.match(r"^(?:Box|Table)\s+\d+\b", header[0], re.I)
            and len(header[0]) <= 180):
        return text_cell_fragments(document, unit, body, lines, parsed, fits, tokenizer,
                                   keyed=False, footer_rows=footer_rows(parsed))

    rows = [header, *parsed]
    footers = footer_rows(rows)
    end = min(footers) if footers else len(rows)
    core = rows[:end]
    numbers = [re.match(r"^(\d+)\.\s+", row[0]) for row in core]
    if (len(core) >= 2 and all(not any(row[1:]) for row in rows)
            and all(numbers) and [int(m[1]) for m in numbers] == list(range(1, len(core) + 1))):
        return checklist_fragments(unit, body, lines, end, fits)

    case_pattern = re.compile(r"^(.+\b(?:case|example|scenario))\s+(\d+)$", re.I)
    anchors = [(i, case_pattern.fullmatch(row[0])) for i, row in enumerate(core)]
    anchors = [(i, m) for i, m in anchors if m]
    if (len(anchors) >= 2 and anchors[0][0] == 0
            and len({m[1].casefold() for _, m in anchors}) == 1
            and [int(m[2]) for _, m in anchors] == list(range(1, len(anchors) + 1))
            and all(len(row) >= 2 and len(set(row[1:])) == 1 and len(row[1]) > 100
                    for i, row in enumerate(core) if i in {n for n, _ in anchors})):
        return case_fragments(unit, body, lines, rows, [i for i, _ in anchors], end, fits)
    return None


def line_spans(unit, body, lines):
    starts, offset = [], body.char_start
    for line in lines:
        starts.append(offset)
        offset += len(line)

    def line(index, role):
        return body.model_copy(update={"char_start": starts[index], "char_end": starts[index] + len(lines[index]), "role": role})

    outside = [p.model_copy(update={"role": "context"}) for p in unit.spans if p is not body]
    return starts, line, outside


def checklist_fragments(unit, body, lines, core_count, fits):
    _, line, outside = line_spans(unit, body, lines)
    # Logical row 0 occupies the Markdown header line. Sequential numbering
    # establishes that it is checklist item 1, not a shared column heading.
    physical = [0, *range(2, len(lines))]
    context = outside + [line(1, "context")] + [line(i, "context") for i in physical[core_count:]]
    result = []
    for i in physical[:core_count]:
        parts = context + [line(i, "body")]
        if not fits(parts):
            raise ValueError("a complete checklist item plus title and definitions cannot fit; review required")
        result.append(Unit(parts, "table", table_columns=[0], notes=["automatic_table_checklist"]))
    return result


def case_fragments(unit, body, lines, rows, anchors, end, fits):
    starts, line, outside = line_spans(unit, body, lines)
    physical = [0, *range(2, len(lines))]

    def projected(row_index, role):
        index = physical[row_index]
        pipes = pipe_positions(lines[index])
        pieces, seen = [], set()

        def add(a, b, selected_role, separator=None):
            if a < b:
                pieces.append(body.model_copy(update={"char_start": starts[index] + a,
                    "char_end": starts[index] + b, "role": selected_role, "separator": separator}))

        add(0, pipes[0] + 1, "alias")
        for column, value in enumerate(rows[row_index]):
            a, b = pipes[column] + 1, pipes[column + 1]
            raw = lines[index][a:b]
            left, right = a + len(raw) - len(raw.lstrip()), b - (len(raw) - len(raw.rstrip()))
            if not value:
                add(a, b + 1, "alias")
                continue
            add(a, left, "alias")
            duplicate = value in seen and len(value) > 100
            add(left, right, "alias" if duplicate else role, "\n\n")
            add(right, b + 1, "alias")
            seen.add(value)
        return pieces

    footer = [line(i, "context") for i in physical[end:]]
    shared = outside + [line(1, "alias")] + footer
    result = []
    for anchor, stop in zip(anchors, anchors[1:] + [end]):
        context = shared + projected(anchor, "context")
        for row in range(anchor + 1, stop):
            parts = context + projected(row, "body")
            if not fits(parts):
                raise ValueError("case description, complete result row and definitions cannot fit; review required")
            result.append(Unit(parts, "table", table_columns=list(range(len(rows[row]))),
                               notes=["automatic_table_case_records"]))
    return result
