document.addEventListener("DOMContentLoaded", () => {
    const documentId = document.body.dataset.documentId;
    const documentTitle = document.body.dataset.documentTitle || "document.docx";
    const canEdit = document.body.dataset.canEdit === "true";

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

    // ===== 1. Отслеживание активности (Heartbeat + выход) =====

    async function sendHeartbeat() {
        if (hasClosed) return;
        try {
            await fetch(`/api/documents/${documentId}/heartbeat`, { method: "POST" });
        } catch {
            // Повторим на следующем интервале
        }
    }

    const heartbeatTimer = setInterval(sendHeartbeat, HEARTBEAT_INTERVAL_MS);

    function sendCloseBeacon() {
        if (hasClosed) return;
        hasClosed = true;
        clearInterval(heartbeatTimer);
        navigator.sendBeacon(`/api/documents/${documentId}/close`);
    }

    window.addEventListener("pagehide", sendCloseBeacon);
    window.addEventListener("beforeunload", sendCloseBeacon);

    if (closeBtn) {
        closeBtn.addEventListener("click", async () => {
            if (hasClosed) return;
            hasClosed = true;
            clearInterval(heartbeatTimer);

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
                } else if (tag === "p" || tag === "div" || /^h[1-6]$/.test(tag)) {
                    paragraphs.push(extractParagraphText(child));
                }
            });
        });

        return { paragraphs, tables };
    }

    function enableInlineTextEditing() {
        if (!canEdit) return;
        const articles = docxContainer.querySelectorAll("section.docx > article");
        articles.forEach((article) => {
            article.setAttribute("contenteditable", "true");
            article.setAttribute("spellcheck", "false");
            article.classList.add("editable-article");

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
        if (!canEdit || !saveBtn) return;
        const payload = collectEditedContent();

        saveBtn.disabled = true;
        try {
            const response = await fetch(`/api/documents/${documentId}/save`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });

            if (response.ok) {
                showToast("Изменения успешно сохранены в файле", "success");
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

    if (saveAsForm) {
        saveAsForm.addEventListener("submit", async (event) => {
            event.preventDefault();
            saveAsError.classList.add("hidden");

            const newTitle = saveAsTitleInput.value.trim();
            if (!newTitle) return;

            const inheritRadio = saveAsForm.querySelector('input[name="inherit_access"]:checked');
            const inheritAccess = inheritRadio ? inheritRadio.value === "true" : true;
            const content = collectEditedContent();

            saveAsSubmitBtn.disabled = true;
            try {
                const response = await fetch(`/api/documents/${documentId}/save-as`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        new_title: newTitle,
                        inherit_access: inheritAccess,
                        paragraphs: content.paragraphs,
                        tables: content.tables,
                    }),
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
            } catch {
                saveAsError.textContent = "Ошибка соединения с сервером.";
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

    async function renderDocument() {
        if (typeof window.docx === "undefined") {
            loadingBox.classList.add("hidden");
            errorBox.textContent =
                "Не удалось загрузить библиотеку отображения DOCX. Проверьте подключение к интернету.";
            errorBox.classList.remove("hidden");
            return;
        }

        try {
            const response = await fetch(`/api/documents/${documentId}/content`);
            if (response.status === 401) {
                window.location.href = "/login";
                return;
            }
            if (!response.ok) {
                throw new Error("Не удалось загрузить файл документа с сервера.");
            }

            const blob = await response.blob();

            await window.docx.renderAsync(blob, docxContainer, null, {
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

            loadingBox.classList.add("hidden");
            enableInlineTextEditing();
            setupPageCounter();
        } catch (err) {
            loadingBox.classList.add("hidden");
            errorBox.textContent =
                err instanceof Error ? err.message : "Ошибка при отображении документа.";
            errorBox.classList.remove("hidden");
        }
    }

    renderDocument();
});