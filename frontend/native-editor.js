import { createAbsolutePositionFromRelativePosition, createRelativePositionFromTypeIndex, UndoManager, XmlElement, XmlText } from 'yjs';

const paragraphs = new Set(['paragraph', 'heading']);
const tags = {
    paragraph: 'p', heading: 'p', bulletList: 'ul', orderedList: 'ol', listItem: 'li',
    table: 'table', tableRow: 'tr', tableCell: 'td', tableHeader: 'th',
};
const types = Object.fromEntries(Object.entries(tags).map(([type, tag]) => [tag, type]));
types.p = types.div = 'paragraph';
const inlineMarks = { bold: 'strong', italic: 'em', underline: 'u', strike: 's' };
const markTags = { b: 'bold', strong: 'bold', i: 'italic', em: 'italic', u: 'underline', s: 'strike', strike: 'strike', del: 'strike' };
const alignments = new Set(['left', 'center', 'right', 'justify']);
const safeLink = href => typeof href === 'string' && /^(https?:\/\/|mailto:)/i.test(href);

function rgbHex(value) {
    if (/^#[\da-f]{6}$/i.test(value)) return value.toLowerCase();
    const rgb = value.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/);
    return rgb ? '#' + rgb.slice(1).map(digit => Number(digit).toString(16).padStart(2, '0')).join('') : '';
}

function renderRun(target, text, marks = {}) {
    const style = marks.textStyle || {};
    if (style.fontFamily || style.fontSize || style.color || style.backgroundColor) {
        const span = document.createElement('span');
        if (style.fontFamily) span.style.fontFamily = style.fontFamily;
        if (style.fontSize) span.style.fontSize = style.fontSize;
        if (style.color) span.style.color = style.color;
        if (style.backgroundColor) span.style.backgroundColor = style.backgroundColor;
        target.append(span);
        target = span;
    }
    if (safeLink(marks.link?.href)) {
        const link = document.createElement('a');
        link.href = marks.link.href;
        target.append(link);
        target = link;
    }
    for (const [mark, tag] of Object.entries(inlineMarks)) {
        if (!marks[mark]) continue;
        const span = document.createElement(tag);
        target.append(span);
        target = span;
    }
    target.append(document.createTextNode(text));
}

function readRuns(root, children = root.childNodes) {
    const runs = [];
    function walk(node, marks) {
        if (node.nodeType === Node.TEXT_NODE) {
            if (node.data) runs.push({ insert: node.data.replaceAll('\u00a0', ' '), attributes: marks });
            return;
        }
        if (!(node instanceof HTMLElement)) return;
        const tag = node.localName;
        if (tag === 'br') {
            if (root.childNodes.length !== 1) runs.push({ insert: '\n', attributes: {} });
            return;
        }
        if (['img', 'svg', 'style', 'script'].includes(tag)) return;
        const next = { ...marks };
        if (markTags[tag]) next[markTags[tag]] = {};
        const { style } = node;
        if (style.fontWeight === 'bold' || Number(style.fontWeight) >= 600) next.bold = {};
        if (style.fontWeight === 'normal') delete next.bold;
        if (style.fontStyle === 'italic') next.italic = {};
        if (style.fontStyle === 'normal') delete next.italic;
        if (style.textDecorationLine.includes('underline')) next.underline = {};
        if (style.textDecorationLine.includes('line-through')) next.strike = {};
        if (tag === 'a' && safeLink(node.getAttribute('href'))) next.link = { href: node.getAttribute('href') };
        const textStyle = { ...next.textStyle };
        const fontFamily = style.fontFamily || node.getAttribute('face');
        const fontSize = style.fontSize || (tag === 'font' && node.hasAttribute('size') ? getComputedStyle(node).fontSize : '');
        const color = rgbHex(style.color || node.getAttribute('color') || '');
        const backgroundColor = rgbHex(style.backgroundColor);
        if (fontFamily) textStyle.fontFamily = fontFamily;
        if (fontSize) textStyle.fontSize = fontSize;
        if (color) textStyle.color = color;
        if (backgroundColor) textStyle.backgroundColor = backgroundColor;
        if (Object.keys(textStyle).length) next.textStyle = textStyle;
        node.childNodes.forEach(child => walk(child, next));
    }
    children.forEach(node => walk(node, {}));
    return runs;
}

