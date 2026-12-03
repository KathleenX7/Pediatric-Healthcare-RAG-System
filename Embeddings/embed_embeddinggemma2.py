"""Embed text chunks using EmbeddingGemma 2's document search format."""

from chunk_embedding import run

MODEL_NAME = "google/embeddinggemma-2"


def embed(chunks, batch_size):
    import torch

    if torch.cuda.is_available():
        device = "cuda"
    elif torch.backends.mps.is_available():
        device = "mps"
    else:
        device = "cpu"

    print(f"Loading EmbeddingGemma 2 on {device} for {len(chunks):,} chunks...", flush=True)
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(
        MODEL_NAME,
        device=device,
        model_kwargs={"dtype": torch.float32},
        config_kwargs={"vision_config": None, "audio_config": None},
    )
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        documents = []
        for chunk in batch:
            title = chunk.get("document_title") or "none"
            document = f"title: {title} | text: {chunk['text']}"
            tokens = model.tokenizer(document, truncation=False, verbose=False)["input_ids"]
            if len(tokens) > model.max_seq_length:
                raise ValueError(
                    f"Chunk {chunk['chunk_id']} exceeds EmbeddingGemma 2's "
                    f"{model.max_seq_length}-token limit ({len(tokens)} tokens)."
                )
            documents.append(document)

        vectors = model.encode(
            documents, prompt="", normalize_embeddings=True, convert_to_numpy=True,
            batch_size=batch_size, show_progress_bar=False,
        )
        for document, vector in zip(documents, vectors, strict=True):
            yield document, vector.tolist(), False

        batch_number = start // batch_size + 1
        processed = start + len(batch)
        if batch_number == 1 or batch_number % 25 == 0 or processed == len(chunks):
            print(f"Embedded {processed:,}/{len(chunks):,} chunks", flush=True)


if __name__ == "__main__":
    run(MODEL_NAME, "embeddings_gemma.json", embed)
