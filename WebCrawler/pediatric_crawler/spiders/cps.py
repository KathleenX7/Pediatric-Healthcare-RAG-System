from urllib.parse import (
    parse_qsl,
    urlencode,
    urlsplit,
    urlunsplit,
)
import re
from datetime import datetime, timezone

import scrapy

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
    def extract_dates(response):
        """
        Extract CPS publication, revision, and reaffirmation dates.
        Return dates in YYYY-MM-DD format where possible.
        """
        from datetime import datetime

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
    def extract_sections(response):
        """
        Extract structured sections from a CPS document.

        Preserves headings, paragraphs, and individual list items.
        """
        wrapper = response.css(".statement-wrapper")

        if not wrapper:
            return []

        sections = []
        current_section = None

        for element in wrapper[0].xpath(
            ".//*[self::h2 or self::h3 or self::p "
            "or self::li]"
        ):
            tag = element.root.tag.lower()

            # Avoid processing nested content twice.
            if tag == "p" and element.xpath(
                "ancestor::li"
            ):
                continue

            # Ignore paragraphs in site boilerplate.
            classes = element.attrib.get("class", "")

            if "hide-for-print" in classes:
                continue

            text = element.xpath(
                "normalize-space(.)"
            ).get()

            if not text:
                continue

            if tag in ("h2", "h3"):
                current_section = {
                    "heading": text,
                    "level": int(tag[1]),
                    "blocks": [],
                }
                sections.append(current_section)
                continue

            if current_section is None:
                continue

            if tag == "li":
                # Skip nested list items here; we'll handle
                # hierarchical lists in a later refinement.
                if element.xpath("ancestor::li"):
                    continue

                block_type = "list_item"

            else:
                block_type = "paragraph"

            current_section["blocks"].append({
                "type": block_type,
                "text": text,
            })

        return sections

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
        Extract metadata from an individual CPS document.
        No full-text content is stored.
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
