from urllib.parse import urljoin

from lxml import html

import pymupdf

from pediatric_crawler.normalize import (
    _pdf_plain_text,
    _pdf_tables,
    clean_pdf_text,
    clean_text,
    extract_content,
    make_doc_id,
)

BASE = "https://example.org/en/page.html"


def extract(markup, **kwargs):
    root = html.fromstring(f"<div>{markup}</div>")
    return extract_content(root, "doc", "Title", lambda href: urljoin(BASE, href), **kwargs)


def test_clean_text_repairs_encoding_and_whitespace():
    assert clean_text("Gort\x92s  Gouda​") == "Gort’s Gouda"


def test_doc_id_separates_pages_with_the_same_slug():
    first = make_doc_id("HC", "https://example.org/a/index.html")
    second = make_doc_id("HC", "https://example.org/b/index.html")

    assert first.startswith("hc:index:")
    assert first != second


def test_heading_paths_and_parents_follow_levels():
    sections, _, _ = extract(
        "<p>Intro</p><h2>A</h2><h3>B</h3><h4>C</h4><h3>D</h3><h2>E</h2>"
    )
    by_heading = {s["heading"]: s for s in sections}

    assert by_heading["Introduction"]["heading_path"] == ["Title"]
    assert by_heading["A"]["parent_section_id"] is None
    assert by_heading["C"]["heading_path"] == ["Title", "A", "B", "C"]
    assert by_heading["D"]["heading_path"] == ["Title", "A", "D"]
    assert by_heading["D"]["parent_section_id"] == by_heading["A"]["section_id"]
    assert by_heading["E"]["heading_path"] == ["Title", "E"]


def test_no_introduction_without_content_before_first_heading():
    sections, _, _ = extract("<h2>A</h2><p>Text</p>")

    assert [s["heading"] for s in sections] == ["A"]


def test_skipped_heading_drops_nested_sections():
    sections, _, _ = extract(
        "<h2>Keep</h2><p>1</p><h2>Drop</h2><p>2</p><h3>Nested</h3><p>3</p><h2>After</h2><p>4</p>",
        skip_heading=lambda heading: heading == "Drop",
    )

    assert [s["heading"] for s in sections] == ["Keep", "After"]


def test_references_survive_under_a_skipped_heading():
    sections, _, references = extract(
        "<h2>Committee</h2><p>Members</p><h3>References</h3>"
        "<ol><li>First.</li><li>Second.</li></ol><p>Disclaimer</p>",
        skip_heading=lambda heading: heading == "Committee",
    )

    assert sections == []
    assert references == ["First.", "Second."]


def test_superscripts_do_not_merge_into_numbers():
    sections, _, _ = extract(
        '<p>1.73 m<sup>2</sup> and 10 mg/kg<sup><a href="#fn1">1</a></sup> '
        'and study<sup>[<a href="#r2">2</a>]</sup> and drug<sup>†</sup></p>'
    )

    assert sections[0]["blocks"][0]["text"] == (
        "1.73 m^2 and 10 mg/kg[1] and study[2] and drug†"
    )


def test_line_breaks_keep_a_space():
    sections, _, _ = extract("<p>Funding<br>None declared</p>")

    assert sections[0]["blocks"][0]["text"] == "Funding None declared"


def test_lead_in_moves_onto_following_list_with_links():
    sections, _, _ = extract(
        '<p>See <a href="/rules.html">the rules</a>:</p><ul><li>one</li></ul>'
    )
    block = sections[0]["blocks"][0]

    assert block["type"] == "list"
    assert block["lead_in"] == "See the rules:"
    assert block["links"] == [
        {"text": "the rules", "url": "https://example.org/rules.html"}
    ]


def test_image_between_lead_in_and_list_does_not_separate_them():
    sections, images, _ = extract(
        '<p>Check for:</p><div><img src="/a.jpg" alt="A"></div><ul><li>one</li></ul>'
    )

    blocks = sections[0]["blocks"]
    assert [b["type"] for b in blocks] == ["image", "list"]
    assert blocks[0]["image_url"] == "https://example.org/a.jpg"
    assert blocks[1]["lead_in"] == "Check for:"
    assert images == [blocks[0]]


def test_nested_and_numbered_lists():
    sections, _, _ = extract(
        "<ol><li>one<ul><li>nested</li></ul></li><li>two</li></ol>"
    )

    assert sections[0]["blocks"][0]["text"] == "1. one\n  - nested\n2. two"


def test_table_expands_spans_and_escapes_pipes():
    sections, _, _ = extract(
        "<table><thead><tr><th rowspan='2'>Age</th><th colspan='2'>Weight</th></tr>"
        "<tr><th>lbs</th><th>kg</th></tr></thead><tbody>"
        "<tr><td rowspan='2'>a|b</td><td>1</td><td>2</td></tr>"
        "<tr><td>3</td><td>4</td></tr>"
        "<tr><td colspan='3'>Subheading</td></tr>"
        "</tbody></table>"
    )

    assert sections[0]["blocks"][0]["text"].splitlines() == [
        "| Age | Weight lbs | Weight kg |",
        "| --- | --- | --- |",
        "| a\\|b | 1 | 2 |",
        "| a\\|b | 3 | 4 |",
        "| Subheading |  |  |",
    ]