function inlineParts(block) {
    let offset = 0;
    return block.toArray().map((node, index) => {
        const start = offset;
        offset += node instanceof XmlText ? node.length : 1;
        return { node, index, start, end: offset };
    });
}

function inlineText(block) {
    return inlineParts(block).map(({ node }) => node instanceof XmlText
        ? node.toDelta().map(run => run.insert).join('') : '\n').join('');
}

function textPosition(block, index, assoc = 0) {
    const parts = inlineParts(block);
    for (const part of parts) {
        if (part.node instanceof XmlText && index <= part.end) {
            return createRelativePositionFromTypeIndex(part.node, Math.max(0, index - part.start), assoc);
        }
    }
    return createRelativePositionFromTypeIndex(block, block.length, assoc);
}

function changeText(block, runs) {
    const before = inlineText(block);
    const after = runs.map(run => run.insert).join('');
    if (before === after) return;
    const oldCharacters = Array.from(before);
    const newCharacters = Array.from(after);
    let prefix = 0;
    let start = 0;
    let oldEnd = before.length;
    let newEnd = after.length;
    while (prefix < oldCharacters.length && oldCharacters[prefix] === newCharacters[prefix]) {
        start += oldCharacters[prefix++].length;
    }
    let oldIndex = oldCharacters.length - 1;
    let newIndex = newCharacters.length - 1;
    while (oldIndex >= prefix && newIndex >= prefix && oldCharacters[oldIndex] === newCharacters[newIndex]) {
        oldEnd -= oldCharacters[oldIndex--].length;
        newEnd -= newCharacters[newIndex--].length;
    }
    for (const part of inlineParts(block).reverse()) {
        const from = Math.max(start, part.start);
        const to = Math.min(oldEnd, part.end);
        if (to <= from) continue;
        if (part.node instanceof XmlText) part.node.delete(from - part.start, to - from);
        else block.delete(part.index, 1);
    }
    if (newEnd === start) return;
    const parts = inlineParts(block);
    const part = parts.find(entry => entry.node instanceof XmlText && start >= entry.start && start <= entry.end);
    const text = part?.node || new XmlText();
    if (!part) block.insert(parts.find(entry => entry.start >= start)?.index ?? block.length, [text]);
    text.insert(part ? start - part.start : 0, after.slice(start, newEnd));
}

function sameMark(left, right) {
    if (left === right) return true;
    if (!left || !right) return false;
    return Object.keys(left).length === Object.keys(right).length
        && Object.keys(left).every(key => left[key] === right[key]);
}

function changeMarks(block, runs) {
    let runIndex = 0;
    let runStart = 0;
    for (const part of inlineParts(block)) {
        if (!(part.node instanceof XmlText)) continue;
        let position = part.start;
        for (const { insert, attributes = {} } of part.node.toDelta()) {
            const end = position + insert.length;
            while (position < end && runIndex < runs.length) {
                const run = runs[runIndex];
                const runEnd = runStart + run.insert.length;
                if (position >= runEnd) {
                    runIndex++;
                    runStart = runEnd;
                    continue;
                }
                const next = Math.min(end, runEnd);
                const patch = {};
                for (const key of new Set([...Object.keys(attributes), ...Object.keys(run.attributes)])) {
                    if (!sameMark(attributes[key], run.attributes[key])) patch[key] = run.attributes[key] ?? null;
                }
                if (Object.keys(patch).length) part.node.format(position - part.start, next - position, patch);
                position = next;
            }
            position = end;
        }
    }
}

