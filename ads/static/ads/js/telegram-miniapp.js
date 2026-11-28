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
      if (result.url === "/" || result.url === "/telegram/connect/") location.replace(result.url);
    } catch {
      status.textContent = "Нет соединения с Доской. Закройте приложение и попробуйте ещё раз.";
    }
  }
  signIn();
})();
