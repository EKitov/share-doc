document.addEventListener("DOMContentLoaded", () => {
    const documentId = document.body.dataset.documentId;
    const closeBtn = document.getElementById("close-doc-btn");
    const loadingBox = document.getElementById("reader-loading");
    const errorBox = document.getElementById("reader-error");
    const docxContainer = document.getElementById("docx-container");
    const zoomStage = document.getElementById("docx-zoom-stage");
    const pageCounter = document.getElementById("page-counter");

    const zoomOutBtn = document.getElementById("zoom-out-btn");
    const zoomInBtn = document.getElementById("zoom-in-btn");
    const zoomResetBtn = document.getElementById("zoom-reset-btn");

    let hasClosed = false;
    let zoomPercent = 100;
    const HEARTBEAT_INTERVAL_MS = 15000;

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

    // ===== 2. Управление масштабом =====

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

    // ===== 3. Счётчик страниц при прокрутке =====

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

    // ===== 4. Загрузка и рендеринг DOCX со стилями и страницами =====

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
            setupPageCounter();
        } catch (err) {
            loadingBox.classList.add("hidden");
            errorBox.textContent =
                err instanceof Error ? err.message : "Ошибка при отображении документа.";
            errorBox.classList.remove("hidden");
        }
    }

    const readerAccessBtn = document.getElementById("reader-access-btn");
    if (readerAccessBtn) {
        readerAccessBtn.addEventListener("click", () => {
            const docTitle = readerAccessBtn.dataset.docTitle || "";
            if (typeof window.openAccessModal === "function") {
                window.openAccessModal(documentId, docTitle, (info) => {
                    // Если владелец передал права другому пользователю, прячем кнопку "Доступ"
                    if (info?.ownershipTransferred) {
                        readerAccessBtn.classList.add("hidden");
                    }
                });
            }
        });
    }

    renderDocument();
});