
import scrapy


class CpsSpider(scrapy.Spider):
    name = "cps"
    allowed_domains = ["cps.ca"]

    def parse(self, response):
        """
        Extract document links from a CPS listing page.
        """

        for link in response.css("a[href]"):
            href = link.attrib["href"]
            url = response.urljoin(href)

            # Only consider CPS document URLs
            if not url.startswith("https://cps.ca/en/documents/"):
                continue

            yield {
                "source_id": "CPS_STATEMENTS",
                "publisher": "Canadian Paediatric Society",
                "title": link.css("::text").get(default="").strip(),
                "source_url": url,
            }
