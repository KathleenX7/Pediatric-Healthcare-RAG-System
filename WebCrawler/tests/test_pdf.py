import pymupdf
import pytest

from pediatric_crawler.pdf import extract_pdf_document


def _draw_table(page, edges, rows, divider):
    for y in edges:
        page.draw_line((30, y), (470, y))
    for x in (30, divider, 470):
        page.draw_line((x, edges[0]), (x, edges[-1]))
    for y, (left, right) in zip(edges, rows):
        page.insert_text((35, y + 13), left)
        page.insert_text((divider + 5, y + 13), right)


@pytest.mark.parametrize(
    ("first_row", "divider", "expected_rows"),
    [
        (("Step 1", "1 minute"), 250, ["| Preparation Step 1 | Wait for 1 minute |"]),
        (("EN", "FR"), 250, ["| Preparation | Wait for |"]),
        (("Next item", "Autre"), 250, ["| Preparation | Wait for |", "| Next item | Autre |"]),
        (("Step 1", "1 minute"), 270, None),
    ],
)
def test_ruled_table_across_page_break(first_row, divider, expected_rows):
    with pymupdf.open() as doc:
        _draw_table(doc.new_page(width=500, height=600), [100, 120, 495],
                    [("EN", "FR"), ("Preparation", "Wait for")], 250)
        _draw_table(doc.new_page(width=500, height=600), [85, 400, 430],
                    [first_row, ("Final note", "Note finale")], divider)
        result = extract_pdf_document(
            doc.tobytes(), "https://example.org/test.pdf",
            {"source_id": "test", "publisher": "Test", "permission_status": "test"},
        )

    tables = [block for section in result["sections"] for block in section["blocks"]
              if block["type"] == "table"]
    if expected_rows is None:
        assert [table["page"] for table in tables] == [1, 2]
        return

    assert len(tables) == 1
    assert tables[0]["page"] == 1
    assert tables[0]["page_end"] == 2
    assert tables[0]["text"].splitlines() == [
        "| EN | FR |", "| --- | --- |", *expected_rows, "| Final note | Note finale |",
    ]
