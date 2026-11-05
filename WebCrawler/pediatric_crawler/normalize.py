"""
Shared document format for all spiders.

Each spider finds its content root and removes site-specific boilerplate, then
`extract_content` turns that root into sections of typed blocks, with images as
blocks where they appear, plus a separate store for references.
`build_document` adds the metadata.
"""
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import io, requests
from PIL import Image
import pytesseract
import pymupdf

SCHEMA_VERSION = "1.0"

HEADING_TAGS = {"h2", "h3", "h4", "h5", "h6"}
LIST_TAGS = {"ul", "ol", "dl"}
# Kept whole inside a section. Other tags (div, section, aside, ...) are layout
# wrappers: we walk into them, or read them as text if they hold no blocks.
BLOCK_TAGS = {"p", "pre", "table", "figure"} | LIST_TAGS
BLOCK_XPATH = " or ".join(
    f"self::{tag}" for tag in sorted(BLOCK_TAGS | HEADING_TAGS | {"details"})
)
# Children that need a space around them when an element is read as one line.
SPACED_TAGS = BLOCK_TAGS | HEADING_TAGS | {
    "br", "div", "li", "dt", "dd", "td", "th", "tr", "caption", "summary",
}

REFERENCES_HEADING = re.compile(r"references?", re.IGNORECASE)
DOWNLOAD_NOTICE = re.compile(
    r"download\b.{0,80}\b(pdf|alternat\w+ format)\b.{0,60}", re.IGNORECASE
)
# Matches a details summary like "Figure 1 - Text description", and alt text that
# only points to one, like "Figure 1. Text version below."
TEXT_DESCRIPTION = re.compile(r"\b(text|long) (version|description)\b", re.IGNORECASE)

ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"))
# Windows-1252 bytes that were decoded as Latin-1, e.g. \x92 for an apostrophe.
MIS_DECODED = re.compile("[\x80-\x9f]") 
MIN_WORD_CONF = 60


def _fix_mis_decoded(match):
    return match.group().encode("latin-1").decode("cp1252", errors="ignore")


def clean_text(text):
    """Repair encoding damage, apply NFC, and collapse whitespace."""
    text = MIS_DECODED.sub(_fix_mis_decoded, text).translate(ZERO_WIDTH)
    return " ".join(unicodedata.normalize("NFC", text).split())


# PDF fonts that store letter pairs as single glyphs PyMuPDF can't map back.
# NFKC handles standard ligatures (ﬁ, ﬂ); these are font-specific (seen in CPS PDFs).
PDF_GLYPHS = str.maketrans({"Ɵ": "ti", "Ō": "ft"})


def clean_pdf_text(text):
    """clean_text, plus ligature and broken-glyph repair for PDF text."""
    return clean_text(unicodedata.normalize("NFKC", text or "").translate(PDF_GLYPHS))


def _pdf_cell(page, bbox):
    # Rebuilt from words: find_tables() drops the spaces inside cells.
    if bbox is None:  # covered by a merged cell
        return ""
    words = page.get_text("words", clip=pymupdf.Rect(bbox), sort=True)
    return clean_pdf_text(" ".join(word[4] for word in words)).replace("|", "\\|")


def _pdf_tables(doc):
    """
    Tables as Markdown together with the text around them (titles, notes,
    sources), in page order. None if the PDF has no tables.
    """
    parts, header, found_table = [], None, False
    for page in doc:
        items = []  # (top of item, text) so tables and text keep page order
        tables = page.find_tables().tables
        for table in tables:
            rows = [[_pdf_cell(page, cell) for cell in row.cells] for row in table.rows]
            rows = [row for row in rows if any(row)]
            if not rows:
                continue
            # Thick or doubled borders show up as thin columns with no text.
            keep = [i for i in range(len(rows[0])) if any(row[i] for row in rows)]
            rows = [[row[i] for i in keep] for row in rows]
            # A table continued from the previous page has no header of its own.
            if header and len(rows[0]) == len(header) and rows[0] != header:
                rows.insert(0, header)
            header = rows[0]
            lines = ["| " + " | ".join(row) + " |" for row in rows]
            lines.insert(1, "|" + " --- |" * len(header))
            items.append((table.bbox[1], "\n".join(lines)))
            found_table = True

        boxes = [pymupdf.Rect(table.bbox) for table in tables]
        for x0, y0, x1, y1, text, _, block_type in page.get_text("blocks", sort=True):
            if block_type != 0:  # image block
                continue
            if any(pymupdf.Rect(x0, y0, x1, y1).intersects(box) for box in boxes):
                continue  # already part of a table
            if text := clean_pdf_text(text):
                items.append((y0, text))

        parts.extend(text for _, text in sorted(items, key=lambda item: item[0]))
    return "\n\n".join(parts) if found_table else None


