"""A single renderer shared by packing, output validation, and downstream encoding."""

from dataclasses import dataclass, field

from .provenance import excerpt


@dataclass
class Unit:
    spans: list
    kind: str = "prose"
    image_ids: list = field(default_factory=list)
    table_rows: list | None = None
    flags: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    table_columns: list | None = None
    table_group_key: str | None = None


def evidence(document, spans):
    output = ""
    previous = None
    for part in spans:
        if part.role == "alias":
            continue
        text = excerpt(document, part)
        separator = "\n\n" if output else ""
        if previous and previous.json_pointer == part.json_pointer:
            if previous.char_end == part.char_start or output.endswith("\n"):
                separator = ""
        if part.separator is not None:
            separator = part.separator if output else ""
        output += separator + text
        previous = part
    return output


def embedding(document, section, spans, config):
    heading = " > ".join(section["heading_path"])
    return config.model.passage_prefix + heading + "\n\n" + evidence(document, spans)


def merge(units):
    spans, seen_context = [], set()
    for unit in units:
        for part in unit.spans:
            key = (part.json_pointer, part.char_start, part.char_end)
            if part.role == "context" and key in seen_context:
                continue
            seen_context.add(key)
            spans.append(part)
    return Unit(spans,
                kind=units[0].kind if len({u.kind for u in units}) == 1 else "mixed",
                image_ids=list(dict.fromkeys(i for u in units for i in u.image_ids)),
                flags=list(dict.fromkeys(f for u in units for f in u.flags)),
                notes=list(dict.fromkeys(n for u in units for n in u.notes)))
