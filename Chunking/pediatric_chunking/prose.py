"""Sentence-first splitting with exact source offsets and bounded prose overlap."""

import re

import pysbd

from .provenance import excerpt
from .render import Unit

# Shared boundary heuristic for all inputs; source language metadata is not a gate.
SEGMENTER = pysbd.Segmenter(language="en", clean=False, char_span=True)


def sentences(document, part):
    text = excerpt(document, part)
    # Attach whitespace between sentences instead of manufacturing text.
    ends = sorted({sentence.end for sentence in SEGMENTER.segment(text)} | {len(text)})
    start = 0
    result = []
    for end in ends:
        if text[start:end].strip():
            result.append(part.model_copy(update={"char_start": part.char_start + start,
                                                  "char_end": part.char_start + end}))
            start = end
    if start < len(text) and result:
        result[-1] = result[-1].model_copy(update={"char_end": part.char_end})
    return result or [part]


def token_fragments(document, part, context, fits, tokenizer):
    """Choose source substring boundaries. Never decode model token IDs."""
    remaining = part
    fragments = []
    while remaining.char_start < remaining.char_end:
        if fits(context + [remaining]):
            fragments.append(remaining)
            break
        text = excerpt(document, remaining)
        offsets = tokenizer.offsets(text)
        boundaries = sorted({end for _, end in offsets if 0 < end < len(text)})
        # Word boundaries first; token boundaries only when a word itself is huge.
        words = [m.end() for m in re.finditer(r"\s+", text) if m.end() < len(text)]
        best = None
        for candidates in (words, boundaries):
            low, high = 0, len(candidates) - 1
            while low <= high:
                mid = (low + high) // 2
                end = remaining.char_start + candidates[mid]
                candidate = remaining.model_copy(update={"char_end": end})
                if fits(context + [candidate]):
                    best = candidate
                    low = mid + 1
                else:
                    high = mid - 1
            if best is not None:
                break
        if best is None or best.char_end <= remaining.char_start:
            raise ValueError("heading/context leaves no room for a source substring")
        fragments.append(best)
        remaining = remaining.model_copy(update={"char_start": best.char_end})
    return fragments


def split_prose(document, unit, fits, tokenizer, fixed=False):
    body = [p for p in unit.spans if p.role == "body"]
    context = [p for p in unit.spans if p.role != "body"]
    result = []
    for part in body:
        pieces = [part] if fixed else sentences(document, part)
        for piece in pieces:
            fallback = not fits(context + [piece])
            divisions = token_fragments(document, piece, context, fits, tokenizer) if fallback else [piece]
            for division in divisions:
                flags = list(unit.flags)
                notes = list(unit.notes)
                # Fixed-window baselines intentionally use token windows.
                if fallback and not fixed:
                    if unit.kind == "image_text":
                        notes.append("image_token_fallback")
                    else:
                        flags.append("token_fallback_review")
                result.append(Unit(context + [division], unit.kind, unit.image_ids,
                                   flags=sorted(set(flags)), notes=sorted(set(notes))))
    return result


def overlap_suffix(document, unit, tokenizer, budget):
    if unit.kind != "prose" or budget <= 0:
        return []
    chosen = []
    for part in reversed(unit.spans):
        if part.role != "body":
            continue
        for sentence in reversed(sentences(document, part)):
            candidate = [sentence, *chosen]
            if tokenizer.count("".join(excerpt(document, p) for p in candidate)) > budget:
                return [p.model_copy(update={"role": "overlap"}) for p in chosen]
            chosen = candidate
    return [p.model_copy(update={"role": "overlap"}) for p in chosen]
