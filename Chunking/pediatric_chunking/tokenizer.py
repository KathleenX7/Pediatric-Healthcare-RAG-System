"""Download only tokenizer/config assets, then verify and use them offline."""

import hashlib
import json
from pathlib import Path

from .config import digest

ASSETS = ["config.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt",
          "special_tokens_map.json", "sentence_bert_config.json"]


class TokenizerError(ValueError):
    """An asset/environment problem, distinct from invalid corpus data."""


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cache_path(config):
    name = config.model.model_id.replace("/", "--")
    return config.root / config.cache_dir / f"models--{name}" / "snapshots" / config.model.revision


def prepare(config):
    from huggingface_hub import snapshot_download
    location = Path(snapshot_download(config.model.model_id, revision=config.model.revision,
                                     cache_dir=config.root / config.cache_dir,
                                     allow_patterns=ASSETS))
    files = {p.name: file_hash(p) for p in location.iterdir() if p.name in ASSETS}
    receipt = {"model": config.model.model_dump(), "files": files}
    (location / "chunking_integrity.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return Tokenizer(config)


class Tokenizer:
    def __init__(self, config):
        from transformers import AutoTokenizer
        location = cache_path(config)
        receipt_path = location / "chunking_integrity.json"
        if not receipt_path.exists():
            raise TokenizerError("Pinned tokenizer is not prepared. Run pediatric_chunking prepare first.")
        receipt = json.loads(receipt_path.read_text())
        if receipt["model"] != config.model.model_dump():
            raise TokenizerError("prepared tokenizer does not match model.lock.json")
        for name in ("config.json", "tokenizer_config.json", "sentence_bert_config.json", "tokenizer.json"):
            if name not in receipt["files"]:
                raise TokenizerError(f"prepared tokenizer is missing required asset {name}")
        for name, expected in receipt["files"].items():
            if name not in ASSETS or file_hash(location / name) != expected:
                raise TokenizerError(f"prepared tokenizer integrity failure: {name}")
        self.backend = AutoTokenizer.from_pretrained(location, use_fast=True,
                                                     local_files_only=True, trust_remote_code=False)
        if not self.backend.is_fast:
            raise TokenizerError("source mapping requires a fast tokenizer")
        architecture = json.loads((location / "config.json").read_text())
        sentence = json.loads((location / "sentence_bert_config.json").read_text())
        limits = [config.model.encoder_max_tokens, architecture["max_position_embeddings"],
                  sentence["max_seq_length"]]
        if self.backend.model_max_length < 1_000_000:
            limits.append(self.backend.model_max_length)
        self.limit = min(limits)
        if config.max_tokens > self.limit:
            raise TokenizerError(f"chunk ceiling {config.max_tokens} exceeds encoder limit {self.limit}")
        self.fingerprint = digest(receipt)
        self.receipt = receipt

    def count(self, text):
        return len(self.backend(text, add_special_tokens=True, truncation=False,
                                padding=False, verbose=False)["input_ids"])

    def offsets(self, text):
        return self.backend(text, add_special_tokens=False, truncation=False, padding=False,
                            return_offsets_mapping=True, verbose=False)["offset_mapping"]
