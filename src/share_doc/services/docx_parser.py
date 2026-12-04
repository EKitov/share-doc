"""Utilities for validating, reading, and generating first-page previews of DOCX files."""

import html
import io
import textwrap
import zipfile
from pathlib import Path

from docx import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from share_doc.core.exceptions import InvalidDocumentError
from share_doc.schemas.document import DocumentBlockSchema

ZIP_MAGIC_PREFIX = b"PK\x03\x04"


def validate_docx_bytes(content: bytes) -> None:
    """Validate that raw bytes represent a readable, non-corrupted DOCX archive.

    Args:
        content: Raw file bytes uploaded by the user.

    Raises:
        InvalidDocumentError: If the payload is not a valid DOCX document.
    """
    if not content.startswith(ZIP_MAGIC_PREFIX):
        raise InvalidDocumentError("Файл не является корректным документом .docx.")

    try:
        DocxDocument(io.BytesIO(content))
    except (PackageNotFoundError, zipfile.BadZipFile, ValueError, KeyError) as exc:
        raise InvalidDocumentError("Не удалось прочитать файл .docx (возможно, он повреждён).") from exc


def parse_docx_blocks(file_path: Path) -> list[DocumentBlockSchema]:
    """Parse a DOCX file into ordered blocks (headings, paragraphs, tables) for the reader.

    Args:
        file_path: Filesystem path to the .docx file.

    Returns:
        Ordered list of DocumentBlockSchema elements.

    Raises:
        InvalidDocumentError: If the file cannot be read or parsed.
    """
    if not file_path.is_file():
        raise InvalidDocumentError("Файл документа не найден на диске.")

    try:
        doc = DocxDocument(str(file_path))
    except (PackageNotFoundError, zipfile.BadZipFile, ValueError, OSError) as exc:
        raise InvalidDocumentError("Ошибка при чтении файла .docx.") from exc

    blocks: list[DocumentBlockSchema] = []
    body = doc.element.body

    for child in body.iterchildren():
        if isinstance(child, CT_P):
            paragraph = Paragraph(child, doc)
            text = paragraph.text.strip()
            if not text:
                continue

            style_name = (paragraph.style.name or "").lower() if paragraph.style else ""
            if "heading 1" in style_name or style_name == "title":
                kind = "heading1"
            elif "heading 2" in style_name:
                kind = "heading2"
            elif "heading 3" in style_name:
                kind = "heading3"
            else:
                kind = "paragraph"

            blocks.append(DocumentBlockSchema(kind=kind, text=text))

        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            rows: list[list[str]] = [
                [cell.text.strip() for cell in row.cells]
                for row in table.rows
            ]
            if rows:
                blocks.append(DocumentBlockSchema(kind="table", rows=rows))

    return blocks


def render_first_page_svg(file_path: Path) -> str:
    """Generate a crisp A4-style SVG thumbnail showing text from the document's first page.

    Args:
        file_path: Filesystem path to the .docx file.

    Returns:
        SVG markup string representing a miniature first page.
    """
    lines: list[tuple[str, bool]] = []  # (text, is_heading)

    try:
        blocks = parse_docx_blocks(file_path)
        for block in blocks:
            if len(lines) >= 16:
                break

            if block.kind.startswith("heading"):
                wrapped = textwrap.wrap(block.text, width=22) or [block.text[:22]]
                for w_line in wrapped[:2]:
                    lines.append((w_line, True))
            elif block.kind == "paragraph":
                wrapped = textwrap.wrap(block.text, width=28)
                for w_line in wrapped:
                    lines.append((w_line, False))
                    if len(lines) >= 16:
                        break
            elif block.kind == "table" and block.rows:
                summary = " | ".join(c for c in block.rows[0] if c)[:28]
                if summary:
                    lines.append((f"[Таблица] {summary}"[:28], False))
    except InvalidDocumentError:
        lines = []

    svg_lines: list[str] = []
    y_pos = 34
    if lines:
        for text_line, is_heading in lines[:15]:
            escaped = html.escape(text_line)
            if is_heading:
                svg_lines.append(
                    f'<text x="16" y="{y_pos}" font-size="8.5" font-weight="700" '
                    f'fill="#1f2937" font-family="Segoe UI, Arial, sans-serif">{escaped}</text>'
                )
                y_pos += 13
            else:
                svg_lines.append(
                    f'<text x="16" y="{y_pos}" font-size="6.8" fill="#4b5563" '
                    f'font-family="Segoe UI, Arial, sans-serif">{escaped}</text>'
                )
                y_pos += 10
            if y_pos > 186:
                break
    else:
        svg_lines.append(
            '<text x="80" y="106" text-anchor="middle" font-size="9" fill="#9ca3af" '
            'font-family="Segoe UI, Arial, sans-serif">Пустой документ</text>'
        )

    content_svg = "\n    ".join(svg_lines)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 208" width="160" height="208">
    <rect x="2" y="2" width="156" height="204" rx="6" fill="#ffffff" stroke="#d8dee6" stroke-width="1.5"/>
    <rect x="2" y="2" width="156" height="6" rx="3" fill="#2563eb"/>
    {content_svg}
    <rect x="108" y="182" width="40" height="16" rx="4" fill="#eff6ff" stroke="#bfdbfe" stroke-width="1"/>
    <text x="128" y="193" text-anchor="middle" font-size="7.5" font-weight="700"
          fill="#2563eb" font-family="Segoe UI, Arial, sans-serif">DOCX</text>
</svg>"""