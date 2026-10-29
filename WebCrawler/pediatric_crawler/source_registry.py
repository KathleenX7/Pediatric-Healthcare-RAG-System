
import csv
from pathlib import Path


REGISTRY_PATH = Path(__file__).resolve().parent.parent / "source_registry.csv"

VALID_PERMISSION_STATUSES = {
    "approved_full_text",
    "metadata_only",
    "link_only",
    "permission_pending",
    "prohibited",
}


def load_sources(publisher=None):
    """
    Load source entries from source_registry.csv.

    Optionally filter by publisher.
    """
    sources = []

    with REGISTRY_PATH.open(
        mode="r",
        encoding="utf-8-sig",
        newline="",
    ) as file:
        reader = csv.DictReader(file)

        for row in reader:
            if row["permission_status"] not in VALID_PERMISSION_STATUSES:
                raise ValueError(
                    f"Invalid permission status for {row['source_id']}: "
                    f"{row['permission_status']}"
                )

            if publisher and row["publisher"] != publisher:
                continue

            sources.append(row)

    return sources
