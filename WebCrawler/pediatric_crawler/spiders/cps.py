import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

import scrapy
from lxml import html

from pediatric_crawler.normalize import (
    build_document,
    extract_content,
    make_doc_id,
    page_language,
    normalize_pdf_url,
    is_pdf_url,
)
from pediatric_crawler.pdf import extract_pdf_document
from pediatric_crawler.source_registry import load_sources

# Remove page furniture before extracting sections, images, and references
BOILERPLATE = (
    ".//script | .//style | .//h1"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' hide-for-print ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' show-for-print ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' grid-x ')]"
    " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' cps-row ')]"
    " | .//a[contains(@href, '/test-your-knowledge')]"
)

SKIP_HEADING = re.compile(
    r"principal author|acknowledg|committee\b|conflict of interest|funding",
    re.IGNORECASE,
)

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
        self.seen_pdfs = set()

    async def start(self):
        for source in self.sources:
            if getattr(self, "source_id", None) and source["source_id"] != self.source_id:
                continue
            if source["permission_status"] not in {
                "approved_full_text", "metadata_only", "link_only"
            }:
                continue
            callback_name = self.CALLBACKS.get(source["source_id"])
            if callback_name is None:
                self.logger.warning("No parser for %s", source["source_id"])
                continue
            yield scrapy.Request(
                source["base_url"],
                callback=getattr(self, callback_name),
                cb_kwargs={"source": source},
            )

    @staticmethod
    def normalize_url(url):
        parts = urlsplit(url)
        tracking = {"fbclid", "gclid", "msclkid"}
        query = urlencode(sorted(
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_") and key.lower() not in tracking
        ))
        return urlunsplit((
            parts.scheme.lower(), parts.netloc.lower(),
            parts.path.rstrip("/") or "/", query, ""
        ))

    @staticmethod
    def is_allowed_url(url, source):
        parts = urlsplit(url)
        domains = {d.strip().lower() for d in source["allowed_domains"].split(";") if d.strip()}
        paths = [p.strip().rstrip("/") for p in source["allowed_paths"].split(";") if p.strip()]
        return (
            parts.scheme == "https"
            and parts.hostname in domains
            and any(parts.path == p or parts.path.startswith(p + "/") for p in paths)
        )

    def is_cps_html_url(self, url):
        parsed = urlparse(url)

        return (
            parsed.scheme == "https"
            and parsed.hostname == "cps.ca"
            and parsed.path.startswith("/en/")
            and not parsed.path.lower().endswith(
                (".pdf", ".jpg", ".jpeg", ".png", ".zip")
            )
        )

    @staticmethod
    def classify_document(url):
        path = urlsplit(url).path
        if path.startswith("/en/documents/position/"):
            return "position_statement"
        if path.startswith("/en/documents/practice-point/"):
            return "practice_point"
        return None
    
    def discover_links(self, response, source):
        for href in response.css("a[href]::attr(href)").getall():
            url = self.normalize_url(response.urljoin(href))
            if self.is_allowed_url(url, source):
                yield url

    def discover_tool_links(self, response):
        content = response.css(".main-body")
        if not content:
            self.logger.warning(
                "No main content found: %s",
                response.url,
            )
            return
        excluded_paths = (
            "/en/documents/",
            "/en/blog-blogue/",
            "/en/media/",
        )
        excluded_pages = {
            "/en",
            "/en/clinical",
        }
        for href in content.css("a[href]::attr(href)").getall():
            url = self.normalize_url(response.urljoin(href))
            if not url or not self.is_cps_html_url(url):
                continue
            path = urlparse(url).path.rstrip("/")
            if path in excluded_pages:
                continue
            if path.startswith(excluded_paths):
                continue
            yield url

    def request_document(self, url, source):
        # Discovery is internal; only parse_document yields exported items.
        if not self.classify_document(url):
            return None
        if source["permission_status"] != "approved_full_text":
            return None
        if url in self.seen_documents:
            return None
        self.seen_documents.add(url)
        document_source = source
        if source["source_id"] == "CPS_CURRENT":
            document_source = next(
                (
                    s for s in self.sources
                    if s["source_id"] == "CPS_DOCUMENTS"
                ),
                source,
            )
        return scrapy.Request(
            url,
            callback=self.parse_document,
            cb_kwargs={"source": document_source},
        )

    @staticmethod
    def extract_dates(response):
        def labelled_date(labels):
            for label in labels:
                value = response.xpath(
                    '//strong[contains(translate(normalize-space(.), '
                    '"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"), $label)]'
                    '/following-sibling::text()[1]',
                    label=label.lower(),
                ).get()
                if value:
                    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
                        try:
                            return datetime.strptime(value.strip(), fmt).date().isoformat()
                        except ValueError:
                            pass
            return None

        return {
            "published_at": labelled_date(["Posted:", "Published:"]),
            "updated_at": labelled_date(["Updated:", "Revised:"]),
            "reaffirmed_at": labelled_date(["Reaffirmed:"]),
        }

    @staticmethod
    def extract_page_content(response, doc_id, title, page_type, pdf_links=None, pdf_source_id=None):
        # Prefer the statement wrapper for clinical documents.
        wrapper = response.css(".statement-wrapper")

        if not wrapper:
            wrapper = response.css(".main-body")

        if not wrapper:
            return [], [], []

        root = html.fromstring(wrapper[0].get())
        skip_heading = lambda heading: False

        if page_type == "document":
            for element in root.xpath(BOILERPLATE):
                element.drop_tree()

            skip_heading = lambda heading: bool(
                SKIP_HEADING.search(heading)
            )

        elif page_type == "tool":
            for element in root.xpath(
                ".//script | .//style | .//h1"
                " | .//nav"
                " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' breadcrumbs ')]"
                " | .//*[contains(concat(' ', normalize-space(@class), ' '), ' breadcrumb ')]"
            ):
                element.drop_tree()
            # Remove interactive filter controls, but preserve screening tool cards.
            for element in root.cssselect(
                "[data-jplist-control], "
                "input, select, button, "
                "legend"
            ):
                element.drop_tree()
            if "/mental-health-screening-tools" in response.url:
                for label in root.cssselect("label"):
                    if label.cssselect(".tool_description"):
                        for description in label.cssselect(".tool_description"):
                            label.addprevious(description)
                    label.drop_tree()
            for heading in root.cssselect(".tool-container > .tool-heading"):
                heading.tag = "h3"

                link = heading.cssselect("a[href]")
                if not link:
                    continue

                link = link[0]
                url = response.urljoin(link.get("href"))
                full_name = link.cssselect("abbr[title]")

                name = (
                    full_name[0].get("title", "").strip()
                    if full_name
                    else heading.text_content().strip()
                )

                resource = html.Element("p")
                resource_link = html.Element("a", href=url)
                resource_link.text = f"Tool: {name}"
                resource.append(resource_link)

                heading.addnext(resource)
        else:
            raise ValueError(f"Unknown page type: {page_type}")

        return extract_content(
            root,
            doc_id,
            title,
            response.urljoin,
            skip_heading=skip_heading,
            pdf_links=pdf_links,
            pdf_source_id=pdf_source_id,
        )

    @staticmethod
    def is_error_page(response):
        title = (
            response.css("h1").xpath("normalize-space(.)").get()
            or ""
        ).strip().lower()

        return response.status != 200 or title in {
            "page not found",
            "404",
            "404 not found",
        }

    def parse_document(self, response, source):
        if not self.is_allowed_url(response.url, source):
            self.logger.warning("Document redirected outside allowed paths: %s", response.url)
            return
        if source["permission_status"] != "approved_full_text":
            return
        if self.is_error_page(response):
            self.logger.warning(
                "Skipping error page: %s", response.url
            )
            return
        title = (
            response.css("h1").xpath("normalize-space(.)").get()
            or response.css("title").xpath("normalize-space(.)").get()
            or ""
        ).strip()
        canonical_url = self.normalize_url(response.urljoin(
            response.css('link[rel="canonical"]::attr(href)').get() or response.url
        ))
        doc_id = make_doc_id(source["source_id"], canonical_url)
        pdf_links = []
        sections, images, references = self.extract_page_content(response, doc_id, title, page_type="document", pdf_links=pdf_links, pdf_source_id=source["source_id"])
        if not sections or not any(section["blocks"] for section in sections):
            self.logger.warning(
                "Skipping document with no extracted content: %s",
                response.url,
            )
            return
        yield build_document(
            doc_id=doc_id,
            source=source,
            canonical_url=canonical_url,
            requested_url=response.url,
            title=title,
            document_type=self.classify_document(response.url),
            language=page_language(response),
            dates=self.extract_dates(response),
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            sections=sections,
            images=images,
            references=references,
        )
        yield from self.schedule_pdfs(pdf_links, source)

    def parse_documents(self, response, source):
        for url in self.discover_links(response, source):
            request = self.request_document(url, source)
            if request is not None:
                yield request
            elif (
                urlsplit(url).path.startswith("/en/documents/authors-auteurs/")
                or urlsplit(url).path.startswith("/en/documents/statements-by-topic")
            ):
                yield scrapy.Request(
                    url, callback=self.parse_documents, cb_kwargs={"source": source}
                )

    def parse_current(self, response, source):
        for url in self.discover_links(response, source):
            if urlsplit(url).path.startswith("/en/documents/statements-by-date/P"):
                yield scrapy.Request(
                    url, callback=self.parse_current, cb_kwargs={"source": source}
                )
            else:
                request = self.request_document(url, source)
                if request is not None:
                    yield request

    def parse_tool(self, response, source, depth):
        if source["permission_status"] != "approved_full_text":
            return

        if self.is_error_page(response):
            self.logger.warning(
                "Skipping error page: %s", response.url
            )
            return

        title = (
            response.css("h1").xpath("normalize-space(.)").get()
            or response.css("title").xpath("normalize-space(.)").get()
            or ""
        ).strip()
        canonical_url = self.normalize_url(response.urljoin(
            response.css('link[rel="canonical"]::attr(href)').get()
            or response.url
        ))
        doc_id = make_doc_id(source["source_id"], canonical_url)
        pdf_links = []
        sections, images, references = self.extract_page_content(
            response, doc_id, title, page_type="tool", pdf_links=pdf_links, pdf_source_id=source["source_id"]
        )

        if sections and any(section["blocks"] for section in sections):
            yield build_document(
                doc_id=doc_id,
                source=source,
                canonical_url=canonical_url,
                requested_url=response.url,
                title=title,
                document_type="clinical_tool_resource",
                language=page_language(response),
                dates=self.extract_dates(response),
                retrieved_at=datetime.now(timezone.utc).isoformat(),
                sections=sections,
                images=images,
                references=references,
            )
            yield from self.schedule_pdfs(pdf_links, source)
        else:
            self.logger.warning(
                "No extractable content: %s", response.url
            )
        if depth >= 2:
            return
        for url in self.discover_tool_links(response):
            yield scrapy.Request(
                url,
                callback=self.parse_tool,
                cb_kwargs={
                    "source": source,
                    "depth": depth + 1,
                },
            )

    def parse_tools(self, response, source):
        self.logger.info("Tools homepage: %s", response.url)

        for url in self.discover_tool_links(response):
            yield scrapy.Request(
                url,
                callback=self.parse_tool,
                cb_kwargs={"source": source, "depth": 1},
            )

    def schedule_pdfs(self, pdf_links, source):
        for pdf_link in pdf_links:
            url = normalize_pdf_url(pdf_link["url"])
            title = pdf_link["title"]
            if not is_pdf_url(url) or url in self.seen_pdfs:
                continue

            self.seen_pdfs.add(url)

            yield scrapy.Request(
                url,
                callback=self.parse_pdf,
                cb_kwargs={
                    "source": source,
                    "canonical_pdf_url": url,
                    "title_hint": title,
                },
                meta={"allow_offsite": True},
            )


    def parse_pdf(self, response, source, canonical_pdf_url, title_hint):
        document = extract_pdf_document(
            response.body,
            canonical_pdf_url,
            source,
            requested_url=response.url,
            title_hint=title_hint,
        )

        if document:
            yield document
        else:
            self.logger.warning(
                "PDF extraction failed: %s", response.url
            )