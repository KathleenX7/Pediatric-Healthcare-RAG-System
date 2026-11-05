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