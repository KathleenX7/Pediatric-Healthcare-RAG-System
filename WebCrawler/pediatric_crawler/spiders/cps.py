
import scrapy

from pediatric_crawler.source_registry import load_sources


class CpsSpider(scrapy.Spider):
    name = "cps"
    allowed_domains = ["cps.ca"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.sources = load_sources(
            publisher="Canadian Paediatric Society"
        )

        for source in self.sources:
            self.logger.info(
                "Loaded source: %s (%s) [%s]",
                source["source_id"],
                source["base_url"],
                source["permission_status"],
            )

    def start_requests(self):
        """
        Schedule requests only for sources explicitly approved
        for crawling.
        """
        for source in self.sources:
            if source["permission_status"] not in {
                "approved_full_text",
                "metadata_only",
                "link_only",
            }:
                self.logger.info(
                    "Skipping %s: permission status is %s",
                    source["source_id"],
                    source["permission_status"],
                )
                continue

            yield scrapy.Request(
                url=source["base_url"],
                callback=self.parse,
                cb_kwargs={"source": source},
            )

    def parse(self, response, source):
        """
        Placeholder for source-specific discovery logic.
        """
        self.logger.info(
            "Processing %s: %s",
            source["source_id"],
            response.url,
        )
