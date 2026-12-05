import shutil

import pytest

from pediatric_chunking.tokenizer import Tokenizer, cache_path


def test_missing_prepared_assets_has_actionable_error(configure, tmp_path):
    cfg = configure(cache_dir=str(tmp_path / "absent"))
    with pytest.raises(ValueError, match="prepare first"):
        Tokenizer(cfg)


def test_cache_tampering_is_detected_without_touching_shared_cache(config, configure, tmp_path):
    cfg = configure(cache_dir=str(tmp_path / "cache"))
    shutil.copytree(cache_path(config), cache_path(cfg))
    path = cache_path(cfg) / "vocab.txt"
    path.write_text(path.read_text() + "\ntampered\n")
    with pytest.raises(ValueError, match="integrity failure"):
        Tokenizer(cfg)


def test_budget_cannot_exceed_model_limit(configure):
    with pytest.raises(ValueError, match="locked encoder limit"):
        configure(target_tokens=500, max_tokens=513)
