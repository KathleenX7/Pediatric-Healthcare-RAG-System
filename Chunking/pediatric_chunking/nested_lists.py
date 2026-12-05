"""Split explicit list trees while repeating every ancestor introduction."""

import re

from .provenance import excerpt
from .render import Unit

MARKER = re.compile(r"(?m)^(?P<indent> *)(?:[-+*]|\d+[.)])\s+")


def nested_fragments(document, unit, fits):
    body = next((p for p in unit.spans if p.json_pointer.endswith("/text") and p.role == "body"), None)
    if body is None:
        raise ValueError("oversized list has no text to split")
    text = excerpt(document, body)
    if "\t" in text:
        raise ValueError("oversized nested list requires unambiguous space indentation")
    markers = list(MARKER.finditer(text))
    if not markers or markers[0].start() != 0:
        raise ValueError("oversized list requires recognizable item boundaries")
    context = [p.model_copy(update={"role": "context"}) for p in unit.spans if p is not body]

    def part(a, b, role="body"):
        return body.model_copy(update={"char_start": body.char_start + a, "char_end": body.char_start + b, "role": role})

    def split(start, end, depth, ancestors):
        whole = part(start, end)
        if fits(context + ancestors + [whole]):
            return [Unit(context + ancestors + [whole], "list", notes=["nested_list_split"])]
        children = [m for m in markers if start < m.start() < end and len(m["indent"]) > depth]
        if not children:
            raise ValueError("a complete leaf list item and its parent conditions cannot fit; review required")
        child_depth = min(len(m["indent"]) for m in children)
        direct = [m for m in children if len(m["indent"]) == child_depth]
        intro = part(start, direct[0].start(), "context")
        if not fits(context + ancestors + [intro]):
            raise ValueError("list parent instructions alone exceed token limit; review required")
        # Unmarked text dedented after a child could be a parent-level
        # qualification. Do not quietly attach it to only the final child.
        for line in text[direct[0].start():end].splitlines():
            if line.strip() and len(line) - len(line.lstrip(" ")) < child_depth:
                raise ValueError("nested list has an ambiguous dedented continuation; review required")
        bounds = [m.start() for m in direct] + [end]
        result = []
        for a, b in zip(bounds, bounds[1:]):
            result.extend(split(a, b, child_depth, ancestors + [intro]))
        return result

    roots = [m for m in markers if not m["indent"]]
    if not roots:
        raise ValueError("nested list has no top-level items")
    bounds = [m.start() for m in roots] + [len(text)]
    return [fragment for a, b in zip(bounds, bounds[1:]) for fragment in split(a, b, 0, [])]
