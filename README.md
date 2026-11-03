# Pediatric-Healthcare-RAG-System

## Get sample documents 
Command Format: 

```bash
scrapy crawl [source] -a only=[subpath] -O data/extracted/[name of file] -s CLOSESPIDER_ITEMCOUNT=[limit count]
```

The result isn't going to be exactly `CLOSESPIDER_ITEMCOUNT`. With basic testing, I'm getting 1 more than the number specified. 

If you care about the technical reason: the code stops scraping when it reaches `CLOSESPIDER_ITEMCOUNT` documents found. Thus, if it started parsing the `CLOSESPIDER_ITEMCOUNT + 1` document, it could finish processing before the program ends. 

Example for ~5 documents: 

```bash
cd WebCrawler
scrapy crawl health_canada -a only=/en/health-canada/ -O data/extracted/hc_5.jsonl -s CLOSESPIDER_ITEMCOUNT=5
scrapy crawl health_canada -a only=/en/public-health/ -O data/extracted/phac_5.jsonl -s CLOSESPIDER_ITEMCOUNT=5
```

If you care about the number of documents extracted: 
```bash
grep -c '"record_type": "document"' data/extracted/cps_5.jsonl
```