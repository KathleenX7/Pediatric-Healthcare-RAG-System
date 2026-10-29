from urllib.parse import (
    parse_qsl,
    urlencode,
    urlsplit,
    urlunsplit,
)
import re
from datetime import datetime, timezone

import scrapy
import trafilatura

from pediatric_crawler.source_registry import load_sources


class CpsSpider(scrapy.Spider):
    name = "cps"
    allowed_domains = ["cps.ca"]

    CALLBACKS = {
        "CPS_DOCUMENTS": "parse_documents",
        "CPS_CURRENT": "parse_current",
        "CPS_TOOLS": "parse_tools",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.sources = load_sources(
            publisher="Canadian Paediatric Society"
        )

        self.seen_documents = set()
        self.seen_discoveries = set()

        for source in self.sources:
            self.logger.info(
                "Loaded source: %s (%s) [%s]",
                source["source_id"],
                source["base_url"],
                source["permission_status"],
            )

    async def start(self):
        """
        Schedule requests only for sources explicitly approved
        for crawling.
        """
        for source in self.sources:
            source_id = source["source_id"]
            status = source["permission_status"]
            
            if status not in {
                "approved_full_text",
                "metadata_only",
                "link_only",
            }:
                self.logger.info(
                    "Skipping %s: permission status is %s",
                    source_id,
                    status,
                )
                continue

            callback_name = self.CALLBACKS.get(source_id)

            if callback_name is None:
                self.logger.warning(
                    "No parser configured for %s",
                    source_id,
                )
                continue
            
            callback = getattr(self, callback_name)

            yield scrapy.Request(
                url=source["base_url"],
                callback=callback,
                cb_kwargs={"source": source},
            )

    
    @staticmethod
    def extract_sections(response):
        """
        Split CPS article HTML by heading, then extract
        each section's content using Trafilatura.
        """
        from lxml import etree, html

        wrapper = response.css(".statement-wrapper")
        if not wrapper:
            return []

        sections = []
        current = None
        elements = []

        def save_section():
            if current is None or not elements:
                return

            section_html = "<article>" + "".join(
                html.tostring(el, encoding="unicode")
                for el in elements
            ) + "</article>"

            content_xml = trafilatura.extract(
                section_html,
                url=response.url,
                output_format="xml",
                include_comments=False,
                include_tables=True,
                include_links=True,
                favor_recall=True,
            )

            # Short sections may be rejected by Trafilatura.
            # Preserve the original HTML rather than lose content.
            current["content_xml"] = content_xml
            current["fallback_text"] = (
                CpsSpider.extract_fallback_text(section_html)
                if content_xml is None
                else None
            )
            current["extraction_method"] = (
                "trafilatura" if content_xml is not None else "lxml"
            )
            current["extraction_success"] = bool(
                content_xml or current["fallback_text"]
            )

            if content_xml:
                from lxml import etree

                root = etree.fromstring(content_xml.encode("utf-8"))
                current["content_text"] = " ".join(
                    text.strip()
                    for text in root.itertext()
                    if text.strip()
                )
            else:
                current["content_text"] = current["fallback_text"]

            sections.append(current)

        def start_section(heading, level):
            nonlocal current, elements
            save_section()
            current = {
                "heading": heading,
                "level": level,
            }
            elements = []

        for element in wrapper[0].xpath("./*"):
            tag = element.root.tag.lower()

            if tag in ("h2", "h3"):
                start_section(
                    element.xpath("normalize-space(.)").get(),
                    int(tag[1]),
                )
                continue

            # CPS sometimes nests introductory h3 headings
            # inside a div (e.g. Principal author(s), Abstract).
            nested_headings = element.xpath(
                "./h2 | ./h3 | .//h2 | .//h3"
            )

            if nested_headings:
                for heading in nested_headings:
                    heading_el = heading.root
                    start_section(
                        " ".join(heading_el.itertext()).strip(),
                        int(heading_el.tag[1]),
                    )

                    # Capture content following this heading
                    # within the same parent.
                    for sibling in heading_el.itersiblings():
                        if sibling.tag in ("h2", "h3"):
                            break
                        elements.append(sibling)

                continue

            if current is None:
                current = {
                    "heading": "Introduction",
                    "level": 1,
                }

            elements.append(element.root)

        save_section()
        return sections
    
    @staticmethod
    def extract_dates(response):
        """
        Extract CPS publication, revision, and reaffirmation dates.
        Return dates in YYYY-MM-DD format where possible.
        """

        def get_labelled_date(labels):
            for label in labels:
                value = response.xpath(
                    '//strong['
                    'contains(translate(normalize-space(.), '
                    '"ABCDEFGHIJKLMNOPQRSTUVWXYZ", '
                    '"abcdefghijklmnopqrstuvwxyz"), $label)'
                    ']/following-sibling::text()[1]',
                    label=label.lower(),
                ).get()

                if not value:
                    continue

                value = value.strip()

                for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
                    try:
                        return datetime.strptime(
                            value, fmt
                        ).date().isoformat()
                    except ValueError:
                        continue

            return None

        return {
            "published_at": get_labelled_date(
                ["Posted:", "Published:"]
            ),
            "updated_at": get_labelled_date(
                ["Updated:", "Revised:"]
            ),
            "reaffirmed_at": get_labelled_date(
                ["Reaffirmed:"]
            ),
        }
    
    @staticmethod
    def normalize_url(url):
        """
        Normalize URLs while preserving meaningful query parameters.
        Remove fragments and common tracking parameters.
        """
        parts = urlsplit(url)

        tracking_params = {
            "fbclid",
            "gclid",
            "msclkid",
        }

        query_params = [
            (key, value)
            for key, value in parse_qsl(
                parts.query, keep_blank_values=True
            )
            if not key.lower().startswith("utm_")
            and key.lower() not in tracking_params
        ]

        query = urlencode(sorted(query_params))

        return urlunsplit((
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            query,
            "",
        ))


    @staticmethod
    def is_allowed_url(url, source):
        """
        Restrict discovery to the registry's host and path.
        """
        parts = urlsplit(url)

        if parts.scheme != "https":
            return False

        allowed_domains = [
            domain.strip().lower()
            for domain in source["allowed_domains"].split(";")
            if domain.strip()
        ]

        allowed_paths = [
            path.strip()
            for path in source["allowed_paths"].split(";")
            if path.strip()
        ]

        if parts.hostname not in allowed_domains:
            return False

        return any(
            parts.path == path.rstrip("/")
            or parts.path.startswith(path.rstrip("/") + "/")
            for path in allowed_paths
        )

    
    @staticmethod
    def classify_document(url):
        """
        Identify CPS document types from their URL paths.
        Returns None for navigation and listing pages.
        """
        path = urlsplit(url).path

        if path.startswith("/en/documents/position/"):
            return "position_statement"

        if path.startswith("/en/documents/practice-point/"):
            return "practice_point"

        return None
    
    @staticmethod
    def classify_category(url, source_id):
        """
        Identify CPS category and listing pages.
        """
        path = urlsplit(url).path.rstrip("/")

        if source_id == "CPS_DOCUMENTS":
            if path.startswith("/en/documents/authors-auteurs/"):
                return "authoring_group"

            if path.startswith("/en/documents/statements-by-topic"):
                return "topic_listing"

        elif source_id == "CPS_TOOLS":
            if path.startswith("/en/tools-outils/"):
                return "clinical_tool_category"

        return None
    
    @staticmethod
    def extract_fallback_text(section_html):
        """
        Extract text from short sections that Trafilatura rejects.
        """
        from lxml import html

        root = html.fromstring(section_html)

        for element in root.xpath(
            ".//script | .//style | .//*[contains("
            "concat(' ', normalize-space(@class), ' '), "
            "' hide-for-print ')]"
        ):
            element.drop_tree()

        return root.text_content().strip()
    
    @staticmethod
    def extract_figures(response):
        """
        Extract linked figures and their image/PDF URLs.

        Does not download or interpret figure content.
        """
        wrapper = response.css(".statement-wrapper")

        if not wrapper:
            return []

        figures = []
        seen = set()

        for image in wrapper[0].css("img"):
            image_url = image.attrib.get("src")

            if not image_url:
                continue

            image_url = response.urljoin(image_url)

            if image_url in seen:
                continue

            seen.add(image_url)

            # Find a linked PDF or other full-size resource.
            parent_link = image.xpath("ancestor::a[1]/@href").get()

            linked_url = (
                response.urljoin(parent_link)
                if parent_link else None
            )

            figures.append({
                "image_url": image_url,
                "linked_url": linked_url,
                "alt_text": image.attrib.get("alt", "").strip(),
            })

        return figures

    def discover_links(self, response, source):
        """
        Extract candidate links from a listing page.
        """
        for link in response.css("a[href]"):
            href = link.attrib.get("href", "")
            url = self.normalize_url(response.urljoin(href))

            if not self.is_allowed_url(url, source):
                continue

            title = " ".join(link.css("::text").getall()).strip()

            yield {
                "url": url,
                "title": title,
            }

    
    def emit_document(self, link, source):
        """
        Create one discovery record per source/document pair.
        """
        url = link["url"]
        key = (source["source_id"], url)

        if key in self.seen_discoveries:
            return None

        self.seen_discoveries.add(key)

        return {
            "record_type": "discovery",
            "source_id": source["source_id"],
            "publisher": source["publisher"],
            "title": link["title"],
            "source_url": url,
            "document_type": self.classify_document(url),
            "permission_status": source["permission_status"],
        }

    
    def handle_document(self, link, source):
        """
        Record discovery and schedule metadata extraction
        only once per document.
        """
        url = link["url"]

        if not self.is_allowed_url(url, source):
            return

        document_type = self.classify_document(url)

        if document_type is None:
            return

        discovery = self.emit_document(link, source)

        if discovery:
            yield discovery

        # Link-only permission does not authorize
        # fetching individual document pages.
        if source["permission_status"] == "link_only":
            return

        if url in self.seen_documents:
            return

        self.seen_documents.add(url)

        yield scrapy.Request(
            url=url,
            callback=self.parse_document,
            cb_kwargs={"source": source},
        )
    
    
    def parse_document(self, response, source):
        """
        Extract metadata and structured full-text content
        from an individual CPS document.
        """
        if not self.is_allowed_url(response.url, source):
            self.logger.warning(
                "Skipping document outside allowed paths: %s",
                response.url,
            )
            return

        if source["permission_status"] != "approved_full_text":
            return
        
        title = (
            response.css("h1::text").get()
            or response.css("title::text").get()
            or ""
        ).strip()

        canonical_url = response.css(
            'link[rel="canonical"]::attr(href)'
        ).get()

        if canonical_url:
            canonical_url = response.urljoin(canonical_url)
        else:
            canonical_url = response.url

        canonical_url = self.normalize_url(canonical_url)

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
            "document_type": self.classify_document(
                response.url
            ),
            "published_at": dates["published_at"],
            "updated_at": dates["updated_at"],
            "reaffirmed_at": dates["reaffirmed_at"],
            "sections": sections,
            "section_count": len(sections),
            "extraction_method": "scrapy+trafilatura",
            "extraction_success": bool(sections) and all(
                section["extraction_success"]
                for section in sections
            ),
            "figures": figures,
            "figure_count": len(figures),
            "retrieved_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "permission_status": source["permission_status"],
        }
    
    def parse_documents(self, response, source):
        """
        Discover CPS documents and follow category pages.
        """
        for link in self.discover_links(response, source):
            url = link["url"]

            document_type = self.classify_document(url)

            if document_type:
                yield from self.handle_document(link, source)
                continue

            category_type = self.classify_category(
                url, source["source_id"]
            )

            if category_type:
                self.logger.info(
                    "Discovered %s: %s",
                    category_type,
                    url,
                )

                yield scrapy.Request(
                    url=url,
                    callback=self.parse_documents,
                    cb_kwargs={"source": source},
                )

    
    def parse_current(self, response, source):
        """
        Discover documents and pagination from the
        date-ordered CPS listing.
        """
        for link in self.discover_links(response, source):
            url = link["url"]
            path = urlsplit(url).path

            # Follow pagination pages
            if path.startswith(
                "/en/documents/statements-by-date/P"
            ):
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_current,
                    cb_kwargs={"source": source},
                )
                continue

            document_type = self.classify_document(url)

            if document_type:
                yield from self.handle_document(link, source)

    
    def parse_tools(self, response, source):
        """
        Discover CPS clinical tool category pages.

        Resource-level classification will be added later.
        """
        for link in self.discover_links(response, source):
            url = link["url"]

            if url == self.normalize_url(source["base_url"]):
                continue

            category_type = self.classify_category(
                url, source["source_id"]
            )

            if category_type:
                self.logger.info(
                    "Discovered clinical tools page: %s",
                    url,
                )

                yield {
                    "source_id": source["source_id"],
                    "publisher": source["publisher"],
                    "title": link["title"],
                    "source_url": url,
                    "record_type": "category_candidate",
                    "permission_status": source["permission_status"],
                }
