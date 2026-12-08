import { Editor } from '@tiptap/core';
import Collaboration from '@tiptap/extension-collaboration';
import CollaborationCaret from '@tiptap/extension-collaboration-caret';
import { TableKit } from '@tiptap/extension-table';
import TextAlign from '@tiptap/extension-text-align';
import { Color, FontFamily, FontSize, TextStyle } from '@tiptap/extension-text-style';
import StarterKit from '@tiptap/starter-kit';
import { WebsocketProvider } from 'y-websocket';
import { Doc } from 'yjs';

const SAVE_BARRIER = 4;
const POINTER_INTERVAL_MS = 80;

class ReadOnlyWebSocket extends WebSocket {
    send(message) {
        // A viewer can request Yjs state, while editor normalization can generate local updates.
        if (message instanceof Uint8Array && message[0] === 0 && message[1] !== 0) return;
        super.send(message);
    }
}

function bindRemotePointers(element, provider, canEdit) {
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
    if (canEdit) {
        element.addEventListener('pointermove', movePointer);
        element.addEventListener('pointerleave', clearPointer);
        window.addEventListener('blur', clearPointer);
        provider.on('connection-close', clearPointer);
    }

    return () => {
        clearPointer();
        element.removeEventListener('pointermove', movePointer);
        element.removeEventListener('pointerleave', clearPointer);
        window.removeEventListener('blur', clearPointer);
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
    const editor = new Editor({
        element,
        editable: false,
        extensions: [
            StarterKit.configure({
                blockquote: false,
                code: false,
                codeBlock: false,
                heading: { levels: [1, 2, 3] },
                horizontalRule: false,
                link: { openOnClick: false },
                undoRedo: false,
            }),
            TextStyle,
            Color,
            FontFamily,
            FontSize,
            TextAlign.configure({ types: ['paragraph', 'heading'] }),
            TableKit,
            Collaboration.configure({ document: sharedDocument }),
            CollaborationCaret.configure({ provider, user }),
        ],
    });

    const updateEditable = () => editor.setEditable(canEdit && provider.synced);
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
    provider.on('sync', updateEditable);
    provider.on('connection-close', rejectConfirmations);
    const removePointers = bindRemotePointers(element, provider, canEdit);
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
            provider.off('sync', updateEditable);
            provider.off('connection-close', rejectConfirmations);
            editor.destroy();
            provider.destroy();
            sharedDocument.destroy();
        },
    };
}

export function bindToolbar(editor, toolbar) {
    const commands = {
        bold: chain => chain.toggleBold(),
        italic: chain => chain.toggleItalic(),
        underline: chain => chain.toggleUnderline(),
        strikeThrough: chain => chain.toggleStrike(),
        justifyLeft: chain => chain.setTextAlign('left'),
        justifyCenter: chain => chain.setTextAlign('center'),
        justifyRight: chain => chain.setTextAlign('right'),
        justifyFull: chain => chain.setTextAlign('justify'),
        insertUnorderedList: chain => chain.toggleBulletList(),
        insertOrderedList: chain => chain.toggleOrderedList(),
        insertTable: chain => chain.insertTable({ rows: 2, cols: 2, withHeaderRow: false }),
        undo: chain => chain.undo(),
        redo: chain => chain.redo(),
    };
    toolbar.querySelectorAll('button[data-command]').forEach(button => {
        const command = commands[button.dataset.command];
        button.addEventListener('mousedown', event => event.preventDefault());
        button.addEventListener('click', () => {
            if (editor.isEditable && command) command(editor.chain().focus()).run();
        });
    });
    const onChange = (id, apply) => {
        toolbar.querySelector(`#${id}`)?.addEventListener('change', event => {
            if (editor.isEditable) apply(editor.chain().focus(), event.target.value).run();
        });
    };
    onChange('font-family', (chain, font) => chain.setFontFamily(font));
    onChange('font-size', (chain, size) => chain.setFontSize(`${size}pt`));
    onChange('text-color', (chain, color) => chain.setColor(color));
    onChange('paragraph-format', (chain, style) => style === 'p'
        ? chain.setParagraph()
        : chain.setHeading({ level: Number(style.slice(1)) }));
    toolbar.querySelector('#insert-link-btn')?.addEventListener('click', () => {
        if (!editor.isEditable) return;
        const href = window.prompt('Введите адрес ссылки:', 'https://');
        if (href) editor.chain().focus().setLink({ href }).run();
    });
}
