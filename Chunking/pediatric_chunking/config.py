"""Versioned configuration; all relative asset paths resolve from project_root."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ModelLock(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    model_id: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    encoder_max_tokens: int = Field(gt=0)
    passage_prefix: str = ""
    add_special_tokens: Literal[True] = True


class Config(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    strategy: Literal["structure_recursive", "fixed_prose"] = "structure_recursive"
    target_tokens: int = 400
    max_tokens: int = 500
    overlap_tokens: int = 40
    min_tokens_warning: int = 80
    source_allowlist: list[str] = Field(default_factory=lambda: ["HC_PEDIATRIC"])
    include_archived: bool = False
    include_pdf_tables: bool = True
    model_lock: str = "Chunking/configs/model.lock.json"
    context_rules: str = "Chunking/configs/context_rules.json"
    cache_dir: str = "data/models"

    @model_validator(mode="after")
    def budgets(self):
        if not 0 < self.target_tokens <= self.max_tokens:
            raise ValueError("require 0 < target_tokens <= max_tokens")
        if not 0 <= self.overlap_tokens < self.target_tokens:
            raise ValueError("overlap_tokens must be nonnegative and less than target_tokens")
        if self.min_tokens_warning < 0 or not self.source_allowlist:
            raise ValueError("invalid warning threshold or empty source allowlist")
        return self


class RuntimeConfig:
    def __init__(self, config, model, rules, root):
        self.settings = config
        self.model = model
        self.rules = rules
        self.root = Path(root).resolve()
        self.effective = {**config.model_dump(exclude={"model_lock", "context_rules", "cache_dir"}),
                          "model": model.model_dump(), "rules": rules, "renderer_version": "2"}
        self.config_hash = digest(self.effective)
        if config.max_tokens > model.encoder_max_tokens:
            raise ValueError("max_tokens exceeds the locked encoder limit")

    def __getattr__(self, name):
        return getattr(self.settings, name)


def load_config(path, root=None):
    root = Path(root or Path(__file__).resolve().parents[2])
    config = Config.model_validate_json(Path(path).read_text(encoding="utf-8"))
    model = ModelLock.model_validate_json((root / config.model_lock).read_text(encoding="utf-8"))
    rules = json.loads((root / config.context_rules).read_text(encoding="utf-8"))
    if not isinstance(rules, dict) or not isinstance(rules.get("rules"), list):
        raise ValueError("context_rules must contain a rules array")
    return RuntimeConfig(config, model, rules["rules"], root)
