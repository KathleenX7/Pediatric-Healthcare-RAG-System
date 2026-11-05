### Running Health Canada
```
cd WebCrawler
scrapy crawl health_canada -O data/extracted/health_canada.jsonl
```

### Running CPS
```
cd WebCrawler
scrapy crawl cps -O data/extracted/cps.jsonl
```

### Output format
Both spiders write one document per line, built by `normalize.py`. CPS also writes
`discovery` and `category_candidate` records, so filter on `record_type == "document"`.

```json
{
  "record_type": "document",
  "doc_id": "hc_pediatric:cribs-cradles-bassinets:fb08abce",
  "source_id": "HC_PEDIATRIC",
  "publisher": "Health Canada",
  "title": "Cribs, cradles and bassinets",
  "canonical_url": "https://www.canada.ca/...",
  "requested_url": "https://www.canada.ca/...",
  "document_type": "web_page",
  "language": "en",
  "published_at": "2011-11-15",
  "published_at_on_page": "2024-11-20",
  "updated_at": "2025-11-03",
  "reaffirmed_at": null,
  "retrieved_at": "2026-11-03T22:41:23+00:00",
  "permission_status": "approved_full_text",
  "content_sha256": "...",
  "extraction_method": "lxml",
  "extraction_success": true,
  "schema_version": "1.0",
  "references": [],
  "sections": [
    {
      "section_id": "s7",
      "order": 7,
      "level": 3,
      "heading": "Baby boxes",
      "heading_path": ["Cribs, cradles and bassinets", "Other products", "Baby boxes"],
      "parent_section_id": "s6",
      "blocks": [
        {"type": "paragraph", "text": "A baby box is..."},
        {
          "type": "image",
          "image_id": "hc_pediatric:cribs-cradles-bassinets:fb08abce:img2",
          "image_url": "https://www.canada.ca/.../fig1-en.jpg",
          "linked_url": null,
          "alt_text": null,
          "caption": "Figure 1.",
          "text_description": "A line drawing shows a bare crib...",
          "text_description_source": "publisher"
        },
        {"type": "list", "lead_in": "Also follow these guidelines:", "text": "- remove all items\n- ..."}
      ]
    }
  ]
}
```

- **Block types:** `paragraph`, `list`, `table`, `callout` and `image`. Text blocks can have `links`.
- **Tables:** `text` is Markdown, with `caption` and optional `footnotes` fields.
- **Images:** `image` blocks sit in `blocks` where they appear in the article. They have no
  `text` field; use `caption`, `alt_text` or `text_description`. An image inside a paragraph
  or list is placed right after that block.
- **References:** the source's reference list, in order, so `[17]` in the text is `references[16]`.
