"""Authenticated Yjs sessions over the existing FastAPI WebSocket server."""

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pycrdt import (
    Awareness,
    Decoder,
    Doc,
    Encoder,
    YSyncMessageType,
    create_awareness_message,
    create_sync_message,
    create_update_message,
    handle_sync_message,
    read_message,
    write_message,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocketState

from share_doc.api.deps import get_optional_current_user
from share_doc.core.security import get_avatar_color
from share_doc.db.models import Document, DocumentAccess, Role
from share_doc.db.session import async_session_factory

router = APIRouter()


@dataclass(eq=False)
class Participant:
    """One connected tab with a server-verified identity."""

    socket: WebSocket
    user_id: int
    role: str
    profile: dict[str, int | str]
    awareness_id: int
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def close(self, code: int) -> None:
        """Close this connection once, even if a broadcast also detects the failure."""
        async with self.send_lock:
            if self.socket.application_state == WebSocketState.CONNECTED:
                try:
                    await self.socket.close(code=code)
                except (OSError, WebSocketDisconnect):
                    pass


@dataclass
class DocumentRoom:
    """Connected participants and transient cursor positions for one document."""

    awareness: Awareness = field(default_factory=lambda: Awareness(Doc()))
    participants: set[Participant] = field(default_factory=set)

    def __post_init__(self) -> None:
        """The server relays presence without appearing as an editor itself."""
        self.awareness.set_local_state(None)

    def update_presence(self, participant: Participant, payload: bytes) -> bytes | None:
        """Relay this tab's cursor and pointer with the verified account identity."""
        decoder = Decoder(payload)
        for _ in range(decoder.read_var_uint()):
            client_id = decoder.read_var_uint()
            clock = decoder.read_var_uint()
            raw_state = decoder.read_var_string()
            # y-websocket also relays states it received from other clients.
            if client_id != participant.awareness_id:
                continue
            state = json.loads(raw_state)
            if state is not None and not isinstance(state, dict):
                raise ValueError("Invalid awareness state")

            normalized: dict[str, Any] | None = None
            if state is not None:
                normalized = {"user": participant.profile}
                if participant.role in {"owner", "editor"}:
                    if isinstance(state.get("cursor"), dict):
                        normalized["cursor"] = state["cursor"]
                    pointer = state.get("pointer")
                    if isinstance(pointer, dict):
                        x, y = pointer.get("x"), pointer.get("y")
                        if all(
                            isinstance(value, (int, float))
                            and not isinstance(value, bool)
                            and 0 <= value <= 1
                            for value in (x, y)
                        ):
                            normalized["pointer"] = {"x": x, "y": y}
            encoder = Encoder()
            encoder.write_var_uint(1)
            encoder.write_var_uint(client_id)
            encoder.write_var_uint(clock)
            encoder.write_var_string(json.dumps(normalized, ensure_ascii=True))
            data = encoder.to_bytes()
            self.awareness.apply_awareness_update(data, participant)
            return create_awareness_message(data)
        return None


# ponytail: presence is process-local; use shared pub/sub before adding workers.
rooms: dict[int, DocumentRoom] = {}


async def document_role(
    session: AsyncSession, document_id: int, user_id: int, *, lock: bool = False
) -> str | None:
    """Read the current database role and optionally lock it through a write."""
    statement = (
        select(Role.name)
        .join(DocumentAccess, DocumentAccess.role_id == Role.id)
        .where(DocumentAccess.document_id == document_id, DocumentAccess.user_id == user_id)
    )
    if lock:
        statement = statement.with_for_update(of=DocumentAccess, read=True)
    return await session.scalar(statement)


async def _broadcast(
    room: DocumentRoom, document_id: int, message: bytes, *, sender: Participant
) -> None:
    async def send(peer: Participant) -> None:
        try:
            async with async_session_factory() as session:
                current_role = await document_role(session, document_id, peer.user_id)
            if current_role != peer.role:
                await peer.close(4001)
            else:
                async with peer.send_lock:
                    await asyncio.wait_for(peer.socket.send_bytes(message), timeout=3)
        except (OSError, RuntimeError, WebSocketDisconnect, asyncio.TimeoutError):
            # A disconnected or slow recipient must not interrupt a saved edit.
            pass

    await asyncio.gather(*(send(peer) for peer in room.participants if peer is not sender))


async def _sync(
    participant: Participant, document_id: int, subtype: int, payload: bytes
) -> tuple[bytes | None, bytes | None]:
    reading = subtype == YSyncMessageType.SYNC_STEP1
    if not reading and subtype not in (YSyncMessageType.SYNC_STEP2, YSyncMessageType.SYNC_UPDATE):
        raise ValueError("Invalid sync message")
    if not reading and payload == b"\x00\x00":
        return None, None

    async with async_session_factory() as session:
        statement = select(Document.collaboration_state).where(Document.id == document_id)
        state = await session.scalar(statement if reading else statement.with_for_update())
        role = await document_role(session, document_id, participant.user_id, lock=not reading)
        if state is None or role != participant.role:
            raise WebSocketDisconnect(4001)
        if not reading and role == "viewer":
            raise WebSocketDisconnect(1008)

        document: Doc[Any] = Doc()
        document.apply_update(state)
        reply = handle_sync_message(bytes([subtype]) + write_message(payload), document)
        if reading:
            return reply, None

        updated_state = document.get_update()
        if len(updated_state) > 16 * 1024 * 1024:
            raise WebSocketDisconnect(1009)
        await session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(collaboration_state=updated_state)
        )
        await session.commit()
        return None, create_update_message(payload)


