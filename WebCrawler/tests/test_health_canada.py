import pytest

from pediatric_crawler.spiders.health_canada import HealthCanadaSpider

URL = (
    "https://www.canada.ca/en/health-canada/services/drugs-medical-devices/"
    "acetaminophen-and-children.html"
)


@pytest.fixture
def parsed_document(html_response):
    response = html_response("health_canada_acetaminophen.html", URL)
    return next(iter(HealthCanadaSpider().parse(response)))


def section(document, heading):
    return next(s for s in document["sections"] if s["heading"] == heading)


def test_extracts_document_title(parsed_document):
    assert parsed_document["title"] == "Acetaminophen and children"


def test_preserves_main_content(parsed_document, document_text):
    assert (
        "Always check the ingredients before giving medication to your child."
    ) in document_text(parsed_document)


def test_excludes_navigation(parsed_document, document_text):
    text = document_text(parsed_document)

    assert "Skip to main content" not in text
    assert "On this page" not in text
    assert "Page details" not in text


def test_uses_shared_top_level_format(parsed_document):
    assert parsed_document["doc_id"].startswith("hc_pediatric:acetaminophen-and-children:")
    assert parsed_document["canonical_url"] == URL
    assert parsed_document["language"] == "en"
    assert "images" not in parsed_document
    for legacy in ("source_url", "figures", "figure_count", "section_count"):
        assert legacy not in parsed_document


def test_h4_headings_nest_as_sections(parsed_document):
    assert section(parsed_document, "Infants 0-23 months")["heading_path"] == [
        "Acetaminophen and children",
        "Proper dosage",
        "Dosage guide",
        "Infants 0-23 months",
    ]


def test_dosing_table_keeps_units_values_and_footnote(parsed_document):
    table = section(parsed_document, "Infants 0-23 months")["blocks"][0]

    assert table["type"] == "table"
    assert table["caption"].startswith("Table 1. Acetaminophen 80 mg/mL drops*")
    assert "Table 1 footnote" not in table["caption"]
    assert table["text"].splitlines() == [
        "| Age months | Weight lbs | Weight kg | Single oral dose (every 4-6 hours) mL "
        "| Maximum daily dose (do not give more than 5 doses in 24 hrs) mL |",
        "| --- | --- | --- | --- | --- |",
        "| 0-3 | 6-11 | 2-5.4 | 0.5 | 2.5 |",
        "| 4-11 | 12-17 | 5.5-7.9 | 1.0 | 5 |",
        "| 12-23 | 18-23 | 8-10.9 | 1.5 | 7.5 |",
    ]
    assert table["footnotes"] == ["Table 1 footnote *: Type of liquid form"]


def test_list_keeps_lead_in_and_nesting(parsed_document):
    block = section(parsed_document, "Safety")["blocks"][1]

    assert block["lead_in"] == "You should never give your child:"
    assert "at the same time, such as:\n  - a pain reliever" in block["text"]


@pytest.mark.parametrize("include_archived, expected", [(True, 1), (False, 0)])
def test_include_archived_controls_archived_pages(monkeypatch, include_archived, expected):
    from scrapy.http import HtmlResponse, Request

    from pediatric_crawler.spiders import health_canada

    monkeypatch.setattr(health_canada, "INCLUDE_ARCHIVED", include_archived)
    body = (
        "<html lang='en'><body><main><h1>ARCHIVED - Child Maltreatment</h1>"
        "<p>Old report.</p></main></body></html>"
    )
    response = HtmlResponse(
        url=URL, request=Request(URL), body=body.encode(), encoding="utf-8",
        headers={"Content-Type": "text/html; charset=utf-8"},
    )

    assert len(list(HealthCanadaSpider().parse(response))) == expected
