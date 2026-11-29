"""Code blocks keep their indentation and line breaks (PDF and DOCX)."""

from pathlib import Path

import docx
import pymupdf
import pytest
from docx.shared import Pt

from eventwise.extraction.code import guess_language
from eventwise.extraction.extract import extract_document
from eventwise.extraction.parsers.pdf import outline_by_page
from eventwise.indexing.units import build_units

CODE = [
    "def fib(n):",
    "    if n < 2:",
    "        return n",
    "    return fib(n - 1) + fib(n - 2)",
]


def make_code_pdf(path: Path, bookmarks: bool = True) -> Path:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Chapter 3. Recursion", fontname="helv", fontsize=18)
    page.insert_text((72, 110), "The classic recursive Fibonacci function is shown below.", fontname="helv",
                     fontsize=11)
    y = 140
    for line in CODE:
        page.insert_text((72, y), line, fontname="cour", fontsize=10)
        y += 13
    page.insert_text((72, y + 30), "It runs in exponential time because subproblems repeat.", fontname="helv",
                     fontsize=11)
    page2 = pdf.new_page()
    page2.insert_text((72, 72), "Chapter 4. Iteration", fontname="helv", fontsize=18)
    page2.insert_text((72, 110), "Loops avoid repeated work.", fontname="helv", fontsize=11)
    if bookmarks:
        pdf.set_toc([[1, "Chapter 3. Recursion", 1], [1, "Chapter 4. Iteration", 2]])
    pdf.save(path)
    return path


def make_code_docx(path: Path) -> Path:
    document = docx.Document()
    document.add_heading("Recursion", level=1)
    document.add_paragraph("The classic recursive Fibonacci function:")
    for line in CODE:
        run = document.add_paragraph().add_run(line)
        run.font.name = "Courier New"
        run.font.size = Pt(10)
    document.add_paragraph("It runs in exponential time.")
    document.save(path)
    return path


def test_pdf_code_block_preserves_indentation(tmp_path):
    doc = extract_document(make_code_pdf(tmp_path / "code.pdf"))
    codes = [e for e in doc.elements if e.kind == "code"]
    assert len(codes) == 1
    assert codes[0].text == "\n".join(CODE)
    assert codes[0].location["language"] == "python"
    prose = [e for e in doc.elements if e.kind == "text"]
    assert any("exponential time" in e.text for e in prose)


def test_pdf_bookmarks_become_outline(tmp_path):
    doc = extract_document(make_code_pdf(tmp_path / "code.pdf"))
    page2 = [e for e in doc.elements if e.page == 2]
    assert page2 and all(e.location["outline"] == ["Chapter 4. Iteration"] for e in page2)
    assert outline_by_page([{"level": 1, "title": "A", "page": 1}, {"level": 2, "title": "B", "page": 2}], 3) == {
        1: ["A"], 2: ["A", "B"], 3: ["A", "B"]}


def test_docx_code_paragraphs_merge_and_keep_whitespace(tmp_path):
    doc = extract_document(make_code_docx(tmp_path / "code.docx"))
    codes = [e for e in doc.elements if e.kind == "code"]
    assert len(codes) == 1
    assert codes[0].text == "\n".join(CODE)
    assert codes[0].section_path == ["Recursion"]


def test_code_units_keep_line_breaks(tmp_path):
    doc = extract_document(make_code_pdf(tmp_path / "code.pdf"))
    units = build_units(doc.to_dict())
    code_units = [u for u in units if u.kind == "code"]
    assert code_units and code_units[0].content == "\n".join(CODE)


def test_long_code_is_split_on_lines():
    lines = [f"    x{i} = compute({i})" for i in range(100)]
    element = {"element_id": "d:p1:c1", "kind": "code", "order": 0, "text": "\n".join(lines),
               "raw_text": "\n".join(lines), "page": 1, "section_path": [], "location": {}}
    units = build_units({"doc_id": "d" * 16, "doc_name": "x.pdf", "elements": [element], "status": "ok"})
    assert len(units) > 1
    assert all(u.content.split("\n")[0].startswith("    x") for u in units)


@pytest.mark.parametrize("code,language", [
    ("SELECT name FROM users WHERE id = 1;", "sql"),
    ("public static void main(String[] args) {\n  System.out.println(1);\n}", "java"),
    ("const add = (a, b) => a + b;\nconsole.log(add(1, 2));", "javascript"),
    ("#include <iostream>\nint main() { std::cout << 1; }", "cpp"),
    ("plain words without code", None),
])
def test_guess_language(code, language):
    assert guess_language(code) == language


def test_pdf_listing_keeps_import_line_separated_by_blank_line(tmp_path):
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Coroutines run on an event loop.", fontname="helv", fontsize=11)
    y = 100
    for line in ["import asyncio", "", "async def main():", "    await asyncio.sleep(1)", "", "asyncio.run(main())"]:
        page.insert_text((72, y), line, fontname="cour", fontsize=9.5)
        y += 13
    path = tmp_path / "listing.pdf"
    pdf.save(path)
    doc = extract_document(path)
    code = [e for e in doc.elements if e.kind == "code"]
    assert len(code) == 1
    assert code[0].text.startswith("import asyncio\n\nasync def main():\n    await asyncio.sleep(1)")
    assert not any(e.kind == "text" and "import asyncio" in e.text for e in doc.elements)