@router.websocket("/ws/documents/{document_id}")
async def collaborative_document(socket: WebSocket, document_id: int) -> None:
    """Synchronize one initialized document using the Yjs WebSocket protocol."""
    origin = urlsplit(socket.headers.get("origin", ""))
    if origin.scheme not in {"http", "https"} or origin.netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return

    client = socket.query_params.get("client", "")
    if not client.isascii() or not client.isdecimal() or len(client) > 10:
        await socket.close(code=1008)
        return
    client_id = int(client)

    async with async_session_factory() as session:
        user = await get_optional_current_user(socket, session)
        role = await document_role(session, document_id, user.id) if user else None
        state = await session.scalar(
            select(Document.collaboration_state).where(Document.id == document_id)
        ) if role else None
    if user is None or role is None or state is None:
        await socket.close(code=1008)
        return

    participant = Participant(
        socket, user.id, role, {
            "id": user.id,
            "name": user.full_name or user.username,
            "color": get_avatar_color(user.username),
            "role": role,
        }, client_id,
    )
    room = rooms.get(document_id)
    if room is None:
        room = rooms[document_id] = DocumentRoom()
    if client_id == room.awareness.client_id or any(
        peer.awareness_id == client_id for peer in room.participants
    ):
        await socket.close(code=1008)
        return

    room.participants.add(participant)
    try:
        async with participant.send_lock:
            await socket.accept()
            document: Doc[Any] = Doc()
            document.apply_update(state)
            await socket.send_bytes(create_sync_message(document))
            if room.awareness.states:
                await socket.send_bytes(create_awareness_message(
                    room.awareness.encode_awareness_update(list(room.awareness.states))
                ))

        while True:
            message = await asyncio.wait_for(socket.receive_bytes(), timeout=45)
            async with async_session_factory() as session:
                if await document_role(session, document_id, participant.user_id) != role:
                    raise WebSocketDisconnect(4001)

            match message[:1]:
                case b"\x00":
                    if len(message) > 4 * 1024 * 1024:
                        raise WebSocketDisconnect(1009)
                    reply, change = await _sync(
                        participant, document_id, message[1], read_message(message[2:])
                    )
                    if reply is not None:
                        async with participant.send_lock:
                            await socket.send_bytes(reply)
                    if change is not None:
                        await _broadcast(room, document_id, change, sender=participant)
                case b"\x01":
                    if len(message) > 65536:
                        raise WebSocketDisconnect(1009)
                    change = room.update_presence(participant, read_message(message[1:]))
                    if change is not None:
                        await _broadcast(room, document_id, change, sender=participant)
                case b"\x04" if len(message) == 1:
                    # The client can export once all preceding writes have committed.
                    async with participant.send_lock:
                        await socket.send_bytes(message)
                case _:
                    raise ValueError("Unknown collaboration message")
    except WebSocketDisconnect as exc:
        if exc.code in {1008, 1009, 4001}:
            await participant.close(exc.code)
    except (ValueError, KeyError, TypeError, IndexError, AssertionError, RuntimeError):
        await participant.close(1003)
    except asyncio.TimeoutError:
        await participant.close(1001)
    finally:
        room.participants.discard(participant)
        if not room.participants:
            rooms.pop(document_id, None)
        elif client_id in room.awareness.states:
            room.awareness.remove_awareness_states([client_id], participant)
            change = create_awareness_message(room.awareness.encode_awareness_update([client_id]))
            await _broadcast(room, document_id, change, sender=participant)
