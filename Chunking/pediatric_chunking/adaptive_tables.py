"""Conservative structural fallbacks; never reconstruct missing PDF headers.

Every displayed word is a substring of the original Markdown. Only simple flat
tables with explicit identifiers, or explicitly labelled parallel language
columns, qualify. Ambiguous/malformed layouts still require review.
"""

import re

from .context import TableLayout
from .prose import sentences, token_fragments
from .provenance import excerpt
from .render import Unit
from .table_layout import layout_fragments, pipe_positions

LANGUAGES = {"en", "fr", "english", "french", "anglais", "français", "francais"}
KEYS = {"item", "id", "name", "nutrient", "parameter", "product", "condition", "test", "category"}
TEXT_HEADERS = {"description", "instructions", "directions", "advice", "notes", "recommendation", "recommendations"}
UNITS = {"unit", "units"}
# These columns often form semantic groups. Do not guess their grouping.
COUPLED = re.compile(r"\b(lower|upper|confidence|percentile|median|p[ -]?value)\b", re.I)
SCALAR = re.compile(r"^[<>≤≥~]?\s*[-+−]?\d+(?:[.,]\d+)?(?:\s*(?:%|[a-zA-Zµμ/²³^−-]+))?$")


def normalized(value):
    return value.strip().casefold()


def prose_cell(value):
    # Numeric sequences and flattened nutrient matrices must not be split as prose.
    words = re.findall(r"[^\W\d_]+", value, re.UNICODE)
    return len(words) >= 12 and bool(re.search(r"[.!?;:]|\n", value))


def cell_sections(document, content):
    """Use explicit questions and numbered instructions as source-backed scope.

    A question repeats with each answer fragment. Explicit colon-labelled answer
    alternatives remain separate; no clinical categories are inferred.
    """
    value = excerpt(document, content)
    def part(a, b, role="body"):
        return content.model_copy(update={"char_start": content.char_start + a,
            "char_end": content.char_start + b, "role": role, "separator": "\n"})
    questions = list(re.finditer(r"\b(?:How|Who|What|When|Where|Why|Which|Does|Do|Is|Are|Can|Should|Will)\b[^?]{2,100}\?", value))
    if len(questions) >= 2 and not value[:questions[0].start()].strip():
        result = []
        for q, end in zip(questions, [m.start() for m in questions[1:]] + [len(value)]):
            labels = list(re.finditer(r"\b[A-Z][a-z]+[†‡§*]?:", value[q.end():end]))
            starts = ([q.end(), *[q.end() + m.start() for m in labels[1:]]]
                      if len(labels) >= 2 and not value[q.end():q.end() + labels[0].start()].strip()
                      else [q.end()])
            for a, b in zip(starts, starts[1:] + [end]):
                if value[a:b].strip():
                    result.append(([part(q.start(), q.end(), "context")], part(a, b)))
        return result
    numbers = list(re.finditer(r"\b([1-9]\d*)\.\s+(?=[A-Z])", value))
    ids = [int(m[1]) for m in numbers]
    if len(ids) >= 3 and ids[0] == 1 and ids == sorted(set(ids)) and not value[:numbers[0].start()].strip():
        starts = [0, *[m.start() for m in numbers[1:]], len(value)]
        return [([], part(a, b)) for a, b in zip(starts, starts[1:])]
    boundaries = sorted({0, len(value)} | {m.start() for m in re.finditer(
        r"\n\s*\n|\b(?:Step\s*\d+|WARNING:|NOTE:|STORAGE:)", value)})
    return [([], part(a, b)) for a, b in zip(boundaries, boundaries[1:])]