def _pdf_plain_text(doc):
    """Text in reading order (top to bottom), one cleaned line per line."""
    lines = (
        clean_pdf_text(line)
        for page in doc
        for line in page.get_text(sort=True).splitlines()
    )
    return "\n".join(line for line in lines if line) or None


def _tag(element):
    return element.tag.lower() if isinstance(element.tag, str) else ""


def _superscript(text, in_link):
    """
    Keep superscripts readable. Without this, 1.73 m<sup>2</sup> becomes "1.73 m2"
    and a footnote after "10 mg/kg" becomes "10 mg/kg1".
    """
    if not text.isdigit():
        return text
    return f"[{text}]" if in_link else f"^{text}"


def _pieces(element, skip=()):
    for child in element:
        tag = _tag(child)
        if tag and tag not in skip:
            spaced = tag in SPACED_TAGS
            if spaced:
                yield " "
            if tag == "sup":
                text = clean_text("".join(_pieces_with_text(child)))
                yield _superscript(text, bool(child.xpath(".//a")))
            else:
                yield from _pieces_with_text(child, skip)
            if spaced:
                yield " "
        if child.tail:
            yield child.tail


def _pieces_with_text(element, skip=()):
    if element.text:
        yield element.text
    yield from _pieces(element, skip)


def element_text(element, skip=()):
    """An element's text on one line. Tags in `skip` are left out."""
    return clean_text("".join(_pieces_with_text(element, skip)))


def _links(element, urljoin):
    links = []
    seen = set()
    for anchor in element.iter("a"):
        href = (anchor.get("href") or "").strip()
        text = element_text(anchor)
        if not text or not href or href.startswith("#"):
            continue
        url = urljoin(href)
        if urlsplit(url).scheme in ("http", "https") and (text, url) not in seen:
            seen.add((text, url))
            links.append({"text": text, "url": url})
    return links


def _block(block_type, text, source, urljoin, **fields):
    block = {"type": block_type, **fields, "text": text}
    links = _links(source, urljoin)
    if links:
        block["links"] = links
    return block


def _list_lines(element, depth=0):
    """A list as Markdown bullets, indented to preserve nesting."""
    indent = "  " * depth
    tag = _tag(element)

    if tag == "dl":
        lines = []
        for child in element:
            text = element_text(child, skip=LIST_TAGS)
            if _tag(child) == "dt" and text:
                lines.append(f"{indent}- {text}")
            elif _tag(child) == "dd" and text:
                if lines and lines[-1].startswith(f"{indent}- ") and not lines[-1].endswith(":"):
                    lines[-1] += ":"
                lines.append(f"{indent}  {text}")
        return lines

    lines = []
    number = int(element.get("start", 1)) if str(element.get("start", 1)).isdigit() else 1
    for item in element.xpath("./li"):
        marker = f"{number}." if tag == "ol" else "-"
        number += 1
        text = element_text(item, skip=LIST_TAGS)
        if text:
            lines.append(f"{indent}{marker} {text}")
        for nested in item.xpath(".//ul | .//ol | .//dl"):
            parents = nested.xpath("ancestor::li[1]")
            if parents and parents[0] is item:
                lines.extend(_list_lines(nested, depth + 1))
    return lines


def _table_grid(rows, width):
    """Expand rowspan/colspan so that every row can stand alone if split."""
    grid = []
    pending = {}  # column -> [rows left, text]
    for row in rows:
        if _is_full_width(row, width):  # a subheading row, not a value per column
            grid.append([element_text(row).replace("|", "\\|")] + [""] * (width - 1))
            continue

        values = []
        column = 0
        cells = [cell for cell in row if _tag(cell) in ("td", "th")]
        position = 0
        while position < len(cells) or column in pending:
            if column in pending:
                span = pending[column]
                values.append(span[1])
                span[0] -= 1
                if span[0] == 0:
                    del pending[column]
                column += 1
                continue
            cell = cells[position]
            position += 1
            text = element_text(cell).replace("|", "\\|")
            colspan = _span(cell, "colspan")
            rowspan = _span(cell, "rowspan")
            for _ in range(colspan):
                values.append(text)
                if rowspan > 1:
                    pending[column] = [rowspan - 1, text]
                column += 1
        grid.append(values)

    return [values + [""] * (width - len(values)) for values in grid]


