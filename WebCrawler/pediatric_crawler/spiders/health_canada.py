import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from lxml import html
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

# Content blocks kept whole inside a section; other tags (div, section, ...)
# are treated as layout wrappers and walked into
BLOCK_TAGS = {
    "p", "ul", "ol", "dl", "table", "figure", "details", "blockquote",
    "pre", "aside", "h4", "h5", "h6",
}
BLOCK_XPATH = " or ".join(f"self::{tag}" for tag in sorted(BLOCK_TAGS | {"h2", "h3"}))

# canada.ca template parts inside <main> that aren't page content
BOILERPLATE = (
    ".//h1"  # page title, stored separately
    " | .//script | .//style | .//nav"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' pagedetails ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' gc-prtts ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' wb-share ')]"
)

# Table-of-contents sections
SKIP_HEADINGS = {"On this page", "Table of contents"}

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
    def block_text(element):
        """Readable text for one content block; lists and tables keep their structure."""
        def clean(el):
            return " ".join(" ".join(el.itertext()).split())

        if element.tag in ("ul", "ol"):
            return "\n".join("- " + clean(li) for li in element.xpath("./li"))
        if element.tag == "table" or element.xpath(".//table"):
            lines = [clean(c) for c in element.xpath(".//caption | .//summary")]
            for row in element.xpath(".//tr"):
                lines.append(" | ".join(clean(cell) for cell in row.xpath("./th | ./td")))
            return "\n".join(line for line in lines if line)
        return clean(element)

    @staticmethod
    def extract_sections(response):
        """
        Walk canada.ca's <main> in document order and split it into
        sections at h2/h3 headings. Same section fields as the CPS spider.
        """
        page = html.fromstring(response.text)
        main = next(iter(page.xpath('//main[@property="mainContentOfPage"] | //main')), None)
        if main is None:
            return []

        for element in main.xpath(BOILERPLATE):
            element.drop_tree()

        groups = []  # [heading, level, blocks]

        def walk(parent):
            for child in parent:
                if not isinstance(child.tag, str):  # comments, processing instructions
                    continue
                if child.tag in ("h2", "h3"):
                    groups.append([" ".join(child.text_content().split()), int(child.tag[1]), []])
                elif child.tag in BLOCK_TAGS or not child.xpath(f".//*[{BLOCK_XPATH}]"):
                    if not groups:
                        groups.append(["Introduction", 1, []])
                    groups[-1][2].append(child)
                else:
                    walk(child)  # layout wrapper (div, section, ...) around blocks

        walk(main)

        sections = []
        for heading, level, blocks in groups:
            if heading in SKIP_HEADINGS:
                continue
            content_text = "\n".join(
                text for text in (HealthCanadaSpider.block_text(b) for b in blocks) if text
            )
            if not content_text:
                continue
            sections.append({
                "heading": heading,
                "level": level,
                "content_xml": "<section>" + "".join(
                    html.tostring(b, encoding="unicode") for b in blocks
                ) + "</section>",
                "fallback_text": None,
                "extraction_method": "lxml",
                "extraction_success": True,
                "content_text": content_text,
            })
        return sections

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
    def extract_figures(response):
        """
        Extract images in the main content and their linked URLs.

        Does not download or interpret figure content.
        """
        figures = []
        seen = set()

        for image in response.xpath("//main//img[not(ancestor::*[contains(@class, 'pagedetails')])]"):
            image_url = image.attrib.get("src")
            if not image_url:
                continue
            image_url = response.urljoin(image_url)
            if image_url in seen:
                continue
            seen.add(image_url)

            parent_link = image.xpath("ancestor::a[1]/@href").get()
            figures.append({
                "image_url": image_url,
                "linked_url": response.urljoin(parent_link) if parent_link else None,
                "alt_text": image.attrib.get("alt", "").strip(),
            })
        return figures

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

        title = (response.css("h1::text").get() or response.css("title::text").get() or "").strip()
        canonical_url = response.urljoin(
            response.css('link[rel="canonical"]::attr(href)').get() or response.url
        )

        dates = self.extract_dates(response)
        sections = self.extract_sections(response)
        figures = self.extract_figures(response)

        yield {
            "record_type": "document",
            "source_id": source["source_id"],
            "publisher": source["publisher"],
            "source_url": canonical_url,
            "requested_url": response.url,
            "title": title,
            "document_type": self.classify_document(response.url),
            "published_at": dates["published_at"],
            "updated_at": dates["updated_at"],
            "reaffirmed_at": dates["reaffirmed_at"],
            "sections": sections,
            "section_count": len(sections),
            "extraction_method": "scrapy+lxml",
            "extraction_success": bool(sections) and all(
                section["extraction_success"] for section in sections
            ),
            "figures": figures,
            "figure_count": len(figures),
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "permission_status": source["permission_status"],
        }
