# Pediatric Healthcare RAG System

## Abstract

**Healthcare professionals and consultants** rely on clinical guidelines, organizational policies, and government publications that are often distributed across multiple sources and updated as new research emerges, making it difficult to locate relevant information and stay up-to-date with evolving recommendations. This project aims to develop a **retrieval-augmented generation (RAG)** assistant that provides efficient, evidence-based access to current Canadian pediatric healthcare information.

Initially, we will develop a **Web Crawler** to collect **pediatric medical documents** from **authoritative Canadian medical sources**, including the Canadian Paediatric Society, Alberta Health Services, and Health Canada. Using our **Pediatric Healthcare RAG System**, collected documents will be parsed, cleaned, and divided into text chunks before being indexed using BM25 keyword search and embedding-based semantic search, combined through hybrid retrieval. Healthcare professionals and consultants will be able to submit pediatric healthcare questions through a Chat UI, receive evidence-based answers grounded in retrieved information, view supporting citations, and follow links to access the original medical documents. Users will be able to ask follow-up questions about previous responses, allowing them to explore pediatric healthcare topics in greater detail. Users will be able to view source information, including publication dates and issuing organizations, to assess the currency and credibility of retrieved evidence.

Using expert-reviewed **benchmark questions** and **evaluation framework**, the team will assess various metrics related to retrieval accuracy, answer correctness, citation support, and the handling of outdated or insufficient evidence. These evaluations will guide the development of a system that helps healthcare professionals efficiently access reliable, up-to-date information supported by authoritative sources.

## Experiments

The [30-question retrieval benchmark](benchmark30/RUNBOOK.md) groups its inputs, scripts, saved results, and local vector data under `benchmark30/`.
## Chunking

The `Chunking/` package consumes normalized crawler JSONL and produces source-traceable, token-bounded chunks, manifests, audit statistics, and an HTML preview. See [Chunking/README.md](Chunking/README.md) for installation, build/validate/inspect commands, tests, and current scope. Health Canada and CPS JSONL exports are supported.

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
scrapy crawl cps -O data/extracted/cps_5.jsonl -s CLOSESPIDER_ITEMCOUNT=5
```

If you care about the number of documents extracted: 
```bash
grep -c '"record_type": "document"' data/extracted/cps_5.jsonl
```
