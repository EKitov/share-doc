document.addEventListener("DOMContentLoaded", () => {
    const documentId = document.body.dataset.documentId;
    const documentTitle = document.body.dataset.documentTitle || "document.docx";
    const canEdit = document.body.dataset.canEdit === "true";
    const collaborative = document.body.dataset.collaborative === "true";

    const closeBtn = document.getElementById("close-doc-btn");
    const saveBtn = document.getElementById("save-doc-btn");
    const saveAsBtn = document.getElementById("save-as-doc-btn");
    const readerAccessBtn = document.getElementById("reader-access-btn");
    const downloadLink = document.getElementById("download-doc-link");

    const loadingBox = document.getElementById("reader-loading");
    const errorBox = document.getElementById("reader-error");
    const docxContainer = document.getElementById("docx-container");
    const zoomStage = document.getElementById("docx-zoom-stage");
    const pageCounter = document.getElementById("page-counter");
    const readerToast = document.getElementById("reader-toast");

    const zoomOutBtn = document.getElementById("zoom-out-btn");
    const zoomInBtn = document.getElementById("zoom-in-btn");
    const zoomResetBtn = document.getElementById("zoom-reset-btn");

    // Элементы модального окна "Сохранить как..."
    const saveAsOverlay = document.getElementById("save-as-overlay");
    const saveAsForm = document.getElementById("save-as-form");
    const saveAsTitleInput = document.getElementById("save-as-title-input");
    const saveAsError = document.getElementById("save-as-error");
    const saveAsCloseX = document.getElementById("save-as-close-x");
    const saveAsCancelBtn = document.getElementById("save-as-cancel-btn");
    const saveAsSubmitBtn = document.getElementById("save-as-submit-btn");

    let hasClosed = false;
    let zoomPercent = 100;
    let toastTimer = null;
    let sharedSession = null;
    let legacyChanges = 0;
    const HEARTBEAT_INTERVAL_MS = 15000;

    function showToast(message, type = "success") {
        if (!readerToast) return;
        readerToast.textContent = message;
        readerToast.className = `toast ${type}`;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => {
            readerToast.classList.add("hidden");
        }, 3800);
    }

    window.showWorkspaceToast = showToast;

    function openCollaborativeReader() {
        if (legacyChanges) {
            document.getElementById("collaboration-notice").classList.remove("hidden");
        } else {
            window.location.reload();
        }
    }

    docxContainer.addEventListener("input", () => {
        if (!collaborative) legacyChanges++;
    });
    document.getElementById("open-collaboration-btn")?.addEventListener("click", () => {
        window.location.reload();
    });

    // ===== 1. Отслеживание активности (Heartbeat + выход) =====

    async function sendHeartbeat() {
        if (hasClosed) return;
        try {
            const response = await fetch(`/api/documents/${documentId}/heartbeat`, { method: "POST" });
            if (!collaborative && response.headers.get("X-ShareDoc-Collaborative") === "true") {
                openCollaborativeReader();
            }
        } catch {
            // Повторим на следующем интервале
        }
    }

    const heartbeatTimer = setInterval(sendHeartbeat, HEARTBEAT_INTERVAL_MS);

    function sendCloseBeacon() {
        if (hasClosed) return;
        hasClosed = true;
        clearInterval(heartbeatTimer);
        sharedSession?.destroy();
        navigator.sendBeacon(`/api/documents/${documentId}/close`);
    }

    window.addEventListener("pagehide", (event) => {
        if (!event.persisted) sendCloseBeacon();
    });

    if (closeBtn) {
        closeBtn.addEventListener("click", async () => {
            if (hasClosed) return;
            if (collaborative && canEdit && sharedSession?.provider.synced) {
                try {
                    await sharedSession.confirmSaved();
                } catch (error) {
                    showToast(error.message, "error");
                    return;
                }
            }
            hasClosed = true;
            clearInterval(heartbeatTimer);
            sharedSession?.destroy();

            try {
                await fetch(`/api/documents/${documentId}/close`, { method: "POST" });
            } finally {
                window.location.href = "/";
            }
        });
    }

    // ===== 2. Кнопка "Доступ" (для владельца) =====

    if (readerAccessBtn) {
        readerAccessBtn.addEventListener("click", () => {
            const docTitle = readerAccessBtn.dataset.docTitle || documentTitle;
            if (typeof window.openAccessModal === "function") {
                window.openAccessModal(documentId, docTitle, (info) => {
                    if (info?.ownershipTransferred) {
                        // После передачи владения текущий юзер стал редактором:
                        // скрываем кнопки "Доступ", "Сохранить как..." и "Скачать"
                        readerAccessBtn.classList.add("hidden");
                        saveAsBtn?.classList.add("hidden");
                        downloadLink?.classList.add("hidden");
                    }
                });
            }
        });
    }

    // ===== 3. Защита от копирования для роли "Зритель" (viewer) =====

    if (!canEdit) {
        const blockEvent = (event) => {
            event.preventDefault();
        };

        ["copy", "cut", "contextmenu", "selectstart", "dragstart"].forEach((evtName) => {
            document.addEventListener(evtName, blockEvent);
        });

        document.addEventListener("keydown", (event) => {
            if (event.ctrlKey || event.metaKey) {
                const key = event.key.toLowerCase();
                if (["c", "x", "a", "s", "p", "u"].includes(key)) {
                    event.preventDefault();
                    showToast("Для роли «Зритель» копирование и сохранение запрещены.", "error");
                }
            }
        });
    }

    // ===== 4. Извлечение текста со страниц для сохранения в .docx =====

    function extractParagraphText(el) {
        const clone = el.cloneNode(true);
        clone.querySelectorAll("br").forEach((br) => {
            br.replaceWith("\n");
        });
        return (clone.textContent || "").replace(/\u00a0/g, " ");
    }

    function collectEditedContent() {
        const paragraphs = [];
        const tables = [];
        const articles = docxContainer.querySelectorAll("section.docx > article");

        articles.forEach((article) => {
            Array.from(article.children).forEach((child) => {
                const tag = child.tagName.toLowerCase();
                if (tag === "table") {
                    const rows = [];
                    child.querySelectorAll("tr").forEach((tr) => {
                        const rowCells = [];
                        tr.querySelectorAll("td, th").forEach((td) => {
                            rowCells.push(extractParagraphText(td).trim());
                        });
                        if (rowCells.length > 0) {
                            rows.push(rowCells);
                        }
                    });
                    tables.push(rows);
                } else if (tag === "ul" || tag === "ol") {
                    child.querySelectorAll(":scope > li").forEach((item) => {
                        paragraphs.push(extractParagraphText(item));
                    });
                } else if (tag === "p" || tag === "div" || /^h[1-6]$/.test(tag)) {
                    paragraphs.push(extractParagraphText(child));
                }
            });
        });

        return { paragraphs, tables };
    }

    function cssColorToHex(value) {
        if (!value || value === "transparent" || value === "rgba(0, 0, 0, 0)") return null;
        const match = value.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/i);
        if (!match) return null;
        return "#" + match.slice(1, 4).map((part) => Number(part).toString(16).padStart(2, "0")).join("");
    }

    function collectFormattedParagraphs() {
        const result = [];
        const articles = docxContainer.querySelectorAll("section.docx > article");
        const collectRuns = (block) => {
            const runs = [];
            const walk = (node) => {
                if (node.nodeType === Node.TEXT_NODE) {
                    if (!node.nodeValue) return;
                    const parent = node.parentElement || block;
                    const style = window.getComputedStyle(parent);
                    const sizePx = Number.parseFloat(style.fontSize);
                    const run = {
                        text: node.nodeValue,
                        href: parent.closest("a")?.getAttribute("href") || null,
                        bold: Number.parseInt(style.fontWeight, 10) >= 600 || style.fontWeight === "bold",
                        italic: style.fontStyle === "italic",
                        underline: style.textDecorationLine.includes("underline"),
                        strike: style.textDecorationLine.includes("line-through"),
                        color: cssColorToHex(style.color),
                        highlight: cssColorToHex(style.backgroundColor),
                        font: style.fontFamily.split(",")[0].replace(/[\"']/g, "").trim() || null,
                        size: Number.isFinite(sizePx) ? Math.round(sizePx * 0.75 * 10) / 10 : null,
                    };
                    const previous = runs[runs.length - 1];
                    if (previous && Object.keys(run).every((key) => key === "text" || previous[key] === run[key])) {
                        previous.text += run.text;
                    } else {
                        runs.push(run);
                    }
                    return;
                }
                if (node.nodeType !== Node.ELEMENT_NODE) return;
                if (["SCRIPT", "STYLE"].includes(node.tagName)) return;
                Array.from(node.childNodes).forEach(walk);
            };
            walk(block);
            return runs;
        };
        articles.forEach((article) => {
            Array.from(article.children).forEach((block) => {
                const tag = block.tagName.toLowerCase();
                if (tag === "table") return;
                if (tag === "ul" || tag === "ol") {
                    block.querySelectorAll(":scope > li").forEach((item) => result.push(collectRuns(item)));
                } else {
                    result.push(collectRuns(block));
                }
            });
        });
        return result;
    }

    function collectParagraphMetadata() {
        const alignments = [];
        const styles = [];
        docxContainer.querySelectorAll("section.docx > article").forEach((article) => {
            Array.from(article.children).forEach((block) => {
                const tag = block.tagName.toLowerCase();
                if (tag === "table") return;
                if (tag === "ul" || tag === "ol") {
                    block.querySelectorAll(":scope > li").forEach((item) => {
                        const align = window.getComputedStyle(item).textAlign;
                        alignments.push(["left", "center", "right", "justify"].includes(align) ? align : "left");
                        styles.push(tag === "ul" ? "li-ul" : "li-ol");
                    });
                    return;
                }
                const align = window.getComputedStyle(block).textAlign;
                alignments.push(["left", "center", "right", "justify"].includes(align) ? align : "left");
                styles.push(["h1", "h2", "h3"].includes(tag) ? tag : "p");
            });
        });
        return { alignments, styles };
    }

    function collectFormattedTables() {
        const result = [];
        docxContainer.querySelectorAll("section.docx > article table").forEach((table) => {
            const rows = [];
            table.querySelectorAll("tr").forEach((tr) => {
                const cells = [];
                tr.querySelectorAll("td, th").forEach((cell) => {
                    const runs = [];
                    const walk = (node) => {
                        if (node.nodeType === Node.TEXT_NODE) {
                            if (!node.nodeValue) return;
                            const parent = node.parentElement || cell;
                            const style = window.getComputedStyle(parent);
                            const sizePx = Number.parseFloat(style.fontSize);
                            runs.push({
                                text: node.nodeValue,
                                href: parent.closest("a")?.getAttribute("href") || null,
                                bold: Number.parseInt(style.fontWeight, 10) >= 600 || style.fontWeight === "bold",
                                italic: style.fontStyle === "italic",
                                underline: style.textDecorationLine.includes("underline"),
                                strike: style.textDecorationLine.includes("line-through"),
                                color: cssColorToHex(style.color),
                                highlight: cssColorToHex(style.backgroundColor),
                                font: style.fontFamily.split(",")[0].replace(/[\"']/g, "").trim() || null,
                                size: Number.isFinite(sizePx) ? Math.round(sizePx * 0.75 * 10) / 10 : null,
                            });
                            return;
                        }
                        if (node.nodeType === Node.ELEMENT_NODE) Array.from(node.childNodes).forEach(walk);
                    };
                    walk(cell);
                    cells.push(runs);
                });
                if (cells.length) rows.push(cells);
            });
            result.push(rows);
        });
        return result;
    }

    function setupFormattingToolbar() {
        const toolbar = document.getElementById("word-toolbar");
        if (!toolbar || !canEdit) return;
        let savedRange = null;
        const rememberSelection = () => {
            const selection = window.getSelection();
            if (selection && selection.rangeCount && docxContainer.contains(selection.anchorNode)) {
                savedRange = selection.getRangeAt(0).cloneRange();
            }
        };
        const restoreSelection = () => {
            if (!savedRange) return;
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(savedRange);
        };
        document.addEventListener("selectionchange", rememberSelection);
        toolbar.addEventListener("mousedown", (event) => {
            if (event.target.closest("button")) event.preventDefault();
        });
        toolbar.querySelectorAll("[data-command]").forEach((button) => {
            button.addEventListener("click", () => {
                const command = button.dataset.command;
                if (collaborative && (command === "undo" || command === "redo")) {
                    sharedSession?.editor[command]();
                    return;
                }
                restoreSelection();
                if (command === "insertTable") {
                    document.execCommand("insertHTML", false,
                        "<table><tr><td><p><br></p></td><td><p><br></p></td></tr>" +
                        "<tr><td><p><br></p></td><td><p><br></p></td></tr></table><p><br></p>");
                } else {
                    document.execCommand(command, false, null);
                }
                rememberSelection();
            });
        });
        document.getElementById("font-family")?.addEventListener("change", (event) => {
            restoreSelection();
            document.execCommand("fontName", false, event.target.value);
            rememberSelection();
        });
        document.getElementById("font-size")?.addEventListener("change", (event) => {
            restoreSelection();
            document.execCommand("fontSize", false, event.target.value);
            rememberSelection();
        });
        document.getElementById("text-color")?.addEventListener("input", (event) => {
            restoreSelection();
            document.execCommand("foreColor", false, event.target.value);
            rememberSelection();
        });
        document.getElementById("highlight-color")?.addEventListener("input", (event) => {
            restoreSelection();
            document.execCommand("hiliteColor", false, event.target.value);
            rememberSelection();
        });
        document.getElementById("paragraph-format")?.addEventListener("change", (event) => {
            restoreSelection();
            document.execCommand("formatBlock", false, event.target.value);
            rememberSelection();
        });
        document.getElementById("insert-link-btn")?.addEventListener("click", () => {
            restoreSelection();
            const url = window.prompt("Введите адрес ссылки:", "https://");
            if (url) document.execCommand("createLink", false, url);
            rememberSelection();
        });
    }

    function enableInlineTextEditing(enabled = true) {
        if (!canEdit) return;
        const articles = docxContainer.querySelectorAll("section.docx > article");
        articles.forEach((article) => {
            article.setAttribute("contenteditable", String(enabled));
            article.setAttribute("spellcheck", "false");
            article.classList.toggle("editable-article", enabled);

            // Вставляем только чистый текст при вставке из буфера (без чужеродного HTML)
            article.addEventListener("paste", (event) => {
                event.preventDefault();
                const plainText = (event.clipboardData || window.clipboardData).getData("text/plain");
                document.execCommand("insertText", false, plainText);
            });
        });
    }

    // ===== 5. Сохранение в текущий файл (Владелец + Редактор) =====

    async function saveCurrentDocument() {
        if (!canEdit || !saveBtn || saveBtn.disabled) return;
        if (collaborative) {
            saveBtn.disabled = true;
            try {
                if (!sharedSession) throw new Error("Дождитесь подключения к документу.");
                await sharedSession.confirmSaved();
                showToast("Изменения сохранены.");
            } catch (error) {
                showToast(error.message, "error");
            } finally {
                saveBtn.disabled = false;
            }
            return;
        }
        const changes = legacyChanges;
        const payload = collectEditedContent();
        payload.formatted_paragraphs = collectFormattedParagraphs();
        payload.formatted_tables = collectFormattedTables();
        const paragraphMetadata = collectParagraphMetadata();
        payload.paragraph_alignments = paragraphMetadata.alignments;
        payload.paragraph_styles = paragraphMetadata.styles;

        saveBtn.disabled = true;
        try {
            const response = await fetch(`/api/documents/${documentId}/save`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });

            if (response.ok) {
                legacyChanges -= changes;
                showToast("Изменения успешно сохранены в файле", "success");
            } else if (response.status === 409) {
                openCollaborativeReader();
            } else {
                const data = await response.json().catch(() => null);
                showToast(data?.detail || "Не удалось сохранить изменения.", "error");
            }
        } catch {
            showToast("Ошибка соединения с сервером.", "error");
        } finally {
            saveBtn.disabled = false;
        }
    }

    if (saveBtn) {
        saveBtn.addEventListener("click", saveCurrentDocument);
    }

    // Горячая клавиша Ctrl+S для владельца и редактора
    if (canEdit) {
        document.addEventListener("keydown", (event) => {
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
                event.preventDefault();
                saveCurrentDocument();
            }
        });
    }

    // ===== 6. "Сохранить как..." (Только владелец) =====

    function openSaveAsModal() {
        if (!saveAsOverlay) return;
        saveAsError.classList.add("hidden");
        const stem = documentTitle.replace(/\.docx$/i, "");
        saveAsTitleInput.value = `${stem} (копия).docx`;
        saveAsOverlay.classList.remove("hidden");
        saveAsTitleInput.focus();
        saveAsTitleInput.select();
    }

    function closeSaveAsModal() {
        saveAsOverlay?.classList.add("hidden");
    }

    saveAsBtn?.addEventListener("click", openSaveAsModal);
    saveAsCloseX?.addEventListener("click", closeSaveAsModal);
    saveAsCancelBtn?.addEventListener("click", closeSaveAsModal);

    if (collaborative) {
        downloadLink?.addEventListener("click", async (event) => {
            event.preventDefault();
            try {
                if (!sharedSession) throw new Error("Дождитесь подключения к документу.");
                await sharedSession.confirmSaved();
                const response = await fetch(downloadLink.href);
                if (!response.ok) {
                    const data = await response.json();
                    throw new Error(data.detail);
                }
                const url = URL.createObjectURL(await response.blob());
                const file = document.createElement("a");
                file.href = url;
                file.download = documentTitle;
                file.click();
                setTimeout(() => URL.revokeObjectURL(url), 1000);
            } catch (error) {
                showToast(error.message, "error");
            }
        });
    }

    if (saveAsForm) {
        saveAsForm.addEventListener("submit", async (event) => {
            event.preventDefault();
            saveAsError.classList.add("hidden");

            const newTitle = saveAsTitleInput.value.trim();
            if (!newTitle) return;

            const inheritRadio = saveAsForm.querySelector('input[name="inherit_access"]:checked');
            const inheritAccess = inheritRadio ? inheritRadio.value === "true" : true;
            saveAsSubmitBtn.disabled = true;
            try {
                const payload = { new_title: newTitle, inherit_access: inheritAccess };
                if (collaborative) {
                    if (!sharedSession) throw new Error("Дождитесь подключения к документу.");
                    await sharedSession.confirmSaved();
                } else {
                    const metadata = collectParagraphMetadata();
                    Object.assign(payload, collectEditedContent(), {
                        formatted_paragraphs: collectFormattedParagraphs(),
                        formatted_tables: collectFormattedTables(),
                        paragraph_alignments: metadata.alignments,
                        paragraph_styles: metadata.styles,
                    });
                }
                const response = await fetch(`/api/documents/${documentId}/save-as`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                });

                const data = await response.json().catch(() => null);
                if (response.ok && data) {
                    closeSaveAsModal();
                    showToast(`Создан новый файл «${data.title}». Переходим в него...`, "success");
                    setTimeout(() => {
                        window.location.href = `/documents/${data.id}`;
                    }, 700);
                } else {
                    saveAsError.textContent = data?.detail || "Не удалось сохранить копию файла.";
                    saveAsError.classList.remove("hidden");
                }
            } catch (error) {
                saveAsError.textContent = error.message || "Ошибка соединения с сервером.";
                saveAsError.classList.remove("hidden");
            } finally {
                saveAsSubmitBtn.disabled = false;
            }
        });
    }

    // ===== 7. Масштаб и счётчик страниц =====

    function applyZoom() {
        const scale = zoomPercent / 100;
        zoomResetBtn.textContent = `${zoomPercent}%`;
        zoomStage.style.transform = `scale(${scale})`;
        zoomStage.style.transformOrigin = "top center";
    }

    zoomOutBtn?.addEventListener("click", () => {
        zoomPercent = Math.max(50, zoomPercent - 10);
        applyZoom();
    });

    zoomInBtn?.addEventListener("click", () => {
        zoomPercent = Math.min(200, zoomPercent + 10);
        applyZoom();
    });

    zoomResetBtn?.addEventListener("click", () => {
        zoomPercent = 100;
        applyZoom();
    });

    function setupPageCounter() {
        const pages = Array.from(docxContainer.querySelectorAll("section.docx"));
        const total = pages.length;
        if (total === 0) return;

        pageCounter.textContent = `Стр. 1 / ${total}`;
        pageCounter.classList.remove("hidden");

        const observer = new IntersectionObserver(
            (entries) => {
                let bestEntry = null;
                entries.forEach((entry) => {
                    if (entry.isIntersecting) {
                        if (!bestEntry || entry.intersectionRatio > bestEntry.intersectionRatio) {
                            bestEntry = entry;
                        }
                    }
                });
                if (bestEntry) {
                    const pageIndex = pages.indexOf(bestEntry.target) + 1;
                    pageCounter.textContent = `Стр. ${pageIndex} / ${total}`;
                }
            },
            { threshold: [0.2, 0.5, 0.8] }
        );

        pages.forEach((page) => observer.observe(page));
    }

    // ===== 8. Рендеринг документа =====

    async function renderCollaborativeDocument() {
        const connectionStatus = document.getElementById("collaboration-status");
        const participants = document.getElementById("collaboration-participants");
        const { userId, userName, userColor, userRole } = document.body.dataset;
        try {
            if (canEdit && !await renderDocument(true)) return;
            const { connectEditor } = await import("./collaboration.bundle.js");
            docxContainer.classList.add("collaborative-document");
            sharedSession = connectEditor({
                element: docxContainer,
                path: "/ws/documents",
                documentId,
                user: { id: Number(userId), name: userName, color: userColor, role: userRole },
                canEdit,
            });
            const { editor, provider } = sharedSession;
            enableInlineTextEditing(false);
            setupFormattingToolbar();
            setupPageCounter();
            docxContainer.addEventListener("keydown", (event) => {
                if (!(event.ctrlKey || event.metaKey)) return;
                const key = event.key.toLowerCase();
                if (key !== "z" && key !== "y") return;
                event.preventDefault();
                if (key === "y" || event.shiftKey) editor.redo();
                else editor.undo();
            });
            provider.on("sync", (synced) => {
                if (synced) loadingBox.classList.add("hidden");
                connectionStatus.textContent = synced ? "Совместная работа" : "Переподключение…";
            });
            provider.on("connection-close", (event) => {
                if (event?.code === 4001) window.location.reload();
                else if (!hasClosed) {
                    connectionStatus.textContent = "Соединение прервано. Переподключаемся…";
                }
            });

            let participantList = "";
            function renderParticipants() {
                const users = new Map();
                for (const { user } of provider.awareness.getStates().values()) {
                    if (user?.id) users.set(user.id, user);
                }
                const members = Array.from(users.values());
                const nextList = JSON.stringify(members);
                if (nextList === participantList) return;
                participantList = nextList;
                participants.replaceChildren(...members.map((user) => {
                    const item = document.createElement("li");
                    const label = { owner: "Владелец", editor: "Редактор", viewer: "Зритель" };
                    item.textContent = `${user.name}${user.id === Number(userId) ? " (вы)" : ""}`;
                    item.title = label[user.role];
                    item.setAttribute("aria-label", `${item.textContent}, ${item.title}`);
                    item.style.borderColor = user.color;
                    return item;
                }));
            }
            renderParticipants();
            provider.awareness.on("change", renderParticipants);
        } catch {
            loadingBox.classList.add("hidden");
            errorBox.textContent = "Не удалось открыть совместный редактор.";
            errorBox.classList.remove("hidden");
        }
    }

    async function renderDocument(layout = false) {
        try {
            const response = await fetch(`/api/documents/${documentId}/content${layout ? "?layout=true" : ""}`);
            if (response.status === 401) {
                window.location.href = "/login";
                return;
            }
            if (response.status === 409) {
                openCollaborativeReader();
                return;
            }
            if (!response.ok) {
                throw new Error("Не удалось загрузить файл документа с сервера.");
            }

            const [{ renderAsync }, blob] = await Promise.all([
                import("./docx-preview.bundle.js"),
                response.blob(),
            ]);
            await renderAsync(blob, docxContainer, null, {
                className: "docx",
                inWrapper: true,
                ignoreWidth: false,
                ignoreHeight: false,
                ignoreFonts: false,
                breakPages: true,
                ignoreLastRenderedPageBreak: false,
                experimental: true,
                trimXmlWhitespace: true,
                useBase64URL: true,
                renderHeaders: true,
                renderFooters: true,
                renderFootnotes: true,
                renderEndnotes: true,
            });

            if (!layout) {
                loadingBox.classList.add("hidden");
                enableInlineTextEditing();
                setupFormattingToolbar();
                setupPageCounter();
            }
            return true;
        } catch (err) {
            loadingBox.classList.add("hidden");
            errorBox.textContent =
                err instanceof Error ? err.message : "Ошибка при отображении документа.";
            errorBox.classList.remove("hidden");
        }
    }

    window.addEventListener("pageshow", (event) => {
        if (event.persisted) sendHeartbeat();
    });
    if (collaborative) renderCollaborativeDocument();
    else renderDocument();
});
