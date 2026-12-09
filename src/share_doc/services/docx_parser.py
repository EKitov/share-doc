"""Utilities for validating, reading, and generating first-page previews of DOCX files."""

import difflib
import html
import io
import textwrap
import zipfile
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.shared import Pt, RGBColor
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
        msg = "Не удалось прочитать файл .docx (возможно, он повреждён)."
        raise InvalidDocumentError(msg) from exc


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
    lines: list[tuple[str, bool]] = []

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
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 208" '
        'width="160" height="208">\n'
        '    <rect x="2" y="2" width="156" height="204" rx="6" fill="#ffffff" '
        'stroke="#d8dee6" stroke-width="1.5"/>\n'
        '    <rect x="2" y="2" width="156" height="6" rx="3" fill="#2563eb"/>\n'
        f"    {content_svg}\n"
        '    <rect x="108" y="182" width="40" height="16" rx="4" fill="#eff6ff" '
        'stroke="#bfdbfe" stroke-width="1"/>\n'
        '    <text x="128" y="193" text-anchor="middle" font-size="7.5" '
        'font-weight="700" fill="#2563eb" '
        'font-family="Segoe UI, Arial, sans-serif">DOCX</text>\n'
        "</svg>"
    )


def _normalize_text(value: str) -> str:
    """Normalize non-breaking spaces and line endings for accurate text comparison."""
    return value.replace("\u00a0", " ").replace("\r\n", "\n")


def _paragraph_has_protected_xml(paragraph: Paragraph) -> bool:
    """Check if a paragraph contains embedded images, drawings, or page/section breaks."""
    protected_nodes = paragraph._p.xpath(
        ".//*[local-name()='drawing' or local-name()='pict' or local-name()='sectPr']"
    )
    return len(protected_nodes) > 0


def _update_paragraph_preserving_style(paragraph: Paragraph, new_text: str) -> None:
    """Replace paragraph text while preserving its paragraph style and first run formatting.

    Args:
        paragraph: Target python-docx Paragraph instance.
        new_text: New text string to write.
    """
    cleaned = _normalize_text(new_text)
    if _normalize_text(paragraph.text) == cleaned:
        return

    runs = paragraph.runs
    if runs:
        runs[0].text = cleaned
        for extra_run in runs[1:]:
            extra_run.text = ""
    else:
        paragraph.add_run(cleaned)


def _insert_paragraph_after(anchor: Paragraph, text: str) -> None:
    """Insert a new paragraph immediately after an anchor paragraph with the same style."""
    new_p = anchor.insert_paragraph_before(_normalize_text(text))
    if anchor.style is not None:
        try:
            new_p.style = anchor.style
        except (ValueError, KeyError):
            pass
    anchor._p.addnext(new_p._p)


def _formatted_value(spec: Any, key: str, default: Any = None) -> Any:
    """Read a formatting property from a Pydantic model or plain dictionary."""
    if isinstance(spec, dict):
        return spec.get(key, default)
    return getattr(spec, key, default)


def _append_formatted_runs(paragraph: Paragraph, run_specs: list[Any]) -> None:
    """Append styled text runs, including safe external hyperlinks, to a paragraph."""
    for spec in run_specs:
        text_value = str(_formatted_value(spec, "text", ""))
        if not text_value:
            continue

        run = paragraph.add_run(text_value)
        run.bold = bool(_formatted_value(spec, "bold", False))
        run.italic = bool(_formatted_value(spec, "italic", False))
        run.underline = bool(_formatted_value(spec, "underline", False))
        run.font.strike = bool(_formatted_value(spec, "strike", False))

        font_name = _formatted_value(spec, "font")
        if font_name:
            run.font.name = str(font_name)[:80]

        font_size = _formatted_value(spec, "size")
        if font_size is not None:
            run.font.size = Pt(max(6, min(float(font_size), 96)))

        color = _formatted_value(spec, "color")
        if color and len(str(color)) == 7 and str(color).startswith("#"):
            run.font.color.rgb = RGBColor.from_string(str(color)[1:].upper())

        highlight = _formatted_value(spec, "highlight")
        if highlight and len(str(highlight)) == 7 and str(highlight).startswith("#"):
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn

            shading = OxmlElement("w:shd")
            shading.set(qn("w:fill"), str(highlight)[1:].upper())
            run._element.get_or_add_rPr().append(shading)

        href = _formatted_value(spec, "href")
        if href and str(href).startswith(("https://", "http://", "mailto:")):
            from docx.opc.constants import RELATIONSHIP_TYPE as RT
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn

            relationship_id = paragraph.part.relate_to(
                str(href), RT.HYPERLINK, is_external=True
            )
            hyperlink = OxmlElement("w:hyperlink")
            hyperlink.set(qn("r:id"), relationship_id)
            run._r.getparent().remove(run._r)
            hyperlink.append(run._r)
            paragraph._p.append(hyperlink)


