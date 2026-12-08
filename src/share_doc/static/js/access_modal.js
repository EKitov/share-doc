(() => {
    let activeDocId = null;
    let activeDocTitle = "";
    let onAccessUpdatedCallback = null;
    let pendingTransferUser = null;
    let pendingTransferSelectEl = null;
    let pendingTransferPrevRole = "";
    let userSearchTimer = null;

    function notify(message, type = "success") {
        if (typeof window.showWorkspaceToast === "function") {
            window.showWorkspaceToast(message, type);
            return;
        }
        let toast = document.getElementById("global-access-toast");
        if (!toast) {
            toast = document.createElement("div");
            toast.id = "global-access-toast";
            toast.className = "toast hidden";
            document.body.appendChild(toast);
        }
        toast.textContent = message;
        toast.className = `toast ${type}`;
        setTimeout(() => toast.classList.add("hidden"), 4000);
    }

    function ensureModalsInserted() {
        if (document.getElementById("access-list-overlay")) return;

        const wrapper = document.createElement("div");
        wrapper.innerHTML = `
            <!-- Окно 1: Список доступа к файлу -->
            <div id="access-list-overlay" class="modal-overlay hidden" role="dialog" aria-modal="true">
                <div class="modal-window">
                    <div class="modal-header">
                        <div>
                            <h2 class="modal-title">Доступ к файлу</h2>
                            <p id="access-modal-doc-title" class="modal-subtitle"></p>
                        </div>
                        <button type="button" id="access-list-close-btn" class="modal-close-btn" aria-label="Закрыть">&times;</button>
                    </div>

                    <div id="access-list-error" class="error-banner hidden"></div>

                    <div id="access-entries-list" class="access-entries-list"></div>

                    <div class="modal-footer">
                        <button type="button" id="open-grant-modal-btn" class="btn-primary modal-btn-auto">
                            + Выдать доступ
                        </button>
                        <button type="button" id="access-list-done-btn" class="btn-secondary-doc">
                            Готово
                        </button>
                    </div>
                </div>
            </div>

            <!-- Окно 2: Выдача доступа (поиск по логину или почте) -->
            <div id="grant-access-overlay" class="modal-overlay hidden" role="dialog" aria-modal="true">
                <div class="modal-window modal-window-sm">
                    <div class="modal-header">
                        <div>
                            <h2 class="modal-title">Выдать доступ</h2>
                            <p class="modal-subtitle">Найдите пользователя по логину или почте</p>
                        </div>
                        <button type="button" id="grant-modal-close-btn" class="modal-close-btn" aria-label="Закрыть">&times;</button>
                    </div>

                    <div id="grant-access-error" class="error-banner hidden"></div>

                    <form id="grant-access-form" class="auth-form">
                        <div class="form-group">
                            <label for="grant-identifier-input">Логин или электронная почта</label>
                            <input
                                type="text"
                                id="grant-identifier-input"
                                placeholder="Введите никнейм или email..."
                                autocomplete="off"
                                required
                            >
                            <div id="user-search-suggestions" class="user-suggestions hidden"></div>
                        </div>

                        <div class="form-group">
                            <label for="grant-role-select">Роль пользователя</label>
                            <select id="grant-role-select" class="modal-select">
                                <option value="editor">Редактор (чтение и редактирование)</option>
                                <option value="viewer">Зритель (только чтение)</option>
                            </select>
                        </div>

                        <div class="modal-footer">
                            <button type="button" id="grant-back-btn" class="btn-secondary-doc">
                                Назад к списку
                            </button>
                            <button type="submit" id="grant-submit-btn" class="btn-primary modal-btn-auto">
                                Предоставить доступ
                            </button>
                        </div>
                    </form>
                </div>
            </div>

            <!-- Окно 3: Подтверждение передачи владения -->
            <div id="transfer-confirm-overlay" class="modal-overlay hidden" role="dialog" aria-modal="true">
                <div class="modal-window modal-window-sm">
                    <div class="modal-header">
                        <h2 class="modal-title">Передача владения файлом</h2>
                        <button type="button" id="transfer-cancel-x" class="modal-close-btn" aria-label="Закрыть">&times;</button>
                    </div>

                    <p id="transfer-confirm-text" class="confirm-text"></p>

                    <div class="modal-footer">
                        <button type="button" id="transfer-cancel-btn" class="btn-secondary-doc">
                            Отмена
                        </button>
                        <button type="button" id="transfer-confirm-btn" class="btn-danger-solid">
                            Подтвердить передачу
                        </button>
                    </div>
                </div>
            </div>
        `;
        document.body.appendChild(wrapper);
        bindModalEvents();
    }

    function showBannerError(elementId, message) {
        const el = document.getElementById(elementId);
        if (!el) return;
        el.textContent = message;
        el.classList.remove("hidden");
    }

    function hideBannerError(elementId) {
        const el = document.getElementById(elementId);
        if (!el) return;
        el.textContent = "";
        el.classList.add("hidden");
    }

    function closeAllAccessModals() {
        document.getElementById("access-list-overlay")?.classList.add("hidden");
        document.getElementById("grant-access-overlay")?.classList.add("hidden");
        document.getElementById("transfer-confirm-overlay")?.classList.add("hidden");
    }

    function openConfirmTransferModal(entry, selectEl) {
        pendingTransferUser = entry;
        pendingTransferSelectEl = selectEl;
        pendingTransferPrevRole = entry.role;

        const textEl = document.getElementById("transfer-confirm-text");
        textEl.textContent =
            `Вы уверены, что хотите передать права владельца на файл «${activeDocTitle}» ` +
            `пользователю @${entry.username} (${entry.full_name})? ` +
            `Файл физически переместится в его директорию на сервере, ваша роль изменится на «Редактор», ` +
            `а роли остальных участников сохранятся.`;

        document.getElementById("transfer-confirm-overlay").classList.remove("hidden");
    }

    function cancelTransferModal() {
        if (pendingTransferSelectEl && pendingTransferPrevRole) {
            pendingTransferSelectEl.value = pendingTransferPrevRole;
        }
        pendingTransferUser = null;
        pendingTransferSelectEl = null;
        document.getElementById("transfer-confirm-overlay").classList.add("hidden");
    }

    function renderAccessEntries(entries) {
        const container = document.getElementById("access-entries-list");
        container.innerHTML = "";

        entries.forEach((entry) => {
            const row = document.createElement("div");
            row.className = "access-entry-row";

            const userInfo = document.createElement("div");
            userInfo.className = "access-user-info";

            const avatar = document.createElement("div");
            avatar.className = "avatar-circle small";
            avatar.style.backgroundColor = entry.avatar_color;
            avatar.textContent = entry.avatar_letter;

            const textBlock = document.createElement("div");
            textBlock.className = "access-user-text";

            const nameLine = document.createElement("div");
            nameLine.className = "access-user-fullname";
            nameLine.textContent = entry.full_name;
            if (entry.is_editing_now) {
                const onlineDot = document.createElement("span");
                onlineDot.className = "online-indicator";
                onlineDot.textContent = "в файле";
                nameLine.appendChild(onlineDot);
            }

            const metaLine = document.createElement("div");
            metaLine.className = "access-user-meta";
            metaLine.textContent = `@${entry.username} • ${entry.email}`;

            textBlock.appendChild(nameLine);
            textBlock.appendChild(metaLine);
            userInfo.appendChild(avatar);
            userInfo.appendChild(textBlock);

            const actions = document.createElement("div");
            actions.className = "access-row-actions";

            if (entry.role === "owner") {
                const ownerBadge = document.createElement("span");
                ownerBadge.className = "owner-static-badge";
                ownerBadge.textContent = "Владелец (Вы)";
                actions.appendChild(ownerBadge);
            } else {
                const roleSelect = document.createElement("select");
                roleSelect.className = "access-role-select";
                roleSelect.innerHTML = `
                    <option value="editor" ${entry.role === "editor" ? "selected" : ""}>Редактор</option>
                    <option value="viewer" ${entry.role === "viewer" ? "selected" : ""}>Зритель</option>
                    <option value="transfer_owner">Передать владение...</option>
                `;

                roleSelect.addEventListener("change", async () => {
                    hideBannerError("access-list-error");
                    const chosen = roleSelect.value;

                    if (chosen === "transfer_owner") {
                        openConfirmTransferModal(entry, roleSelect);
                        return;
                    }

                    roleSelect.disabled = true;
                    try {
                        const resp = await fetch(
                            `/api/documents/${activeDocId}/access/${entry.user_id}`,
                            {
                                method: "PATCH",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({ role: chosen }),
                            }
                        );
                        const data = await resp.json().catch(() => null);
                        if (resp.ok && data) {
                            renderAccessEntries(data.entries);
                            notify(`Роль @${entry.username} изменена`, "success");
                            onAccessUpdatedCallback?.();
                        } else {
                            roleSelect.value = entry.role;
                            showBannerError(
                                "access-list-error",
                                data?.detail || "Не удалось изменить роль."
                            );
                        }
                    } catch {
                        roleSelect.value = entry.role;
                        showBannerError("access-list-error", "Ошибка соединения с сервером.");
                    } finally {
                        roleSelect.disabled = false;
                    }
                });

                const revokeBtn = document.createElement("button");
                revokeBtn.type = "button";
                revokeBtn.className = "btn-revoke-user";
                revokeBtn.title = "Исключить пользователя (отозвать доступ)";
                revokeBtn.textContent = "Исключить";

                revokeBtn.addEventListener("click", async () => {
                    hideBannerError("access-list-error");
                    revokeBtn.disabled = true;
                    try {
                        const resp = await fetch(
                            `/api/documents/${activeDocId}/access/${entry.user_id}`,
                            { method: "DELETE" }
                        );
                        const data = await resp.json().catch(() => null);
                        if (resp.ok) {
                            row.remove();
                            await fetchAndRenderAccessList();
                            notify(`Доступ для @${entry.username} отозван`, "success");
                            onAccessUpdatedCallback?.();
                        } else {
                            showBannerError(
                                "access-list-error",
                                data?.detail || "Не удалось отозвать доступ."
                            );
                        }
                    } catch {
                        showBannerError("access-list-error", "Ошибка соединения с сервером.");
                    } finally {
                        revokeBtn.disabled = false;
                    }
                });

                actions.appendChild(roleSelect);
                actions.appendChild(revokeBtn);
            }

            row.appendChild(userInfo);
            row.appendChild(actions);
            container.appendChild(row);
        });
    }

    async function fetchAndRenderAccessList() {
        hideBannerError("access-list-error");
        const container = document.getElementById("access-entries-list");
        container.innerHTML = `<div class="notif-empty">Загрузка списка доступа...</div>`;

        try {
            const response = await fetch(`/api/documents/${activeDocId}/access`);
            const data = await response.json().catch(() => null);
            if (!response.ok || !data) {
                showBannerError(
                    "access-list-error",
                    data?.detail || "Не удалось загрузить список доступа."
                );
                container.innerHTML = "";
                return;
            }
            activeDocTitle = data.document_title;
            document.getElementById("access-modal-doc-title").textContent = data.document_title;
            renderAccessEntries(data.entries);
        } catch {
            showBannerError("access-list-error", "Ошибка соединения с сервером.");
            container.innerHTML = "";
        }
    }

    function bindModalEvents() {
        const listOverlay = document.getElementById("access-list-overlay");
        const grantOverlay = document.getElementById("grant-access-overlay");
        const grantForm = document.getElementById("grant-access-form");
        const identifierInput = document.getElementById("grant-identifier-input");
        const roleSelect = document.getElementById("grant-role-select");
        const suggestionsBox = document.getElementById("user-search-suggestions");

        document.getElementById("access-list-close-btn").addEventListener("click", closeAllAccessModals);
        document.getElementById("access-list-done-btn").addEventListener("click", closeAllAccessModals);

        // Открытие второго окна ("Выдать доступ")
        document.getElementById("open-grant-modal-btn").addEventListener("click", () => {
            hideBannerError("grant-access-error");
            identifierInput.value = "";
            roleSelect.value = "editor";
            suggestionsBox.classList.add("hidden");
            suggestionsBox.innerHTML = "";
            grantOverlay.classList.remove("hidden");
            identifierInput.focus();
        });

        function closeGrantModal() {
            grantOverlay.classList.add("hidden");
            suggestionsBox.classList.add("hidden");
        }

        document.getElementById("grant-modal-close-btn").addEventListener("click", closeGrantModal);
        document.getElementById("grant-back-btn").addEventListener("click", closeGrantModal);

        // Живой поиск пользователей по логину или почте
        identifierInput.addEventListener("input", () => {
            const q = identifierInput.value.trim();
            clearTimeout(userSearchTimer);
            if (q.length < 1) {
                suggestionsBox.classList.add("hidden");
                suggestionsBox.innerHTML = "";
                return;
            }

            userSearchTimer = setTimeout(async () => {
                try {
                    const resp = await fetch(
                        `/api/documents/users/search?q=${encodeURIComponent(q)}`
                    );
                    if (!resp.ok) return;
                    const users = await resp.json();
                    suggestionsBox.innerHTML = "";

                    if (!users || users.length === 0) {
                        suggestionsBox.classList.add("hidden");
                        return;
                    }

                    users.forEach((u) => {
                        const item = document.createElement("button");
                        item.type = "button";
                        item.className = "user-suggestion-item";
                        item.innerHTML = `
                            <span class="avatar-circle small" style="background-color: ${u.avatar_color};">${u.avatar_letter}</span>
                            <div class="access-user-text">
                                <div class="access-user-fullname"></div>
                                <div class="access-user-meta"></div>
                            </div>
                        `;
                        item.querySelector(".access-user-fullname").textContent = u.full_name;
                        item.querySelector(".access-user-meta").textContent = `@${u.username} • ${u.email}`;

                        item.addEventListener("click", () => {
                            identifierInput.value = u.username;
                            suggestionsBox.classList.add("hidden");
                        });

                        suggestionsBox.appendChild(item);
                    });
                    suggestionsBox.classList.remove("hidden");
                } catch {
                    // Игнорируем сбой автодополнения
                }
            }, 180);
        });

        // Выдача доступа
        grantForm.addEventListener("submit", async (event) => {
            event.preventDefault();
            hideBannerError("grant-access-error");

            const submitBtn = document.getElementById("grant-submit-btn");
            submitBtn.disabled = true;

            try {
                const resp = await fetch(`/api/documents/${activeDocId}/access`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        identifier: identifierInput.value.trim(),
                        role: roleSelect.value,
                    }),
                });
                const data = await resp.json().catch(() => null);

                if (resp.ok && data) {
                    closeGrantModal();
                    renderAccessEntries(data.entries);
                    notify("Доступ успешно предоставлен", "success");
                    onAccessUpdatedCallback?.();
                } else {
                    showBannerError(
                        "grant-access-error",
                        data?.detail || "Не удалось выдать доступ."
                    );
                }
            } catch {
                showBannerError("grant-access-error", "Ошибка соединения с сервером.");
            } finally {
                submitBtn.disabled = false;
            }
        });

        // Окно подтверждения передачи владения
        document.getElementById("transfer-cancel-btn").addEventListener("click", cancelTransferModal);
        document.getElementById("transfer-cancel-x").addEventListener("click", cancelTransferModal);

        document.getElementById("transfer-confirm-btn").addEventListener("click", async () => {
            if (!pendingTransferUser) return;
            const confirmBtn = document.getElementById("transfer-confirm-btn");
            confirmBtn.disabled = true;

            try {
                const resp = await fetch(
                    `/api/documents/${activeDocId}/transfer-ownership`,
                    {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ target_user_id: pendingTransferUser.user_id }),
                    }
                );

                if (resp.ok) {
                    const newOwnerName = pendingTransferUser.username;
                    closeAllAccessModals();
                    notify(
                        `Владение файлом передано пользователю @${newOwnerName}. Вы теперь редактор.`,
                        "success"
                    );
                    onAccessUpdatedCallback?.({ ownershipTransferred: true });
                } else {
                    const data = await resp.json().catch(() => null);
                    cancelTransferModal();
                    showBannerError(
                        "access-list-error",
                        data?.detail || "Не удалось передать владение файлом."
                    );
                }
            } catch {
                cancelTransferModal();
                showBannerError("access-list-error", "Ошибка соединения с сервером.");
            } finally {
                confirmBtn.disabled = false;
            }
        });

        // Закрытие по клику на фон
        listOverlay.addEventListener("click", (e) => {
            if (e.target === listOverlay) closeAllAccessModals();
        });
    }

    window.openAccessModal = (documentId, documentTitle, onUpdated = null) => {
        ensureModalsInserted();
        activeDocId = documentId;
        activeDocTitle = documentTitle || "";
        onAccessUpdatedCallback = onUpdated;

        document.getElementById("access-modal-doc-title").textContent = activeDocTitle;
        document.getElementById("access-list-overlay").classList.remove("hidden");
        fetchAndRenderAccessList();
    };
})();