def automatic_fragments(document, unit, body, lines, parsed, fits, tokenizer):
    from .structured import cells
    from .table_panels import panel_fragments

    panel = panel_fragments(document, unit, body, lines, parsed, fits, tokenizer)
    if panel is not None:
        return panel
    from .table_notes import note_tail_fragments

    linked = note_tail_fragments(document, unit, body, lines, parsed, fits, tokenizer)
    if linked is not None:
        return linked

    headers = cells(lines[0])
    names = [normalized(h) for h in headers]
    if not parsed or any(not h or len(h) > 100 for h in headers) or len(set(names)) != len(names):
        return None
    parallel = len(headers) > 1 and all(h in LANGUAGES for h in names)
    keyed = names[0] in KEYS and all(row[0] for row in parsed)
    if keyed and len({row[0] for row in parsed}) != len(parsed):
        return None
    if keyed and any(not row[1].strip() for row in parsed):
        # A label-only row can scope following rows. Keep subgroup propagation
        # with whole-row/reviewed handling instead of treating it as a plain ID.
        return None
    if parallel or (keyed and len(headers) == 2 and names[1] in TEXT_HEADERS):
        # All nonempty body cells must be plausible prose. In keyed tables the
        # identifier is context, not text to divide.
        values = [v for row in parsed for v in (row if parallel else row[1:]) if v.strip()]
        if not values or not any(prose_cell(v) for v in values):
            return None
        return text_cell_fragments(document, unit, body, lines, parsed, fits, tokenizer, keyed=not parallel)
    if not keyed or len(headers) < 3 or any(COUPLED.search(h) for h in headers):
        return None
    # Only compact flat numeric matrices are projected automatically. This also
    # avoids treating continuation paragraphs or multi-row headers as a matrix.
    if any(not SCALAR.fullmatch(v.strip())
           for row in parsed for index, v in enumerate(row[1:], 1) if names[index] not in UNITS):
        return None
    identifiers = [0] + [i for i, name in enumerate(names) if name in UNITS]
    values = [i for i in range(1, len(headers)) if i not in identifiers]
    if not values:
        return None
    groups = [sorted(identifiers + [i]) for i in values]
    layout = TableLayout(block_index=0, column_groups=groups, subgroup_rows=[])
    return layout_fragments(document, unit, body, lines, fits, layout,
                            notes=["automatic_table_columns"])


def text_cell_fragments(document, unit, body, lines, parsed, fits, tokenizer, keyed, footer_rows=()):
    positions = [pipe_positions(line) for line in lines]
    offsets, offset = [], body.char_start
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    body_index = unit.spans.index(body)
    before = [p.model_copy(update={"role": "context"}) for p in unit.spans[:body_index]]
    after = [p.model_copy(update={"role": "context"}) for p in unit.spans[body_index + 1:]]
    for row in footer_rows:
        index = row + 2
        after.append(body.model_copy(update={"char_start": offsets[index],
            "char_end": offsets[index] + len(lines[index]), "role": "context"}))

    def part(index, start, end, role="context", separator=""):
        return body.model_copy(update={"char_start": offsets[index] + start,
                                       "char_end": offsets[index] + end,
                                       "role": role, "separator": separator})

    def prefix(index, separator):
        return part(index, positions[index][0], positions[index][0] + 1, separator=separator)

    def cell(index, column, role="context"):
        return part(index, positions[index][column] + 1, positions[index][column + 1] + 1, role)

    result = []
    for row_index, row in enumerate(parsed):
        if row_index in footer_rows:
            continue
        index = row_index + 2
        for column in range(1 if keyed else 0, len(row)):
            columns = [0, column] if keyed else [column]
            header = [p for h in (0, 1)
                      for p in [prefix(h, "\n"), *[cell(h, c) for c in columns]]]
            context = before + header + [prefix(index, "\n")]
            if keyed:
                context.append(cell(index, 0))
            start, end = positions[index][column] + 1, positions[index][column + 1]
            closing = part(index, end, end + 1)

            def assembled(pieces):
                return context + pieces + [closing] + after

            if not fits(assembled([])):
                raise ValueError("text-cell header, row identifier and caption/footnotes exceed token limit")
            content = part(index, start, end, "body") if start < end else None
            if content is None or not excerpt(document, content).strip():
                pieces = [content] if content else []
                result.append(Unit(assembled(pieces), "table", table_rows=[row_index, row_index + 1],
                                   table_columns=columns, notes=["automatic_table_text_cells"]))
                continue
            if not fits(assembled([content])) and not prose_cell(excerpt(document, content)):
                raise ValueError("oversized table cell is not clearly prose; review its row/value relationships")
            pending, flags = [], []

            def flush():
                nonlocal pending, flags
                if pending:
                    result.append(Unit(assembled(pending), "table", table_rows=[row_index, row_index + 1],
                                       table_columns=columns, flags=flags,
                                       notes=["automatic_table_text_cells"]))
                    pending, flags = [], []

            # Split paragraphs and explicit instruction headings first; use
            # sentences inside each segment. Keep every original character.
            base_context = list(context)
            for scope, segment in cell_sections(document, content):
                flush()
                context = base_context + scope
                for sentence in sentences(document, segment):
                    fallback = not fits(assembled([sentence]))
                    divisions = (token_fragments(document, sentence, [], lambda ps: fits(assembled(ps)), tokenizer)
                                 if fallback else [sentence])
                    for division in divisions:
                        if pending and not fits(assembled(pending + [division])):
                            flush()
                        pending.append(division)
                        if fallback:
                            flags = ["token_fallback_review"]
            flush()
    return result
