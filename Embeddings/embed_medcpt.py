"""Embed chunks using the MedCPT document-side article encoder."""

from chunk_embedding import run

MODEL_NAME = "ncbi/MedCPT-Article-Encoder"
MAX_LENGTH = 512


def embed(chunks, batch_size):
    import torch
    from transformers import AutoModel, AutoTokenizer

    if torch.cuda.is_available():
        device = "cuda"
    elif torch.backends.mps.is_available():
        device = "mps"
    else:
        device = "cpu"

    print(f"Loading MedCPT on {device} for {len(chunks):,} chunks...", flush=True)
    tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
    model = AutoModel.from_pretrained(MODEL_NAME).to(device).eval()
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        titles = [chunk.get("document_title") or "" for chunk in batch]
        texts = [chunk["text"] for chunk in batch]
        full = tokenizer(titles, texts, truncation=False, verbose=False)["input_ids"]
        encoded = tokenizer(
            titles, texts, max_length=MAX_LENGTH, truncation=True,
            padding=True, return_tensors="pt",
        ).to(device)
        with torch.inference_mode():
            vectors = model(**encoded).last_hidden_state[:, 0, :].cpu().tolist()
        for title, text, tokens, vector in zip(titles, texts, full, vectors, strict=True):
            yield [title, text], vector, len(tokens) > MAX_LENGTH

        batch_number = start // batch_size + 1
        processed = start + len(batch)
        if batch_number == 1 or batch_number % 25 == 0 or processed == len(chunks):
            print(f"Embedded {processed:,}/{len(chunks):,} chunks", flush=True)


if __name__ == "__main__":
    run(MODEL_NAME, "embeddings_medcpt.json", embed)
