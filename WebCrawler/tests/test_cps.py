import pytest

from pediatric_crawler.spiders.cps import CpsSpider

URL = "https://cps.ca/en/documents/position/clostridium-difficile-in-paediatric-populations"


@pytest.fixture
def parsed_cps_document(html_response):
    spider = CpsSpider()
    source = next(s for s in spider.sources if s["source_id"] == "CPS_DOCUMENTS")
    response = html_response("cps_document.html", URL)
    return next(iter(spider.parse_document(response, source)))


def section(document, heading):
    return next(s for s in document["sections"] if s["heading"] == heading)


def test_cps_extracts_complete_title(parsed_cps_document):
    assert parsed_cps_document["title"] == "Clostridioides difficile in children"


def test_cps_preserves_main_content(parsed_cps_document, document_text):
    text = document_text(parsed_cps_document)

    assert (
        "This statement replaces previous Canadian Paediatric Society "
        "guidance published in 2000 and 2014."
    ) in text
    assert "Antibiotic exposure is the predominant risk factor for CDI." in text


def test_cps_excludes_page_furniture_and_back_matter(parsed_cps_document, document_text):
    text = document_text(parsed_cps_document)

    assert "Skip to Content" not in text
    assert "Posted:" not in text
    assert "Principal author" not in text
    assert "Acknowledgements" not in text
    assert "Potential Conflict of Interest" not in text
    assert "Disclaimer:" not in text
    assert parsed_cps_document["images"] == []


def test_cps_has_no_empty_introduction(parsed_cps_document):
    assert parsed_cps_document["sections"][0]["heading"] == "Abstract"


def test_cps_keeps_abstract(parsed_cps_document):
    assert section(parsed_cps_document, "Abstract")["blocks"]


def test_cps_builds_heading_hierarchy(parsed_cps_document):
    diagnosis = section(parsed_cps_document, "Diagnosis")
    recommendations = section(parsed_cps_document, "Recommendations")

    assert diagnosis["heading_path"] == [
        "Clostridioides difficile in children",
        "Recommendations",
        "Diagnosis",
    ]
    assert diagnosis["parent_section_id"] == recommendations["section_id"]


def test_cps_moves_references_to_their_own_store(parsed_cps_document):
    references = parsed_cps_document["references"]

    assert references[0].startswith("American Academy of Pediatrics.")
    assert not any(s["heading"] == "References" for s in parsed_cps_document["sections"])


def test_cps_table_uses_title_row_and_footnote_row(parsed_cps_document):
    table = next(
        block
        for block in section(parsed_cps_document, "Treatment")["blocks"]
        if block["type"] == "table"
    )

    assert table["caption"].startswith("Table 1. Treatment recommendations")
    assert table["text"].splitlines()[0] == (
        "| Clinical categorization | Supportive clinical findings† "
        "| Treatment recommendationsⱡ |"
    )
    assert "40 mg/kg/day" in table["text"]
    assert len(table["footnotes"]) == 5
    assert "12.5 kg" in table["footnotes"][-1]
