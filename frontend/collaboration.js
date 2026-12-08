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

export function connectEditor({ element, path, documentId, user, canEdit }) {
    const url = new URL(path, window.location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';

    const sharedDocument = new Doc();
    const provider = new WebsocketProvider(url.href, String(documentId), sharedDocument, {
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