def _span(cell, attribute):
    value = cell.get(attribute, "1")
    return max(int(value), 1) if value.isdigit() else 1


def _is_full_width(row, width):
    cells = [cell for cell in row if _tag(cell) in ("td", "th")]
    return width > 1 and len(cells) == 1 and _span(cells[0], "colspan") >= width


def _table_footnotes(element):
    footnotes = []
    for term in element.iter("dt"):
        definition = term.getnext()
        if definition is not None and _tag(definition) == "dd":
            footnotes.append(f"{element_text(term)}: {element_text(definition)}")
    if footnotes:
        return footnotes
    paragraphs = [element_text(p) for p in element.iter("p")]
    return [text for text in paragraphs if text] or [element_text(element)]


def _table_block(table, urljoin):
    """A table as Markdown, with its caption and footnotes in their own fields."""
    captions = table.xpath("./caption")
    caption = element_text(captions[0]) if captions else None

    footnotes = []
    for foot in table.xpath(".//tfoot"):
        footnotes.extend(_table_footnotes(foot))

    rows = [
        row for row in table.xpath(".//tr[not(ancestor::tfoot)]")
        if row.xpath("ancestor::table[1]")[0] is table
    ]
    width = max(
        (
            sum(_span(cell, "colspan") for cell in row if _tag(cell) in ("td", "th"))
            for row in rows
        ),
        default=0,
    )

    # Some tables put their title and notes in full-width rows (CPS does this).
    if rows and caption is None and _is_full_width(rows[0], width):
        caption = element_text(rows[0])
        rows = rows[1:]
    while rows and _is_full_width(rows[-1], width) and rows[-1].xpath(
        ".//*[contains(@class, 'footnote')]"
    ):
        footnotes = _table_footnotes(rows.pop()) + footnotes

    header_count = len(table.xpath(".//thead//tr"))
    if not header_count:
        for row in rows:
            cells = [cell for cell in row if _tag(cell) in ("td", "th")]
            if not cells or any(_tag(cell) != "th" for cell in cells):
                break
            header_count += 1
    header_count = header_count or 1

    grid = _table_grid(rows, width)
    lines = []
    if grid:
        # Join stacked header rows per column, e.g. "Weight" + "kg" -> "Weight kg".
        header = []
        for column in range(len(grid[0])):
            parts = []
            for values in grid[:header_count]:
                if values[column] and values[column] not in parts:
                    parts.append(values[column])
            header.append(" ".join(parts))
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + " --- |" * len(header))
        lines.extend("| " + " | ".join(values) + " |" for values in grid[header_count:])

    fields = {"caption": caption}
    if footnotes:
        fields["footnotes"] = footnotes
    return _block("table", "\n".join(lines), table, urljoin, **fields)


def _is_callout(element):
    classes = (element.get("class") or "").split()
    return any(name == "alert" or name.startswith("alert-") for name in classes)


