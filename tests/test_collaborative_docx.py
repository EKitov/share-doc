import io
from base64 import b64decode
from collections.abc import Callable
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.shared import Pt, RGBColor
from httpx import AsyncClient

from share_doc.core.security import create_access_token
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


def test_word_snapshot_preserves_manual_page_break(tmp_path: Path) -> None:
    """The Word template supplies the original page break on export."""
    source = tmp_path / "Разрыв страницы.docx"
    doc = Document()
    doc.add_paragraph("Начало").add_run().add_break(WD_BREAK.PAGE)
    doc.add_paragraph("Вторая страница")
    doc.save(source)
    exported = Document(io.BytesIO(export_docx(source, import_docx(source))))
    assert exported.element.body.xpath(".//w:br[@w:type='page']")
    assert [paragraph.text for paragraph in exported.paragraphs] == ["Начало", "Вторая страница"]


def test_word_snapshot_preserves_embedded_picture(tmp_path: Path) -> None:
    """The exported file retains the Word template's embedded image and relationship."""
    source = tmp_path / "Иллюстрация.docx"
    png = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
    )
    doc = Document()
    doc.add_paragraph("Иллюстрация").add_run().add_picture(io.BytesIO(png))
    doc.save(source)

    exported = Document(io.BytesIO(export_docx(source, import_docx(source))))
    assert exported.paragraphs[0].text == "Иллюстрация"
    assert len(exported.inline_shapes) == 1


async def test_collaboration_uses_shared_snapshot_for_download_and_copy(
    client: AsyncClient,
    user_payload_factory: Callable[..., dict[str, str]],
    docx_bytes_factory: Callable[..., bytes],
) -> None:
    """An invitee opens the live editor directly and the owner can export its state."""
    response = await client.post("/api/auth/register", json=user_payload_factory())
    assert response.status_code == 201
    owner_id = response.json()["user"]["id"]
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

    owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id)}"}
    for role in ("editor", "viewer"):
        account = user_payload_factory()
        registration = await client.post("/api/auth/register", json=account)
        assert registration.status_code == 201
        client.cookies.clear()
        grant = await client.post(
            f"{path}/access", json={"identifier": account["username"], "role": role},
            headers=owner_headers,
        )
        assert grant.status_code == 200
        user_id = registration.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {create_access_token(user_id)}"}
        page = await client.get(f"/documents/{document_id}", headers=headers)
        assert page.status_code == 200
        assert page.headers["Cache-Control"] == "no-store"
        assert 'data-collaborative="true"' in page.text
        assert f'data-can-edit="{str(role == "editor").lower()}"' in page.text
        assert (await client.get(f"{path}/content", headers=headers)).status_code == 409
        layout = await client.get(f"{path}/content?layout=true", headers=headers)
        assert layout.status_code == (200 if role == "editor" else 403)

    heartbeat = await client.post(f"{path}/heartbeat", headers=owner_headers)
    assert heartbeat.status_code == 204
    assert heartbeat.headers["X-ShareDoc-Collaborative"] == "true"

    exported = await client.get(f"{path}/download", headers=owner_headers)
    assert exported.status_code == 200
    assert Document(io.BytesIO(exported.content)).paragraphs[1].text == "Общий текст"
    copied = await client.post(
        f"{path}/save-as", headers=owner_headers, json={
            "new_title": "Копия", "paragraphs": ["Устаревший текст"], "inherit_access": True,
        },
    )
    assert copied.status_code == 201
    copy = await client.get(f"/api/documents/{copied.json()['id']}/download", headers=owner_headers)
    assert Document(io.BytesIO(copy.content)).paragraphs[1].text == "Общий текст"
