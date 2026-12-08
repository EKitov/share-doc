import io
from collections.abc import Callable
from pathlib import Path

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.shared import Pt, RGBColor
from httpx import AsyncClient

from share_doc.core.exceptions import InvalidDocumentError
from share_doc.services.collaborative_docx import export_docx, import_docx


def test_word_snapshot_preserves_supported_content(tmp_path: Path) -> None:
    """ShareDoc imports ordered Word blocks and can export them at any time."""
    source = tmp_path / "Образец.docx"
    doc = Document()
    doc.add_heading("Отчёт", level=2)
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    title = paragraph.add_run("Жирный 😀")
    title.bold = True
    title.font.name = "Arial"
    title.font.size = Pt(14)
    title.font.color.rgb = RGBColor.from_string("CC2233")
    title.add_break()
    paragraph.add_run("Курсив").italic = True
    doc.add_paragraph("Пункт", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Ячейка"
    table.cell(0, 1).add_paragraph("Второй абзац").runs[0].underline = True
    doc.add_paragraph("После таблицы")
    doc.save(source)

    state = import_docx(source)
    exported = Document(io.BytesIO(export_docx(source, state)))
    assert exported.paragraphs[0].style.name == "Heading 2"
    assert exported.paragraphs[1].text == "Жирный 😀\nКурсив"
    assert exported.paragraphs[1].alignment == WD_ALIGN_PARAGRAPH.RIGHT
    runs = exported.paragraphs[1].runs
    assert runs[0].bold and runs[-1].italic
    assert runs[0].font.name == "Arial" and runs[0].font.size.pt == 14
    assert str(runs[0].font.color.rgb) == "CC2233"
    assert exported.paragraphs[2].style.name == "List Bullet"
    assert exported.tables[0].cell(0, 0).text == "Ячейка"
    assert exported.tables[0].cell(0, 1).paragraphs[1].runs[0].underline
    assert exported.element.body[-3].tag.endswith("}tbl")
    assert exported.paragraphs[-1].text == "После таблицы"


def test_word_with_manual_page_break_stays_in_legacy_editor(tmp_path: Path) -> None:
    """The owner keeps the original Word file when the import cannot represent its layout."""
    source = tmp_path / "Разрыв страницы.docx"
    doc = Document()
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    doc.save(source)
    with pytest.raises(InvalidDocumentError):
        import_docx(source)


async def test_collaboration_uses_shared_snapshot_for_download_and_copy(
    client: AsyncClient,
    user_payload_factory: Callable[..., dict[str, str]],
    docx_bytes_factory: Callable[..., bytes],
) -> None:
    """The owner can opt in, export the shared state and copy with existing access rules."""
    response = await client.post("/api/auth/register", json=user_payload_factory())
    assert response.status_code == 201
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    response = await client.post(
        "/api/documents/upload",
        files={"file": ("Общий.docx", docx_bytes_factory(paragraphs=["Общий текст"]), mime)},
    )
    assert response.status_code == 201
    document_id = response.json()["id"]
    path = f"/api/documents/{document_id}"

    heartbeat = await client.post(f"{path}/heartbeat")
    assert heartbeat.status_code == 204
    assert "X-ShareDoc-Collaborative" not in heartbeat.headers

    assert (await client.post(f"{path}/collaboration")).status_code == 204
    assert (await client.post(f"{path}/collaboration")).status_code == 204
    assert (await client.get(f"{path}/content")).status_code == 409
    page = await client.get(f"/documents/{document_id}")
    assert page.headers["Cache-Control"] == "no-store"
    assert 'data-collaborative="true"' in page.text
    heartbeat = await client.post(f"{path}/heartbeat")
    assert heartbeat.status_code == 204
    assert heartbeat.headers["X-ShareDoc-Collaborative"] == "true"

    exported = await client.get(f"{path}/download")
    assert exported.status_code == 200
    assert Document(io.BytesIO(exported.content)).paragraphs[1].text == "Общий текст"
    copied = await client.post(f"{path}/save-as", json={
        "new_title": "Копия", "paragraphs": ["Устаревший текст"], "inherit_access": True,
    })
    assert copied.status_code == 201
    copy = await client.get(f"/api/documents/{copied.json()['id']}/download")
    assert Document(io.BytesIO(copy.content)).paragraphs[1].text == "Общий текст"
