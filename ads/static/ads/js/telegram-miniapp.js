(() => {
  const app = window.Telegram?.WebApp;
  if (!app) return;

  function resize() {
    const insets = app.contentSafeAreaInset;
    const root = document.documentElement;
    root.style.setProperty("--telegram-safe-top", `${insets?.top || 0}px`);
    root.style.setProperty("--telegram-safe-bottom", `${insets?.bottom || 0}px`);
  }

  app.ready();
  app.expand();
  if (app.isVersionAtLeast("6.1")) {
    app.setHeaderColor("#ffffff");
    app.setBackgroundColor("#f7f8fb");
    if (location.pathname === "/" || location.pathname === "/telegram/") {
      app.BackButton.hide();
    } else {
      app.BackButton.show();
      app.BackButton.onClick(() => {
        if (document.referrer.startsWith(location.origin + "/")) history.back();
        else location.assign("/");
      });
    }
  }
  resize();
  app.onEvent("contentSafeAreaChanged", resize);
  app.onEvent("safeAreaChanged", resize);

  document.querySelectorAll("[data-telegram-link]").forEach((link) => {
    link.addEventListener("click", (event) => {
      if (!app.initData || typeof app.openTelegramLink !== "function") return;
      event.preventDefault();
      app.openTelegramLink(link.href);
    });
  });

  const subscriptions = document.querySelector("[data-telegram-subscriptions]");
  if (subscriptions && app.initData && app.isVersionAtLeast("6.9") && typeof app.requestWriteAccess === "function") {
    subscriptions.addEventListener("submit", (event) => {
      if (subscriptions.dataset.botCanWrite === "1" || !subscriptions.querySelector('input[type="checkbox"]:checked')) return;
      event.preventDefault();
      app.requestWriteAccess((granted) => {
        if (!granted) {
          subscriptions.querySelector("[data-telegram-subscription-status]").textContent = "Подписки выключены. Чтобы их включить, разрешите сообщения от бота.";
          return;
        }
        subscriptions.elements.write_granted.value = "1";
        subscriptions.submit();
      });
    });
  }

  const gate = document.querySelector("[data-telegram-gate]");
  if (!gate) return;
  const status = document.querySelector("[data-telegram-status]");
  if (!app.initData) {
    status.textContent = "Откройте приложение через кнопку в Telegram-боте Доски.";
    return;
  }

  async function signIn() {
    try {
      const response = await fetch(gate.dataset.telegramGate, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": gate.querySelector('[name="csrfmiddlewaretoken"]').value,
        },
        body: JSON.stringify({ init_data: app.initData }),
        signal: AbortSignal.timeout(12000),
      });
      const result = await response.json();
      if (!response.ok) {
        status.textContent = result.detail || "Не удалось войти. Откройте приложение ещё раз.";
        return;
      }
      const destinations = ["/", "/telegram/connect/", "/settings/", "/messages/", "/notifications/", "/help/"];
      if (destinations.includes(result.url)) location.replace(result.url);
    } catch {
      status.textContent = "Нет соединения с Доской. Закройте приложение и попробуйте ещё раз.";
    }
  }
  signIn();
})();
