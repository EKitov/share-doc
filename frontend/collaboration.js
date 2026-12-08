import { Editor } from '@tiptap/core';
import Collaboration from '@tiptap/extension-collaboration';
import CollaborationCaret from '@tiptap/extension-collaboration-caret';
import StarterKit from '@tiptap/starter-kit';
import { WebsocketProvider } from 'y-websocket';
import { Doc } from 'yjs';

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
            StarterKit.configure({ undoRedo: false }),
            Collaboration.configure({ document: sharedDocument }),
            CollaborationCaret.configure({ provider, user }),
        ],
    });

    const updateEditable = () => editor.setEditable(canEdit && provider.synced);
    provider.on('sync', updateEditable);
    provider.connect();

    return {
        editor,
        provider,
        destroy() {
            provider.off('sync', updateEditable);
            editor.destroy();
            provider.destroy();
            sharedDocument.destroy();
        },
    };
}
