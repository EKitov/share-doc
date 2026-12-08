import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
from pycrdt import (
    Awareness,
    Doc,
    Text,
    create_awareness_message,
    create_sync_message,
    create_update_message,
    handle_sync_message,
    read_message,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from share_doc.api import collaboration
from share_doc.core.exceptions import DocumentConflictError
from share_doc.core.security import create_access_token
from share_doc.db.models import Document, DocumentAccess, Role, User
from share_doc.main import app
from share_doc.schemas.document import SaveDocumentRequest
from share_doc.services.document import save_document_changes


async def test_websocket_merges_and_persists_edits(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two writers merge updates and a connected viewer cannot overwrite the result."""
    assert db_session.bind is not None
    monkeypatch.setattr(
        collaboration, "async_session_factory",
        async_sessionmaker(db_session.bind, expire_on_commit=False),
    )
    peers = {
        role: User(
            username=role, email=f"{role}@example.com", full_name=role, hashed_password="unused"
        )
        for role in ("owner", "editor", "viewer")
    }
    initial = Doc({"body": Text("Старт ")})
    document = Document(
        title="Тест.docx", file_path="test.docx", collaboration_state=initial.get_update()
    )
    db_session.add_all([document, *peers.values()])
    await db_session.flush()
    document_id = document.id
    roles = {role.name: role.id for role in (await db_session.scalars(select(Role))).all()}
    for role, user in peers.items():
        db_session.add(
            DocumentAccess(document_id=document_id, user_id=user.id, role_id=roles[role])
        )
    await db_session.commit()

    def headers(role: str) -> dict[str, str]:
        return {
            "Origin": "http://testserver",
            "Authorization": f"Bearer {create_access_token(peers[role].id)}",
        }

    alice = Doc({"body": Text()})
    bob = Doc({"body": Text()})
    viewer = Doc({"body": Text()})
    path = f"/ws/documents/{document_id}"

    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f"{path}?client=1", headers={"Origin": "http://testserver"}):
                pytest.fail("Unauthenticated connection was accepted")

        with (
            client.websocket_connect(
                f"{path}?client={alice.client_id}", headers=headers("owner")
            ) as left,
            client.websocket_connect(
                f"{path}?client={bob.client_id}", headers=headers("editor")
            ) as right,
            client.websocket_connect(
                f"{path}?client={viewer.client_id}", headers=headers("viewer")
            ) as read_only,
        ):
            for connection, replica in [(left, alice), (right, bob), (read_only, viewer)]:
                connection.receive_bytes()  # server state vector
                connection.send_bytes(create_sync_message(replica))
                handle_sync_message(connection.receive_bytes()[1:], replica)

            before_alice = alice.get_state()
            before_bob = bob.get_state()
            alice["body"] += "Алиса"
            bob["body"] += "Борис"
            left.send_bytes(create_update_message(alice.get_update(before_alice)))
            right.send_bytes(create_update_message(bob.get_update(before_bob)))
            handle_sync_message(left.receive_bytes()[1:], alice)
            handle_sync_message(right.receive_bytes()[1:], bob)
            for _ in range(2):
                handle_sync_message(read_only.receive_bytes()[1:], viewer)

            merged = str(alice["body"])
            assert merged == str(bob["body"]) == str(viewer["body"])
            assert "Алиса" in merged and "Борис" in merged
            left.send_bytes(b"\x04")
            assert left.receive_bytes() == b"\x04"

            alice_awareness = Awareness(alice)
            alice_awareness.set_local_state({
                "user": {"name": "Someone else"},
                "pointer": {"x": 0.25, "y": 0.75, "extra": "ignored"},
            })
            left.send_bytes(create_awareness_message(
                alice_awareness.encode_awareness_update([alice.client_id])
            ))
            bob_awareness = Awareness(bob)
            bob_awareness.apply_awareness_update(read_message(right.receive_bytes()[1:]), None)
            assert bob_awareness.states[alice.client_id]["user"]["name"] == "owner"
            assert bob_awareness.states[alice.client_id]["pointer"] == {"x": 0.25, "y": 0.75}
            read_only.receive_bytes()  # server-verified presence of the owner

            alice_awareness.set_local_state_field("pointer", {"x": 1.1, "y": 0.5})
            left.send_bytes(create_awareness_message(
                alice_awareness.encode_awareness_update([alice.client_id])
            ))
            bob_awareness.apply_awareness_update(read_message(right.receive_bytes()[1:]), None)
            assert "pointer" not in bob_awareness.states[alice.client_id]
            read_only.receive_bytes()

            viewer_awareness = Awareness(viewer)
            viewer_awareness.set_local_state({
                "pointer": {"x": 0.5, "y": 0.75},
                "cursor": {"anchor": 1},
            })
            read_only.send_bytes(create_awareness_message(
                viewer_awareness.encode_awareness_update([viewer.client_id])
            ))
            bob_awareness.apply_awareness_update(read_message(right.receive_bytes()[1:]), None)
            assert bob_awareness.states[viewer.client_id]["pointer"] == {"x": 0.5, "y": 0.75}
            assert "cursor" not in bob_awareness.states[viewer.client_id]

            before_viewer = viewer.get_state()
            viewer["body"] += "лишняя запись"
            read_only.send_bytes(create_update_message(viewer.get_update(before_viewer)))
            with pytest.raises(WebSocketDisconnect) as denied:
                read_only.receive_bytes()
            assert denied.value.code == 1008

    persisted = await db_session.scalar(
        select(Document.collaboration_state).where(Document.id == document_id)
    )
    assert persisted is not None
    restored = Doc({"body": Text()})
    restored.apply_update(persisted)
    assert str(restored["body"]) == merged
    with pytest.raises(DocumentConflictError):
        await save_document_changes(db_session, peers["owner"], document_id, SaveDocumentRequest())
