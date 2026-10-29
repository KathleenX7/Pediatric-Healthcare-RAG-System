from urllib.parse import urlsplit, urlunsplit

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
    def normalize_url(url):
        """
        Remove fragments and query parameters for basic
        document URL deduplication.
        """
        parts = urlsplit(url)

        return urlunsplit((
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            "",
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
        Return one discovery record per unique document URL.
        """
        url = link["url"]

        if url in self.seen_documents:
            return None

        self.seen_documents.add(url)

        return {
            "source_id": source["source_id"],
            "publisher": source["publisher"],
            "source_type": source["source_type"],
            "title": link["title"],
            "source_url": url,
            "permission_status": source["permission_status"],
        }

    def parse_documents(self, response, source):
        """
        Discover CPS statements and practice points.
        """
        for link in self.discover_links(response, source):
            url = link["url"]

            # Don't emit listing pages as documents
            if "/statements-by-date" in url:
                continue

            if url == self.normalize_url(source["base_url"]):
                continue

            item = self.emit_document(link, source)

            if item:
                yield item

    def parse_current(self, response, source):
        """
        Discover date-ordered CPS statements and pagination.
        """
        for link in self.discover_links(response, source):
            url = link["url"]

            if "/statements-by-date/P" in url:
                yield scrapy.Request(
                    url=url,
                    callback=self.parse_current,
                    cb_kwargs={"source": source},
                )
                continue

            if "/statements-by-date" in url:
                continue

            item = self.emit_document(link, source)

            if item:
                yield item

    def parse_tools(self, response, source):
        """
        Discover links to CPS clinical tools.
        """
        for link in self.discover_links(response, source):
            url = link["url"]

            if url == self.normalize_url(source["base_url"]):
                continue

            item = self.emit_document(link, source)

            if item:
                yield item