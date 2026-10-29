import csv
from pathlib import Path

REGISTRY_PATH = Path(__file__).resolve().parent.parent / "source_registry.csv"

# Only these sources may be crawled for full text
CRAWLABLE_STATUSES = {"approved_full_text"}


def split_list(value):
    """allowed_domains / allowed_paths may hold several values separated by ';'."""
    return [v.strip() for v in value.split(";") if v.strip()]


def load_registry(path=REGISTRY_PATH):
    """Return {source_id: row} from source_registry.csv."""
    with open(path, newline="", encoding="utf-8") as f:
        return {row["source_id"]: row for row in csv.DictReader(f)}
