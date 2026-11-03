import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from lxml import html
from scrapy.spiders import SitemapSpider

from pediatric_crawler.normalize import (
    build_document,
    extract_content,
    make_doc_id,
    page_language,
)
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

# canada.ca template parts inside <main> that aren't page content
BOILERPLATE = (
    ".//h1"  # page title, stored separately
    " | .//script | .//style | .//nav"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' pagedetails ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' gc-prtts ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' wb-share ')]"
    # Hidden screen-reader text and "return to footnote" links
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' wb-inv ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' fn-rtn ')]"
)

# Page details repeated at the top of many canada.ca pages
PAGE_LABEL = re.compile(r"(organization|date published)\s*:", re.IGNORECASE)
PAGE_DATE = re.compile(r"date published\s*:\s*(\d{4}-\d{2}-\d{2})", re.IGNORECASE)

# Navigation sections, not content
SKIP_HEADINGS = {"on this page", "table of contents", "related links"}

# (URL path marker, document_type), first match wins; otherwise "web_page"
DOCUMENT_TYPES = (
    ("/canadian-immunization-guide", "immunization_guide"),
    ("/public-health-notices/", "public_health_notice"),
    ("/national-advisory-committee-on-immunization-naci/", "advisory_committee_statement"),
    ("/consumer-product-safety/", "product_safety"),
    ("/drugs-health-products/", "drug_health_product_info"),
    ("/publications/", "publication"),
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

    @staticmethod
    def extract_document_content(response, doc_id, title):
        """
        Convert canada.ca's <main> to the shared format.
        Returns (sections, images, references, date printed on the page).
        """
        page = html.fromstring(response.text)
        main = next(iter(page.xpath('//main[@property="mainContentOfPage"] | //main')), None)
        if main is None:
            return [], [], [], None

        for element in main.xpath(BOILERPLATE):
            element.drop_tree()

        published_at_on_page = None
        for paragraph in main.xpath(".//p[strong]"):
            text = " ".join(paragraph.text_content().split())
            if PAGE_LABEL.match(text):
                if match := PAGE_DATE.match(text):
                    published_at_on_page = match.group(1)
                paragraph.drop_tree()

        sections, images, references = extract_content(
            main,
            doc_id,
            title,
            response.urljoin,
            skip_heading=lambda heading: heading.lower() in SKIP_HEADINGS,
        )
        return sections, images, references, published_at_on_page

    @staticmethod
    def extract_dates(response):
        """canada.ca pages carry dates in Dublin Core meta tags (YYYY-MM-DD)."""
        def meta(name):
            return response.css(f'meta[name="{name}"]::attr(content)').get()

        return {
            "published_at": meta("dcterms.issued"),
            "updated_at": meta("dcterms.modified"),
            "reaffirmed_at": None,
        }

    @staticmethod
    def classify_document(url):
        """Identify canada.ca document types from their URL paths."""
        path = urlparse(url).path
        for marker, document_type in DOCUMENT_TYPES:
            if marker in path:
                return document_type
        return "web_page"

    def parse(self, response):
        source = self.source_for(urlparse(response.url).path)
        if source is None or b"text/html" not in response.headers.get("Content-Type", b""):
            return

        title = (
            response.css("h1").xpath("normalize-space(.)").get()
            or response.css("title").xpath("normalize-space(.)").get()
            or ""
        ).strip()
        canonical_url = response.urljoin(
            response.css('link[rel="canonical"]::attr(href)').get() or response.url
        )

        doc_id = make_doc_id(source["source_id"], canonical_url)
        sections, images, references, published_at_on_page = self.extract_document_content(
            response, doc_id, title
        )

        yield build_document(
            doc_id=doc_id,
            source=source,
            canonical_url=canonical_url,
            requested_url=response.url,
            title=title,
            document_type=self.classify_document(response.url),
            language=page_language(response),
            dates=self.extract_dates(response),
            published_at_on_page=published_at_on_page,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            sections=sections,
            images=images,
            references=references,
        )
