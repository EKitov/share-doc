document.addEventListener("DOMContentLoaded", () => {
    const MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024; // 10 МБ

    const avatarBtn = document.getElementById("avatar-btn");
    const dropdown = document.getElementById("avatar-dropdown");
    const logoutBtn = document.getElementById("logout-btn");
    const menuUploadBtn = document.getElementById("menu-upload-btn");
    const fabUploadBtn = document.getElementById("fab-upload-btn");
    const fileInput = document.getElementById("docx-file-input");

    const workspaceMain = document.getElementById("workspace-main");
    const emptyState = document.getElementById("empty-state");
    const myFilesSection = document.getElementById("my-files-section");
    const myFilesToggle = document.getElementById("my-files-toggle");
    const myFilesCount = document.getElementById("my-files-count");
    const myFilesGrid = document.getElementById("my-files-grid");
    const toast = document.getElementById("toast");

    let toastTimer = null;

    function showToast(message, type = "error") {
        toast.textContent = message;
        toast.className = `toast ${type}`;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => {
            toast.classList.add("hidden");
        }, 4000);
    }

    function formatDate(isoString) {
        const date = new Date(isoString);
        return date.toLocaleString("ru-RU", {
            day: "2-digit",
            month: "2-digit",
            year: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        });
    }

    function closeAllFileMenus() {
        document.querySelectorAll(".file-menu-dropdown").forEach((menu) => {
            menu.classList.add("hidden");
        });
    }

    // Меню аккаунта
    if (avatarBtn && dropdown) {
        avatarBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            closeAllFileMenus();
            const isHidden = dropdown.classList.toggle("hidden");
            avatarBtn.setAttribute("aria-expanded", String(!isHidden));
        });
    }

    document.addEventListener("click", (event) => {
        if (dropdown && !dropdown.contains(event.target) && event.target !== avatarBtn) {
            dropdown.classList.add("hidden");
            avatarBtn.setAttribute("aria-expanded", "false");
        }
        if (!event.target.closest(".file-menu-wrap")) {
            closeAllFileMenus();
        }
    });

    // Выход из аккаунта
    if (logoutBtn) {
        logoutBtn.addEventListener("click", async () => {
            try {
                await fetch("/api/auth/logout", { method: "POST" });
            } finally {
                window.location.href = "/login";
            }
        });
    }

    // Сворачивание / разворачивание "Мои файлы"
    if (myFilesToggle) {
        myFilesToggle.addEventListener("click", () => {
            const isExpanded = myFilesToggle.getAttribute("aria-expanded") === "true";
            myFilesToggle.setAttribute("aria-expanded", String(!isExpanded));
            myFilesGrid.classList.toggle("hidden", isExpanded);
        });
    }

    // Открытие диалога выбора файла (из меню аккаунта или FAB)
    function openFilePicker() {
        if (dropdown) {
            dropdown.classList.add("hidden");
            avatarBtn.setAttribute("aria-expanded", "false");
        }
        fileInput.value = "";
        fileInput.click();
    }

    if (menuUploadBtn) menuUploadBtn.addEventListener("click", openFilePicker);
    if (fabUploadBtn) fabUploadBtn.addEventListener("click", openFilePicker);

    // Загрузка файла по сети
    fileInput.addEventListener("change", async () => {
        const file = fileInput.files[0];
        if (!file) return;

        if (!file.name.toLowerCase().endsWith(".docx")) {
            showToast("Можно загружать только файлы формата .docx", "error");
            return;
        }
        if (file.size > MAX_FILE_SIZE_BYTES) {
            showToast("Файл слишком большой. Максимальный размер — 10 МБ.", "error");
            return;
        }

        const formData = new FormData();
        formData.append("file", file);

        fabUploadBtn.disabled = true;
        try {
            const response = await fetch("/api/documents/upload", {
                method: "POST",
                body: formData,
            });

            if (response.ok) {
                showToast(`Файл «${file.name}» успешно загружен`, "success");
                await loadDocuments();
                return;
            }

            const data = await response.json().catch(() => null);
            showToast(data?.detail || "Не удалось загрузить файл.", "error");
        } catch {
            showToast("Ошибка соединения с сервером.", "error");
        } finally {
            fabUploadBtn.disabled = false;
        }
    });

    // Создание карточки файла
    function createFileCard(doc) {
        const card = document.createElement("div");
        card.className = "file-card";
        card.title = "Двойной клик — открыть документ";

        // Двойной клик — открываем читалку
        card.addEventListener("dblclick", (event) => {
            if (event.target.closest(".file-menu-wrap")) return;
            window.location.href = `/documents/${doc.id}`;
        });

        // Превью первой страницы
        const thumbBox = document.createElement("div");
        thumbBox.className = "file-thumb-box";
        const thumbImg = document.createElement("img");
        thumbImg.className = "file-thumb-img";
        thumbImg.src = doc.thumbnail_url;
        thumbImg.alt = `Первая страница ${doc.title}`;
        thumbBox.appendChild(thumbImg);

        // Тело карточки
        const body = document.createElement("div");
        body.className = "file-card-body";

        // Заголовок + три точки
        const header = document.createElement("div");
        header.className = "file-card-header";

        const titleEl = document.createElement("div");
        titleEl.className = "file-title";
        titleEl.textContent = doc.title;

        const menuWrap = document.createElement("div");
        menuWrap.className = "file-menu-wrap";

        const dotsBtn = document.createElement("button");
        dotsBtn.type = "button";
        dotsBtn.className = "file-dots-btn";
        dotsBtn.setAttribute("aria-label", "Действия с файлом");
        dotsBtn.innerHTML = `
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
                <circle cx="12" cy="5" r="2"/>
                <circle cx="12" cy="12" r="2"/>
                <circle cx="12" cy="19" r="2"/>
            </svg>
        `;

        const menuDropdown = document.createElement("div");
        menuDropdown.className = "file-menu-dropdown hidden";

        const accessBtn = document.createElement("button");
        accessBtn.type = "button";
        accessBtn.className = "file-menu-item";
        accessBtn.disabled = true;
        accessBtn.textContent = "Управление правами (скоро)";

        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "file-menu-item danger";
        deleteBtn.textContent = "Удалить файл";

        deleteBtn.addEventListener("click", async (event) => {
            event.stopPropagation();
            closeAllFileMenus();
            if (!confirm(`Удалить файл «${doc.title}»?`)) return;

            try {
                const resp = await fetch(`/api/documents/${doc.id}`, { method: "DELETE" });
                if (resp.ok) {
                    showToast(`Файл «${doc.title}» удалён`, "success");
                    await loadDocuments();
                } else {
                    const data = await resp.json().catch(() => null);
                    showToast(data?.detail || "Не удалось удалить файл.", "error");
                }
            } catch {
                showToast("Ошибка соединения с сервером.", "error");
            }
        });

        dotsBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            const wasHidden = menuDropdown.classList.contains("hidden");
            closeAllFileMenus();
            if (wasHidden) {
                menuDropdown.classList.remove("hidden");
            }
        });

        menuDropdown.appendChild(accessBtn);
        menuDropdown.appendChild(deleteBtn);
        menuWrap.appendChild(dotsBtn);
        menuWrap.appendChild(menuDropdown);

        header.appendChild(titleEl);
        header.appendChild(menuWrap);

        // Даты
        const dates = document.createElement("div");
        dates.className = "file-dates";
        const createdLine = document.createElement("span");
        createdLine.textContent = `Создан: ${formatDate(doc.created_at)}`;
        const updatedLine = document.createElement("span");
        updatedLine.textContent = `Изменён: ${formatDate(doc.updated_at)}`;
        dates.appendChild(createdLine);
        dates.appendChild(updatedLine);

        // Работающие сейчас пользователи
        const activeRow = document.createElement("div");
        activeRow.className = "file-active-users";

        if (doc.active_users.length === 0) {
            activeRow.textContent = "Сейчас никто не работает";
        } else {
            const label = document.createElement("span");
            label.textContent = "Работают:";
            activeRow.appendChild(label);

            doc.active_users.forEach((u) => {
                const pill = document.createElement("span");
                pill.className = "active-pill";
                pill.title = `${u.full_name} (@${u.username})`;

                const miniAvatar = document.createElement("span");
                miniAvatar.className = "mini-avatar";
                miniAvatar.style.backgroundColor = u.avatar_color;
                miniAvatar.textContent = u.avatar_letter;

                const nameSpan = document.createElement("span");
                nameSpan.textContent = u.username;

                pill.appendChild(miniAvatar);
                pill.appendChild(nameSpan);
                activeRow.appendChild(pill);
            });
        }

        body.appendChild(header);
        body.appendChild(dates);
        body.appendChild(activeRow);

        card.appendChild(thumbBox);
        card.appendChild(body);
        return card;
    }

    // Загрузка списка файлов с сервера
    async function loadDocuments() {
        try {
            const response = await fetch("/api/documents");
            if (response.status === 401) {
                window.location.href = "/login";
                return;
            }
            if (!response.ok) return;

            const data = await response.json();
            const files = data.my_files || [];

            myFilesCount.textContent = String(files.length);
            myFilesGrid.innerHTML = "";

            if (files.length === 0) {
                workspaceMain.classList.remove("has-files");
                myFilesSection.classList.add("hidden");
                emptyState.classList.remove("hidden");
            } else {
                workspaceMain.classList.add("has-files");
                emptyState.classList.add("hidden");
                myFilesSection.classList.remove("hidden");

                files.forEach((doc) => {
                    myFilesGrid.appendChild(createFileCard(doc));
                });
            }
        } catch {
            // Тихо пропускаем при фоновом обновлении
        }
    }

    // Первая загрузка + периодическое обновление статусов работающих пользователей
    loadDocuments();
    setInterval(loadDocuments, 10000);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) {
            loadDocuments();
        }
    });
});