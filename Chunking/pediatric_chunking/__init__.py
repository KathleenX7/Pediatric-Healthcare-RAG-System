"""Chunk normalized documents without fetching their original source pages."""

__version__ = "0.5.0"


def chunk_document(document, config, tokenizer):
    """Public API; model assets are loaded explicitly by the caller."""
    from .chunker import chunk_document as implementation

    return implementation(document, config, tokenizer)
