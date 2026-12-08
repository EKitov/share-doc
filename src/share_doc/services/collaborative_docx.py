"""Import the supported Word content into Tiptap's Yjs fragment and export a snapshot."""

import io
import re
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from docx import Document as DocxDocument
from docx.document import Document as WordDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.hyperlink import Hyperlink
from docx.text.paragraph import Paragraph
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from share_doc.core.exceptions import InvalidDocumentError
from share_doc.services.docx_parser import _append_formatted_runs

ALIGNMENTS = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}
INLINE_MARKS = ("bold", "italic", "underline", "strike")
LIST_STYLES = {"bulletList": "List Bullet", "orderedList": "List Number"}
UNSUPPORTED = (
    "Этот файл содержит элементы, которые пока не поддерживаются в совместном режиме."
)


def _read_word(source: Path) -> WordDocument:
    try:
        return DocxDocument(str(source))
    except (PackageNotFoundError, BadZipFile, ValueError, OSError) as exc:
        raise InvalidDocumentError("Не удалось открыть исходный файл .docx.") from exc


def _import_paragraph(node: XmlElement, paragraph: Paragraph) -> None:
    alignment = next(
        (name for name, value in ALIGNMENTS.items() if value == paragraph.alignment), None
    )
    if alignment:
        node.attributes["textAlign"] = alignment
    previous: XmlText | None = None
    for part in paragraph.iter_inner_content():
        runs = part.runs if isinstance(part, Hyperlink) else [part]
        for run in runs:
            marks: dict[str, dict[str, str]] = {
                name: {} for name in INLINE_MARKS if getattr(run.font, name) is True
            }
            if isinstance(part, Hyperlink):
                if not part.url.startswith(("http://", "https://", "mailto:")):
                    raise InvalidDocumentError(UNSUPPORTED)
                marks["link"] = {"href": part.url}
            style = {}
            if run.font.name:
                style["fontFamily"] = run.font.name
            if run.font.size:
                style["fontSize"] = f"{run.font.size.pt:g}pt"
            if run.font.color.rgb:
                style["color"] = f"#{run.font.color.rgb}"
            if style:
                marks["textStyle"] = style

            for index, line in enumerate(run.text.split("\n")):
                if index:
                    node.children.append(XmlElement("hardBreak"))
                    previous = None
                if line:
                    if previous is None:
                        previous = XmlText()
                        node.children.append(previous)
                    previous.insert(len(previous), line, marks)


def _list_type(document: WordDocument, paragraph: Paragraph) -> str | None:
    numbers = paragraph._p.xpath("./w:pPr/w:numPr/w:numId/@w:val")
    if numbers and (num_id := int(numbers[0])):
        levels = paragraph._p.xpath("./w:pPr/w:numPr/w:ilvl/@w:val")
        if levels and levels[0] != "0":
            raise InvalidDocumentError(UNSUPPORTED)
        root = document.part.numbering_part.element
        abstract_ids = root.xpath(f"./w:num[@w:numId='{num_id}']/w:abstractNumId/@w:val")
        if abstract_ids:
            abstract_id = int(abstract_ids[0])
            formats = root.xpath(
                f"./w:abstractNum[@w:abstractNumId='{abstract_id}']"
                "/w:lvl[@w:ilvl='0']/w:numFmt/@w:val"
            )
            if formats and formats[0] in ("bullet", "decimal"):
                return "bulletList" if formats[0] == "bullet" else "orderedList"
        raise InvalidDocumentError(UNSUPPORTED)
    style = paragraph.style.name if paragraph.style else ""
    return next((tag for tag, name in LIST_STYLES.items() if style == name), None)


def _import_table(parent: XmlFragment, table: Table) -> None:
    if table._tbl.xpath(
        ".//w:tbl | .//w:vMerge | .//w:gridSpan | .//w:gridBefore | .//w:gridAfter"
    ):
        raise InvalidDocumentError(UNSUPPORTED)
    node = XmlElement("table")
    parent.children.append(node)
    for row in table.rows:
        row_node = XmlElement("tableRow")
        node.children.append(row_node)
        for cell in row.cells:
            cell_node = XmlElement("tableCell")
            row_node.children.append(cell_node)
            for paragraph in cell.paragraphs:
                paragraph_node = XmlElement("paragraph")
                cell_node.children.append(paragraph_node)
                _import_paragraph(paragraph_node, paragraph)


