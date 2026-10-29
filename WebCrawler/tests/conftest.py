from pathlib import Path

import pytest
from scrapy.http import HtmlResponse, Request


FIXTURE_DIR = Path(__file__).parent / "fixtures"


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
        )

    return build