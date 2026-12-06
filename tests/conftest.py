"""Pytest fixtures, testcontainers PostgreSQL setup, and fixture factories."""

import io
from collections.abc import AsyncGenerator, Callable, Generator
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.postgres import PostgresContainer

from share_doc.core.config import settings
from share_doc.db.base import Base
from share_doc.db.models import Role, RoleName
from share_doc.db.session import get_db_session
from share_doc.main import app


@pytest.fixture(scope="session")
def postgres_db_url() -> Generator[str, None, None]:
    """Spin up an isolated PostgreSQL container via testcontainers for integration tests."""
    try:
        container = PostgresContainer("postgres:16-alpine", driver="asyncpg")
        container.start()
    except Exception:
        # Fallback to configured database URL if Docker daemon is not running locally
        yield settings.database_url
        return

    try:
        yield container.get_connection_url()
    finally:
        container.stop()


@pytest.fixture()
async def db_session(postgres_db_url: str) -> AsyncGenerator[AsyncSession, None]:
    """Create a clean database schema, seed base roles, and yield an AsyncSession."""
    test_engine = create_async_engine(postgres_db_url, poolclass=NullPool)

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_maker() as session:
        existing = (await session.execute(select(Role))).scalars().all()
        if not existing:
            session.add_all(
                [
                    Role(name=RoleName.OWNER.value),
                    Role(name=RoleName.EDITOR.value),
                    Role(name=RoleName.VIEWER.value),
                ]
            )
            await session.commit()
        yield session

    await test_engine.dispose()


@pytest.fixture()
async def client(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[AsyncClient, None]:
    """Provide an asynchronous HTTP test client with isolated DB and temp storage."""
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path / "documents"))

    async def _override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_get_db_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture()
def docx_bytes_factory() -> Callable[..., bytes]:
    """Fixture factory that generates valid in-memory .docx binary payloads."""

    def _create_docx(
        heading: str = "Тестовый заголовок",
        paragraphs: list[str] | None = None,
        table_rows: list[list[str]] | None = None,
    ) -> bytes:
        doc = DocxDocument()
        if heading:
            doc.add_heading(heading, level=1)

        for p_text in paragraphs or ["Первый абзац документа.", "Второй абзац документа."]:
            doc.add_paragraph(p_text)

        if table_rows:
            cols_count = len(table_rows[0])
            table = doc.add_table(rows=len(table_rows), cols=cols_count)
            for r_idx, row in enumerate(table_rows):
                for c_idx, cell_value in enumerate(row):
                    table.rows[r_idx].cells[c_idx].text = cell_value

        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()

    return _create_docx


@pytest.fixture()
def user_payload_factory() -> Callable[..., dict[str, str]]:
    """Fixture factory that builds valid registration payloads for distinct test users."""
    counter = 0

    def _make_user(
        username: str | None = None,
        email: str | None = None,
        full_name: str = "Тестовый Пользователь",
        password: str = "SecretPass123",
    ) -> dict[str, str]:
        nonlocal counter
        counter += 1
        uname = username or f"user_{counter}"
        mail = email or f"{uname}@example.com"
        return {
            "username": uname,
            "email": mail,
            "full_name": full_name,
            "password": password,
        }

    return _make_user