function readBlocks(container, bindings, inset = 0, nodes = [...(container.rows || container.children)]) {
    return nodes.flatMap(element => {
        const tag = element.localName;
        if (tag === 'blockquote') return readBlocks(element, bindings, inset + 40);
        const level = /^h[1-3]$/.test(tag) ? Number(tag[1]) : 0;
        const type = level ? 'heading' : types[tag];
        if (!type) return [];
        const node = bindings.get(element);
        if (paragraphs.has(type)) {
            const indent = Math.min(400, inset + (parseFloat(element.style.marginLeft) || 0));
            const paragraph = { type, level, indent, alignment: element.style.textAlign };
            const blockElements = new Set([...element.children].filter(child =>
                ['ul', 'ol', 'table', 'blockquote'].includes(child.localName)));
            if (!blockElements.size) return [{ ...paragraph, element, node, runs: readRuns(element) }];

            // Some browsers wrap a list or table in the original editable paragraph.
            const blocks = [];
            let inline = [];
            function flush() {
                const runs = readRuns(element, inline);
                if (runs.length) blocks.push({ ...paragraph, runs });
                inline = [];
            }
            for (const child of element.childNodes) {
                if (!blockElements.has(child)) {
                    inline.push(child);
                } else {
                    flush();
                    blocks.push(...readBlocks(element, bindings, inset, [child]));
                }
            }
            flush();
            if (blocks.length) blocks[0].sourceIndex = node?.getAttribute('sourceIndex');
            return blocks;
        }
        const children = readBlocks(element, bindings);
        if (['listItem', 'tableCell', 'tableHeader'].includes(type) && !children.length) {
            children.push({ type: 'paragraph', runs: readRuns(element), level: 0 });
        }
        return [{ element, node, type, children }];
    });
}

function writeBlock(parent, index, spec, bindings) {
    let node = parent.get(index);
    if (node !== spec.node || !node) {
        node = new XmlElement(spec.type);
        parent.insert(index, [node]);
    }
    spec.node = node;
    if (Number.isInteger(spec.sourceIndex) && node.getAttribute('sourceIndex') === undefined) {
        node.setAttribute('sourceIndex', spec.sourceIndex);
    }
    if (spec.element) bindings.set(spec.element, node);
    if (spec.runs) {
        if ((node.getAttribute('level') || 0) !== spec.level) node.setAttribute('level', spec.level);
        const indent = spec.indent || 0;
        if ((node.getAttribute('indent') || 0) !== indent) node.setAttribute('indent', indent);
        const alignment = alignments.has(spec.alignment) ? spec.alignment : undefined;
        if (alignment !== node.getAttribute('textAlign')) {
            if (alignment) node.setAttribute('textAlign', alignment);
            else node.removeAttribute('textAlign');
        }
        changeText(node, spec.runs);
        changeMarks(node, spec.runs);
    } else {
        writeBlocks(node, spec.children, bindings);
    }
    return node;
}

function writeBlocks(parent, specs, bindings, start = 0, count = parent.length) {
    const original = parent.toArray().slice(start, start + count);
    const retained = new Set(specs.map(spec => spec.node));
    if (original.length === specs.length) {
        specs.forEach((spec, index) => {
            const existing = original[index];
            if (!spec.node && !retained.has(existing) && existing instanceof XmlElement
                && (existing.nodeName === spec.type || (spec.runs && paragraphs.has(existing.nodeName)))) {
                spec.node = existing;
                retained.add(existing);
            }
        });
    }
    for (let index = original.length - 1; index >= 0; index--) {
        if (!retained.has(original[index])) parent.delete(start + index, 1);
    }
    const currentCount = original.filter(node => retained.has(node)).length;
    const result = specs.map((spec, index) => writeBlock(parent, start + index, spec, bindings));
    const originalNodes = new Set(original);
    const currentNodes = new Set(result);
    const insertedCount = result.filter(node => !originalNodes.has(node)).length;
    for (let index = currentCount + insertedCount - 1; index >= 0; index--) {
        if (!currentNodes.has(parent.get(start + index))) parent.delete(start + index, 1);
    }
    return result;
}

function createSheet(container) {
    const wrapper = document.createElement('div');
    wrapper.className = 'docx-wrapper';
    const page = document.createElement('section');
    page.className = 'docx native-sheet';
    const article = document.createElement('article');
    page.append(article);
    wrapper.append(page);
    container.append(wrapper);
    return article;
}

function relativeOffset(element, node, offset) {
    const range = document.createRange();
    range.selectNodeContents(element);
    range.setEnd(node, offset);
    const content = range.cloneContents();
    for (const br of content.querySelectorAll('br')) br.replaceWith('\n');
    return content.textContent.length;
}

