from collections import Counter
from pathlib import Path

from scrapy.http import HtmlResponse, Request

from pediatric_crawler.spiders.health_canada import HealthCanadaSpider
from pediatric_chunking import chunk_document
from pediatric_chunking.audit import audit

ROOT = Path(__file__).resolve().parents[2]


def test_exact_health_canada_jsonl_contract_end_to_end(sample, config, tokenizer):
    assert len(sample) == 6
    counts = Counter(b["type"] for d in sample for s in d["sections"] for b in s["blocks"])
    assert counts == {"paragraph": 273, "list": 57, "table": 7, "image": 24}
    assert all("images" not in d for d in sample)
    chunks = []
    for document in sorted(sample, key=lambda d: d["doc_id"]):
        result = chunk_document(document, config, tokenizer)
        assert not [i for i in result.issues if i.severity == "error"]
        chunks.extend(result.chunks)
    report = audit(sample, chunks, config, tokenizer)
    assert report["passed"] and report["source_coverage"] == 1
    assert report["tokens"]["max"] <= 500
    assert all(c.page_start is None and c.page_end is None for c in chunks)
    assert any(c.chunk_type == "table" for c in chunks)
    assert all(not c.index_eligible for c in chunks if c.document_status == "archived")
    assert all(c.document_status != "current" for c in chunks)


def test_saved_health_canada_html_to_crawler_to_chunker_preserves_dose_table(config, tokenizer):
    url = "https://www.canada.ca/en/health-canada/services/drugs-medical-devices/acetaminophen-and-children.html"
    body = (ROOT / "WebCrawler/tests/fixtures/health_canada_acetaminophen.html").read_bytes()
    response = HtmlResponse(url, request=Request(url), body=body, encoding="utf-8", headers={"Content-Type": "text/html; charset=utf-8"})
    document = next(iter(HealthCanadaSpider().parse(response)))
    result = chunk_document(document, config, tokenizer)
    assert not [i for i in result.issues if i.severity == "error"]
    assert audit([document], result.chunks, config, tokenizer)["passed"]
    table = next(c for c in result.chunks if c.chunk_type == "table" and "80 mg/mL" in c.text)
    assert "Weight kg" in table.text
    assert "every 4-6 hours" in table.text
    assert "do not give more than 5 doses in 24 hrs" in table.text
    assert "| 0-3 | 6-11 | 2-5.4 | 0.5 | 2.5 |" in table.text
    assert "Table 1 footnote *: Type of liquid form" in table.text
