import { WebsocketProvider } from 'y-websocket';
import { Doc } from 'yjs';
import { bindNativeEditor } from './native-editor.js';

const SAVE_BARRIER = 4;
const POINTER_INTERVAL_MS = 80;

class ReadOnlyWebSocket extends WebSocket {
    send(message) {
        // Viewers request Yjs state and send presence; the provider also generates sync replies.
        if (message instanceof Uint8Array && message[0] === 0 && message[1] !== 0) return;
        super.send(message);
    }
}

function bindRemotePointers(element, provider) {
    const { awareness } = provider;
    const layer = document.createElement('div');
    layer.className = 'collaboration-pointers';
    layer.setAttribute('aria-hidden', 'true');
    element.append(layer);

    const markers = new Map();
    function renderPointers({ added, updated, removed }) {
        for (const id of [...added, ...updated, ...removed]) {
            if (id === awareness.clientID) continue;
            const state = awareness.getStates().get(id);
            let marker = markers.get(id);
            if (!state?.pointer || !state.user) {
                marker?.remove();
                markers.delete(id);
                continue;
            }
            if (!marker) {
                marker = document.createElement('span');
                marker.className = 'collaboration-pointer';
                const label = document.createElement('span');
                label.className = 'collaboration-pointer-label';
                marker.append(label);
                layer.append(marker);
                markers.set(id, marker);
            }
            marker.firstElementChild.textContent = state.user.name;
            marker.style.setProperty('--pointer-color', state.user.color);
            marker.style.left = `${state.pointer.x * 100}%`;
            marker.style.top = `${state.pointer.y * 100}%`;
        }
    }

    let pointer = null;
    let sendTimer = null;
    function movePointer(event) {
        if (!provider.synced || event.pointerType === 'touch') return;
        const bounds = element.getBoundingClientRect();
        if (!bounds.width || !bounds.height) return;
        pointer = {
            x: Math.min(1, Math.max(0, (event.clientX - bounds.left) / bounds.width)),
            y: Math.min(1, Math.max(0, (event.clientY - bounds.top) / bounds.height)),
        };
        if (sendTimer !== null) return;
        sendTimer = setTimeout(() => {
            sendTimer = null;
            awareness.setLocalStateField('pointer', pointer);
        }, POINTER_INTERVAL_MS);
    }

    function clearPointer() {
        clearTimeout(sendTimer);
        sendTimer = null;
        if (pointer === null) return;
        pointer = null;
        awareness.setLocalStateField('pointer', null);
    }

    awareness.on('change', renderPointers);
    element.addEventListener('pointermove', movePointer);
    element.addEventListener('pointerleave', clearPointer);
    provider.on('connection-close', clearPointer);

    return () => {
        clearPointer();
        element.removeEventListener('pointermove', movePointer);
        element.removeEventListener('pointerleave', clearPointer);
        provider.off('connection-close', clearPointer);
        awareness.off('change', renderPointers);
        layer.remove();
    };
}

export function connectEditor({ element, path, documentId, user, canEdit }) {
    const url = new URL(path, window.location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';

    const sharedDocument = new Doc();
    const provider = new WebsocketProvider(url.href, String(documentId), sharedDocument, {
        WebSocketPolyfill: canEdit ? WebSocket : ReadOnlyWebSocket,
        connect: false,
        disableBc: true,
        params: { client: String(sharedDocument.clientID) },
        resyncInterval: 15000,
    });
    const editor = bindNativeEditor(element, sharedDocument, provider, canEdit);
    provider.awareness.setLocalStateField('user', user);
    const confirmations = [];
    provider.messageHandlers[SAVE_BARRIER] = () => {
        const request = confirmations.shift();
        if (request) {
            clearTimeout(request.timer);
            request.resolve();
        }
    };
    const rejectConfirmations = () => {
        for (const request of confirmations.splice(0)) {
            clearTimeout(request.timer);
            request.reject(new Error('Соединение прервано.'));
        }
    };
    provider.on('connection-close', rejectConfirmations);
    const removePointers = bindRemotePointers(element, provider);
    provider.connect();

    return {
        editor,
        provider,
        confirmSaved() {
            return new Promise((resolve, reject) => {
                if (!provider.synced || !provider.ws || provider.ws.readyState !== WebSocket.OPEN) {
                    reject(new Error('Дождитесь подключения к документу.'));
                    return;
                }
                const socket = provider.ws;
                const timer = setTimeout(() => {
                    reject(new Error('Сервер не подтвердил сохранение.'));
                    socket.close();
                }, 5000);
                confirmations.push({ resolve, reject, timer });
                // This reply follows all prior writes on this connection.
                socket.send(Uint8Array.of(SAVE_BARRIER));
            });
        },
        destroy() {
            removePointers();
            rejectConfirmations();
            provider.off('connection-close', rejectConfirmations);
            editor.destroy();
            provider.destroy();
            sharedDocument.destroy();
        },
    };
}