def test_callout_keeps_heading_and_list_in_one_block():
    sections, _, _ = extract(
        '<h2>A</h2><section class="alert alert-warning"><h3>Warning</h3>'
        "<p>Do not:</p><ul><li>shake</li></ul></section>"
    )

    assert [s["heading"] for s in sections] == ["A"]
    assert sections[0]["blocks"] == [
        {"type": "callout", "text": "Warning\nDo not:\n- shake"}
    ]


def test_images_are_blocks_in_page_order_with_description():
    sections, images, _ = extract(
        '<h2>A</h2><p>Before</p><figure><figcaption>Figure 1.</figcaption>'
        '<img src="/f.jpg" alt="Figure 1. Text version below.">'
        "<details><summary>Figure 1 - Text description</summary><p>A crib.</p></details>"
        '</figure><p>Between</p><a href="/big.pdf"><img src="/g.jpg" alt=" A cradle "></a>'
        '<img src="/f.jpg" alt="Duplicate"><img src="data:image/png;base64,AA==">'
        "<h2>B</h2><p>After</p>"
    )

    assert sections[0]["blocks"] == [
        {"type": "paragraph", "text": "Before"},
        {
            "type": "image",
            "image_id": "doc:img0",
            "image_url": "https://example.org/f.jpg",
            "linked_url": None,
            "alt_text": None,
            "caption": "Figure 1.",
            "text_description": "A crib.",
            "text_description_source": "publisher",
            "img_text": None,
        },
        {"type": "paragraph", "text": "Between"},
        {
            "type": "image",
            "image_id": "doc:img1",
            "image_url": "https://example.org/g.jpg",
            "linked_url": "https://example.org/big.pdf",
            "alt_text": "A cradle",
            "caption": None,
            "text_description": None,
            "text_description_source": None,
            "img_text": None,
        },
    ]
    assert sections[1]["blocks"] == [{"type": "paragraph", "text": "After"}]
    assert images == [sections[0]["blocks"][1], sections[0]["blocks"][3]]


def test_image_inside_paragraph_goes_after_it():
    sections, _, _ = extract('<p>Text <img src="/a.jpg"> more</p><p>Next</p>')

    assert [b["type"] for b in sections[0]["blocks"]] == ["paragraph", "image", "paragraph"]


def test_description_right_after_figure_attaches_to_it():
    sections, images, _ = extract(
        '<h2>A</h2><figure><img src="/f.jpg"></figure>'
        "<details><summary>Long description</summary><p>A chart.</p></details>"
    )

    assert images[0]["text_description"] == "A chart."
    assert [b["type"] for b in sections[0]["blocks"]] == ["image"]


def test_download_notices_are_removed():
    sections, images, _ = extract(
        '<figure><img src="/f.jpg"><figcaption><a href="/f.pdf">Download in PDF format</a>'
        "<br>(670 KB, 5 pages)</figcaption></figure><p>Body</p>"
    )

    assert images[0]["caption"] is None
    assert [b.get("text") for b in sections[0]["blocks"]] == [None, "Body"]


def _pdf_with_tables(*pages):
    """A PDF with one ruled table per page; each page is a list of rows."""
    doc = pymupdf.open()
    width, height, left, top = 150, 30, 50, 50
    for rows in pages:
        page = doc.new_page()
        columns, count = len(rows[0]), len(rows)
        for r in range(count + 1):
            page.draw_line((left, top + r * height), (left + columns * width, top + r * height))
        for c in range(columns + 1):
            page.draw_line((left + c * width, top), (left + c * width, top + count * height))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                page.insert_text((left + c * width + 5, top + r * height + 20), text, fontsize=10)
    return doc


def test_clean_pdf_text_repairs_ligatures_and_broken_glyphs():
    assert clean_pdf_text("AnƟbioƟc  oŌen  superﬁcial ﬂuctuant") == (
        "Antibiotic often superficial fluctuant"
    )


def test_pdf_tables_keep_spaces_and_repeat_header_on_continued_page():
    doc = _pdf_with_tables(
        [["Antibiotic", "Dose"], ["Amoxicillin", "50 mg/kg/day"]],
        [["Penicillin", "a|b dose"], ["Vancomycin", "60 mg/kg/day"]],
    )

    assert _pdf_tables(doc) == (
        "| Antibiotic | Dose |\n| --- | --- |\n| Amoxicillin | 50 mg/kg/day |\n\n"
        "| Antibiotic | Dose |\n| --- | --- |\n| Penicillin | a\\|b dose |\n"
        "| Vancomycin | 60 mg/kg/day |"
    )


def test_pdf_tables_keep_title_and_notes_around_them_in_order():
    doc = _pdf_with_tables([["Antibiotic", "Dose"], ["Amoxicillin", "50 mg/kg/day"]])
    page = doc[0]
    page.insert_text((50, 30), "Table 1. Antimicrobials", fontsize=10)
    page.insert_text((50, 150), "* Consult pharmacy.", fontsize=10)

    assert _pdf_tables(doc) == (
        "Table 1. Antimicrobials\n\n"
        "| Antibiotic | Dose |\n| --- | --- |\n| Amoxicillin | 50 mg/kg/day |\n\n"
        "* Consult pharmacy."
    )


def test_pdf_without_tables_falls_back_to_text_in_reading_order():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 200), "Second step", fontsize=10)
    page.insert_text((50, 100), "First step", fontsize=10)

    assert _pdf_tables(doc) is None
    assert _pdf_plain_text(doc) == "First step\nSecond step"