def apply_text_changes_to_docx(
    source_path: Path,
    target_path: Path,
    paragraphs: list[str],
    tables: list[list[list[str]]],
    formatted_paragraphs: list[list[Any]] | None = None,
    formatted_tables: list[list[list[list[Any]]]] | None = None,
    paragraph_alignments: list[str] | None = None,
    paragraph_styles: list[str] | None = None,
) -> None:
    """Apply edited paragraph and table text to a DOCX file while preserving Word styles.

    Args:
        source_path: Path to the original .docx file used as the style/layout template.
        target_path: Path where the updated .docx file will be saved.
        paragraphs: Ordered list of edited body paragraph strings.
        tables: Ordered 3D list of edited table cell strings (table -> row -> cell).

    Raises:
        InvalidDocumentError: If the source document cannot be read or saved.
    """
    if not source_path.is_file():
        raise InvalidDocumentError("Исходный файл документа не найден на диске.")

    try:
        source_bytes = source_path.read_bytes()
        doc = DocxDocument(io.BytesIO(source_bytes))
    except (PackageNotFoundError, zipfile.BadZipFile, ValueError, OSError) as exc:
        raise InvalidDocumentError("Не удалось открыть документ .docx для сохранения.") from exc

    body = doc.element.body

    for table_obj, new_rows in zip(doc.tables, tables, strict=False):
        for row_obj, new_row_cells in zip(table_obj.rows, new_rows, strict=False):
            unique_cells: list[Any] = []
            seen_tcs: set[object] = set()
            for cell in row_obj.cells:
                if cell._tc not in seen_tcs:
                    seen_tcs.add(cell._tc)
                    unique_cells.append(cell)

            for cell_obj, new_cell_text in zip(unique_cells, new_row_cells, strict=False):
                old_cell = _normalize_text(cell_obj.text.strip())
                new_cell = _normalize_text(new_cell_text.strip())
                if old_cell != new_cell:
                    if cell_obj.paragraphs:
                        _update_paragraph_preserving_style(
                            cell_obj.paragraphs[0],
                            new_cell_text,
                        )
                        for extra_p in cell_obj.paragraphs[1:]:
                            _update_paragraph_preserving_style(extra_p, "")
                    else:
                        cell_obj.text = _normalize_text(new_cell_text)

    doc_paragraphs = list(doc.paragraphs)
    old_texts = [_normalize_text(p.text) for p in doc_paragraphs]
    new_texts = [_normalize_text(t) for t in paragraphs]

    if not doc_paragraphs and new_texts:
        for text_item in new_texts:
            doc.add_paragraph(text_item)
    elif doc_paragraphs:
        matcher = difflib.SequenceMatcher(None, old_texts, new_texts)
        for tag, i1, i2, j1, j2 in reversed(matcher.get_opcodes()):
            if tag == "equal":
                continue

            if tag == "replace":
                old_slice = doc_paragraphs[i1:i2]
                new_slice = new_texts[j1:j2]
                common_len = min(len(old_slice), len(new_slice))

                for k in range(common_len):
                    _update_paragraph_preserving_style(old_slice[k], new_slice[k])

                if len(new_slice) > common_len:
                    anchor = old_slice[common_len - 1]
                    for extra_text in reversed(new_slice[common_len:]):
                        _insert_paragraph_after(anchor, extra_text)
                elif len(old_slice) > common_len:
                    for extra_p in old_slice[common_len:]:
                        if _paragraph_has_protected_xml(extra_p):
                            _update_paragraph_preserving_style(extra_p, "")
                        else:
                            body.remove(extra_p._p)

            elif tag == "insert":
                new_slice = new_texts[j1:j2]
                if i1 > 0:
                    anchor = doc_paragraphs[i1 - 1]
                    for extra_text in reversed(new_slice):
                        _insert_paragraph_after(anchor, extra_text)
                else:
                    first_p = doc_paragraphs[0]
                    for extra_text in new_slice:
                        inserted = first_p.insert_paragraph_before(extra_text)
                        if first_p.style is not None:
                            try:
                                inserted.style = first_p.style
                            except (ValueError, KeyError):
                                pass

            elif tag == "delete":
                for del_p in doc_paragraphs[i1:i2]:
                    if _paragraph_has_protected_xml(del_p):
                        _update_paragraph_preserving_style(del_p, "")
                    else:
                        body.remove(del_p._p)

    # Apply inline formatting after text reconciliation while preserving Word page breaks.
    if formatted_paragraphs:
        for paragraph, run_specs in zip(doc.paragraphs, formatted_paragraphs, strict=False):
            if run_specs:
                # Сохраняем все разрывы страниц и картинки внутри абзаца перед очисткой
                preserved_breaks = paragraph._p.xpath(
                    ".//*[local-name()='lastRenderedPageBreak' or "
                    "(local-name()='br' and @*[local-name()='type']='page')]"
                )
                paragraph.clear()
                _append_formatted_runs(paragraph, run_specs)
                if preserved_breaks:
                    target_run = (
                        paragraph.runs[0]._r
                        if paragraph.runs
                        else paragraph.add_run()._r
                    )
                    for br_node in reversed(preserved_breaks):
                        target_run.insert(0, br_node)

    alignment_values = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    }
    for paragraph, alignment in zip(doc.paragraphs, paragraph_alignments or [], strict=False):
        if alignment in alignment_values:
            paragraph.alignment = alignment_values[alignment]

    # Меняем стиль только если пользователь явно выбрал заголовок или список в панели,
    # не сбрасывая оригинальные стили абзацев Word на "Normal" ("p").
    style_values = {
        "h1": "Heading 1",
        "h2": "Heading 2",
        "h3": "Heading 3",
        "li-ul": "List Bullet",
        "li-ol": "List Number",
    }
    for paragraph, style_name in zip(doc.paragraphs, paragraph_styles or [], strict=False):
        if style_name in style_values:
            try:
                paragraph.style = style_values[style_name]
            except (KeyError, ValueError):
                pass

    if formatted_tables:
        for table_obj, formatted_rows in zip(doc.tables, formatted_tables, strict=False):
            for row_obj, formatted_cells in zip(table_obj.rows, formatted_rows, strict=False):
                unique_cells = []
                seen_tcs = set()
                for cell in row_obj.cells:
                    if cell._tc not in seen_tcs:
                        seen_tcs.add(cell._tc)
                        unique_cells.append(cell)
                for cell_obj, run_specs in zip(unique_cells, formatted_cells, strict=False):
                    if not run_specs:
                        continue
                    paragraph = (
                        cell_obj.paragraphs[0]
                        if cell_obj.paragraphs
                        else cell_obj.add_paragraph()
                    )
                    paragraph.clear()
                    _append_formatted_runs(paragraph, run_specs)
                    for extra_paragraph in cell_obj.paragraphs[1:]:
                        extra_paragraph.clear()

    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(target_path))
    except OSError as exc:
        raise InvalidDocumentError("Не удалось записать изменения в файл на диске.") from exc
