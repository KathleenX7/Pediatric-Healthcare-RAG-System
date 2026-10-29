import pytest


@pytest.fixture
def parsed_cps_document(html_response):
    pytest.skip(
        "Waiting for the CPS document parser"
    )


def test_cps_extracts_complete_title(parsed_cps_document):
    assert (
        parsed_cps_document["title"]
        == "Clostridioides difficile in children"
    )


def test_cps_preserves_main_content(parsed_cps_document):
    text = " ".join(parsed_cps_document["text"].split())

    assert (
        "This statement replaces previous Canadian Paediatric Society "
        "guidance published in 2000 and 2014."
    ) in text


def test_cps_excludes_navigation(parsed_cps_document):
    text = " ".join(parsed_cps_document["text"].split())

    assert "Skip to Content" not in text