class _Extractor:
    def __init__(self, doc_id, title, urljoin, skip_heading, pdf_links=None, pdf_source_id=None):
        self.doc_id = doc_id
        self.title = title
        self.urljoin = urljoin
        self.skip_heading = skip_heading
        self.sections = []
        self.images = []  # every image block, in page order
        self.references = []
        self.image_urls = set()
        self.path = []  # open headings: (level, heading, section_id)
        self.section = None
        self.skip_below = None  # level of the skipped heading we're inside
        self.in_references = False
        self.pdf_links = pdf_links
        self.pdf_source_id = pdf_source_id
        self.pdf_urls = set()
        self.image_pdf_alternatives = set()

    # Sections

    def open_section(self, heading, level):
        self.path = [entry for entry in self.path if entry[0] < level]
        section_id = f"s{len(self.sections)}"
        self.section = {
            "section_id": section_id,
            "order": len(self.sections),
            "level": level,
            "heading": heading,
            "heading_path": [self.title, *(entry[1] for entry in self.path), heading],
            "parent_section_id": self.path[-1][2] if self.path else None,
            "blocks": [],
        }
        self.sections.append(self.section)
        self.path.append((level, heading, section_id))

    def start_heading(self, element):
        heading = element_text(element)
        if not heading:
            return
        level = int(_tag(element)[1])

        # The reference list is kept even when it's nested under a skipped heading.
        if REFERENCES_HEADING.fullmatch(heading):
            self.in_references = True
            self.skip_below = level
            self.section = None
            return

        self.in_references = False
        if self.skip_below is not None and level > self.skip_below:
            return
        self.skip_below = None

        if self.skip_heading(heading):
            self.skip_below = level
            self.section = None
            return
        self.open_section(heading, level)

    @property
    def skipping(self):
        return self.skip_below is not None

    def current_section(self):
        if self.section is None:
            # Content before the first heading. "Introduction" is only a label,
            # so the heading path stops at the page title.
            self.section = {
                "section_id": f"s{len(self.sections)}",
                "order": len(self.sections),
                "level": 1,
                "heading": "Introduction",
                "heading_path": [self.title],
                "parent_section_id": None,
                "blocks": [],
            }
            self.sections.append(self.section)
        return self.section

    def add_blocks(self, *blocks):
        for block in blocks:
            self.current_section()["blocks"].append(block)

            if self.pdf_links is None or not self.pdf_source_id:
                continue

            if block.get("type") not in {
                "paragraph", "list", "table", "callout"
            }:
                continue

            for link in block.get("links", []):
                url = normalize_pdf_url(link["url"])

                if not is_pdf_url(url):
                    continue

                if url in self.image_pdf_alternatives:
                    continue

                linked_doc_id = make_pdf_doc_id(url)

                self.current_section()["blocks"].append({
                    "type": "document_link",
                    "text": link["text"],
                    "url": url,
                    "linked_doc_id": linked_doc_id,
                })

                if url not in self.pdf_urls:
                    self.pdf_urls.add(url)
                    self.pdf_links.append({
                        "url": url,
                        "title": link["text"],
                    })

    # PDF Links
    
    def add_pdf_link(self, anchor):
        href = anchor.get("href", "")
        url = self.urljoin(href)
        if not urlsplit(url).path.lower().endswith(".pdf"):
            return
        linked_doc_id = make_doc_id("PDF", url)
        self.add_blocks({
            "type": "document_link",
            "text": element_text(anchor),
            "url": url,
            "linked_doc_id": linked_doc_id,
        })
        if url not in self.pdf_urls:
            self.pdf_urls.add(url)
            self.pdf_links.append(url)
    
    # Images

    def ocr_image(self, url):
        try:
            img = Image.open(io.BytesIO(requests.get(url, timeout=30).content))
            
            # set background for pngs to be white
            img = img.convert("RGBA")
            background = Image.new("RGBA", img.size, "white")
            background.alpha_composite(img)            # transparent → white, not black
            img = background.convert("L")
            if img.width < 1000:
                img = img.resize((img.width * 3, img.height * 3), Image.LANCZOS)
            
            data = pytesseract.image_to_data(img, config="--psm 3", output_type=pytesseract.Output.DICT
        )
        except Exception as error:
            return None
        
        words = [(w, float(c)) for w, c in zip(data["text"], data["conf"])
            if w.strip() and float(c) >= 0]
        if not words or sum(c for _, c in words) / len(words) < MIN_WORD_CONF:
            return None
        
        kept = [w for w, c in words if c >= MIN_WORD_CONF]
        return " ".join(kept) if len(kept) >= 3 else None
    
    def pdf_img_text(self, url):
        """
        Text of a PDF version of an image: its tables as Markdown (like table
        blocks), otherwise its text in reading order. None if it can't be read.
        """
        try:
            data = requests.get(url, timeout=30).content
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception:
            return None
        with doc:
            return _pdf_tables(doc) or _pdf_plain_text(doc)

    def add_image(self, image, caption=None, text_description=None):
        source = (image.get("src") or "").strip()
        if not source or source.startswith("data:"):
            return None
        url = self.urljoin(source)
        if url in self.image_urls:
            return None
        self.image_urls.add(url)

        links = image.xpath("ancestor::a[1]/@href")
        alt_text = clean_text(image.get("alt") or "")
        if TEXT_DESCRIPTION.search(alt_text):
            alt_text = ""
        linked_url = self.urljoin(links[0]) if links else None
        
        img_text = None
        if linked_url and urlsplit(linked_url).path.lower().endswith(".pdf"):
            img_text = self.pdf_img_text(linked_url)
        if not img_text:
            img_text = self.ocr_image(url)

        block = {
            "type": "image",
            "image_id": f"{self.doc_id}:img{len(self.images)}",
            "image_url": url,
            "linked_url": linked_url,
            "alt_text": alt_text or None,
            "caption": caption,
            "text_description": text_description,
            "text_description_source": "publisher" if text_description else None,
            "img_text": img_text,
        }
        self.images.append(block)
        self.add_blocks(block)
        return block

    def add_images(self, element):
        for image in element.iter("img"):
            self.add_image(image)

    def add_figure(self, figure):
        captions = figure.xpath(".//figcaption")
        caption = element_text(captions[0]) if captions else ""
        if DOWNLOAD_NOTICE.fullmatch(caption):
            caption = ""

        descriptions = [
            element_text(details, skip={"summary"})
            for details in figure.xpath(".//details")
        ]
        description = " ".join(text for text in descriptions if text)

        tables = figure.xpath(".//table")
        for table in tables:
            block = _table_block(table, self.urljoin)
            block["caption"] = block["caption"] or caption or None
            self.add_blocks(block)

        images = list(figure.iter("img"))
        for image in images:
            self.add_image(
                image,
                caption=None if tables else caption or None,
                text_description=description or None,
            )
        if not tables and not images and caption:
            self.add_blocks(_block("paragraph", caption, figure, self.urljoin))

    def is_figure_description(self, details):
        summaries = details.xpath("./summary")
        return bool(
            summaries
            and self.images
            and self.section is not None
            and any(block is self.images[-1] for block in self.section["blocks"])
            and TEXT_DESCRIPTION.search(element_text(summaries[0]))
        )

    def attach_description(self, details):
        """Publishers often put a figure's text description right after it."""
        description = element_text(details, skip={"summary"})
        if description:
            self.images[-1]["text_description"] = description
            self.images[-1]["text_description_source"] = "publisher"

    # Blocks

    def blocks_for(self, element):
        tag = _tag(element)
        if tag == "table":
            return [_table_block(element, self.urljoin)]
        if tag in LIST_TAGS:
            text = "\n".join(_list_lines(element))
            return [_block("list", text, element, self.urljoin, lead_in=None)] if text else []

        text = element_text(element)
        if not text or DOWNLOAD_NOTICE.fullmatch(text):
            return []
        return [_block("paragraph", text, element, self.urljoin)]

    def add_callout(self, element):
        lines = []
        for child in element.iter():
            tag = _tag(child)
            if tag not in LIST_TAGS | HEADING_TAGS | {"p"}:
                continue
            if child.xpath("ancestor::ul | ancestor::ol | ancestor::dl"):
                continue
            if tag in LIST_TAGS:
                lines.extend(_list_lines(child))
            elif text := element_text(child):
                lines.append(text)
        text = "\n".join(lines) or element_text(element)
        if text:
            self.add_blocks(_block("callout", text, element, self.urljoin))
        self.add_images(element)

    def add_references(self, element):
        if _tag(element) in ("ol", "ul"):
            self.references.extend(
                text for item in element.xpath("./li") if (text := element_text(item))
            )
        else:
            for nested in element.xpath(".//ol | .//ul"):
                self.add_references(nested)

    def add_loose_text(self, text):
        """Text sitting directly inside a wrapper, outside any block."""
        if self.skipping or self.in_references:
            return
        text = clean_text(text or "")
        if text:
            self.add_blocks({"type": "paragraph", "text": text})

    # Walking

    def walk(self, parent):
        self.add_loose_text(parent.text)
        for child in parent:
            self.visit(child)
            self.add_loose_text(child.tail)

    def visit(self, element):
        tag = _tag(element)
        if not tag:  # comments and processing instructions
            return
        if tag in HEADING_TAGS:
            self.start_heading(element)
            return

        if self.in_references:
            self.add_references(element)
            return
        if self.skipping:
            # A heading further down may still end the skipped part.
            if element.xpath(".//h2 | .//h3 | .//h4 | .//h5 | .//h6"):
                self.walk(element)
            return

        if _is_callout(element):
            self.add_callout(element)
        elif tag == "figure":
            self.add_figure(element)
        elif tag == "details" and self.is_figure_description(element):
            self.attach_description(element)
        elif tag in BLOCK_TAGS:
            self.add_blocks(*self.blocks_for(element))
            self.add_images(element)
        elif element.xpath(f".//*[{BLOCK_XPATH}]"):
            self.walk(element)
        else:
            self.add_blocks(*self.blocks_for(element))
            self.add_images(element)


