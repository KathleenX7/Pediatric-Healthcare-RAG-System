"""Retrieval order must survive expansion regardless of storage order."""

from itertools import permutations

import pytest

from pediatric_chunking import chunk_document
from pediatric_chunking.retrieval_context import expand_required_context


@pytest.fixture
def make_chunk(document, config, tokenizer):
    base = chunk_document(document([{"type": "paragraph", "text": "Source evidence."}]), config, tokenizer).chunks[0]

    def make(name, index, required=(), group=None, **changes):
        return base.model_copy(update={"chunk_id": name, "chunk_index": index,
                                       "table_group_id": group,
                                       "required_context_chunk_ids": list(required), **changes})
    return make


def test_rank_is_preserved_without_expansion(make_chunk):
    a, b = make_chunk("A", 0), make_chunk("B", 1)
    for store in ([a, b], [b, a]):
        assert expand_required_context(store, ["B", "A"]) == [b, a]


def test_added_context_is_stable_with_transitive_links_cycles_and_shared_dependencies(make_chunk):
    a = make_chunk("A", 0, ["C"], "group")
    b = make_chunk("B", 1, ["D", "C"], "group")
    c = make_chunk("C", 2, ["D"], "group")
    d = make_chunk("D", 3, ["B"], "group")
    for store in permutations([a, b, c, d]):
        assert expand_required_context(store, ["B", "A"]) == [b, a, c, d]
    b_reordered = b.model_copy(update={"required_context_chunk_ids": ["C", "D"]})
    assert expand_required_context([d, c, b_reordered, a], ["B", "A"]) == [b_reordered, a, c, d]


def test_selected_supporting_chunk_keeps_its_own_rank_and_is_not_duplicated(make_chunk):
    a = make_chunk("A", 0, ["C"], "group")
    b = make_chunk("B", 1)
    c = make_chunk("C", 2, group="group")
    assert expand_required_context([a, b, c], iter(["C", "B", "A", "C", "B"])) == [c, b, a]
    assert expand_required_context([a, b, c], []) == []


def test_context_ties_are_broken_by_chunk_id(make_chunk):
    a = make_chunk("A", 0, ["D", "C"], "group")
    c, d = make_chunk("C", 2, group="group"), make_chunk("D", 2, group="group")
    assert expand_required_context([d, a, c], ["A"]) == [a, c, d]


def test_rank_fix_preserves_missing_context_and_eligibility_checks(make_chunk):
    a = make_chunk("A", 0, ["C"], "group")
    c = make_chunk("C", 1, group="group")
    with pytest.raises(ValueError, match="missing"):
        expand_required_context([a], ["A"])
    with pytest.raises(ValueError, match="missing"):
        expand_required_context([a, c], ["missing"])
    with pytest.raises(ValueError, match="not index eligible"):
        expand_required_context([a, c.model_copy(update={"index_eligible": False})], ["A"])
    with pytest.raises(ValueError, match="outside"):
        expand_required_context([a, c.model_copy(update={"table_group_id": "another-group"})], ["A"])
    with pytest.raises(ValueError, match="duplicate"):
        expand_required_context([a, a, c], ["A"])