function domOffset(element, offset) {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    let node;
    while ((node = walker.nextNode())) {
        if (node.nodeType === Node.TEXT_NODE) {
            if (offset <= node.length) return [node, offset];
            offset -= node.length;
        } else if (node.localName === 'br') {
            if (!offset) return [node.parentNode, [...node.parentNode.childNodes].indexOf(node)];
            offset--;
        }
    }
    return [element, element.childNodes.length];
}

export function bindNativeEditor(container, doc, provider, canEdit) {
    const root = doc.getXmlFragment('default');
    const origin = {};
    const bindings = new WeakMap();
    const templates = new WeakMap();
    const pages = [...container.querySelectorAll('section.docx > article')];
    if (!pages.length) pages.push(createSheet(container));
    const slots = pages.flatMap(page => [...page.children].map(element => ({ page, element })));
    const placements = new WeakMap();
    const views = new WeakMap();
    const carets = new Map();
    const awareness = provider.awareness;
    const history = new UndoManager(root, { trackedOrigins: new Set([origin]) });
    let initialized = false;
    let previousSelection = null;
    let composing = false;
    let pending = false;

    function bindTemplate(node, template) {
        if (!template || !(node instanceof XmlElement)) return;
        templates.set(node, template);
        if (paragraphs.has(node.nodeName)) return;
        const children = template.localName === 'table' ? [...template.rows] : [...template.children];
        node.toArray().forEach((child, index) => bindTemplate(child, children[index]));
    }

    function renderNode(node) {
        const level = Number(node.getAttribute('level'));
        const tag = paragraphs.has(node.nodeName) && level >= 1 && level <= 3 ? `h${level}` : tags[node.nodeName];
        if (!tag) return document.createElement('p');
        const view = document.createElement(tag);
        const template = templates.get(node);
        if (template) {
            view.className = template.className;
            view.style.cssText = template.style.cssText;
        }
        bindings.set(view, node);
        views.set(node, view);
        if (paragraphs.has(node.nodeName)) {
            const alignment = node.getAttribute('textAlign');
            if (alignments.has(alignment)) view.style.textAlign = alignment;
            const indent = node.getAttribute('indent');
            if (Number.isFinite(indent) && indent >= 0 && indent <= 400) view.style.marginLeft = `${indent}px`;
            for (const child of node.toArray()) {
                if (child instanceof XmlText) {
                    for (const run of child.toDelta()) if (typeof run.insert === 'string') renderRun(view, run.insert, run.attributes);
                } else if (child.nodeName === 'hardBreak') {
                    view.append(document.createElement('br'));
                }
            }
            if (template) {
                for (const image of template.querySelectorAll('img, svg')) {
                    const media = image.cloneNode(true);
                    media.setAttribute('contenteditable', 'false');
                    view.append(media);
                }
            }
            if (!view.hasChildNodes()) view.append(document.createElement('br'));
        } else {
            if (tag === 'table') {
                const columns = template?.querySelector(':scope > colgroup');
                if (columns) view.append(columns.cloneNode(true));
            }
            for (const child of node.toArray()) {
                if (child instanceof XmlElement) view.append(renderNode(child));
            }
        }
        return view;
    }

    function draw(changed = null) {
        const blocks = root.toArray().filter(node => node instanceof XmlElement);
        const hasTemplateIndices = blocks.some(node => node.getAttribute('sourceIndex') !== undefined);
        let page = pages[0];
        let slotIndex = 0;
        const pageBlocks = new Map(pages.map(article => [article, []]));
        for (const node of blocks) {
            if (!initialized) {
                const slot = slots[hasTemplateIndices ? node.getAttribute('sourceIndex') : slotIndex];
                if (slot) {
                    page = slot.page;
                    bindTemplate(node, slot.element);
                }
                if (!hasTemplateIndices) slotIndex += node.nodeName.endsWith('List') ? node.length : 1;
            } else {
                page = placements.get(node) || page;
            }
            placements.set(node, page);
            const view = views.get(node);
            pageBlocks.get(page).push(view && changed && !changed.has(node) ? view : renderNode(node));
        }
        for (const [article, elements] of pageBlocks) {
            elements.forEach((element, index) => {
                if (article.children[index] !== element) article.insertBefore(element, article.children[index] || null);
            });
            while (article.children.length > elements.length) article.lastElementChild.remove();
        }
        initialized = true;
    }

    function getPosition(node, offset) {
        let element = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
        while (element && element !== container) {
            const block = bindings.get(element);
            if (block && paragraphs.has(block.nodeName)) return textPosition(block, relativeOffset(element, node, offset));
            if (block && ['listItem', 'tableCell', 'tableHeader'].includes(block.nodeName)) {
                const paragraph = block.get(0);
                if (views.get(paragraph) === element) return textPosition(paragraph, relativeOffset(element, node, offset));
            }
            element = element.parentElement;
        }
        return null;
    }

    function selection() {
        const current = window.getSelection();
        if (!current?.rangeCount || !container.contains(current.anchorNode) || !container.contains(current.focusNode)) return null;
        const anchor = getPosition(current.anchorNode, current.anchorOffset);
        const head = getPosition(current.focusNode, current.focusOffset);
        return anchor && head ? { anchor, head } : null;
    }

    function position(relative) {
        if (!relative) return null;
        const point = createAbsolutePositionFromRelativePosition(relative, doc);
        if (!point) return null;
        const block = point.type instanceof XmlText ? point.type.parent : point.type;
        const view = views.get(block);
        if (!view?.isConnected) return null;
        const parts = inlineParts(block);
        const offset = point.type instanceof XmlText
            ? (parts.find(part => part.node === point.type)?.start ?? 0) + point.index
            : parts[point.index]?.start ?? inlineText(block).length;
        return domOffset(view, offset);
    }

    function restoreSelection(saved) {
        if (!saved) return;
        const anchor = position(saved.anchor);
        const head = position(saved.head);
        if (anchor && head) window.getSelection().setBaseAndExtent(...anchor, ...head);
    }

    function drawCarets() {
        const bounds = container.getBoundingClientRect();
        if (!bounds.width || !bounds.height) return;
        const active = new Set();
        for (const [id, state] of awareness.getStates()) {
            if (id === awareness.clientID || !state.cursor?.head || !state.user) continue;
            let endpoint;
            let anchor;
            try {
                endpoint = position(state.cursor.head);
                anchor = position(state.cursor.anchor);
            } catch {
                continue;
            }
            if (!endpoint) continue;
            const range = document.createRange();
            range.setStart(...endpoint);
            range.collapse(true);
            const measured = range.getBoundingClientRect();
            const rect = measured.height ? measured : endpoint[0].getBoundingClientRect?.();
            if (!rect?.height) continue;
            active.add(id);
            let markers = carets.get(id);
            if (!markers) {
                const layer = document.createElement('div');
                layer.className = 'native-caret-layer';
                layer.setAttribute('aria-hidden', 'true');
                const selection = document.createElement('div');
                const caret = document.createElement('span');
                caret.className = 'native-remote-caret';
                const name = document.createElement('span');
                name.className = 'collaboration-pointer-label';
                caret.append(name);
                layer.append(selection, caret);
                container.append(layer);
                markers = { layer, selection, caret };
                carets.set(id, markers);
            }
            markers.caret.firstElementChild.textContent = state.user.name;
            markers.layer.style.setProperty('--pointer-color', state.user.color);
            function place(element, box) {
                element.style.left = `${(box.left - bounds.left) / bounds.width * 100}%`;
                element.style.top = `${(box.top - bounds.top) / bounds.height * 100}%`;
                element.style.height = `${box.height / bounds.height * 100}%`;
            }
            place(markers.caret, rect);
            const selected = [];
            if (anchor && (anchor[0] !== endpoint[0] || anchor[1] !== endpoint[1])) {
                range.setStart(...anchor);
                range.setEnd(...endpoint);
                if (range.collapsed) {
                    range.setStart(...endpoint);
                    range.setEnd(...anchor);
                }
                for (const box of range.getClientRects()) {
                    const area = document.createElement('span');
                    area.className = 'native-remote-selection';
                    area.style.width = `${box.width / bounds.width * 100}%`;
                    place(area, box);
                    selected.push(area);
                }
            }
            markers.selection.replaceChildren(...selected);
        }
        for (const [id, markers] of carets) {
            if (!active.has(id)) {
                markers.layer.remove();
                carets.delete(id);
            }
        }
    }

    function sendCaret() {
        if (canEdit && provider.synced) awareness.setLocalStateField('cursor', selection());
    }

    let caretFrame = null;
    function queueCarets() {
        if (caretFrame !== null) return;
        caretFrame = requestAnimationFrame(() => {
            caretFrame = null;
            drawCarets();
        });
    }

    function remember(transaction) {
        if (transaction.origin !== origin && initialized && !composing) previousSelection = selection();
    }

    function receive(events, transaction) {
        if (transaction.origin === origin || !initialized) return;
        if (composing) {
            pending = true;
            return;
        }
        const changed = new Set();
        for (const { target } of events) {
            if (target === root) continue;
            let block = target;
            while (block.parent && block.parent !== root) block = block.parent;
            changed.add(block);
        }
        draw(changed);
        restoreSelection(previousSelection);
        drawCarets();
    }

    function applyInput(event) {
        if (!canEdit || !provider.synced || !initialized || composing) return;
        const article = event.target.closest('article');
        if (!pages.includes(article)) return;
        let specs = readBlocks(article, bindings);
        if (!specs.length) {
            const current = window.getSelection();
            const inside = current && article.contains(current.anchorNode);
            const offset = inside ? relativeOffset(article, current.anchorNode, current.anchorOffset) : 0;
            const paragraph = document.createElement('p');
            paragraph.append(...article.childNodes);
            article.append(paragraph);
            if (inside) current.collapse(...domOffset(paragraph, offset));
            specs = readBlocks(article, bindings);
        }
        const blocks = root.toArray();
        const index = pages.indexOf(article);
        const start = blocks.filter(node => pages.indexOf(placements.get(node)) < index).length;
        const count = blocks.filter(node => placements.get(node) === article).length;
        doc.transact(() => {
            const result = writeBlocks(root, specs, bindings, start, count);
            function register(spec, parent) {
                const element = spec.element || parent;
                views.set(spec.node, element);
                spec.children?.forEach(child => register(child, element));
            }
            specs.forEach(spec => register(spec, article));
            result.forEach(node => placements.set(node, article));
        }, origin);
        drawCarets();
        sendCaret();
    }

    function finishComposition(event) {
        composing = false;
        if (pending) {
            pending = false;
            // Reapply the composed text at its original relative position after remote updates.
            draw();
            restoreSelection(previousSelection);
            if (event.data && previousSelection && container.contains(window.getSelection()?.anchorNode)) {
                document.execCommand('insertText', false, event.data);
            }
            return;
        }
        applyInput(event);
    }

    function editable(synced) {
        if (synced && !initialized) draw();
        for (const article of pages) {
            article.contentEditable = String(canEdit && synced);
            article.classList.toggle('editable-article', canEdit && synced);
        }
        drawCarets();
    }

    provider.on('sync', editable);
    doc.on('beforeTransaction', remember);
    root.observeDeep(receive);
    awareness.on('change', queueCarets);
    document.addEventListener('selectionchange', sendCaret);
    container.addEventListener('input', applyInput);
    const startComposition = () => {
        previousSelection = selection();
        composing = true;
    };
    container.addEventListener('compositionstart', startComposition);
    container.addEventListener('compositionend', finishComposition);
    return {
        undo() { if (canEdit && provider.synced) history.undo(); },
        redo() { if (canEdit && provider.synced) history.redo(); },
        destroy() {
            cancelAnimationFrame(caretFrame);
            for (const { layer } of carets.values()) layer.remove();
            provider.off('sync', editable);
            doc.off('beforeTransaction', remember);
            root.unobserveDeep(receive);
            awareness.off('change', queueCarets);
            document.removeEventListener('selectionchange', sendCaret);
            container.removeEventListener('input', applyInput);
            container.removeEventListener('compositionstart', startComposition);
            container.removeEventListener('compositionend', finishComposition);
            history.destroy();
        },
    };
}