def _attach_lead_ins(sections):
    """
    Move a "...:" paragraph onto the list it introduces. Images between the
    two don't separate them; they stay where they are, before the list.
    """
    for section in sections:
        blocks = []
        for block in section["blocks"]:
            index = len(blocks) - 1
            while index >= 0 and blocks[index]["type"] == "image":
                index -= 1
            previous = blocks[index] if index >= 0 else None
            if (
                block["type"] == "list"
                and previous is not None
                and previous["type"] == "paragraph"
                and previous["text"].endswith(":")
            ):
                del blocks[index]
                block["lead_in"] = previous["text"]
                links = previous.get("links", []) + block.get("links", [])
                if links:
                    block["links"] = links
            blocks.append(block)
        section["blocks"] = blocks


def extract_content(root, doc_id, title, urljoin, skip_heading=lambda heading: False, pdf_links=None, pdf_source_id=None):
    """
    Turn a cleaned content root into (sections, images, references).

    Images are `image` blocks inside their sections. `images` lists those same
    blocks in page order, for callers that want them all at once.

    `skip_heading` drops a section and anything nested under it.
    """
    extractor = _Extractor(
        doc_id, title, urljoin, skip_heading,
        pdf_links=pdf_links,
        pdf_source_id=pdf_source_id,
    )

    # PDF alternatives linked directly from images are handled
    # by the existing image-processing pipeline.
    for anchor in root.xpath(".//a[@href][.//img]"):
        alternative = normalize_pdf_url(urljoin(anchor.get("href")))
        if is_pdf_url(alternative):
            extractor.image_pdf_alternatives.add(alternative)

    extractor.walk(root)
    _attach_lead_ins(extractor.sections)

    return extractor.sections, extractor.images, extractor.references


