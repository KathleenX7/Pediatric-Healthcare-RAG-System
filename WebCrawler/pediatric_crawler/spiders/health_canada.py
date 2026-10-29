import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import trafilatura
from scrapy.spiders import SitemapSpider

from pediatric_crawler.source_registry import load_sources

# Registry source_id -> sitemap. Domains, paths, publisher and permission
# come from source_registry.csv.
SITEMAPS = {
    "HC_PEDIATRIC": "https://www.canada.ca/en/health-canada.sitemap.xml",
    "PHAC_PEDIATRIC": "https://www.canada.ca/en/public-health.sitemap.xml",
}

# Only these sources may be crawled for full text
CRAWLABLE_STATUSES = {"approved_full_text"}


def split_list(value):
    """allowed_domains / allowed_paths may hold several values separated by ';'."""
    return [v.strip() for v in value.split(";") if v.strip()]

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

# Sections (under each source's allowed path) skipped even if they match:
# news, corporate reports, funding calls, consultations and video descriptions
EXCLUDE = (
    "/news/",
    "/corporate/",
    "/programs/",
    "/campaigns/",
    "/services/video/",
    "/services/funding-opportunities/",
)


class HealthCanadaSpider(SitemapSpider):
    name = "health_canada"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        registry = {row["source_id"]: row for row in load_sources()}

        self.sources = {}
        for source_id in SITEMAPS:
            row = registry[source_id]
            if row["permission_status"] not in CRAWLABLE_STATUSES:
                self.logger.warning("Skipping %s: permission_status is %s", source_id, row["permission_status"])
                continue
            self.sources[source_id] = row

        self.sitemap_urls = [SITEMAPS[source_id] for source_id in self.sources]
        self.allowed_domains = sorted({d for row in self.sources.values() for d in split_list(row["allowed_domains"])})
        # allowed path prefix -> source_id
        self.path_prefixes = {
            p.rstrip("/"): source_id
            for source_id, row in self.sources.items()
            for p in split_list(row["allowed_paths"])
        }

    def source_for(self, path):
        return next((sid for prefix, sid in self.path_prefixes.items() if path.startswith(prefix + "/")), None)

    def is_wanted(self, path):
        if self.source_for(path) is None:
            return False
        if any(path.startswith(prefix + section) for prefix in self.path_prefixes for section in EXCLUDE):
            return False
        return path.startswith(INCLUDE_WHOLE) or bool(PEDIATRIC_TERMS.search(path.lower()))

    def sitemap_filter(self, entries):
        for entry in entries:
            path = urlparse(entry["loc"]).path
            # Pass through nested sitemaps in case either file is a sitemap index
            if path.endswith(".xml") or self.is_wanted(path):
                yield entry

    def parse(self, response):
        if b"text/html" not in response.headers.get("Content-Type", b""):
            return

        source_id = self.source_for(urlparse(response.url).path)
        if source_id is None:
            return
        source = self.sources[source_id]
        text = trafilatura.extract(response.text, include_tables=True) or ""

        def meta(name):
            return response.css(f'meta[name="{name}"]::attr(content)').get()

        yield {
            "source_id": source_id,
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
