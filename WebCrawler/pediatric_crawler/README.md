# Web Crawler 
## Medical Sources

### Government of Canada: Health Canada and PHAC (`health_canada` spider)

| `source_id` | Publisher | Crawled path |
|---|---|---|
| `HC_PEDIATRIC` | Health Canada | `www.canada.ca/en/health-canada/` |
| `PHAC_PEDIATRIC` | Public Health Agency of Canada | `www.canada.ca/en/public-health/` |

- **Found through sitemaps, not by following links.** canada.ca publishes a sitemap for each
  department, and the spider reads it to get every page URL.
- **Pediatric pages are picked by URL only.** A page is kept if its path contains a pediatric
  term (`PEDIATRIC_TERMS`: infant, child, youth, pregnancy, crib, ...). This is fast, but it
  misses pediatric pages whose URLs don't say so.
  - `INCLUDE_WHOLE` keeps whole sections whatever their URLs say. It's currently empty, so the
    Canadian Immunization Guide and the vaccine-preventable disease pages are **not** crawled.
  - `EXCLUDE` skips news, corporate reports, programs, campaigns, videos and funding calls,
    even when they match a term. Without it, news releases fill small test crawls.
  - It can still let through non-clinical pages
- **Archived pages are crawled by default.** Some pages are titled `ARCHIVED - ...` and may be
  out of date. Set `INCLUDE_ARCHIVED = False` in `health_canada.py` to skip them.
- **Dates:** `published_at` and `updated_at` come from Dublin Core `<meta>` tags.
  `published_at_on_page` is the "Date published" printed on the page, which can differ from
  the meta date.

### Canadian Paediatric Society (`cps` spider)

| `source_id` | Start page | Content |
|---|---|---|
| `CPS_DOCUMENTS` | `cps.ca/en/documents` | Position statements and practice points |
| `CPS_CURRENT` | `cps.ca/en/documents/statements-by-date` | The same documents, listed by date |
| `CPS_TOOLS` | `cps.ca/en/tools-outils` | Clinical tools |

- **Found by following links from the listing pages.** `CPS_DOCUMENTS` and `CPS_CURRENT` list
  many of the same documents; each URL is only fetched once.
- **Document types come from the URL:** `/en/documents/position/` is a position statement and
  `/en/documents/practice-point/` is a practice point.
- **Dates:** the labels "Posted", "Updated"/"Revised" and "Reaffirmed" on the page. Reaffirmed
  dates matter: a reaffirmed older statement is still current guidance.
- **Skipped sections:** principal authors, acknowledgements, committee lists, conflicts of
  interest and funding (`SKIP_HEADING`).
- **References:** each statement's numbered reference list goes into `references`, so `[17]`
  in the text is `references[16]`.
- **Tables and figures are images.** CPS publishes most of them as `.jpg`/`.png` files, often
  with a PDF version linked from the image (`linked_url`).
  - When there's a PDF, its text is used, since it's more accurate than OCR.
  - CPS PDFs use a font that stores some letter pairs as single characters (`Ɵ` for "ti",
    `Ō` for "ft"). `clean_pdf_text` repairs them, but a few letters are lost for good, e.g.
    `hepa c` for "hepatic".

## Libraries

| Library | Used for |
|---|---|
| [Scrapy](https://docs.scrapy.org/) | Crawling: scheduling requests, throttling, retries, robots.txt, sitemaps (`SitemapSpider`) and writing JSONL (`-O`) |
| [lxml](https://lxml.de/) | Parsing HTML and turning it into sections and blocks (`normalize.py`) |
| [Requests](https://requests.readthedocs.io/) | Downloading images and PDFs for text extraction |
| [PyMuPDF](https://pymupdf.readthedocs.io/) | Reading the PDF versions of tables and figures (text and tables) |
| [pytesseract](https://github.com/madmaze/pytesseract) + [Pillow](https://pillow.readthedocs.io/) | OCR on images with no PDF version: Pillow prepares the image, Tesseract reads it |
| [pytest](https://docs.pytest.org/) | Tests (`tests/`), run offline on saved HTML |

### Why lxml instead of Beautiful Soup

Beautiful Soup is easier to start with, but lxml fits this crawler better:

- **Scrapy already uses it.** Scrapy's selectors are built on lxml, so it's installed anyway and
  `response.xpath(...)` and our code use the same parser.
- **XPath.** Most of the rules are XPath expressions, which Beautiful Soup doesn't support:
  boilerplate lists (`BOILERPLATE`), "the nearest link around this image"
  (`ancestor::a[1]/@href`) and "the text right after the 'Posted:' label"
  (`following-sibling::text()[1]`).
- **Removing elements without losing text.** `drop_tree()` removes an element but keeps the text
  that follows it (its `tail`). With Beautiful Soup's `decompose()`, that text has to be handled
  by hand.
- **Text and `tail`.** lxml separates an element's own text from the text after it, which
  `normalize.py` relies on to keep loose text in order (`walk`, `add_loose_text`).
- **Speed.** lxml is written in C and is much faster when parsing thousands of sitemap pages.

## Running Web Crawler
Command Format: 

```bash
scrapy crawl [spider] [filter] -O data/extracted/[file].jsonl -s CLOSESPIDER_ITEMCOUNT=[item_limit]
```

- `[spider]`: `health_canada` or `cps`
- `[filter]` (optional): limits what gets crawled. Each spider has its own:
  - `health_canada`: `-a only=[path prefix]`, e.g. `-a only=/en/health-canada/services/safe-sleep/`
  - `cps`: `-a source_id=[CPS_DOCUMENTS | CPS_CURRENT | CPS_TOOLS]`
- `-O` overwrites the output file (`-o` appends instead).
- `[item_limit]`: stop after about this many documents. The crawl usually returns a few more,
  because pages that are already downloading still finish.
  - Crawls are also capped at 20 pages by `CLOSESPIDER_PAGECOUNT` in `settings.py`. For a full crawl,
    add `-s CLOSESPIDER_ITEMCOUNT=0 -s CLOSESPIDER_PAGECOUNT=0`.

  
The result isn't going to be exactly `CLOSESPIDER_ITEMCOUNT`. With basic testing, I'm getting 1 more than the number specified. 

If you care about the technical reason: the code stops scraping when it reaches `CLOSESPIDER_ITEMCOUNT` documents found. Thus, if it started parsing the `CLOSESPIDER_ITEMCOUNT + 1` document, it could finish processing before the program ends. 

Example for ~5 documents: 

```bash
cd WebCrawler

scrapy crawl health_canada -a only=/en/health-canada/ -O data/extracted/hc_5.jsonl -s CLOSESPIDER_ITEMCOUNT=5

scrapy crawl cps -O data/extracted/cps_5.jsonl -s CLOSESPIDER_ITEMCOUNT=5
```

If you care about the number of documents extracted: 
```bash
grep -c '"record_type": "document"' data/extracted/cps_5.jsonl
```