document.addEventListener("DOMContentLoaded", () => {
    const tabButtons = document.querySelectorAll(".tab-btn");
    const loginForm = document.getElementById("login-form");
    const registerForm = document.getElementById("register-form");
    const errorBanner = document.getElementById("auth-error");

    function showError(message) {
        errorBanner.textContent = message;
        errorBanner.classList.remove("hidden");
    }

    function clearError() {
        errorBanner.textContent = "";
        errorBanner.classList.add("hidden");
    }

    function extractErrorMessage(data, fallback) {
        if (!data || !data.detail) {
            return fallback;
        }
        if (typeof data.detail === "string") {
            return data.detail;
        }
        if (Array.isArray(data.detail) && data.detail.length > 0) {
            const rawMsg = data.detail[0].msg || fallback;
            return rawMsg.replace(/^Value error,\s*/i, "");
        }
        return fallback;
    }

    // Переключение вкладок Вход / Регистрация
    tabButtons.forEach((btn) => {
        btn.addEventListener("click", () => {
            clearError();
            tabButtons.forEach((b) => b.classList.remove("active"));
            btn.classList.add("active");

            if (btn.dataset.tab === "login") {
                loginForm.classList.remove("hidden");
                registerForm.classList.add("hidden");
            } else {
                registerForm.classList.remove("hidden");
                loginForm.classList.add("hidden");
            }
        });
    });

    // Глаз для показа/скрытия пароля
    document.querySelectorAll(".toggle-password").forEach((btn) => {
        btn.addEventListener("click", () => {
            const input = document.getElementById(btn.dataset.target);
            const eyeOpen = btn.querySelector(".eye-open");
            const eyeClosed = btn.querySelector(".eye-closed");

            if (input.type === "password") {
                input.type = "text";
                eyeOpen.classList.add("hidden");
                eyeClosed.classList.remove("hidden");
            } else {
                input.type = "password";
                eyeOpen.classList.remove("hidden");
                eyeClosed.classList.add("hidden");
            }
        });
    });

    // Отправка формы входа
    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        clearError();

        const submitBtn = loginForm.querySelector('button[type="submit"]');
        submitBtn.disabled = true;

        try {
            const response = await fetch("/api/auth/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    identifier: document.getElementById("login-identifier").value,
                    password: document.getElementById("login-password").value,
                }),
            });

            if (response.ok) {
                window.location.href = "/";
                return;
            }

            const data = await response.json().catch(() => null);
            showError(extractErrorMessage(data, "Не удалось выполнить вход."));
        } catch {
            showError("Ошибка соединения с сервером.");
        } finally {
            submitBtn.disabled = false;
        }
    });

    // Отправка формы регистрации
    registerForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        clearError();

        const submitBtn = registerForm.querySelector('button[type="submit"]');
        submitBtn.disabled = true;

        try {
            const response = await fetch("/api/auth/register", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    username: document.getElementById("reg-username").value,
                    email: document.getElementById("reg-email").value,
                    full_name: document.getElementById("reg-fullname").value,
                    password: document.getElementById("reg-password").value,
                }),
            });

            if (response.ok) {
                window.location.href = "/";
                return;
            }

            const data = await response.json().catch(() => null);
            showError(extractErrorMessage(data, "Не удалось завершить регистрацию."));
        } catch {
            showError("Ошибка соединения с сервером.");
        } finally {
            submitBtn.disabled = false;
        }
    });
});