from pathlib import Path

import pytest
from scrapy.http import HtmlResponse, Request


FIXTURE_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def no_ocr(monkeypatch):
    """Tests never download images or PDFs, or run Tesseract."""
    from pediatric_crawler.normalize import _Extractor

    monkeypatch.setattr(_Extractor, "ocr_image", lambda self, url: None)
    monkeypatch.setattr(_Extractor, "pdf_img_text", lambda self, url: None)


@pytest.fixture
def html_response():
    """Build a Scrapy response from a saved file without downloading it."""

    def build(filename, url):
        body = (FIXTURE_DIR / filename).read_bytes()
        request = Request(url=url)

        return HtmlResponse(
            url=url,
            request=request,
            body=body,
            encoding="utf-8",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    return build


@pytest.fixture
def document_text():
    """All block text in a document, on one line."""

    def build(document):
        parts = []
        for section in document["sections"]:
            parts.append(section["heading"])
            for block in section["blocks"]:
                parts.extend([
                    block.get("caption") or "",
                    block.get("lead_in") or "",
                    block.get("text") or "",
                    block.get("alt_text") or "",
                    block.get("text_description") or "",
                    *block.get("footnotes", []),
                ])
        return " ".join(" ".join(parts).split())

    return build
