import pytest


@pytest.fixture
def parsed_document(html_response):
    """Connect the real document parser here when it is available."""
    pytest.skip("Waiting for the Health Canada document parser")                # Update once HC crawler is implemented


def test_extracts_document_title(parsed_document):
    assert parsed_document["title"] == "Acetaminophen and children"


def test_preserves_main_content(parsed_document):
    # Ignore formatting differences such as extra spaces or newlines.
    text = " ".join(parsed_document["text"].split())

    assert (
        "Always check the ingredients before giving medication "
        "to your child."
    ) in text


def test_excludes_navigation(parsed_document):
    text = " ".join(parsed_document["text"].split())

    assert "Skip to main content" not in text