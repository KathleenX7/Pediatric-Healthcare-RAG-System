import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import trafilatura
from scrapy.spiders import SitemapSpider

from pediatric_crawler.source_registry import load_sources

# Registry source_id -> sitemap. Path, publisher and permission come from
# source_registry.csv.
SITEMAPS = {
    "HC_PEDIATRIC": "https://www.canada.ca/en/health-canada.sitemap.xml",
    "PHAC_PEDIATRIC": "https://www.canada.ca/en/public-health.sitemap.xml",
}

# Matched against the URL path; canada.ca slugs are hyphen-separated, so \b
# splits words (e.g. "kids" matches, "kidney" doesn't).
PEDIATRIC_TERMS = re.compile(
    r"infant|bab(?:y|ies)|newborn|neonat|toddler|child|\bkids?\b|youth"
    r"|\bteens?\b|teenager|adolescen|\byoung\b|school|pregnan|breast-?feed"
    r"|p(?:a)?ediatric|\btoys?\b|\bcribs?\b|cradle|bassinet|playpen|playard"
    r"|stroller|car-seat|high-chair|pacifier|soother"
)

# Kept regardless of keywords: pediatric content whose URLs don't say so
INCLUDE_WHOLE = (
    "/en/public-health/services/canadian-immunization-guide",
    "/en/public-health/services/publications/healthy-living/canadian-immunization-guide-part-",
    "/en/public-health/services/immunization/vaccine-preventable-diseases/",
)

# Sections (relative to each source's allowed path) skipped even if they match:
# news, corporate reports, funding calls, consultations and video descriptions
EXCLUDE = (
    "news/",
    "corporate/",
    "programs/",
    "campaigns/",
    "services/video/",
    "services/funding-opportunities/",
)


class HealthCanadaSpider(SitemapSpider):
    name = "health_canada"
    allowed_domains = ["www.canada.ca"]

    def __init__(self, only=None, *args, **kwargs):
        """only: optional path prefix for test runs, e.g. -a only=/en/health-canada/services/safe-sleep/"""
        super().__init__(*args, **kwargs)
        self.only = only
        # allowed_paths (e.g. "/en/health-canada/") -> registry row
        self.sources = {
            row["allowed_paths"]: row
            for row in load_sources()
            if row["source_id"] in SITEMAPS and row["permission_status"] == "approved_full_text"
        }
        self.sitemap_urls = [SITEMAPS[row["source_id"]] for row in self.sources.values()]

    def source_for(self, path):
        return next((row for prefix, row in self.sources.items() if path.startswith(prefix)), None)

    def sitemap_filter(self, entries):
        for entry in entries:
            path = urlparse(entry["loc"]).path
            source = self.source_for(path)
            if source is None or (self.only and not path.startswith(self.only)):
                continue
            if path.removeprefix(source["allowed_paths"]).startswith(EXCLUDE):
                continue
            if path.startswith(INCLUDE_WHOLE) or PEDIATRIC_TERMS.search(path.lower()):
                yield entry

    def parse(self, response):
        source = self.source_for(urlparse(response.url).path)
        if source is None or b"text/html" not in response.headers.get("Content-Type", b""):
            return

        text = trafilatura.extract(response.text, include_tables=True) or ""

        def meta(name):
            return response.css(f'meta[name="{name}"]::attr(content)').get()

        yield {
            "source_id": source["source_id"],
            "source_url": response.url,
            "canonical_url": response.css('link[rel="canonical"]::attr(href)').get(),
            "title": (response.css("h1::text").get() or meta("dcterms.title") or "").strip(),
            "publisher": meta("dcterms.creator") or source["publisher"],
            "topic_tags": meta("dcterms.subject"),
            "published_date": meta("dcterms.issued"),
            "updated_date": meta("dcterms.modified"),
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "http_status": response.status,
            "permission_status": source["permission_status"],
            "extraction_method": "trafilatura",
            "extraction_version": trafilatura.__version__,
            "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "text": text,
        }
