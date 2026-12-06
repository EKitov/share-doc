"""Integration tests for FastAPI endpoints backed by PostgreSQL."""

from collections.abc import Callable

import pytest
from httpx import AsyncClient

from share_doc.core.config import settings
from share_doc.core.security import create_access_token


async def test_auth_registration_login_and_pages(
    client: AsyncClient,
    user_payload_factory: Callable[..., dict[str, str]],
) -> None:
    """Test user registration, duplicate prevention, login by username/email, and HTML routes."""
    # Неавторизованный переход на / редиректит на /login
    home_resp = await client.get("/", follow_redirects=False)
    assert home_resp.status_code == 302
    assert home_resp.headers["location"] == "/login"

    login_page_resp = await client.get("/login")
    assert login_page_resp.status_code == 200

    # Регистрация
    payload = user_payload_factory(username="alice_dev", email="alice@example.com")
    reg_resp = await client.post("/api/auth/register", json=payload)
    assert reg_resp.status_code == 201
    user_data = reg_resp.json()["user"]
    assert user_data["username"] == "alice_dev"
    assert user_data["avatar_letter"] == "A"

    # Повторная регистрация с тем же логином или почтой -> 409 Conflict
    dup_resp = await client.post("/api/auth/register", json=payload)
    assert dup_resp.status_code == 409

    # Авторизованный / возвращает 200, а /login редиректит на /
    authed_home = await client.get("/")
    assert authed_home.status_code == 200
    authed_login = await client.get("/login", follow_redirects=False)
    assert authed_login.status_code == 302

    # Проверка /api/auth/me через Bearer-заголовок
    bearer_token = create_access_token(user_data["id"])
    me_resp = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {bearer_token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alice@example.com"

    # Выход
    logout_resp = await client.post("/api/auth/logout")
    assert logout_resp.status_code == 200

    # Вход по почте и неверный пароль
    bad_login = await client.post(
        "/api/auth/login",
        json={"identifier": "alice@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401

    good_login = await client.post(
        "/api/auth/login",
        json={"identifier": "alice@example.com", "password": payload["password"]},
    )
    assert good_login.status_code == 200


async def test_document_upload_limits_with_monkeypatch(
    client: AsyncClient,
    user_payload_factory: Callable[..., dict[str, str]],
    docx_bytes_factory: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test upload validation and 413 size limit using monkeypatch."""
    await client.post("/api/auth/register", json=user_payload_factory(username="uploader"))

    # Загрузка не-.docx файла -> 400
    bad_resp = await client.post(
        "/api/documents/upload",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_resp.status_code == 400

    # Мокируем лимит размера файла до 64 байт -> 413 Request Entity Too Large
    monkeypatch.setattr(settings, "max_upload_size_bytes", 64)
    large_resp = await client.post(
        "/api/documents/upload",
        files={
            "file": (
                "big.docx",
                docx_bytes_factory(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert large_resp.status_code == 413


async def test_full_collaboration_lifecycle(
    client: AsyncClient,
    user_payload_factory: Callable[..., dict[str, str]],
    docx_bytes_factory: Callable[..., bytes],
) -> None:
    """Test upload, reader, editing, save, save-as, access matrix, notifications, and transfer."""
    owner_payload = user_payload_factory(username="owner_user", email="owner@example.com")
    collab_payload = user_payload_factory(username="collab_user", email="collab@example.com")

    # Регистрируем коллаборатора, затем владельца
    collab_reg = await client.post("/api/auth/register", json=collab_payload)
    collab_id = collab_reg.json()["user"]["id"]
    await client.post("/api/auth/logout")

    owner_reg = await client.post("/api/auth/register", json=owner_payload)
    owner_id = owner_reg.json()["user"]["id"]

    owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id)}"}
    collab_headers = {"Authorization": f"Bearer {create_access_token(collab_id)}"}
    client.cookies.clear()

    # 1. Владелец загружает .docx
    upload_resp = await client.post(
        "/api/documents/upload",
        headers=owner_headers,
        files={
            "file": (
                "Проект.docx",
                docx_bytes_factory(heading="План проекта", paragraphs=["Стартовый текст"]),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload_resp.status_code == 201
    doc_id = upload_resp.json()["id"]

    # 2. Превью, контент, читалка, пульс и поиск
    thumb_resp = await client.get(f"/api/documents/{doc_id}/thumbnail", headers=owner_headers)
    assert thumb_resp.status_code == 200
    assert "image/svg+xml" in thumb_resp.headers["content-type"]

    content_resp = await client.get(f"/api/documents/{doc_id}/content", headers=owner_headers)
    assert content_resp.status_code == 200

    reader_resp = await client.get(f"/documents/{doc_id}", headers=owner_headers)
    assert reader_resp.status_code == 200

    hb_resp = await client.post(f"/api/documents/{doc_id}/heartbeat", headers=owner_headers)
    assert hb_resp.status_code == 204

    list_resp = await client.get("/api/documents?search=Проект", headers=owner_headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()["my_files"]) == 1

    # 3. Поиск пользователя и выдача доступа (роль 'viewer')
    search_u = await client.get("/api/documents/users/search?q=collab", headers=owner_headers)
    assert search_u.status_code == 200
    assert len(search_u.json()) == 1

    grant_resp = await client.post(
        f"/api/documents/{doc_id}/access",
        headers=owner_headers,
        json={"identifier": "collab_user", "role": "viewer"},
    )
    assert grant_resp.status_code == 200
    assert len(grant_resp.json()["entries"]) == 2

    # 4. Зритель видит файл в разделе "Файлы owner_user", но не может сохранять или скачивать
    collab_list = await client.get("/api/documents", headers=collab_headers)
    shared_sections = collab_list.json()["shared_sections"]
    assert len(shared_sections) == 1
    assert shared_sections[0]["section_title"] == "Файлы owner_user"

    forbidden_save = await client.put(
        f"/api/documents/{doc_id}/save",
        headers=collab_headers,
        json={"paragraphs": ["Взлом"], "tables": []},
    )
    assert forbidden_save.status_code == 403

    forbidden_dl = await client.get(
        f"/api/documents/{doc_id}/download",
        headers=collab_headers,
    )
    assert forbidden_dl.status_code == 403

    # 5. Владелец меняет роль на 'editor' -> редактор сохраняет правки
    patch_role = await client.patch(
        f"/api/documents/{doc_id}/access/{collab_id}",
        headers=owner_headers,
        json={"role": "editor"},
    )
    assert patch_role.status_code == 200

    editor_save = await client.put(
        f"/api/documents/{doc_id}/save",
        headers=collab_headers,
        json={"paragraphs": ["План проекта", "Обновлённый редактором текст"], "tables": []},
    )
    assert editor_save.status_code == 200

    # 6. Владелец делает "Сохранить как..." с наследованием доступа
    save_as_resp = await client.post(
        f"/api/documents/{doc_id}/save-as",
        headers=owner_headers,
        json={
            "new_title": "Проект (копия).docx",
            "inherit_access": True,
            "paragraphs": ["План проекта", "Текст в копии"],
            "tables": [],
        },
    )
    assert save_as_resp.status_code == 201
    copy_doc_id = save_as_resp.json()["id"]

    # 7. Проверяем уведомления у коллаборатора и отмечаем прочитанными
    notifs_resp = await client.get("/api/notifications", headers=collab_headers)
    assert notifs_resp.status_code == 200
    assert notifs_resp.json()["unread_count"] >= 3

    read_all = await client.post("/api/notifications/read-all", headers=collab_headers)
    assert read_all.status_code == 204
    notifs_after = await client.get("/api/notifications", headers=collab_headers)
    assert notifs_after.json()["unread_count"] == 0

    # 8. Передача владения основным файлом коллаборатору
    transfer_resp = await client.post(
        f"/api/documents/{doc_id}/transfer-ownership",
        headers=owner_headers,
        json={"target_user_id": collab_id},
    )
    assert transfer_resp.status_code == 204

    # Теперь новый владелец может скачать файл, а старый владелец удаляет свою копию
    new_owner_dl = await client.get(f"/api/documents/{doc_id}/download", headers=collab_headers)
    assert new_owner_dl.status_code == 200

    del_resp = await client.delete(f"/api/documents/{copy_doc_id}", headers=owner_headers)
    assert del_resp.status_code == 204