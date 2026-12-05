document.addEventListener("DOMContentLoaded", () => {
    const MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024; // 10 МБ
    const ROLE_LABELS = {
        owner: "Владелец",
        editor: "Редактор",
        viewer: "Зритель",
    };

    const avatarBtn = document.getElementById("avatar-btn");
    const avatarDropdown = document.getElementById("avatar-dropdown");
    const logoutBtn = document.getElementById("logout-btn");
    const menuUploadBtn = document.getElementById("menu-upload-btn");
    const fabUploadBtn = document.getElementById("fab-upload-btn");
    const fileInput = document.getElementById("docx-file-input");

    const searchInput = document.getElementById("workspace-search");
    const searchClearBtn = document.getElementById("search-clear-btn");

    const notifBtn = document.getElementById("notif-btn");
    const notifBadge = document.getElementById("notif-badge");
    const notifDropdown = document.getElementById("notif-dropdown");
    const notifReadAllBtn = document.getElementById("notif-read-all-btn");
    const notifList = document.getElementById("notif-list");

    const workspaceMain = document.getElementById("workspace-main");
    const emptyState = document.getElementById("empty-state");
    const emptyStateText = document.getElementById("empty-state-text");
    const sectionsContainer = document.getElementById("sections-container");
    const toast = document.getElementById("toast");

    // Храним состояние свёрнутых разделов, чтобы они не раскрывались сами при автообновлении
    const collapsedSections = new Set();
    let toastTimer = null;
    let searchDebounceTimer = null;

    function showToast(message, type = "error") {
        toast.textContent = message;
        toast.className = `toast ${type}`;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => {
            toast.classList.add("hidden");
        }, 4000);
    }

    window.showWorkspaceToast = showToast;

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

    function isAnyFileMenuOpen() {
        return Boolean(document.querySelector(".file-menu-dropdown:not(.hidden)"));
    }

    // ===== Выпадающие меню шапки (Аватар и Колокольчик) =====

    if (avatarBtn && avatarDropdown) {
        avatarBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            closeAllFileMenus();
            notifDropdown?.classList.add("hidden");
            const isHidden = avatarDropdown.classList.toggle("hidden");
            avatarBtn.setAttribute("aria-expanded", String(!isHidden));
        });
    }

    if (notifBtn && notifDropdown) {
        notifBtn.addEventListener("click", async (event) => {
            event.stopPropagation();
            closeAllFileMenus();
            avatarDropdown?.classList.add("hidden");
            const isHidden = notifDropdown.classList.toggle("hidden");
            notifBtn.setAttribute("aria-expanded", String(!isHidden));
            if (!isHidden) {
                await loadNotifications();
            }
        });
    }

    document.addEventListener("click", (event) => {
        if (avatarDropdown && !avatarDropdown.contains(event.target) && event.target !== avatarBtn) {
            avatarDropdown.classList.add("hidden");
            avatarBtn?.setAttribute("aria-expanded", "false");
        }
        if (notifDropdown && !notifDropdown.contains(event.target) && !notifBtn.contains(event.target)) {
            notifDropdown.classList.add("hidden");
            notifBtn?.setAttribute("aria-expanded", "false");
        }
        if (!event.target.closest(".file-menu-wrap")) {
            closeAllFileMenus();
        }
    });

    if (logoutBtn) {
        logoutBtn.addEventListener("click", async () => {
            try {
                await fetch("/api/auth/logout", { method: "POST" });
            } finally {
                window.location.href = "/login";
            }
        });
    }

    // ===== Уведомления (Колокольчик) =====

    async function loadNotifications() {
        try {
            const response = await fetch("/api/notifications");
            if (!response.ok) return;
            const data = await response.json();

            const unreadCount = data.unread_count || 0;
            if (unreadCount > 0) {
                notifBadge.textContent = unreadCount > 99 ? "99+" : String(unreadCount);
                notifBadge.classList.remove("hidden");
            } else {
                notifBadge.classList.add("hidden");
            }

            const items = data.items || [];
            notifList.innerHTML = "";

            if (items.length === 0) {
                const empty = document.createElement("div");
                empty.className = "notif-empty";
                empty.textContent = "Уведомлений пока нет";
                notifList.appendChild(empty);
                return;
            }

            items.forEach((item) => {
                const row = document.createElement("div");
                row.className = `notif-item ${item.is_read ? "" : "unread"}`;

                const dateEl = document.createElement("div");
                dateEl.className = "notif-date";
                dateEl.textContent = formatDate(item.created_at);

                const msgEl = document.createElement("div");
                msgEl.className = "notif-msg";
                msgEl.textContent = item.message;

                row.appendChild(dateEl);
                row.appendChild(msgEl);
                notifList.appendChild(row);
            });
        } catch {
            // Игнорируем сетевые ошибки при фоновом опросе
        }
    }

    if (notifReadAllBtn) {
        notifReadAllBtn.addEventListener("click", async () => {
            try {
                await fetch("/api/notifications/read-all", { method: "POST" });
                await loadNotifications();
            } catch {
                showToast("Не удалось обновить статус уведомлений.", "error");
            }
        });
    }

    // ===== Поиск файлов =====

    if (searchInput) {
        searchInput.addEventListener("input", () => {
            const hasValue = searchInput.value.trim().length > 0;
            searchClearBtn.classList.toggle("hidden", !hasValue);

            clearTimeout(searchDebounceTimer);
            searchDebounceTimer = setTimeout(() => {
                loadDocuments(true);
            }, 220);
        });
    }

    if (searchClearBtn) {
        searchClearBtn.addEventListener("click", () => {
            searchInput.value = "";
            searchClearBtn.classList.add("hidden");
            loadDocuments(true);
        });
    }

    // ===== Загрузка .docx файла =====

    function openFilePicker() {
        avatarDropdown?.classList.add("hidden");
        fileInput.value = "";
        fileInput.click();
    }

    menuUploadBtn?.addEventListener("click", openFilePicker);
    fabUploadBtn?.addEventListener("click", openFilePicker);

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
                await loadDocuments(true);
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

    // ===== Рендеринг карточек и сворачиваемых разделов =====

    function createFileCard(doc) {
        const card = document.createElement("div");
        card.className = "file-card";
        card.title = "Двойной клик — открыть документ";

        card.addEventListener("dblclick", (event) => {
            if (event.target.closest(".file-menu-wrap")) return;
            window.location.href = `/documents/${doc.id}`;
        });

        const thumbBox = document.createElement("div");
        thumbBox.className = "file-thumb-box";
        const thumbImg = document.createElement("img");
        thumbImg.className = "file-thumb-img";
        thumbImg.src = doc.thumbnail_url;
        thumbImg.alt = `Первая страница ${doc.title}`;
        thumbBox.appendChild(thumbImg);

        // Бейдж роли пользователя на превью
        const roleBadge = document.createElement("span");
        roleBadge.className = `role-badge role-${doc.role}`;
        roleBadge.textContent = ROLE_LABELS[doc.role] || doc.role;
        thumbBox.appendChild(roleBadge);

        const body = document.createElement("div");
        body.className = "file-card-body";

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
        accessBtn.disabled = !doc.is_owner;
        accessBtn.textContent = doc.is_owner
            ? "Управление правами"
            : "Управление правами (только владелец)";

        if (doc.is_owner) {
            accessBtn.addEventListener("click", (event) => {
                event.stopPropagation();
                closeAllFileMenus();
                if (typeof window.openAccessModal === "function") {
                    window.openAccessModal(doc.id, doc.title, () => loadDocuments(true));
                }
            });
        }

        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = `file-menu-item ${doc.is_owner ? "danger" : ""}`;
        deleteBtn.disabled = !doc.is_owner;
        deleteBtn.textContent = doc.is_owner
            ? "Удалить файл"
            : "Удалить файл (только владелец)";

        if (doc.is_owner) {
            deleteBtn.addEventListener("click", async (event) => {
                event.stopPropagation();
                closeAllFileMenus();
                if (!confirm(`Удалить файл «${doc.title}»?`)) return;

                try {
                    const resp = await fetch(`/api/documents/${doc.id}`, { method: "DELETE" });
                    if (resp.ok) {
                        showToast(`Файл «${doc.title}» удалён`, "success");
                        await loadDocuments(true);
                    } else {
                        const data = await resp.json().catch(() => null);
                        showToast(data?.detail || "Не удалось удалить файл.", "error");
                    }
                } catch {
                    showToast("Ошибка соединения с сервером.", "error");
                }
            });
        }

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

        const dates = document.createElement("div");
        dates.className = "file-dates";
        const createdLine = document.createElement("span");
        createdLine.textContent = `Создан: ${formatDate(doc.created_at)}`;
        const updatedLine = document.createElement("span");
        updatedLine.textContent = `Изменён: ${formatDate(doc.updated_at)}`;
        dates.appendChild(createdLine);
        dates.appendChild(updatedLine);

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

    function createCollapsibleSection(sectionKey, title, subtitle, files) {
        const sectionEl = document.createElement("section");
        sectionEl.className = "files-section";

        const isCollapsed = collapsedSections.has(sectionKey);

        const toggleBtn = document.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.className = "section-header";
        toggleBtn.setAttribute("aria-expanded", String(!isCollapsed));
        toggleBtn.innerHTML = `
            <svg class="section-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
                <polyline points="6 9 12 15 18 9"/>
            </svg>
            <span class="section-title"></span>
            ${subtitle ? `<span class="section-subtitle"></span>` : ""}
            <span class="section-badge">${files.length}</span>
        `;
        toggleBtn.querySelector(".section-title").textContent = title;
        if (subtitle) {
            toggleBtn.querySelector(".section-subtitle").textContent = subtitle;
        }

        const gridEl = document.createElement("div");
        gridEl.className = `files-grid ${isCollapsed ? "hidden" : ""}`;
        files.forEach((doc) => {
            gridEl.appendChild(createFileCard(doc));
        });

        toggleBtn.addEventListener("click", () => {
            const expanded = toggleBtn.getAttribute("aria-expanded") === "true";
            toggleBtn.setAttribute("aria-expanded", String(!expanded));
            gridEl.classList.toggle("hidden", expanded);
            if (expanded) {
                collapsedSections.add(sectionKey);
            } else {
                collapsedSections.delete(sectionKey);
            }
        });

        sectionEl.appendChild(toggleBtn);
        sectionEl.appendChild(gridEl);
        return sectionEl;
    }

    async function loadDocuments(force = false) {
        if (!force && isAnyFileMenuOpen()) {
            return;
        }

        const searchQuery = searchInput ? searchInput.value.trim() : "";
        const url = searchQuery
            ? `/api/documents?search=${encodeURIComponent(searchQuery)}`
            : "/api/documents";

        try {
            const response = await fetch(url);
            if (response.status === 401) {
                window.location.href = "/login";
                return;
            }
            if (!response.ok) return;

            const data = await response.json();
            const myFiles = data.my_files || [];
            const sharedSections = data.shared_sections || [];

            sectionsContainer.innerHTML = "";

            const totalFilesCount =
                myFiles.length +
                sharedSections.reduce((acc, s) => acc + (s.files?.length || 0), 0);

            if (totalFilesCount === 0) {
                workspaceMain.classList.remove("has-files");
                sectionsContainer.classList.add("hidden");
                emptyState.classList.remove("hidden");
                emptyStateText.textContent = searchQuery
                    ? `По запросу «${searchQuery}» файлов не найдено`
                    : "У вас пока нет файлов";
                return;
            }

            workspaceMain.classList.add("has-files");
            emptyState.classList.add("hidden");
            sectionsContainer.classList.remove("hidden");

            if (myFiles.length > 0) {
                sectionsContainer.appendChild(
                    createCollapsibleSection("my-files", "Мои файлы", "", myFiles)
                );
            }

            sharedSections.forEach((sec) => {
                if (sec.files && sec.files.length > 0) {
                    sectionsContainer.appendChild(
                        createCollapsibleSection(
                            `owner-${sec.owner_id}`,
                            sec.section_title,
                            `(${sec.owner_full_name})`,
                            sec.files
                        )
                    );
                }
            });
        } catch {
            // Игнорируем ошибки фонового обновления
        }
    }

    loadDocuments(true);
    loadNotifications();

    setInterval(() => {
        loadDocuments(false);
        loadNotifications();
    }, 10000);

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) {
            loadDocuments(false);
            loadNotifications();
        }
    });
});