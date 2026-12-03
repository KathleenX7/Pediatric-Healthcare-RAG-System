"""Expand selected chunk IDs to their complete required table context.

This is an integration helper, not an automatic change to a retrieval service.
The caller must load the referenced chunks and fit the expanded evidence in its
answer-generation budget without silently trimming required qualifications.
"""


def expand_required_context(chunks, selected_ids):
    chunks = list(chunks)
    lookup = {c.chunk_id: c for c in chunks}
    if len(lookup) != len(chunks):
        raise ValueError("duplicate chunk IDs in context lookup")
    pending, wanted = list(selected_ids), set()
    while pending:
        chunk_id = pending.pop()
        if chunk_id in wanted:
            continue
        if chunk_id not in lookup:
            raise ValueError(f"required context chunk is missing: {chunk_id}")
        chunk = lookup[chunk_id]
        if not chunk.index_eligible:
            raise ValueError(f"required context chunk is not index eligible: {chunk_id}")
        wanted.add(chunk_id)
        for other_id in chunk.required_context_chunk_ids:
            if other_id not in lookup:
                raise ValueError(f"required context chunk is missing: {other_id}")
            other = lookup[other_id]
            if not chunk.table_group_id or other.table_group_id != chunk.table_group_id:
                raise ValueError("required table context points outside its evidence group")
            pending.append(other_id)
    return [c for c in chunks if c.chunk_id in wanted]