def make_doc_id(source_id, canonical_url):
    """Readable, stable ID. The hash separates pages with the same slug."""
    path = urlsplit(canonical_url).path.rstrip("/")
    slug = re.sub(r"\.html?$", "", path.rsplit("/", 1)[-1]) or "index"
    digest = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:8]
    return f"{source_id.lower()}:{slug}:{digest}"


def make_pdf_doc_id(url):
    return make_doc_id("pdf", normalize_pdf_url(url))


def normalize_pdf_url(url):
    """Stable URL for a PDF: strip fragments and tracking parameters."""
    parts = urlsplit(url)
    tracking = {"fbclid", "gclid", "msclkid"}

    query = urlencode(sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
        and key.lower() not in tracking
    ))

    return urlunsplit((
        parts.scheme.lower(),
        parts.netloc.lower(),
        parts.path,
        query,
        "",
    ))


def is_pdf_url(url):
    parts = urlsplit(url)
    return (
        parts.scheme.lower() == "https"
        and parts.path.lower().endswith(".pdf")
    )


def page_language(response):
    language = response.xpath("/html/@lang").get()
    return language.split("-")[0].lower() if language else None


def build_document(
    *,
    doc_id,
    source,
    canonical_url,
    requested_url,
    title,
    document_type,
    language,
    dates,
    retrieved_at,
    sections,
    references,
    images=None,
    published_at_on_page=None,
):
    """
    Assemble the JSONL record. Every spider emits exactly these fields.

    `images` is accepted for older callers but not written: images are already
    blocks inside `sections`.
    """
    content = json.dumps(
        {"sections": sections, "references": references},
        ensure_ascii=False,
        sort_keys=True,
    )
    return {
        "record_type": "document",
        "doc_id": doc_id,
        "source_id": source["source_id"],
        "publisher": source["publisher"],
        "title": title,
        "canonical_url": canonical_url,
        "requested_url": requested_url,
        "document_type": document_type,
        "language": language,
        "published_at": dates["published_at"],
        "published_at_on_page": published_at_on_page,
        "updated_at": dates["updated_at"],
        "reaffirmed_at": dates["reaffirmed_at"],
        "retrieved_at": retrieved_at,
        "permission_status": source["permission_status"],
        "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "extraction_method": "lxml",
        "extraction_success": bool(sections),
        "schema_version": SCHEMA_VERSION,
        "references": references,
        "sections": sections,
    }
