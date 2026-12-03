"""Reviewed table projections built only from exact source-cell substrings.

Default tables first use whole rows. A reviewed layout explicitly names coherent
column groups (each retains the row key), multiline headers, and/or a reliable
numbered-footnote mapping. Simple automatically inferred numeric projections use
the same source-cell machinery. No header/value text is summarized.
"""

import re

from .provenance import excerpt
from .render import Unit

MARKER = re.compile(r"\[(\d+)\]")
LABEL = re.compile(r"\bFootnote\s+(\d+)\s*:", re.I)


def pipe_positions(line):
    positions, slashes = [], 0
    for index, char in enumerate(line):
        if char == "|" and slashes % 2 == 0:
            positions.append(index)
        slashes = slashes + 1 if char == "\\" else 0
    return positions


def layout_fragments(document, unit, body, lines, fits, layout, notes=None):
    notes = ["reviewed_table_layout"] if notes is None else notes
    positions = [pipe_positions(line) for line in lines]
    width = len(positions[0]) - 1
    groups = layout.column_groups or [list(range(width))]
    if any(not group or group != sorted(set(group)) or group[0] != 0
           or any(column < 0 or column >= width for column in group) for group in groups):
        raise ValueError("each column group must contain row key column 0 and ordered valid columns")
    if set(column for group in groups for column in group) != set(range(width)):
        raise ValueError("column groups must cover every original column")
    if layout.header_lines > len(lines):
        raise ValueError("table layout header_lines exceeds source line count")
    if layout.subgroup_rows is not None and any(
        row < 0 or row >= len(lines) - layout.header_lines for row in layout.subgroup_rows
    ):
        raise ValueError("table subgroup_rows must be valid data-row indices")
    footers = set(layout.footer_rows)
    row_count = len(lines) - 2
    if footers and (sorted(footers) != list(range(min(footers), row_count))
                    or min(footers) < layout.header_lines - 2):
        raise ValueError("table footer_rows must be a contiguous suffix of data rows")

    offsets, offset = [], body.char_start
    for line in lines:
        offsets.append(offset)
        offset += len(line)

    def row_parts(index, columns, role):
        pipes = positions[index]
        prefix = body.model_copy(update={"char_start": offsets[index] + pipes[0],
                                          "char_end": offsets[index] + pipes[0] + 1,
                                          "role": role,
                                          "separator": "\n\n" if index == 0 else "\n"})
        parts = [prefix]
        for column in columns:
            parts.append(body.model_copy(update={"char_start": offsets[index] + pipes[column] + 1,
                                                 "char_end": offsets[index] + pipes[column + 1] + 1,
                                                 "role": role, "separator": ""}))
        return parts

    body_index = unit.spans.index(body)
    before = [p.model_copy(update={"role": "context"}) for p in unit.spans[:body_index]]
    after = [p.model_copy(update={"role": "context"}) for p in unit.spans[body_index + 1:]]
    for row in sorted(footers):
        after.extend(row_parts(row + 2, list(range(width)), "context"))
    footnotes = [p for p in after if "/footnotes/" in p.json_pointer]
    other_after = [p for p in after if "/footnotes/" not in p.json_pointer]
    note_map, numbered = {}, {}
    for part in footnotes:
        match = LABEL.search(excerpt(document, part))
        if match:
            number = match[1]
            if number in note_map:
                raise ValueError("ambiguous repeated numbered footnote label")
            note_map[number] = part
            numbered[part.json_pointer] = number
    if any(index < 0 or index >= len(footnotes) for index in layout.always_footnote_indices):
        raise ValueError("always_footnote_indices must address existing footnotes")
    # Unmarked/unreferenced notes remain global; no text is dropped to fit.
    all_markers = set(MARKER.findall("\n".join(excerpt(document, p) for p in before) + "\n" + excerpt(document, body)))
    global_notes = {p.json_pointer for p in footnotes if p.json_pointer not in numbered
                    or numbered[p.json_pointer] not in all_markers}
    global_notes.update(footnotes[index].json_pointer for index in layout.always_footnote_indices)

    def notes_for(parts):
        if layout.footnotes == "all":
            return footnotes
        needed = set(MARKER.findall("\n".join(excerpt(document, p) for p in parts)))
        unknown = needed - note_map.keys()
        if unknown:
            raise ValueError(f"numbered footnote markers have no mapped definition: {sorted(unknown)}")
        included = set(global_notes)
        included.update(note_map[number].json_pointer for number in needed)
        # Preserve notes referenced by other included definitions as well.
        while True:
            extra = set()
            for part in footnotes:
                if part.json_pointer in included:
                    for number in MARKER.findall(excerpt(document, part)):
                        if number not in note_map:
                            raise ValueError("footnote definition references an unmapped footnote")
                        extra.add(note_map[number].json_pointer)
            if extra <= included:
                break
            included.update(extra)
        return [p for p in footnotes if p.json_pointer in included]

    fragments = []
    for columns in groups:
        header = [p for index in range(layout.header_lines) for p in row_parts(index, columns, "context")]
        current, subgroups = [], []
        first_row = layout.header_lines - 2

        def assembled(rows):
            parts = before + header + subgroups + rows + other_after
            return parts + notes_for(parts)

        def flush(end_row):
            nonlocal current
            if current:
                fragments.append(Unit(assembled(current), "table", table_rows=[first_row, end_row],
                                      table_columns=columns, notes=notes))
                current = []

        if len(lines) == layout.header_lines:
            if not fits(assembled([])):
                raise ValueError("reviewed table header/context cannot fit")
            fragments.append(Unit(assembled([]), "table", table_rows=[0, 0],
                                  table_columns=columns, notes=notes))
        for index in range(layout.header_lines, len(lines)):
            if index - 2 in footers:
                continue
            row = row_parts(index, columns, "body")
            raw = [lines[index][positions[index][column] + 1:positions[index][column + 1]].strip()
                   for column in range(width)]
            data_index = index - layout.header_lines
            is_subgroup = (data_index in layout.subgroup_rows if layout.subgroup_rows is not None
                           else bool(raw[0]) and all(not value for value in raw[1:]))
            if is_subgroup:
                had_rows = bool(current)
                flush(index - 2)
                if had_rows:
                    subgroups = []
                subgroups.extend(p.model_copy(update={"role": "context"}) for p in row)
                if index == (min(footers) + 1 if footers else len(lines) - 1):
                    if not fits(assembled([])):
                        raise ValueError("reviewed table subgroup/context cannot fit")
                    fragments.append(Unit(assembled([]), "table", table_rows=[index - 2, index - 1],
                                          table_columns=columns, notes=notes))
                continue
            if current and not fits(assembled(current + row)):
                flush(index - 2)
            if not current:
                first_row = index - 2
            if not fits(assembled(current + row)):
                raise ValueError("reviewed column group, complete row and applicable context cannot fit")
            current.extend(row)
        flush(min(footers) if footers else len(lines) - 2)
    return fragments
