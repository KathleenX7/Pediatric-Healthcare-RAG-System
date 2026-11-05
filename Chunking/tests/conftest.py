import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from pediatric_chunking.config import Config, RuntimeConfig, load_config
from pediatric_chunking.tokenizer import Tokenizer

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def config():
    return load_config(ROOT / "Chunking/configs/structure_400.json", ROOT)


@pytest.fixture(scope="session")
def tokenizer(config):
    # Deliberately fail if unprepared: a fake tokenizer cannot verify this contract.
    return Tokenizer(config)


@pytest.fixture
def configure(config):
    def make(**changes):
        rules = changes.pop("rules", config.rules)
        settings = Config.model_validate({**config.settings.model_dump(), **changes})
        return RuntimeConfig(settings, config.model, rules, ROOT)
    return make


@pytest.fixture
def document():
    def make(blocks, sections=None, **changes):
        value = {
            "record_type": "document", "schema_version": "1.0", "doc_id": "hc:test:12345678",
            "source_id": "HC_PEDIATRIC", "publisher": "Health Canada", "title": "Test guidance",
            "canonical_url": "https://www.canada.ca/en/health-canada/test.html",
            "document_type": "web_page", "language": "en", "permission_status": "approved_full_text",
            "content_sha256": hashlib.sha256(json.dumps(blocks).encode()).hexdigest(),
            "extraction_success": True, "retrieved_at": "2026-11-05T00:00:00+00:00",
            "sections": sections or [{"section_id": "s0", "order": 0, "level": 1,
                                      "heading": "Introduction", "heading_path": ["Test guidance"],
                                      "parent_section_id": None, "blocks": deepcopy(blocks)}],
            "references": [], "extension_metadata": {"keep": True}}
        value.update(changes)
        return value
    return make


@pytest.fixture
def sample():
    return [json.loads(line) for line in (ROOT / "WebCrawler/example_output/hc_5.jsonl").read_text().splitlines() if line.strip()]