def import_docx(source: Path) -> bytes:
    """Initialize shared state once, preserving the original DOCX on disk."""
    document = _read_word(source)
    if document.element.body.xpath(
        ".//w:drawing | .//w:pict | .//w:object | .//w:fldSimple | .//w:instrText | .//w:sdt"
        " | .//w:ins | .//w:del | .//w:commentRangeStart | .//w:footnoteReference"
        " | .//w:endnoteReference | .//m:oMath | .//w:pPr/w:sectPr | .//w:altChunk"
        " | .//w:br[@w:type='page' or @w:type='column']"
    ):
        raise InvalidDocumentError(UNSUPPORTED)

    fragment = XmlFragment()
    shared = Doc({"default": fragment})
    current_list: XmlElement | None = None
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            _import_table(fragment, block)
            current_list = None
            continue

        style = block.style.name if block.style else ""
        heading = re.fullmatch(r"Heading ([1-3])", style)
        paragraph = XmlElement("heading" if heading else "paragraph")
        list_type = _list_type(document, block)
        if list_type:
            if current_list is None or current_list.tag != list_type:
                current_list = XmlElement(list_type)
                fragment.children.append(current_list)
            current_list.children.append(XmlElement("listItem", contents=[paragraph]))
        else:
            current_list = None
            fragment.children.append(paragraph)
        if heading:
            paragraph.attributes["level"] = int(heading[1])
        _import_paragraph(paragraph, block)

    if not len(fragment.children):
        fragment.children.append(XmlElement("paragraph"))
    return shared.get_update()


def _export_paragraph(target: Paragraph, source: XmlElement) -> None:
    alignment = source.attributes.get("textAlign")
    if isinstance(alignment, str) and alignment in ALIGNMENTS:
        target.alignment = ALIGNMENTS[alignment]
    for node in source.children:
        if isinstance(node, XmlElement) and node.tag == "hardBreak":
            target.add_run().add_break()
            continue
        if not isinstance(node, XmlText):
            raise InvalidDocumentError(UNSUPPORTED)
        for text, marks in node.diff():
            if not isinstance(text, str):
                raise InvalidDocumentError(UNSUPPORTED)
            marks = marks or {}
            run = {"text": text, **{name: name in marks for name in INLINE_MARKS}}
            style = marks.get("textStyle")
            style = style if isinstance(style, dict) else {}
            color = style.get("color")
            if isinstance(color, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                run["color"] = color
            if isinstance(font := style.get("fontFamily"), str):
                run["font"] = font
            size = re.fullmatch(r"(\d{1,3}(?:\.\d+)?)(pt|px)", str(style.get("fontSize")))
            if size:
                run["size"] = float(size[1]) * (0.75 if size[2] == "px" else 1)
            link = marks.get("link")
            if isinstance(link, dict):
                run["href"] = link.get("href")
            _append_formatted_runs(target, [run])


def _elements(parent: XmlElement | XmlFragment) -> list[XmlElement]:
    elements = []
    for node in parent.children:
        if not isinstance(node, XmlElement):
            raise InvalidDocumentError(UNSUPPORTED)
        elements.append(node)
    return elements


def _export_list(document: WordDocument, node: XmlElement, depth: int = 1) -> None:
    style = LIST_STYLES[str(node.tag)]
    if depth > 1:
        style += f" {min(depth, 3)}"
    for item in _elements(node):
        for index, block in enumerate(_elements(item)):
            if block.tag in LIST_STYLES:
                _export_list(document, block, depth + 1)
            elif block.tag in {"paragraph", "heading"}:
                paragraph = document.add_paragraph(style=style if index == 0 else None)
                _export_paragraph(paragraph, block)
            else:
                raise InvalidDocumentError(UNSUPPORTED)


def _export_table(document: WordDocument, node: XmlElement) -> None:
    rows = [_elements(row) for row in _elements(node)]
    columns = len(rows[0]) if rows else 0
    if not 0 < columns <= 63 or any(len(row) != columns for row in rows):
        raise InvalidDocumentError(UNSUPPORTED)
    table = document.add_table(rows=len(rows), cols=columns)
    table.style = "Table Grid"
    for row, source_row in zip(table.rows, rows, strict=True):
        for target, source in zip(row.cells, source_row, strict=True):
            for index, block in enumerate(_elements(source)):
                if block.tag not in {"paragraph", "heading"}:
                    raise InvalidDocumentError(UNSUPPORTED)
                paragraph = target.add_paragraph() if index else target.paragraphs[0]
                _export_paragraph(paragraph, block)


def export_docx(source: Path, state: bytes) -> bytes:
    """Serialize the committed shared snapshot to a new Word file."""
    shared: Doc[Any] = Doc()
    fragment = shared.get("default", type=XmlFragment)
    shared.apply_update(state)
    target = _read_word(source)
    target.element.body.clear_content()
    for node in _elements(fragment):
        if node.tag in {"paragraph", "heading"}:
            level = node.attributes.get("level")
            paragraph = target.add_paragraph()
            if node.tag == "heading" and level in (1, 2, 3):
                paragraph.style = f"Heading {int(level)}"
            _export_paragraph(paragraph, node)
        elif node.tag in LIST_STYLES:
            _export_list(target, node)
        elif node.tag == "table":
            _export_table(target, node)
        else:
            raise InvalidDocumentError(UNSUPPORTED)

    output = io.BytesIO()
    target.save(output)
    return output.getvalue()
